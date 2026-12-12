"""Tests for lapdata's handling of Layer 1 crossings on the counter contract.

paho is not installed in the test venv, so it is stubbed before import. The module only
uses it for I/O, which sits behind an `if __name__ == '__main__'` guard.
"""
import json
import sys
import threading
import time
import types

import pytest


def _stub(name, **attrs):
    module = types.ModuleType(name)
    module.__dict__.update(attrs)
    sys.modules.setdefault(name, module)


_stub('paho')
_stub('paho.mqtt')
_stub(
    'paho.mqtt.client',
    Client=lambda *a, **k: types.SimpleNamespace(
        publish=lambda *a, **k: None, will_set=lambda *a, **k: None,
        on_connect=None, on_message=None,
    ),
    CallbackAPIVersion=types.SimpleNamespace(VERSION2=2),
)

sys.path.insert(0, str(__import__('pathlib').Path(__file__).parent))
import timestamps_to_lapdata as tsl  # noqa: E402
from lap_clock import ClockAnchors, Crossing  # noqa: E402

CLOCK = 'ble:aa11bb:1'


@pytest.fixture
def published(monkeypatch):
    """Capture MQTT publishes, and give each test a clean anchor set and phantom filter."""
    sent = []
    monkeypatch.setattr(tsl, 'client', types.SimpleNamespace(
        publish=lambda topic, payload, **k: sent.append((topic, json.loads(payload)))))
    monkeypatch.setattr(tsl, 'anchors', ClockAnchors())
    monkeypatch.setattr(tsl, 'prev_crossing', [None] * 6)
    monkeypatch.setattr(tsl, '_recent_crossings',
                        [tsl.collections.deque(maxlen=tsl.DEDUP_WINDOW) for _ in range(6)])
    monkeypatch.setattr(tsl, '_last_seq', {})
    monkeypatch.setattr(tsl, '_last_car_seq', {})
    monkeypatch.setattr(tsl, '_seq_missing_warned', False)
    monkeypatch.setattr(tsl, '_layer1_statuses', {})
    monkeypatch.setattr(tsl, '_race_timing_source', None)
    monkeypatch.setattr(tsl.race, 'on_lap', lambda lane, crossing, crossed_at=None: False)
    return sent


def _laps(sent):
    return [p for topic, p in sent if topic == 'lap']


def _msg(topic, payload):
    return types.SimpleNamespace(topic=topic, payload=json.dumps(payload).encode())


SOURCE = 'ble:aa11bb'


def _crossing(car, counter_ms, clock=CLOCK, seq=None, source=SOURCE, car_seq=None):
    crossing = {'car': car, 'lane': 1, 'counter_ms': counter_ms, 'clock': clock}
    if seq is not None:
        crossing.update(source=source, seq=seq)
    if car_seq is not None:
        crossing['car_seq'] = car_seq
    return crossing


# --- The old contract is rejected outright, not guessed at ---

@pytest.mark.parametrize('payload', [
    {'car': 1, 'lane': 1, 'timestamp': 1_700_000_000_000_000_000},   # the old format
    {'car': 1, 'lane': 1, 'counter_ms': 5000},                       # no clock
    {'car': 1, 'lane': 1, 'clock': CLOCK},                           # no counter
    {'car': 1, 'lane': 1, 'counter_ms': -1, 'clock': CLOCK},
    {'car': 1, 'lane': 1, 'counter_ms': '5000', 'clock': CLOCK},
    {'car': 1, 'lane': 1, 'counter_ms': True, 'clock': CLOCK},       # bool is an int
    {'car': 1, 'lane': 1, 'counter_ms': 5000, 'clock': ''},
])
def test_an_old_or_malformed_car_timestamp_is_dropped_with_an_error(published, caplog, payload):
    """Decision 4: the contract changes in one step, with no fallback. A Layer 1 image
    older than lapdata would otherwise publish laps that look plausible and are timed on
    a different basis — worse at a meet than counting nothing and saying why."""
    tsl.handle_car_timestamp(payload, arrival=1000.0)
    assert _laps(published) == []
    assert 'older than lapdata' in caplog.text


# --- Lap timing comes from the counter, never from arrival ---

def test_lap_time_comes_from_counter_deltas_not_arrival(published):
    """Two crossings 5.000s apart on Layer 1's counter, delivered with very different
    latency, still measure 5.000s."""
    tsl.handle_car_timestamp(_crossing(1, 10_000), arrival=1010.1)   # 100ms late
    tsl.handle_car_timestamp(_crossing(1, 15_000), arrival=1015.9)   # 900ms late
    assert _laps(published)[-1]['lapTime'] == pytest.approx(5.0)


def test_first_crossing_of_a_race_reports_no_lap_time(published):
    """There is genuinely no interval to report. The old code seeded a previous crossing
    time and invented one."""
    tsl.handle_car_timestamp(_crossing(1, 10_000), arrival=1010.0)
    assert _laps(published)[0]['lapTime'] is None


def test_phantom_filter_works_on_counters(published, monkeypatch):
    """Two crossings closer together than MINIMUM_LAP_TIME on Layer 1's counter are a
    phantom trigger even when latency spread their arrivals much further apart — which
    is exactly what a Slot rotation does."""
    monkeypatch.setattr(tsl.race, 'default_min_lap_time', 4.0)
    tsl.handle_car_timestamp(_crossing(1, 10_000), arrival=1010.0)
    tsl.handle_car_timestamp(_crossing(1, 11_000), arrival=1020.0)   # 1s later, 10s apart
    assert len(_laps(published)) == 1


