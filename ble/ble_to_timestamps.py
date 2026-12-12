# Layer 1 alternative to gpio_to_timestamps.py: reads lap crossings straight from a
# Scalextric ARC Pro powerbase over Bluetooth LE instead of two GPIO finish-line
# sensors, and republishes them on the same car_timestamp contract. One container
# replaces both gpio/gpio_to_timestamps.py instances (BLE reports all 6 digital
# car IDs over one connection, gpio needs one process per physical lane sensor).
#
#   export MQTT_HOSTNAME=mosquitto
#   export BLE_ADDRESS=AA:BB:CC:DD:EE:FF   # optional, skips the discovery scan
#   python3 ble_to_timestamps.py
#
# Requires BlueZ's D-Bus socket to be reachable from the container
# (bind-mount /var/run/dbus) and a working Bluetooth adapter on the host.

import asyncio
import itertools
import json
import logging
import os
import secrets
import time
from typing import NamedTuple

import paho.mqtt.client as mqtt      # uses >= 2.0.0
from bleak import BleakClient, BleakScanner

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

mqtt_hostname = os.getenv('MQTT_HOSTNAME')
logger.info(f"MQTT_HOSTNAME: {mqtt_hostname}")

# BLE_ADDRESS skips the discovery scan and connects to a known powerbase directly —
# the recommended mode on a dedicated race Pi, since scanning by name needs broader
# Bluetooth capabilities than connecting to a known address.
device_name = os.getenv('BLE_DEVICE_NAME', 'Scalextric ARC')
device_address = os.getenv('BLE_ADDRESS')
scan_timeout = float(os.getenv('BLE_SCAN_TIMEOUT', '10'))
reconnect_delay = float(os.getenv('BLE_RECONNECT_DELAY', '5'))
# How hard to chase the first reconnect. See the backoff in run().
RECONNECT_FAST_DELAY = float(os.getenv('BLE_RECONNECT_FAST_DELAY', '1'))
RECONNECT_FAST_WINDOW_S = float(os.getenv('BLE_RECONNECT_FAST_WINDOW', '30'))

MQTT_TIMESTAMP_TOPIC = "car_timestamp"
# This Layer 1's stable name (#116): on every crossing, and the key of its own retained
# status topic, so another Layer 1 running alongside (GPIO, timing laps while this one
# controls power) can't overwrite it. Unlike `source` it doesn't change between runs.
LAYER1 = "ble"
STATUS_TOPIC = f"layer1_status/{LAYER1}"
MQTT_CLOCK_TOPIC = "layer1_clock"

# Plan A (docs/lap-timing-plan.md), confirmed by HW-12 on 2026-09-20: the Throttle
# characteristic's throttleTimestamp is a live reading of the same clock the Slot
# crossings are stamped on, so notifying it gives lapdata a steady stream of
# (clock, counter) samples to anchor against — including while the cars are sitting on
# the grid, which is when lap 1's anchor has to be right. 'none' turns it off, leaving
# only crossings to anchor from (plan C).
clock_heartbeat = os.getenv('BLE_CLOCK_HEARTBEAT', 'throttle').strip().lower()

# Scalextric ARC "slot" GATT characteristic (notify-only). Confirmed against
# github.com/RazManager/ScalextricArcBleProtocolExplorer, which implements
# Scalextric's official ARC BLE protocol doc. Notification payload (18 bytes,
# little-endian):
#   byte[0]      packet sequence
#   byte[1]      CarId, 1-6 — already the digital car ID, no CARCODE bit-decode needed
#   byte[2:6]    TimestampStartFinish1 (uint32 ticks) — physical lane 1 sensor
#   byte[6:10]   TimestampStartFinish2 (uint32 ticks) — physical lane 2 sensor
#   byte[10:18]  pitlane timestamps — unused, this project has no pit lane feature
SLOT_CHARACTERISTIC_UUID = "00003b0b-0000-1000-8000-00805f9b34fb"

# ⚠️ Powerbase timestamps count in 10ms ticks, NOT the milliseconds the protocol doc says.
# Measured on a real ARC Pro on 2026-09-18 (hardware_check.py): four independent checks
# put the device clock at 0.1x wall time when read as ms — HW-04 lap deltas (a 54.08s
# lap read "5.296s"), HW-10's drift over 125 crossings (902,424 ppm = 0.098x), and
# HW-12's throttleTimestamp rate (0.1x), with HW-06's halt arithmetic only consistent in
# ticks. Read as ms, every lap came out ~10x short and fell under MINIMUM_LAP_TIME. It
# applies to both the Slot and the throttleTimestamp values. Every conversion of a device
# value to seconds goes through device_seconds(), including hardware_check.py and the
# mock powerbase, so this is the one place the unit lives.
DEVICE_TICK_S = 0.01


def device_seconds(ticks: int) -> float:
    return ticks * DEVICE_TICK_S

# Throttle characteristic (notify, 20 bytes, "many times per second"):
#   byte[0]      packet sequence
#   byte[1:7]    throttle per car, 0...0x3f, +0x40 brake button, +0x80 lane-change button
#   byte[7:11]   throttleTimestamp (uint32 ticks, see DEVICE_TICK_S) — "when the throttle
#                packet was last updated"
#   byte[11]     isDigital flags, then firmware versions — unused
# Not subscribed to yet. HW-12 in hardware_check.py finds out whether throttleTimestamp is
# a live reading of the same clock as the Slot timestamps; if it is, the lap-timing
# redesign (docs/lap-timing-plan.md) uses it as a clock heartbeat.
THROTTLE_CHARACTERISTIC_UUID = "00003b09-0000-1000-8000-00805f9b34fb"

# Command characteristic (write-only, 20 bytes): byte 0 selects one of these overall
# powerbase states (power + whether Slot characteristic timestamps tick/halt/reset);
# bytes 1-6 are the per-car power multiplier, 7-12 rumble, 13-18 brake, 19 KERS — see
# ble/reference/Scalextric_ARC_BLE_Protocol.md for the full table.
COMMAND_CHARACTERISTIC_UUID = "00003b0a-0000-1000-8000-00805f9b34fb"
NO_POWER_TIMER_STOPPED = 0
NO_POWER_TIMER_TICKING = 1
POWER_ON_RACE_TRIGGER = 2
POWER_ON_RACING = 3
POWER_ON_TIMER_HALT = 4
NO_POWER_REBOOT_PIC18 = 5

# Per-car power multiplier (Command bytes 1-6). Under POWER_ON_RACING the protocol doc
# is explicit that "power outputs follow the throttle levels *and* the car power bytes",
# so these are NOT inert padding: leaving them at 0 caps every car at zero output and
# no car moves however hard its trigger is pulled. 0x3f is the documented maximum, i.e.
# "throttle passes through untouched" — the GPIO-parity behaviour this Layer 1 wants.
# The 0x80 bit (app drives the car directly, ignoring its controller) stays clear; it's
# what a future ghost-car or fuel-cut feature would set.
FULL_POWER = 0x3F
NO_POWER = 0x00


def power_pct_to_multiplier(pct: int) -> int:
    """Percent of full power (0-100), as lapdata's race manager publishes in
    race_state.power_pct, to a Command characteristic multiplier byte (0x00-0x3f).

    ⚠️ Linear, and UNVALIDATED beyond the four points HW-03 actually measured on real
    hardware (0x3f full speed, 0x2f and 0x20 visibly slower, 0x00 stopped) — see
    docs/per-car-power-plan.md. Treat any percent other than 0 or 100 as nominal, not a
    promise of proportional speed, until a real calibration sweep exists.
    """
    pct = max(0, min(100, pct))
    return round(pct * FULL_POWER / 100)


class PowerState(NamedTuple):
    """One Command characteristic write: the powerbase state byte and the per-car power
    multiplier that goes with it. The pair travels together because either one alone is
    ambiguous — POWER_ON_RACING means "cars race" or "cars stand still" depending
    entirely on the multiplier."""
    command: int
    power: int


# ⚠️ Stopping the cars must NEVER stop the powerbase's counter (Greg, 2026-09-20).
#
# The protocol offers no state that cuts power and leaves the timestamps ticking: 0 and 1
# zero them, 2 and 4 freeze them. So stopping the cars via the state byte would break the
# counter mid-race, forcing a new clock at the cut and another at the restart, and every
# lap spanning the stoppage would go through lapdata's anchor instead of being an exact
# counter subtraction.
#
# Holding the multiplier at zero under POWER_ON_RACING instead leaves the counter running
# throughout, so the counter never breaks, no clock changes, and the lap either side of a
# yellow flag is one long lap measured exactly — which is what it really was. Cars sat
# still for 30s of it; that is expected and correct.
#
# ✅ CONFIRMED on a real ARC Pro, 2026-09-20 (HW-03): with a trigger held flat, the car ran
# at 0x3f, slowed distinctly at 0x2f and again at 0x20, and STOPPED at 0x00 — and the
# counter advanced at rate 1.0 through every step, the 0x00 one included. So both halves
# hold: a zero multiplier really does stop the car, and it does it without breaking the
# counter. PowerState(POWER_ON_TIMER_HALT, NO_POWER) remains the fallback if a different
# powerbase or firmware ever disagrees.
#
# Note this leaves the track energised (command 3 keeps power on the rails, which digital
# Scalextric needs for its data signal anyway) — it stops the cars, it does not kill the
# track.
TRACK_RACING = PowerState(POWER_ON_RACING, FULL_POWER)
CARS_STOPPED = PowerState(POWER_ON_RACING, NO_POWER)

# Per car-ID (index 0..5 = car 1..6): last-seen raw StartFinish1/2 values, so a
# notification only turns into a crossing when one of them actually changed —
# the powerbase renotifies the full slot state on any field change, not just laps.
# [None, None] means "not yet seeded since connecting", which is distinct from
# [0, 0] ("seen, and the powerbase's timers are at zero") — see
# handle_slot_notification().
_last_start_finish = [[None, None] for _ in range(6)]
# Which clock each car's baseline above was recorded on. Without this, a timer reset
# would start SIX new clocks rather than one: each car's zeroed packet over the next
# rotation reads as "went backwards" in turn. See handle_slot_notification().
_baseline_clock: list = [None] * 6

# The clock id published alongside every counter. lapdata compares these for equality
# and never parses them, so the shape is ours alone — but the rules are not:
#
#   1. Within one clock, counter_ms advances at real-time rate.
#   2. We start a new clock whenever that stops being true, OR MIGHT HAVE.
#   3. A clock value is never reused, across container restarts included — hence the
#      random per-process part. A restarted ble publishing "ble:1" again would have
#      lapdata comparing its counters against the dead process's.
#
# ⚠️ Rule 2 is now the thing that can go wrong. Missing an event that breaks the counter
# reproduces the old post-halt bug in a new place: lapdata would subtract counters
# across a discontinuity and believe the answer. Every such event needs a test.
_PROCESS_ID = secrets.token_hex(3)
_clock_sequence = itertools.count(1)
_clock = ''


def _new_clock(reason: str) -> str:
    """Start a new clock: the counter has broken continuity, or may have."""
    global _clock
    _clock = f"ble:{_PROCESS_ID}:{next(_clock_sequence)}"
    logger.info(f"New Layer 1 clock {_clock} — {reason}")
    return _clock


_new_clock('process start')

# Crossings are numbered 1, 2, 3… for this process, so lapdata can tell when one never
# reached it (#78): `seq` over every crossing, so a loss shows on the very next one, and
# `car_seq` per car, which names the car once it next crosses. `source` names the process,
# so a restart is a new sequence rather than one that went backwards; like the clock,
# lapdata only compares it for equality. Numbered at publish, so a car crossing twice
# while the powerbase link is down (it keeps only the latest stamp) is the one loss this
# can't see.
SOURCE = f"ble:{_PROCESS_ID}"
_crossing_sequence = itertools.count(1)
_car_sequence = [itertools.count(1) for _ in range(6)]

# Commands that break the Slot timestamps' continuity: 0 and 1 zero them, 2 and 4 freeze
# them. Freezing is the easy one to miss — it stops the clock WITHOUT moving it backwards,
# so the backwards-detection in handle_slot_notification() can never catch it.
#
# ⚠️ This project no longer sends any of them: stopping the cars is CARS_STOPPED (command
# 3 at a zero multiplier), which leaves the counter running. The machinery stays because
# it is cheap and the alternative is silent, wrong lap times — a future limp mode, an
# operator's external ARC app, or the HW-03 fallback could all put one of these on the
# wire, and lapdata must see a new clock if any of them does.
#
# ⚠️ HW-11 settles whether command 1 zeroes once and then ticks (its name says so) or
# holds at zero until command 3. It is in this set on the assumption it may hold; if the
# hardware says it ticks, move it out — it then starts a new clock at the write, and
# command 3 after it is not a restart.
_TIMESTAMP_BREAKING_COMMANDS = {NO_POWER_TIMER_STOPPED, NO_POWER_TIMER_TICKING,
                                POWER_ON_RACE_TRIGGER, POWER_ON_TIMER_HALT}

# Whether the powerbase's timestamps are (or may be) frozen. Starts True (and is reset
# on every connect) because we don't know what state the powerbase was left in.
_timestamps_halted = True