def test_the_staged_races_session_setting_overrides_the_env_fallback(published, monkeypatch):
    """min_lap_time comes from the session; the env var is only the fallback."""
    monkeypatch.setattr(tsl.race, 'default_min_lap_time', 4.0)
    monkeypatch.setattr(tsl.race, 'min_lap_time', 1.0)
    tsl.handle_car_timestamp(_crossing(1, 10_000), arrival=1010.0)
    tsl.handle_car_timestamp(_crossing(1, 12_000), arrival=1012.0)   # 2s: over 1s, under 4s
    assert len(_laps(published)) == 2


def test_a_genuine_lap_is_not_filtered_by_a_late_notification(published, monkeypatch):
    """The mirror case, and the one that loses a real lap: a delayed notification must
    not be able to push two genuine crossings under MINIMUM_LAP_TIME."""
    monkeypatch.setattr(tsl.race, 'default_min_lap_time', 4.0)
    tsl.handle_car_timestamp(_crossing(1, 10_000), arrival=1010.0)
    tsl.handle_car_timestamp(_crossing(1, 15_000), arrival=1010.2)   # arrived 200ms apart
    assert len(_laps(published)) == 2


def test_lanes_are_filtered_independently(published, monkeypatch):
    monkeypatch.setattr(tsl.race, 'default_min_lap_time', 4.0)
    tsl.handle_car_timestamp(_crossing(1, 10_000), arrival=1010.0)
    tsl.handle_car_timestamp(_crossing(2, 10_100), arrival=1010.1)
    assert len(_laps(published)) == 2


def test_a_crossing_feeds_the_clock_anchor(published):
    tsl.handle_car_timestamp(_crossing(1, 10_000), arrival=1010.0)
    assert tsl.anchors.offset(CLOCK) == pytest.approx(1000.0)


# --- driver_lap provenance ---

def test_driver_lap_carries_the_clock_counter_and_timing(published, monkeypatch):
    """The only way to re-check a disputed lap after the meet is to know which clock
    timed it and how."""
    driver = types.SimpleNamespace(driver_id=9, lap_times=[], last_lap_timing='')

    def count_a_lap(lane, crossing, crossed_at=None):
        driver.lap_times.append(4.5)
        driver.last_lap_timing = 'counter'
        return 'counted'

    monkeypatch.setattr(tsl.race, 'on_lap', count_a_lap)
    monkeypatch.setattr(tsl.race, 'drivers', {1: driver})
    monkeypatch.setattr(tsl, 'publish_race_state', lambda: None)

    tsl.handle_car_timestamp(_crossing(1, 12_340), arrival=1012.4)

    lap = next(p for topic, p in published if topic == 'driver_lap')
    assert lap['outcome'] == 'counted'
    assert lap['clock'] == CLOCK
    assert lap['counter_ms'] == 12_340
    assert lap['timing'] == 'counter'
    assert lap['lap_time'] == pytest.approx(4.5)


def test_every_crossing_acted_on_is_published_with_its_outcome(published, monkeypatch):
    """#86: void crossings are recorded too, for traceability, but carry no lap number or
    time. lap_number is the raw ordinal, never net of a penalty — publishing a net count
    would have results subtract the penalty a second time (#83)."""
    driver = types.SimpleNamespace(driver_id=9, lap_times=[4.5] * 5, last_lap_timing='counter')
    outcomes = iter(['yellow_flag', 'counted', None])

    def on_lap(lane, crossing, crossed_at=None):
        outcome = next(outcomes)
        if outcome == 'counted':
            driver.lap_times.append(4.5)
        return outcome

    monkeypatch.setattr(tsl.race, 'on_lap', on_lap)
    monkeypatch.setattr(tsl.race, 'drivers', {1: driver})
    monkeypatch.setattr(tsl, 'publish_race_state', lambda: None)

    tsl.handle_car_timestamp(_crossing(1, 20_000), arrival=1020.0)   # yellow-flag crossing
    tsl.handle_car_timestamp(_crossing(1, 25_000), arrival=1025.0)   # a real lap
    tsl.handle_car_timestamp(_crossing(1, 30_000), arrival=1030.0)   # ignored

    laps = [p for topic, p in published if topic == 'driver_lap']
    assert [(lap['outcome'], lap['lap_number'], lap['lap_time'], lap['timing']) for lap in laps] == [
        ('yellow_flag', None, None, None),
        ('counted', 6, 4.5, 'counter'),
    ]
    # A void crossing still says where and when it fell, exactly as a lap does (#27).
    assert (laps[0]['clock'], laps[0]['counter_ms']) == (CLOCK, 20_000)
    assert laps[0]['crossed_at'] == pytest.approx(laps[1]['crossed_at'] - 5.0, abs=0.01)


# --- QoS 1 redelivery and lost crossings (#78) ---

def _acted_on(monkeypatch):
    """Record every crossing that reaches the race manager."""
    seen = []
    monkeypatch.setattr(tsl.race, 'on_lap', lambda lane, crossing, crossed_at=None: seen.append((lane, crossing.counter_ms)))
    return seen


def test_a_redelivered_crossing_is_ignored(published, monkeypatch):
    """QoS 1 means the broker can resend a crossing we already handled. It must not
    reach the race manager, publish a lap, or touch the phantom filter a second time —
    even when it arrives after a later crossing, where the phantom filter alone would
    read it as a lap going backwards."""
    seen = _acted_on(monkeypatch)
    tsl.handle_car_timestamp(_crossing(1, 10_000, seq=1), arrival=1010.0)
    tsl.handle_car_timestamp(_crossing(1, 15_000, seq=2), arrival=1015.0)
    tsl.handle_car_timestamp(_crossing(1, 10_000, seq=1), arrival=1016.0)   # redelivered
    tsl.handle_car_timestamp(_crossing(1, 15_000, seq=2), arrival=1016.1)   # redelivered
    assert seen == [(1, 10_000), (1, 15_000)]
    assert len(_laps(published)) == 2
    assert tsl.prev_crossing[0].counter_ms == 15_000


def test_the_same_counter_on_another_clock_or_car_is_not_a_redelivery(published, monkeypatch):
    """The key is the whole crossing: ARC ticks are 10 ms, so two cars can share a
    counter, and a new clock restarts the counter from wherever it now is."""
    seen = _acted_on(monkeypatch)
    tsl.handle_car_timestamp(_crossing(1, 10_000), arrival=1010.0)
    tsl.handle_car_timestamp(_crossing(2, 10_000), arrival=1010.0)
    tsl.handle_car_timestamp(_crossing(1, 10_000, clock='ble:aa11bb:2'), arrival=1020.0)
    assert seen == [(1, 10_000), (2, 10_000), (1, 10_000)]


def _errors(caplog):
    return [r.getMessage() for r in caplog.records if r.levelname == 'ERROR']


def test_a_lost_crossing_is_logged_at_once_and_then_named(published, caplog):
    """BLE numbers every crossing (seq) and each car's (car_seq). The seq gap shows on
    the very next crossing, whoever it is; car_seq names the car when it crosses again."""
    tsl.handle_car_timestamp(_crossing(3, 10_000, seq=1, car_seq=1), arrival=1010.0)
    # seq 2 — car 3's car_seq 2 — never arrives.
    tsl.handle_car_timestamp(_crossing(1, 12_000, seq=3, car_seq=1), arrival=1012.0)
    assert len(_errors(caplog)) == 1
    assert '1 car_timestamp(s) from ble:aa11bb never arrived' in _errors(caplog)[0]
    assert 'a later LOST CROSSING line names the car' in _errors(caplog)[0]

    tsl.handle_car_timestamp(_crossing(3, 25_000, seq=4, car_seq=3), arrival=1025.0)
    assert len(_errors(caplog)) == 2
    assert 'LOST CROSSING: car 3' in _errors(caplog)[1]


def test_consecutive_crossings_log_no_gap(published, caplog):
    """Including another car's crossings in between: car_seq is per car."""
    tsl.handle_car_timestamp(_crossing(1, 10_000, seq=1, car_seq=1), arrival=1010.0)
    tsl.handle_car_timestamp(_crossing(2, 11_000, seq=2, car_seq=1), arrival=1011.0)
    tsl.handle_car_timestamp(_crossing(1, 15_000, seq=3, car_seq=2), arrival=1015.0)
    assert not _errors(caplog)


def test_a_restarted_layer1_is_a_new_sequence_not_a_gap(published, caplog):
    """A restart is a new source, starting again at 1. Nor is the first crossing seen
    from a source a gap: a Layer 1 already running when lapdata started has numbered
    crossings lapdata was never sent."""
    tsl.handle_car_timestamp(_crossing(1, 10_000, seq=40, car_seq=12), arrival=1010.0)
    tsl.handle_car_timestamp(_crossing(1, 2_000, clock='ble:cc22dd:1', seq=1, car_seq=1,
                                       source='ble:cc22dd'), arrival=1020.0)
    tsl.handle_car_timestamp(_crossing(1, 7_000, clock='ble:cc22dd:1', seq=2, car_seq=2,
                                       source='ble:cc22dd'), arrival=1025.0)
    assert not _errors(caplog)


def _gpio(car, counter_ms, seq, lane_container):
    return _crossing(car, counter_ms, clock='gpio:b00t', seq=seq, source=f'gpio:{lane_container}')


def test_a_gpio_lane_change_is_not_a_gap(published, caplog):
    """GPIO runs one process per lane sensor on a shared clock, each numbering all of its
    own crossings. A car changing lane moves from one sequence to the other."""
    tsl.handle_car_timestamp(_gpio(1, 10_000, seq=7, lane_container='lane1'), arrival=1010.0)
    tsl.handle_car_timestamp(_gpio(2, 11_000, seq=3, lane_container='lane2'), arrival=1011.0)
    tsl.handle_car_timestamp(_gpio(1, 15_000, seq=4, lane_container='lane2'), arrival=1015.0)
    tsl.handle_car_timestamp(_gpio(2, 16_000, seq=8, lane_container='lane1'), arrival=1016.0)
    assert not _errors(caplog)


def test_a_gpio_lost_crossing_shows_on_the_containers_next_crossing(published, caplog):
    """Whatever car that is — so a loss is seen even if the car it belonged to never
    crosses that sensor again. GPIO can't say which car it was."""
    tsl.handle_car_timestamp(_gpio(1, 10_000, seq=7, lane_container='lane1'), arrival=1010.0)
    tsl.handle_car_timestamp(_gpio(2, 16_000, seq=9, lane_container='lane1'), arrival=1016.0)
    assert len(_errors(caplog)) == 1
    assert "1 car_timestamp(s) from gpio:lane1 never arrived (seq 7 then 9)" in _errors(caplog)[0]
    assert "can't say which car" in _errors(caplog)[0]