# time.monotonic() when the BLE link dropped, or None while connected. Only used to say
# how long we were away in the reconnect log — nothing times a lap with it.
_disconnected_at: float | None = None

# The highest counter value seen from the powerbase, from a crossing or a heartbeat. Its
# job is diagnostic: logged on reconnect so a smaller value afterwards identifies a power
# cycle at a glance, which is otherwise invisible in the logs and is exactly what a
# "we lost two laps" report needs to be checked against.
_last_counter_ms_seen: int | None = None

# Retry for a Command write that fails while connected (a disconnect is covered instead
# by run()'s connect-time write). Without it a rejected CARS_STOPPED would leave cars
# racing until the next race_state transition. Backs off so a powerbase that
# rejects every write (ARC One: no Command characteristic) isn't hammered. Only ever
# touched on bleak's loop.
POWER_RETRY_INITIAL_DELAY = 1.0
POWER_RETRY_MAX_DELAY = 30.0
_power_retry_at: float | None = None   # time.monotonic() at which a retry is due
_power_retry_delay = POWER_RETRY_INITIAL_DELAY

# Set once BLE is connected (inside run()), cleared on disconnect. Lets
# handle_race_control(), which runs on paho's own MQTT thread, hand a GATT write
# off to bleak's asyncio client safely via run_coroutine_threadsafe (see
# send_command() below) — bleak's client isn't thread-safe to call directly.
_bleak_client: BleakClient | None = None
_ble_loop: asyncio.AbstractEventLoop | None = None

# ⚠️ Any connection loss stops the cars (Greg, 2026-10-25): a link that is down is a lap
# that can't be counted, and drivers racing on unaware is how "you missed my lap"
# complaints happen. _power_hold names why the cars are held, or is None. While held:
# power stays 0, race_control power writes are ignored, and lapdata is asked to pause the
# race, so what the race says matches what the track is doing and an operator resumes it.
# The hold ends on a race_state that isn't racing (lapdata has paused, or there's no race).
RACING_STATES = ('ArmedForStart', 'Running', 'Yellow', 'SafetyCar')
# lapdata republishes race_state every 2s, so three missed beats means it is hung, or the
# broker or our link to it is gone.
RACE_STATE_TIMEOUT_S = 6.0
# After a powerbase reconnect, the stamps of crossings made while away arrive over one Slot
# rotation (~1.8s measured). They are real laps, so lapdata isn't asked to pause until
# they're in: a crossing reaching a Paused race is void.
POWERBASE_ROTATION_S = 2.5
MQTT_KEEPALIVE_S = 5
_power_hold: str | None = None
_pause_request_due: float | None = None   # time.monotonic() from which to ask lapdata to pause
_last_race_state_at = time.monotonic()
_powerbase_connected = False
# Which powerbase, and how the link is going (#118): shown in Admin and on every display.
_configured_address: str | None = None   # chosen in Admin, from the retained ble_config
_connected_powerbase: dict | None = None  # {'name', 'address'} while connected
_ble_error: str | None = 'connecting'     # why not connected (classify_ble_error), else None
_scan_requested = False                   # Admin's Scan: drop the link and look around
_last_scan: list = []                     # [{'name', 'address', 'rssi'}], strongest first
_last_race_state_name: str | None = None  # whether a race is under way (see _race_under_way)

mqtt_client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)

CAPABILITIES = ['lap_timing', 'power_control', 'throttle', 'rumble', 'car_id']


def _layer1_status(online: bool = True) -> str:
    """`online` is this container's own MQTT link (False only in its Last Will);
    `powerbase_connected` is the BLE link. Laps are only counted, and power only
    controllable, when both are up — displays show "Track offline" otherwise. Static
    otherwise: this Layer 1 always targets an ARC Pro powerbase, which is what the
    Command writes throughout this file assume. Nothing downstream may branch on
    'layer1', only on 'capabilities' (CLAUDE.md "Layer 1 capability advertising")."""
    return json.dumps({
        'layer1': LAYER1,
        'capabilities': CAPABILITIES,
        'timing_resolution_ms': 10,
        'online': online,
        'powerbase_connected': _powerbase_connected and online,
        # Which powerbase, and if not connected, why (#118). `address_fixed`: BLE_ADDRESS
        # is set, so Admin's choice is ignored.
        'powerbase': _connected_powerbase if (_powerbase_connected and online) else None,
        'chosen_address': device_address or _configured_address,  # = chosen_address(), defined below
        'address_fixed': bool(device_address),
        'error': None if (_powerbase_connected or not online) else _ble_error,
    })


# The broker publishes this if we vanish (a crash, a dropped Pi link), so lapdata pauses
# the race and every display says the track is offline.
mqtt_client.will_set(STATUS_TOPIC, _layer1_status(online=False), retain=True)


def counter_ms(device_ticks: int) -> int:
    """A raw powerbase tick count as the milliseconds the car_timestamp contract carries.
    Goes through device_seconds() so DEVICE_TICK_S stays the one place the unit lives."""
    return round(device_seconds(device_ticks) * 1000)


def _note_counter_seen(value_ms: int):
    """Remember the highest counter the powerbase has reported. Diagnostic only — see
    _last_counter_ms_seen."""
    global _last_counter_ms_seen
    if _last_counter_ms_seen is None or value_ms > _last_counter_ms_seen:
        _last_counter_ms_seen = value_ms


def publish_crossing(car_number: int, lane: int, device_ticks: int):
    """Publish the crossing as the powerbase's OWN counter, unconverted.

    Nothing here anchors it to anyone's wall clock any more. The powerbase measured this
    crossing at the sensor, and that number has no reporting jitter in it — the Slot
    characteristic's round-robin delay is in when we HEAR about it, not in the value.
    lapdata subtracts two of these to get a lap time, so the delay cancels out entirely
    and never reaches a lap. The anchor it keeps is only for lap 1.
    """
    _note_counter_seen(counter_ms(device_ticks))
    seq = next(_crossing_sequence)
    payload = {"car": car_number, "lane": lane,
               "counter_ms": counter_ms(device_ticks), "clock": _clock,
               "layer1": LAYER1, "source": SOURCE, "seq": seq,
               "car_seq": next(_car_sequence[car_number - 1])}
    # QoS 1 (#78): paho holds it while our broker link is down and sends it on reconnect,
    # and the broker queues it for lapdata's persistent session. A redelivery is dropped
    # by lapdata on (car, clock, counter_ms).
    mqtt_client.publish(MQTT_TIMESTAMP_TOPIC, payload=json.dumps(payload), qos=1)
    logger.info(f"car_timestamp: car={car_number} lane={lane} "
                f"counter={counter_ms(device_ticks)}ms clock={_clock} seq={seq}")