def test_a_crossing_without_a_sequence_still_counts(published, monkeypatch, caplog):
    """A Layer 1 older than lapdata: gap detection is a diagnostic, so its laps still
    count, with one warning rather than one per crossing."""
    seen = _acted_on(monkeypatch)
    tsl.handle_car_timestamp(_crossing(1, 10_000), arrival=1010.0)
    tsl.handle_car_timestamp(_crossing(1, 15_000), arrival=1015.0)
    assert len(seen) == 2
    assert caplog.text.count('older than lapdata') == 1


def test_car_timestamp_is_subscribed_at_qos_1_and_control_topics_are_not(monkeypatch):
    """lapdata's session is persistent, so the broker queues whatever it subscribed to at
    QoS 1 while it's away. That must be crossings only: a queued race_control replayed on
    reconnect could stage or start a race."""
    subscribed = {}
    fake = types.SimpleNamespace(subscribe=lambda topic, qos=0: subscribed.__setitem__(topic, qos))
    monkeypatch.setattr(tsl.race, 'race_id', 5)
    monkeypatch.setattr(tsl, 'publish_race_state', lambda: None)
    tsl.on_connect(fake, None, None, None, None)
    assert subscribed == {'car_timestamp': 1, 'layer1_clock': 0, 'layer1_status/+': 0, 'race_control': 0}


# --- driver_penalty ---

def test_a_penalty_is_published_as_its_own_event_after_its_crossing(published, monkeypatch):
    """#88: a penalty is its own fact on its own topic, not a crossing outcome. It follows
    the void crossing that incurred it, and is published once."""
    driver = types.SimpleNamespace(driver_id=9, lap_times=[4.5], last_lap_timing='counter')

    def yellow_flag_crossing(lane, crossing, crossed_at=None):
        tsl.race.pending_penalty_records.append({
            'penalty_id': 'c0ffee00-0000-4000-8000-000000000001', 'issued_at': 1020.0,
            'driver_id': 9, 'penalty_type': 'lap', 'amount': 2,
            'reason': 'yellow_flag_grace_expired',
            'clock': crossing.clock, 'counter_ms': crossing.counter_ms,
        })
        return 'yellow_flag'

    monkeypatch.setattr(tsl.race, 'on_lap', yellow_flag_crossing)
    monkeypatch.setattr(tsl.race, 'drivers', {1: driver})
    monkeypatch.setattr(tsl.race, 'race_id', 5)
    monkeypatch.setattr(tsl.race, 'pending_penalty_records', [])
    monkeypatch.setattr(tsl, 'publish_race_state', lambda: None)

    tsl.handle_car_timestamp(_crossing(1, 20_000), arrival=1020.0)

    topics = [topic for topic, _ in published if topic in ('driver_lap', 'driver_penalty')]
    assert topics == ['driver_lap', 'driver_penalty']
    penalty = next(p for topic, p in published if topic == 'driver_penalty')
    assert penalty == {
        'race_id': 5, 'penalty_id': 'c0ffee00-0000-4000-8000-000000000001',
        'issued_at': 1020.0, 'driver_id': 9, 'penalty_type': 'lap', 'amount': 2,
        'reason': 'yellow_flag_grace_expired', 'clock': CLOCK, 'counter_ms': 20_000,
    }
    assert tsl.race.pending_penalty_records == []


def test_a_penalty_is_published_at_qos_1(monkeypatch):
    """#94: at least once, like driver_lap, so the broker queues it for dbwriter's
    persistent session. Safe because race_penalties is unique on penalty_id."""
    sent = []
    monkeypatch.setattr(tsl, 'client', types.SimpleNamespace(
        publish=lambda topic, payload=None, qos=0, **k: sent.append((topic, qos))))
    monkeypatch.setattr(tsl.race, 'race_id', 5)
    monkeypatch.setattr(tsl.race, 'pending_penalty_records', [{
        'penalty_id': 'c0ffee00-0000-4000-8000-000000000001', 'issued_at': 1020.0,
        'driver_id': 9, 'penalty_type': 'lap', 'amount': 1,
        'reason': 'yellow_flag_grace_expired', 'clock': CLOCK, 'counter_ms': 20_000,
    }])

    tsl.publish_pending_penalties()

    assert sent == [('driver_penalty', 1)]


# --- layer1_clock heartbeat ---

def test_layer1_clock_feeds_the_anchor():
    """This is what makes lap 1 accurate: crossings anchor the clock too, but only once
    a car has crossed, and lap 1 is timed from lights-out before any of that."""
    anchors = ClockAnchors()
    tsl.anchors, saved = anchors, tsl.anchors
    try:
        tsl.handle_layer1_clock({'clock': CLOCK, 'counter_ms': 9_000}, arrival=1009.05)
        assert anchors.offset(CLOCK) == pytest.approx(1000.05)
    finally:
        tsl.anchors = saved


@pytest.mark.parametrize('payload', [
    {'counter_ms': 9_000}, {'clock': CLOCK}, {'clock': CLOCK, 'counter_ms': -1},
    {'clock': '', 'counter_ms': 9_000}, {'clock': CLOCK, 'counter_ms': 'x'},
])
def test_a_malformed_heartbeat_is_ignored_quietly(payload):
    """Unlike a crossing, these arrive several times a second — a bad one must not flood
    the log, and dropping it costs only a little anchor accuracy."""
    anchors = ClockAnchors()
    tsl.anchors, saved = anchors, tsl.anchors
    try:
        tsl.handle_layer1_clock(payload, arrival=1009.0)
        assert anchors.offset(payload.get('clock') or CLOCK) is None
    finally:
        tsl.anchors = saved


# --- Timing values are taken before the race lock ---

def _run_while_lock_is_held(target, hold_for=0.2):
    """Run `target` on a worker thread while _race_lock is held elsewhere, so anything
    it stamps *after* acquiring the lock is late by `hold_for`."""
    got_lock = threading.Event()
    release = threading.Event()

    def hold():
        with tsl._race_lock:
            got_lock.set()
            release.wait(5)

    holder = threading.Thread(target=hold, daemon=True)
    holder.start()
    assert got_lock.wait(5)

    before = time.monotonic()
    worker = threading.Thread(target=target, daemon=True)
    worker.start()
    time.sleep(hold_for)
    release.set()
    worker.join(5)
    holder.join(5)
    return before


def test_arrival_is_stamped_before_the_race_lock(monkeypatch):
    """The anchor is a running minimum of (arrival - counter), so time spent waiting for
    the lock would look like transport delay and degrade every anchor behind it."""
    captured = []
    monkeypatch.setattr(tsl, 'handle_car_timestamp',
                        lambda data, arrival: captured.append(arrival))

    before = _run_while_lock_is_held(
        lambda: tsl.on_message(None, None, _msg('car_timestamp', _crossing(1, 10_000))))

    assert captured, 'handler never ran'
    assert captured[0] - before < 0.1


def test_lights_out_takes_its_instant_before_the_race_lock(monkeypatch):
    """Every lap 1 in the race is timed from this value."""
    captured = []
    monkeypatch.setattr(tsl.race, 'state', 'ArmedForStart')
    monkeypatch.setattr(tsl.race, 'start', lambda go=None: captured.append(go))
    monkeypatch.setattr(tsl, '_schedule_end_timer', lambda: None)
    monkeypatch.setattr(tsl, 'publish_race_state', lambda: None)
    monkeypatch.setattr(tsl, 'fetch_pending_race', lambda: None)

    before = _run_while_lock_is_held(tsl._lights_out(tsl._start_generation))

    assert captured, 'lights-out never ran'
    assert captured[0] - before < 0.1


def test_lights_out_clears_the_phantom_filter(monkeypatch):
    """No phantom laps bleed across a race start, and the first crossing of the new race
    is never filtered."""
    monkeypatch.setattr(tsl.race, 'state', 'ArmedForStart')
    monkeypatch.setattr(tsl.race, 'start', lambda go=None: None)
    monkeypatch.setattr(tsl, '_schedule_end_timer', lambda: None)
    monkeypatch.setattr(tsl, 'publish_race_state', lambda: None)
    monkeypatch.setattr(tsl, 'fetch_pending_race', lambda: None)
    monkeypatch.setattr(tsl, 'prev_crossing', [Crossing(CLOCK, 1, 1.0)] * 6)

    tsl._lights_out(tsl._start_generation)()

    assert tsl.prev_crossing == [None] * 6


# --- Lap target for a staged race ---

def _pending(**extra):
    """Minimal /races/pending/ payload: one driver in lane 1."""
    return {
        'race_id': 7,
        'race_number': 3,
        'lane_assignments': [{'lane_number': 1, 'id': 4, 'driver_name': 'Dave', 'lane_enabled': True}],
        **extra,
    }


def test_staged_race_takes_its_lap_target_from_the_payload():
    """Regression: /races/pending/ now carries the session's lap target, so a 5-lap
    session must stage as 5. It used to be a hardcoded 20 at every call site, so a
    staged race showed 20 laps until RaceControl armed it with its own lookup."""
    tsl._load_pending(_pending(target_laps=5))
    assert tsl.race.target_laps == 5


def test_explicit_target_laps_beats_the_payload():
    """An arm/start race_control message naming target_laps is a deliberate instruction
    from a client, so it wins over the payload's default."""
    tsl._load_pending(_pending(target_laps=5), target_laps=12)
    assert tsl.race.target_laps == 12


def test_falls_back_when_the_api_sends_no_lap_target():
    """An API image older than the target_laps field leaves lapdata to guess."""
    tsl._load_pending(_pending())
    assert tsl.race.target_laps == tsl.DEFAULT_TARGET_LAPS


# --- API reachability: a plain 404 is normal, a genuine failure must be loud ---

class _FakeResponse:
    def __init__(self, body: bytes):
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self._body


def test_a_clean_404_is_not_treated_as_unreachable(monkeypatch, published):
    """404 from /races/pending/ is the normal "nothing queued yet" answer (between
    sessions, or before one is started) — the API answered fine, there's just no race.
    Must not trip the unreachable flag, or an idle meet would falsely show "app is dead"
    the moment a session ends."""
    monkeypatch.setattr(tsl, '_api_reachable', False)  # start pessimistic to prove the flip

    def fake_urlopen(*a, **k):
        raise tsl.urllib.error.HTTPError('url', 404, 'Not Found', {}, None)
    monkeypatch.setattr(tsl.urllib.request, 'urlopen', fake_urlopen)

    result = tsl.fetch_pending_race()

    assert result is None
    assert tsl._api_reachable is True
    # The flip to reachable is itself worth a publish, same as the flip away from it.
    assert any(p.get('api_reachable') is True for _, p in published)