def decode_slot(data: bytearray) -> tuple[int, int, int] | None:
    """(car_id, StartFinish1, StartFinish2) in raw ticks from a Slot notification, or None for a
    packet to ignore. Shared with hardware_check.py, so the real powerbase is validated
    against exactly this decoding."""
    # Python slices truncate silently rather than raising, so a short packet would
    # yield a wrong int.from_bytes value that almost certainly differs from the stored
    # previous one — i.e. a fabricated lap. Bail instead. (Documented length is 18;
    # 10 is all we read, since the pitlane timestamps are unused.)
    if len(data) < 10:
        logger.warning(f"Ignoring short slot notification ({len(data)} bytes)")
        return None
    car_id = data[1]
    if not (1 <= car_id <= 6):
        return None
    return car_id, int.from_bytes(data[2:6], 'little'), int.from_bytes(data[6:10], 'little')


def decode_throttle(data: bytearray) -> tuple[int, tuple[int, ...]] | None:
    """(throttleTimestamp in raw ticks, the six raw per-car throttle bytes) from a Throttle
    notification, or None for a packet too short to hold them. Shared with
    hardware_check.py. Doesn't log a short packet: this characteristic notifies many times
    a second, so a misbehaving base would flood the log."""
    if len(data) < 11:
        return None
    return int.from_bytes(data[7:11], 'little'), tuple(data[1:7])


def handle_slot_notification(_sender, data: bytearray):
    decoded = decode_slot(data)
    if decoded is None:
        return
    car_id, timestamp1, timestamp2 = decoded
    idx = car_id - 1

    previous1, previous2 = _last_start_finish[idx]

    # A device timestamp moving BACKWARDS means the powerbase zeroed its timers
    # (commands 0/1, or a power cycle), so counters either side of it can't be compared:
    # a new clock.
    #
    # ⚠️ Only when this car's baseline is from the CURRENT clock. A reset zeroes all six
    # cars, and we see their zeroed packets one at a time over the next round-robin
    # rotation. Without this guard each of the remaining five would read as another
    # backwards jump and start another clock — six clocks for one reset, and every lap
    # that spanned any of them downgraded from an exact counter subtraction to an
    # anchored one.
    if (previous1 is not None and _baseline_clock[idx] == _clock
            and (timestamp1 < previous1 or timestamp2 < previous2)):
        _new_clock(f"powerbase timers went backwards (car {car_id})")

    # Record even a zero — the powerbase really does reset its timers on commands 0/1,
    # and storing that is what lets the next real crossing read as a change.
    _last_start_finish[idx] = [timestamp1, timestamp2]
    _baseline_clock[idx] = _clock

    # First packet EVER seen for this car: that was the baseline, publish nothing. The
    # powerbase keeps counting while nothing is connected (POWER_ON_RACING leaves
    # timestamps ticking — only commands 0 and 1 zero them), so on the first connect of
    # this process it hands us whatever each car's last crossing was, from a race we may
    # not even have been running. Comparing that against "unknown" would read as a change
    # and fake a lap for every car — six phantom laps at startup.
    #
    # ⚠️ This is NOT reached on a reconnect any more (Greg, 2026-09-20): run() keeps the
    # baselines, so a crossing made while the link was down is recognised as a change and
    # published like any other. Those are real laps and must be counted. See run().
    if previous1 is None:
        return

    # Compared against the baseline whatever clock it came from: the powerbase's values
    # run on continuously across a halt, so "changed" still means "crossed". Only the
    # clock the crossing is PUBLISHED on has to be the current one.
    if timestamp1 and timestamp1 != previous1:
        publish_crossing(car_id, 1, timestamp1)
    if timestamp2 and timestamp2 != previous2:
        publish_crossing(car_id, 2, timestamp2)


# At most one layer1_clock sample per this many seconds. The measured Throttle cadence
# is one notification per ~300ms (3.3/s, HW-12 on real hardware 2026-09-20), so on this
# powerbase nothing is ever actually dropped — this only bounds a future firmware that
# notifies faster.
#
# ⚠️ Deliberately a rate limit, NOT the "buffer a 100ms window and publish its
# least-delayed sample" the plan describes. Buffering would hold every sample back by up
# to a window before lapdata could stamp its arrival, which makes every sample LATER —
# and lateness is the only thing that degrades the anchor. Publishing promptly and
# dropping the excess is strictly better for the one job this has.
HEARTBEAT_MIN_INTERVAL_S = 0.1
_last_heartbeat_at: float | None = None


def publish_clock_sample(device_ticks: int):
    """Publish a bare reading of the powerbase's counter, for lapdata to pair with its
    own arrival time.

    This is what makes lap 1 accurate. Crossings anchor the clock too, but a car has to
    cross before they do — and lap 1 is timed from lights-out, which happens before any
    car has crossed anything. Throttle notifications arrive continuously, cars moving or
    not, so by the time the lights go out the anchor has long since converged.

    ⚠️ Published on the SLOT clock, because HW-12 measured throttleTimestamp to be a live
    reading of that same clock (same_clock, live_at_rest, the two anchors agreeing to
    148ms over 10 crossings). If a later powerbase or firmware ever keeps throttle on a
    clock of its own, these samples must carry their own clock id instead — a heartbeat
    from a different clock with a smaller offset would silently drag lapdata's anchor
    down, and a running minimum cannot notice that.
    """
    global _last_heartbeat_at
    now = time.monotonic()
    if _last_heartbeat_at is not None and now - _last_heartbeat_at < HEARTBEAT_MIN_INTERVAL_S:
        return
    _last_heartbeat_at = now
    _note_counter_seen(counter_ms(device_ticks))
    mqtt_client.publish(MQTT_CLOCK_TOPIC, payload=json.dumps(
        {"clock": _clock, "counter_ms": counter_ms(device_ticks)}))


def handle_throttle_notification(_sender, data: bytearray):
    """Throttle notifications are used ONLY as a clock heartbeat here. The throttle
    positions themselves are decoded and discarded — they belong to the fuel and
    jump-start features, which are not implemented (see CLAUDE.md)."""
    decoded = decode_throttle(data)
    if decoded is None:
        return
    publish_clock_sample(decoded[0])


def command_payload(command: int, power: int = FULL_POWER) -> bytes:
    """The 20-byte Command write: byte 0 is the powerbase state, bytes 1-6 the per-car
    power multiplier (not padding — see FULL_POWER), and rumble/brake/KERS (bytes 7-19)
    are genuinely unused. Shared with hardware_check.py, which only ever wants full
    power, hence the default."""
    return bytes([command]) + bytes([power] * 6) + bytes(13)


def _note_command_applied(command: int):
    """Start a new clock when our own write breaks the timestamps' continuity — at the
    halt AND again at the restart. Runs on bleak's loop, the same thread as
    handle_slot_notification(), so it can't interleave with a crossing.

    ⚠️ In normal operation nothing here fires after the connect-time write: a yellow flag
    or a pause sends CARS_STOPPED, which is command 3 at a zero multiplier and does not
    touch the counter (see TRACK_RACING/CARS_STOPPED). This is the safety net for a
    halting command reaching the powerbase some other way.

    Both ends matter, for different reasons. At the **restart**: a halt of D seconds
    leaves the counter D behind real time forever after, so counters either side of it
    are D apart in a way no subtraction can see. At the **halt**: the counter is frozen,
    so heartbeat samples during the halt would keep reporting the same value at later
    and later arrival times — on a fresh clock those are harmless, but on the pre-halt
    clock they would corrupt the anchor that pre-halt laps were timed on.

    Only on a transition. Re-sending POWER_ON_RACING while already racing (which
    handle_race_state does on several transitions) must not burn a clock: the counter
    never stopped, so nothing is discontinuous.
    """
    global _timestamps_halted
    if command in _TIMESTAMP_BREAKING_COMMANDS:
        if not _timestamps_halted:
            _new_clock(f"command {command} halted or zeroed the powerbase timestamps")
        _timestamps_halted = True
    elif _timestamps_halted:
        _new_clock(f"command {command} restarted the powerbase timestamps after a halt")
        _timestamps_halted = False


def _schedule_power_retry():
    global _power_retry_at, _power_retry_delay
    _power_retry_at = time.monotonic() + _power_retry_delay
    logger.warning(f"Retrying the power command in {_power_retry_delay:.0f}s")
    _power_retry_delay = min(_power_retry_delay * 2, POWER_RETRY_MAX_DELAY)


async def _retry_power_if_due():
    """Called once a second from run()'s connected loop. Retries with the power state
    the race calls for NOW, never the state that failed: by the time the retry runs that
    may be stale, and a retried CARS_STOPPED landing after a resume would hold the cars
    on a running race."""
    if _power_retry_at is None or time.monotonic() < _power_retry_at:
        return
    await _write_command_async(_command_for_power_pct(_last_seen_power_pct))


async def _write_command_async(state: PowerState):
    """Never raises. The Command write is an optional extra on top of this container's
    real job (publishing car_timestamp), so a powerbase that rejects it — no such
    characteristic on ARC One, GATT permission error, bad length — must not be able to
    tear down a working slot-notification subscription. Swallowing here also means the
    fire-and-forget send_command() path can't lose an exception in a dropped future."""
    global _power_retry_at, _power_retry_delay
    if not (_bleak_client and _bleak_client.is_connected):
        logger.warning(f"Cannot write command {state.command}: BLE not connected")
        return
    try:
        await _bleak_client.write_gatt_char(COMMAND_CHARACTERISTIC_UUID,
                                            command_payload(*state))
    except Exception as e:
        logger.error(f"Command characteristic write ({state.command}) failed: {e}")
        _schedule_power_retry()
        return
    _note_command_applied(state.command)
    _power_retry_at = None
    _power_retry_delay = POWER_RETRY_INITIAL_DELAY
    logger.info(f"Command characteristic <- {state.command} at power 0x{state.power:02x}")


def send_command(state: PowerState):
    """Thread-safe entry point for scheduling a Command characteristic write from
    outside bleak's asyncio loop (e.g. paho's on_message thread)."""
    # Read the global ONCE into a local. This runs on paho's thread while run()'s
    # finally clears _ble_loop on the bleak thread, so re-reading it after the None
    # check can hand run_coroutine_threadsafe a None loop — an AttributeError from
    # inside asyncio, plus a never-awaited coroutine.
    loop = _ble_loop
    if loop is None:
        logger.warning(f"Cannot write command {state.command}: BLE not connected")
        return
    asyncio.run_coroutine_threadsafe(_write_command_async(state), loop)


def handle_race_control(data: dict):
    """Translate a race_control command into a Command characteristic write.

    Most transitions map to TRACK_RACING — Layer 1 stays dumb and lapdata's race
    manager is the sole authority on what counts as a real lap, so this only needs to
    keep the powerbase powered and ticking, matching what GPIO always did (it has no
    ability to cut power at all). 'yellow' also keeps full power: the grace period
    (lapdata's race manager, see race_manager.yellow()) lets cars keep racing at
    speed — and their laps keep counting — while lapdata's own timer transitions
    Yellow -> Paused when the grace expires. That transition is never announced over
    race_control, only race_state, so the actual power cut happens in
    handle_race_state() below — using whatever percent the session's grace/post-grace
    settings actually call for, not always TRACK_RACING/CARS_STOPPED as the immediate
    writes here do; this is the belt-and-braces default, corrected moments later.
    'pause' is the immediate, no-grace stop and stops the cars directly here, always a
    hard 0% regardless of session settings — unaffected by the yellow-flag power
    percentages, which only apply to a grace-expiry Paused.

    Note 'arm' fires several seconds before the actual lights-out "go" (lapdata
    runs the start-light countdown internally, with no race_control message at the
    precise go instant) — see handle_race_state() below for the write that lands
    exactly then.
    """
    command = data.get('command')
    if _power_hold is not None and command in ('prepare', 'arm', 'start', 'yellow', 'safety_car', 'resume', 'end', 'pause', 'restart'):
        # A connection is down, so a Resume from a page that hasn't noticed must not put
        # the cars back on track with nothing counting. They stay stopped until lapdata
        # reports the race stopped (see _power_hold).
        if command not in ('pause', 'restart'):
            logger.warning(f"race_control {command} ignored: cars held stopped ({_power_hold})")
        return
    # 'restart' (#124) stops the cars at once too: it is often a pile-up. lapdata's
    # Abandoned race_state then holds them at 0 until the replacement is staged.
    if command in ('pause', 'restart'):
        send_command(CARS_STOPPED)
    elif command in ('prepare', 'arm', 'start', 'yellow', 'resume', 'end'):
        send_command(TRACK_RACING)
    # 'safety_car' writes nothing here: only lapdata knows the session's Safety Car power,
    # and its race_state (power_pct) follows within milliseconds. A blanket write now
    # would either stop the cars or send them to full power first.
    elif command not in ('status', 'reload_lineup', 'safety_car'):
        logger.warning(f"Unknown race_control command: {command}")


# Last power_pct seen in a race_state message, so handle_race_state() can detect edges
# instead of rewriting on every message (race_state is republished on every single lap
# crossing, and every 2s as a heartbeat). None means "haven't heard from lapdata yet",
# which always writes on the first message regardless of what it says.
_last_seen_power_pct: int | None = None