def test_a_genuine_connection_failure_is_treated_as_unreachable(monkeypatch, published):
    """A real network failure (connection refused, DNS, timeout — anything that isn't a
    clean HTTP response) means the API is actually down. lapdata depends on it for the
    pending-race queue, and it is what persists the race lifecycle (from race_state, #79)
    — not a React-only nicety — so this must be surfaced loudly
    (published in race_state) rather than logged and silently worked around."""
    monkeypatch.setattr(tsl, '_api_reachable', True)  # start optimistic to prove the flip

    def fake_urlopen(*a, **k):
        raise tsl.urllib.error.URLError('connection refused')
    monkeypatch.setattr(tsl.urllib.request, 'urlopen', fake_urlopen)

    result = tsl.fetch_pending_race()

    assert result is None
    assert tsl._api_reachable is False
    assert any(p.get('api_reachable') is False for _, p in published)


def test_reachability_recovers_on_the_next_successful_fetch(monkeypatch, published):
    """Once the API answers again, the flag — and every race_state after it — must
    reflect that immediately, not stay stuck on the last failure."""
    monkeypatch.setattr(tsl, '_api_reachable', False)

    def fake_urlopen(*a, **k):
        return _FakeResponse(json.dumps(_pending()).encode())
    monkeypatch.setattr(tsl.urllib.request, 'urlopen', fake_urlopen)

    result = tsl.fetch_pending_race()

    assert result is not None
    assert tsl._api_reachable is True
    assert any(p.get('api_reachable') is True for _, p in published)


def test_every_race_state_carries_the_current_reachability(monkeypatch, published):
    """api_reachable must be present on every publish, not only the ones that changed
    it — a display that (re)connects mid-meet needs the current answer immediately."""
    monkeypatch.setattr(tsl, '_api_reachable', False)
    tsl.publish_race_state()
    assert published[-1][1]['api_reachable'] is False


# --- race_state is retained, heartbeated and has a Last Will (#76) ---

@pytest.fixture
def publish_calls(monkeypatch):
    """Capture every publish with its keyword arguments (retain)."""
    calls = []

    class _Published:
        def wait_for_publish(self, timeout=None):
            return True

    def publish(topic, payload, **kwargs):
        calls.append((topic, json.loads(payload), kwargs))
        return _Published()
    monkeypatch.setattr(tsl, 'client', types.SimpleNamespace(
        publish=publish, disconnect=lambda: calls.append(('disconnect', None, {}))))
    return calls


def test_race_state_is_published_retained(publish_calls):
    """A subscriber that (re)connects — a refreshed browser, a restarted BLE — must get
    the current state from the broker at once, with no `status` round trip."""
    tsl.publish_race_state()
    topic, _, kwargs = publish_calls[-1]
    assert topic == 'race_state'
    assert kwargs.get('retain') is True


def test_heartbeat_republishes_race_state(monkeypatch, publish_calls):
    monkeypatch.setattr(tsl, '_startup_done', True)
    monkeypatch.setattr(tsl, '_api_reachable', True)
    tsl._beat()
    assert [t for t, _, _ in publish_calls] == ['race_state']


def test_heartbeat_waits_for_the_startup_load(monkeypatch, publish_calls):
    """Before the first startup load the race manager is empty only because nothing has
    been read yet; beating that would make it the retained state mid-recovery."""
    monkeypatch.setattr(tsl, '_startup_done', False)
    monkeypatch.setattr(tsl, '_api_reachable', True)
    tsl._beat()
    assert publish_calls == []


def test_heartbeat_reprobes_a_down_api(monkeypatch, publish_calls):
    """What a `status` request used to do: clear a stale "Connection lost" once the API
    answers again, without waiting for a race event."""
    monkeypatch.setattr(tsl, '_startup_done', True)
    monkeypatch.setattr(tsl, '_api_reachable', False)
    monkeypatch.setattr(tsl, '_startup_load_pending', False)
    probed = threading.Event()
    monkeypatch.setattr(tsl, 'fetch_pending_race', probed.set)
    tsl._beat()
    assert probed.wait(2)


def test_clean_shutdown_publishes_offline_before_disconnecting(publish_calls):
    """A clean disconnect doesn't fire the Last Will, so lapdata must say Offline itself."""
    tsl._shutdown(None, None)
    (topic, payload, kwargs), last = publish_calls
    assert topic == 'race_state' and kwargs.get('retain') is True
    assert payload['state'] == 'Offline' and payload['race_id'] is None
    assert last[0] == 'disconnect'


# --- Any connection loss stops the race (Greg, 2026-10-25) ---

@pytest.fixture
def staged_race(monkeypatch, publish_calls):
    monkeypatch.setattr(tsl, 'race', tsl.RaceManager())
    monkeypatch.setattr(tsl, '_layer1_statuses', {})
    monkeypatch.setattr(tsl, '_race_timing_source', None)
    tsl.race.race_id = 5
    return publish_calls


@pytest.mark.parametrize('state', ['Running', 'Yellow'])
def test_a_lost_layer1_pauses_a_racing_race(staged_race, state):
    tsl.race.state = state
    tsl.handle_layer1_status('ble', {'layer1': 'ble', 'online': False, 'capabilities': []})
    assert tsl.race.state == 'Paused' and tsl.race.power_pct == 0
    assert staged_race[-1][1]['state'] == 'Paused'