def _command_for_power_pct(pct: int | None) -> PowerState:
    """The power state the powerbase should be in for a given race_state.power_pct.
    None — no race, staged, armed, or not yet heard from lapdata — is full power,
    matching GPIO, which can never cut it."""
    return PowerState(POWER_ON_RACING, power_pct_to_multiplier(100 if pct is None else pct))


def handle_race_state(data: dict):
    """Redundant, precisely-timed write reacting to a race_state transition lapdata
    already computed — belt-and-braces alongside the immediate writes in
    handle_race_control(), and the ONLY place that reacts to the Yellow -> Paused
    grace-expiry, since lapdata drives that transition with its own internal timer
    rather than a race_control message.

    lapdata resolves power_pct itself — it's the one place that knows *why* a Paused
    race is Paused (a yellow-grace expiry vs. an immediate manual pause), so this never
    branches on the bare state name any more, just the resolved percent.

    Edge-triggered, so a transition that lands while BLE is disconnected is dropped
    here — run() makes up for it by writing _command_for_power_pct() on every connect.

    `Offline` (lapdata's Last Will, or its clean shutdown, #76) holds the cars stopped:
    with lapdata gone nothing counts laps. It must never read as "no race", which would
    mean full power — a lapdata dying while Paused would set cars moving with marshals
    on track. While held (see _power_hold), a racing state keeps them stopped and asks
    lapdata again to pause; the first state that isn't racing ends the hold."""
    global _last_seen_power_pct, _last_race_state_at, _power_hold, _last_race_state_name
    _last_race_state_name = data.get('state')
    if data.get('state') == 'Offline':
        hold_power('lapdata is offline')
        return
    _last_race_state_at = time.monotonic()
    if _power_hold is not None:
        if data.get('state') in RACING_STATES:
            _request_pause_if_due()
            return
        logger.info(f"Power hold ended: race is {data.get('state')} ({_power_hold})")
        _power_hold = None
    pct = data.get('power_pct')
    resolved = 100 if pct is None else pct
    if resolved != _last_seen_power_pct:
        send_command(_command_for_power_pct(pct))
    _last_seen_power_pct = resolved


def on_mqtt_message(_client, _userdata, msg):
    try:
        if msg.topic == 'ble_config':
            # An empty retained message clears the choice.
            handle_ble_config(json.loads(msg.payload) if msg.payload else None)
            return
        data = json.loads(msg.payload.decode('utf-8', 'ignore'))
        if msg.topic == 'ble_command':
            handle_ble_command(data)
        elif msg.topic == 'race_control':
            handle_race_control(data)
        elif msg.topic == 'race_state':
            handle_race_state(data)
    except Exception as e:
        logger.error(f"Error handling {msg.topic}: {e}", exc_info=True)


def on_mqtt_connect(client, _userdata, _flags, _reason_code, _properties):
    client.subscribe('race_control')
    # race_state is retained (#76), so subscribing is enough to hear the current state:
    # a container restart mid-pause learns the race is Paused before run()'s connect-time
    # power write, rather than putting cars back on full power.
    client.subscribe('race_state')
    # The powerbase chosen in Admin (retained, from the API) and Admin's Scan (#118).
    client.subscribe('ble_config')
    client.subscribe('ble_command')
    # Retained: a browser or lapdata connecting mid-meet needs the answer immediately,
    # the same reason race_state itself is meant to be browser-independent.
    _publish_layer1_status(client)


def _publish_layer1_status(client=None):
    (client or mqtt_client).publish(STATUS_TOPIC, _layer1_status(), retain=True)


def on_mqtt_disconnect(_client, _userdata, _flags, _reason_code, _properties):
    """Our crossings can't reach lapdata, and we can't hear it stop the race."""
    hold_power('lost the MQTT broker')


def hold_power(reason: str, pause_after_s: float = 0.0, write: bool = True):
    """Stop the cars and hold them stopped until lapdata reports a race that isn't
    racing. Thread-safe (send_command is). See _power_hold. `write=False` is for run()'s
    reconnect, whose connect-time write sends the 0 itself."""
    global _power_hold, _last_seen_power_pct, _pause_request_due
    if _power_hold is None:
        logger.warning(f"Cars stopped: {reason}. Held until lapdata reports the race stopped.")
        _pause_request_due = time.monotonic() + pause_after_s
    _power_hold = reason
    if write and _last_seen_power_pct != 0:
        send_command(CARS_STOPPED)
    _last_seen_power_pct = 0
    _request_pause_if_due()


def _request_pause_if_due():
    """Ask lapdata to pause, so the race stops too and an operator restarts it. Repeated
    on each racing race_state while held, so a lapdata that missed it (hung, or the
    broker was down) still gets it. Harmless when the race isn't racing: lapdata ignores
    a pause then."""
    if _power_hold is None or _pause_request_due is None or time.monotonic() < _pause_request_due:
        return
    mqtt_client.publish('race_control', json.dumps({'command': 'pause', 'reason': _power_hold}))


def check_race_state_timeout():
    """Called once a second from run()'s connected loop."""
    if _power_hold is None and time.monotonic() - _last_race_state_at > RACE_STATE_TIMEOUT_S:
        hold_power(f"no race_state for {RACE_STATE_TIMEOUT_S:.0f}s")
    _request_pause_if_due()


def _name_matches(device, adv) -> bool:
    """Prefix match, whitespace-stripped, and NOT `==`.

    The powerbase advertises "Scalextric ARC  " — with two trailing spaces, per the
    spec's Advertising Packet and GAP Device Name (0x2A00) sections. An exact match
    against 'Scalextric ARC' therefore never fires, and the container just loops
    "no device found" forever. Prefix-matching also tolerates a model suffix.

    d.name can be None when the name isn't cached (bleak >= 1.0), so fall back to the
    advertisement's local_name.
    """
    for candidate in (getattr(device, 'name', None), getattr(adv, 'local_name', None)):
        if candidate and candidate.strip().startswith(device_name.strip()):
            return True
    return False


# --- Which powerbase (#118) ---
#
# The operator picks it in Admin (Settings → Track hardware); the API stores it and
# publishes it on the retained `ble_config` topic, so a restarted container has it at
# once. BLE_ADDRESS, if set, overrides it (a fixed install). With neither, a scan that
# finds exactly one powerbase connects to it; two in range (a club with two tracks) is
# never guessed, since laps from the wrong track would simply be counted.

class PowerbaseError(Exception):
    """A connection problem with a known cause, carried to the displays as `code`."""
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def classify_ble_error(e: Exception) -> str:
    """The code layer1_status/ble reports for a failed connect, so the screen can say
    what to do rather than just "Track offline". bleak's errors are mostly strings from
    BlueZ, so this matches text. ⚠️ A powerbase held by a phone's ARC app stops
    advertising, so it looks exactly like one that is off: both are `not_found`."""
    if isinstance(e, PowerbaseError):
        return e.code
    text = f"{type(e).__name__} {e}".lower()
    # bleak's BleakBluetoothNotAvailableError says "No powered Bluetooth adapters found"
    # when rfkill has the adapter off (#135), so match the class name as well as the text.
    if any(s in text for s in ('bluetoothnotavailable', 'no bluetooth adapters',
                               'no powered bluetooth adapters', 'notready', 'not ready',
                               'not powered', 'rfkill', 'blocked')):
        return 'adapter_unavailable'
    if any(s in text for s in ('inprogress', 'in progress', 'alreadyconnected',
                               'already connected')):
        return 'in_use'
    if any(s in text for s in ('not found', 'notfound')):
        return 'not_found'
    return 'connect_failed'


def chosen_address() -> str | None:
    """The powerbase to connect to: BLE_ADDRESS, else the one chosen in Admin, else None
    (scan and take the only one in range)."""
    return (device_address or _configured_address or None)


def handle_ble_config(data: dict | None):
    """The retained choice from Admin. None (a cleared topic) or an empty address means
    "no choice": take the only powerbase in range. run() moves to a new choice once no
    race is under way (see _should_drop_link)."""
    global _configured_address
    address = ((data or {}).get('powerbase_address') or '').strip().upper()
    _configured_address = address or None
    if device_address and _configured_address and _configured_address != device_address.upper():
        logger.warning(f"Admin chose powerbase {_configured_address}, but BLE_ADDRESS "
                       f"({device_address}) overrides it.")
    else:
        logger.info(f"Powerbase choice: {_configured_address or 'the only one in range'}")
    _publish_layer1_status()


def handle_ble_command(data: dict):
    """`scan` from Admin's Track hardware panel. A connected powerbase doesn't advertise,
    so scanning means dropping the link first, which with cars on track is the Track
    offline case: refused while a race is under way."""
    global _scan_requested
    if data.get('command') != 'scan':
        return
    if _race_under_way():
        logger.warning(f"Scan refused: the race is {_last_race_state_name}")
        _publish_scan(refused='race_under_way')
        return
    _scan_requested = True
    _publish_scan(scanning=True)   # at once, replacing any earlier refusal


def _race_under_way() -> bool:
    """Not a moment to drop the powerbase link: cars may be on track, and a different
    powerbase would be a different track's laps."""
    return _last_race_state_name in RACING_STATES or _last_race_state_name == 'Paused'


def _should_drop_link(connected_address: str) -> bool:
    """Checked once a second while connected: a scan was asked for, or Admin chose a
    different powerbase. Either waits until no race is under way."""
    wanted = chosen_address()
    moving = wanted is not None and wanted.upper() != connected_address.upper()
    return (_scan_requested or moving) and not _race_under_way()


def _publish_scan(scanning: bool = False, refused: str | None = None):
    """Retained, so Admin shows the last scan when it opens."""
    mqtt_client.publish('ble_scan', json.dumps({
        'scanning': scanning, 'refused': refused, 'powerbases': _last_scan,
    }), retain=True)


async def scan_powerbases() -> list:
    """Every powerbase advertising nearby, strongest signal first."""
    global _last_scan
    logger.info(f"Scanning for powerbases ('{device_name.strip()}*', {scan_timeout}s)...")
    _publish_scan(scanning=True)
    try:
        found = await BleakScanner.discover(timeout=scan_timeout, return_adv=True)
    finally:
        # Even on failure (no adapter), so the panel doesn't say "Scanning" forever.
        _publish_scan()
    _last_scan = sorted(
        ({'name': (getattr(adv, 'local_name', None) or getattr(device, 'name', None) or '').strip(),
          'address': device.address.upper(), 'rssi': getattr(adv, 'rssi', None)}
         for device, adv in found.values() if _name_matches(device, adv)),
        key=lambda p: -(p['rssi'] if p['rssi'] is not None else -999))
    _publish_scan()
    logger.info(f"Found {len(_last_scan)} powerbase(s): "
                f"{', '.join(p['address'] for p in _last_scan) or 'none'}")
    return _last_scan


async def find_device_address(found: list | None = None) -> str:
    """`found`: a scan just made (Admin's Scan), so as not to scan twice."""
    wanted = chosen_address()
    if wanted:
        return wanted
    if found is None:
        found = await scan_powerbases()
    if not found:
        raise PowerbaseError('not_found', f"No powerbase named '{device_name.strip()}*' found "
                                          f"within {scan_timeout}s.")
    if len(found) > 1:
        raise PowerbaseError('choose_powerbase', f"{len(found)} powerbases in range: choose "
                                                 f"one in Admin (Settings → Track hardware).")
    return found[0]['address']


def _powerbase_name(address: str) -> str:
    for p in _last_scan:
        if p['address'] == address.upper():
            return p['name']
    return device_name.strip()


async def _subscribe_clock_heartbeat(client):
    """Subscribe to Throttle purely as a clock heartbeat (plan A). Never raises: a
    powerbase without this characteristic (or one that refuses the subscription) must
    still count laps, exactly as it does with BLE_CLOCK_HEARTBEAT=none. The cost of
    losing it is a less accurate lap 1, not a broken race."""
    if clock_heartbeat != 'throttle':
        logger.info(f"Clock heartbeat disabled (BLE_CLOCK_HEARTBEAT={clock_heartbeat!r}) — "
                    f"lap 1 will be anchored from crossings alone.")
        return
    try:
        await client.start_notify(THROTTLE_CHARACTERISTIC_UUID, handle_throttle_notification)
    except Exception as e:
        logger.error(f"Could not subscribe to the Throttle characteristic: {e}. Laps will "
                     f"still be counted; lap 1 falls back to anchoring from crossings.")
        return
    logger.info("Subscribed to throttle notifications as a clock heartbeat.")