def test_a_lost_layer1_during_the_start_lights_aborts_the_start(staged_race):
    """A Paused race has no lights-out to resume from, so the operator re-arms."""
    tsl.race.state = 'ArmedForStart'
    tsl.race.start_lights = 3
    tsl.handle_layer1_status('ble', {'layer1': 'ble', 'online': False})
    assert tsl.race.state == 'NotStarted' and tsl.race.start_lights == 0


@pytest.mark.parametrize('state', ['NotStarted', 'Finished', 'Paused'])
def test_a_pause_leaves_a_race_that_isnt_racing_alone(staged_race, state):
    """BLE keeps asking for a pause while it holds the cars; a staged or finished race
    must survive that."""
    tsl.race.state = state
    tsl.handle_race_control({'command': 'pause', 'reason': 'lost the MQTT broker'}, 0.0)
    assert tsl.race.state == state
    assert staged_race == []


def test_a_powerbase_link_drop_alone_does_not_pause(staged_race):
    """Its crossings arrive on reconnect and must count; BLE asks for the pause after."""
    tsl.race.state = 'Running'
    tsl.handle_layer1_status('ble', {'layer1': 'ble', 'online': True, 'powerbase_connected': False})
    assert tsl.race.state == 'Running'


def test_a_layer1_that_says_nothing_about_online_is_online(staged_race):
    tsl.race.state = 'Running'
    tsl.handle_layer1_status('gpio', {'layer1': 'gpio', 'capabilities': ['lap_timing']})
    assert tsl.race.state == 'Running'


# --- A status per Layer 1 (#116) ---

@pytest.fixture
def layer1s(monkeypatch):
    monkeypatch.setattr(tsl, '_layer1_statuses', {})
    monkeypatch.setattr(tsl, '_layer1_capabilities', [])


BLE_STATUS = {'layer1': 'ble', 'online': True, 'capabilities': ['lap_timing', 'power_control']}
GPIO_STATUS = {'layer1': 'gpio', 'online': True, 'capabilities': ['lap_timing']}


def test_two_layer1s_dont_overwrite_each_other(layer1s):
    """BLE for power and GPIO for timing: GPIO's status mustn't take power control away."""
    tsl.handle_layer1_status('ble', BLE_STATUS)
    tsl.handle_layer1_status('gpio', GPIO_STATUS)
    assert tsl._layer1_capabilities == ['lap_timing', 'power_control']


def test_a_cleared_layer1_is_forgotten_not_offline(layer1s, staged_race):
    """deploy.ps1 clears the topic of the Layer 1 it stopped on purpose."""
    tsl.race.state = 'Running'
    tsl.handle_layer1_status('ble', BLE_STATUS)
    tsl.handle_layer1_status('gpio', GPIO_STATUS)
    tsl.handle_layer1_status('ble', None)
    assert tsl._layer1_capabilities == ['lap_timing']
    assert tsl.race.state == 'Running'


def test_one_layer1_going_offline_pauses_the_race(layer1s, staged_race):
    """GPIO counts by default (#116), so losing it pauses, with BLE still up."""
    tsl.handle_layer1_status('ble', BLE_TIMER)
    tsl.handle_layer1_status('gpio', GPIO_TIMER)
    tsl.race.state = 'Running'
    tsl.handle_layer1_status('gpio', {**GPIO_TIMER, 'online': False})
    assert tsl.race.state == 'Paused'


def test_a_cleared_status_topic_reaches_the_handler(layer1s):
    tsl.handle_layer1_status('ble', BLE_STATUS)
    tsl.on_message(None, None, types.SimpleNamespace(topic='layer1_status/ble', payload=b''))
    assert tsl._layer1_statuses == {}
    tsl.on_message(None, None, types.SimpleNamespace(topic='layer1_status/gpio', payload=json.dumps(GPIO_STATUS).encode()))
    assert tsl._layer1_capabilities == ['lap_timing']


def test_lapdata_losing_the_broker_pauses_the_race(staged_race):
    tsl.race.state = 'Running'
    tsl.on_disconnect(None, None, None, None, None)
    assert tsl.race.state == 'Paused'


# --- BLE and GPIO together: one timing source per race (#116) ---

BLE_TIMER = {'layer1': 'ble', 'online': True, 'capabilities': ['lap_timing', 'power_control'],
             'timing_resolution_ms': 10}
GPIO_TIMER = {'layer1': 'gpio', 'online': True, 'capabilities': ['lap_timing'],
              'timing_resolution_ms': 1}
GPIO_CLOCK = 'gpio:cc22dd:1'


@pytest.fixture
def two_layer1s(published, monkeypatch):
    """A Running race 7 with a driver on lane 1, BLE and GPIO both online, and a race
    manager that records which crossings reach it."""
    reached = []
    monkeypatch.setattr(tsl.race, 'race_id', 7)
    monkeypatch.setattr(tsl.race, 'state', 'Running')
    monkeypatch.setattr(tsl.race, 'timing_source', None)
    monkeypatch.setattr(tsl.race, 'drivers',
                        {1: types.SimpleNamespace(driver_id=9, finished=False, lap_times=[])})
    monkeypatch.setattr(tsl.race, 'on_lap',
                        lambda lane, crossing, crossed_at=None: reached.append(crossing.clock))
    monkeypatch.setattr(tsl, 'publish_race_state', lambda: None)
    tsl._layer1_statuses.update(ble=BLE_TIMER, gpio=GPIO_TIMER)
    return reached


def _from(layer1, counter_ms, clock):
    return {**_crossing(1, counter_ms, clock=clock), 'layer1': layer1}


def _other_source(sent):
    return [p for topic, p in sent if topic == 'driver_lap' and p['outcome'] == 'other_source']


def test_with_no_session_choice_the_finer_timer_counts(two_layer1s, published):
    """Greg, 2026-12-12: GPIO by default. Picked on timing_resolution_ms, not the name."""
    tsl.handle_car_timestamp(_from('gpio', 5_000, GPIO_CLOCK), arrival=1005.0)
    tsl.handle_car_timestamp(_from('ble', 5_010, CLOCK), arrival=1006.0)
    assert two_layer1s == [GPIO_CLOCK]
    [other] = _other_source(published)
    assert other['clock'] == CLOCK and other['counter_ms'] == 5_010
    assert other['lap_time'] is None and other['lap_number'] is None
    assert other['race_id'] == 7 and other['driver_id'] == 9
    assert len(_laps(published)) == 1   # the other source's crossing isn't a `lap` either


def test_the_sessions_choice_wins(two_layer1s, published, monkeypatch):
    monkeypatch.setattr(tsl.race, 'timing_source', 'ble')
    tsl.handle_car_timestamp(_from('gpio', 5_000, GPIO_CLOCK), arrival=1005.0)
    tsl.handle_car_timestamp(_from('ble', 5_010, CLOCK), arrival=1006.0)
    assert two_layer1s == [CLOCK]
    assert [p['clock'] for p in _other_source(published)] == [GPIO_CLOCK]


def test_a_choice_that_isnt_running_falls_back(two_layer1s, monkeypatch):
    monkeypatch.setattr(tsl.race, 'timing_source', 'something-else')
    assert tsl.timing_source() == 'gpio'


def test_the_source_is_fixed_once_the_race_is_under_way(two_layer1s, published):
    """A Layer 1 joining mid-race must not move anyone's laps onto its clock."""
    del tsl._layer1_statuses['gpio']
    tsl.handle_car_timestamp(_from('ble', 5_000, CLOCK), arrival=1005.0)
    tsl._layer1_statuses['gpio'] = GPIO_TIMER
    tsl.handle_car_timestamp(_from('gpio', 10_000, GPIO_CLOCK), arrival=1010.0)
    assert two_layer1s == [CLOCK]
    assert tsl.timing_source() == 'ble'


def test_a_new_race_chooses_again(two_layer1s, monkeypatch):
    del tsl._layer1_statuses['gpio']
    assert tsl.timing_source() == 'ble'
    tsl._layer1_statuses['gpio'] = GPIO_TIMER
    monkeypatch.setattr(tsl.race, 'race_id', 8)
    assert tsl.timing_source() == 'gpio'


def test_the_source_isnt_fixed_before_the_race(two_layer1s, monkeypatch):
    monkeypatch.setattr(tsl.race, 'state', 'NotStarted')
    del tsl._layer1_statuses['gpio']
    assert tsl.timing_source() == 'ble'
    tsl._layer1_statuses['gpio'] = GPIO_TIMER
    assert tsl.timing_source() == 'gpio'


def test_other_source_crossings_are_recorded_only_while_counting(two_layer1s, published, monkeypatch):
    monkeypatch.setattr(tsl.race, 'state', 'Paused')
    tsl.handle_car_timestamp(_from('ble', 5_010, CLOCK), arrival=1006.0)
    assert _other_source(published) == []


def test_one_layer1_counts_as_before(published, monkeypatch):
    """No status at all (or just one Layer 1): every crossing goes to the race manager."""
    reached = []
    monkeypatch.setattr(tsl.race, 'on_lap',
                        lambda lane, crossing, crossed_at=None: reached.append(crossing.clock))
    tsl.handle_car_timestamp(_from('ble', 5_000, CLOCK), arrival=1005.0)
    assert reached == [CLOCK]


@pytest.fixture
def racing_on_gpio(staged_race):
    tsl.race.state = 'Running'
    tsl._layer1_statuses.update(ble=BLE_TIMER, gpio=GPIO_TIMER)
    assert tsl.timing_source() == 'gpio'
    return staged_race


def test_losing_the_timing_source_pauses(racing_on_gpio):
    tsl.handle_layer1_status('gpio', {**GPIO_TIMER, 'online': False})
    assert tsl.race.state == 'Paused'


def test_losing_power_control_pauses_even_when_it_isnt_timing(racing_on_gpio):
    """BLE holds power at 0 when it loses the broker, so the cars have stopped anyway."""
    tsl.handle_layer1_status('ble', {'layer1': 'ble', 'online': False})   # a Will may omit them
    assert tsl.race.state == 'Paused'


def test_losing_a_timer_that_isnt_counting_carries_on(staged_race):
    tsl.race.state = 'Running'
    tsl.race.timing_source = 'ble'
    tsl._layer1_statuses.update(ble=BLE_TIMER, gpio=GPIO_TIMER)
    tsl.handle_layer1_status('gpio', {**GPIO_TIMER, 'online': False})
    assert tsl.race.state == 'Running'


def test_race_state_names_the_timing_source(racing_on_gpio):
    tsl.publish_race_state()
    assert racing_on_gpio[-1][1]['timing_source'] == 'gpio'