async def run():
    global _bleak_client, _ble_loop, _timestamps_halted, _power_retry_at, _power_retry_delay
    global _last_heartbeat_at, _disconnected_at, _powerbase_connected
    global _scan_requested, _connected_powerbase, _ble_error
    attempts_since_drop = 0
    _publish_layer1_status()  # not connected yet: displays say the track is offline
    while True:
        try:
            scanned = None
            if _scan_requested:
                # Asked for by Admin, while no race was under way (handle_ble_command).
                _scan_requested = False
                scanned = await scan_powerbases()
            address = await find_device_address(scanned)
            logger.info(f"Connecting to {address}...")
            async with BleakClient(address) as client:
                if _disconnected_at is None:
                    logger.info("Connected to Scalextric ARC powerbase.")
                else:
                    logger.info(f"Reconnected to Scalextric ARC powerbase after "
                                f"{time.monotonic() - _disconnected_at:.1f}s. Last counter "
                                f"seen before the drop: {_last_counter_ms_seen}ms — a smaller "
                                f"one from here means the powerbase was power-cycled.")
                # ⚠️ The per-car baselines are deliberately KEPT across a reconnect (Greg,
                # 2026-09-20). Clearing them used to force every car's first packet to be
                # swallowed as a fresh baseline, which threw away a real lap: the powerbase
                # reports each car's LAST crossing as absolute state, so a crossing made
                # while we were away is still there when we come back. Remembering what we
                # last saw is what makes it decidable per car, with no phantom-lap risk:
                #
                #   unchanged  -> nothing crossed while away, publish nothing
                #   larger     -> a real crossing while away, publish it
                #   smaller    -> the timers were zeroed, so the powerbase was power-cycled
                #                 and a non-zero value is a real crossing since power-up
                #   None       -> genuinely unknown (first connect of this process), seed
                #
                # A car that crossed TWICE while we were away still loses one: the
                # powerbase keeps only the most recent stamp per car, and no software can
                # recover what it never kept. That is what the fast reconnect is for.
                #
                # Still a new clock, though: the powerbase may have been power-cycled
                # (which zeroes its timer), or halted, or simply carried on — we can't
                # tell, and "might have broken continuity" is exactly what a new clock is
                # for. It may also still be halted from before we dropped, so treat its
                # timestamps as frozen until our first write restarts them.
                _new_clock('connected to the powerbase')
                _timestamps_halted = True
                _last_heartbeat_at = None
                # A retry left over from the last connection is superseded by the
                # connect-time write below.
                _power_retry_at = None
                _power_retry_delay = POWER_RETRY_INITIAL_DELAY

                await client.start_notify(SLOT_CHARACTERISTIC_UUID, handle_slot_notification)
                logger.info("Subscribed to slot notifications — waiting for crossings.")
                await _subscribe_clock_heartbeat(client)

                # Publishing race_control writes is only meaningful once connected —
                # exposing the client/loop here is what lets send_command() (called
                # from paho's thread) reach this asyncio loop via
                # run_coroutine_threadsafe.
                _bleak_client = client
                _ble_loop = asyncio.get_running_loop()
                if _disconnected_at is not None:
                    # The cars kept their power while we were away (HW-07: nothing can
                    # cut it over a dead link) and may still be racing. Stop them now,
                    # and have lapdata pause only once the stamps of crossings made while
                    # away have arrived — they're real laps, and void if the race is
                    # already Paused. A race that isn't racing ends the hold at once.
                    hold_power(f"the powerbase link was down for "
                               f"{time.monotonic() - _disconnected_at:.1f}s",
                               pause_after_s=POWERBASE_ROTATION_S, write=False)
                # Match the race, not a blanket TRACK_RACING: reconnecting while the
                # race is Paused must not set cars moving with marshals on the track.
                # Read the percent only after _ble_loop is set, so a race_state edge
                # arriving from here on is written by handle_race_state() instead.
                await _write_command_async(_command_for_power_pct(_last_seen_power_pct))

                _disconnected_at = None
                attempts_since_drop = 0
                _powerbase_connected = True
                _connected_powerbase = {'name': _powerbase_name(address), 'address': address.upper()}
                _ble_error = None
                _publish_layer1_status()
                while client.is_connected:
                    await asyncio.sleep(1)
                    await _retry_power_if_due()
                    check_race_state_timeout()
                    if _should_drop_link(address):
                        logger.info("Dropping the powerbase link: "
                                    + ("a scan was asked for" if _scan_requested else
                                       f"Admin chose {chosen_address()}"))
                        break
                else:
                    logger.warning("BLE connection dropped.")
        except Exception as e:
            # exc_info matters here: this wraps discovery, connection, start_notify and
            # the whole connected lifetime, several bleak exceptions stringify to almost
            # nothing, and a real programming error would otherwise look identical to
            # "powerbase out of range" — on the only diagnostic surface available at a
            # meet with no network.
            _ble_error = classify_ble_error(e)
            if isinstance(e, PowerbaseError):
                logger.error(f"BLE: {e}")   # expected, needs no traceback
            else:
                logger.error(f"BLE error ({_ble_error}): {e}", exc_info=True)
            _publish_layer1_status()
        finally:
            _bleak_client = None
            _ble_loop = None
            if _disconnected_at is None:
                _disconnected_at = time.monotonic()
            if _powerbase_connected:
                # Power can't be cut over a dead link, so the next best thing: every
                # display says the track is offline, so drivers stop.
                _powerbase_connected = False
                _connected_powerbase = None
                _ble_error = 'connecting'
                _publish_layer1_status()

        # Retry fast at first, then back off. ⚠️ Every second we are not subscribed is a
        # second of crossings the powerbase can only remember one of per car, so the first
        # reconnect after a power cycle is worth chasing hard — a powerbase takes a few
        # seconds to boot and the old flat 5s could idle through most of that. The backoff
        # then stops a base that is simply switched off (overnight, between meets) from
        # filling the Pi's disk with retry lines.
        attempts_since_drop += 1
        delay = (RECONNECT_FAST_DELAY
                 if attempts_since_drop * RECONNECT_FAST_DELAY <= RECONNECT_FAST_WINDOW_S
                 else reconnect_delay)
        if delay != RECONNECT_FAST_DELAY or attempts_since_drop == 1:
            logger.info(f"Retrying in {delay}s...")
        await asyncio.sleep(delay)


mqtt_client.on_connect = on_mqtt_connect
mqtt_client.on_disconnect = on_mqtt_disconnect
mqtt_client.on_message = on_mqtt_message

# Only the I/O sits behind the guard, so this module stays importable by
# test_ble_to_timestamps.py. The container (CMD ["python", "ble_to_timestamps.py"])
# runs as __main__ and still connects exactly as before.
if __name__ == '__main__':
    # The broker fires our Last Will 1.5x keepalive after we silently vanish (a dropped
    # network rather than a closed socket). At paho's default 60s that is 90s of a race
    # still reading Running, with nothing saying the track is offline.
    mqtt_client.connect(mqtt_hostname, keepalive=MQTT_KEEPALIVE_S)
    # create a new thread to handle the network loop. Also handles reconnecting
    mqtt_client.loop_start()

    asyncio.run(run())
