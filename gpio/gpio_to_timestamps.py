# Non-docker, local Ubuntu, run with the following commands:
#
#   export LANE_NUMBER=1
#   export MQTT_HOSTNAME=mosquitto
#   sudo -E python3 gpio_to_timestamps.py
#
# Note: -E is needed to pass the environment variables to sudo

import json
import logging
import threading
import time
import os
import paho.mqtt.client as mqtt     #uses >= 2.0.0
import RPi.GPIO as GPIO             # actually uses the lgpio library for compativility with newer Linux kernels
from layer1_clock import CLOCK, HEARTBEAT_INTERVAL_S, MQTT_CLOCK_TOPIC, SOURCE, counter_ms, next_seq

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# LANE_NUMBER starts from 1.
#   It is passed in as an environment variable in the docker compose file.
lane_idx = int(os.getenv('LANE_NUMBER')) - 1
logger.info(f"LANE_NUMBER: {lane_idx + 1}")

mqtt_hostname = os.getenv('MQTT_HOSTNAME')
logger.info(f"MQTT_HOSTNAME: {mqtt_hostname}")

MQTT_TIMESTAMP_TOPIC = "car_timestamp"
# This Layer 1's stable name (#116): on every crossing, and the key of its own retained
# status topic, so BLE running alongside can't overwrite it. Both lane containers share
# it, so either one's Last Will takes the whole Layer 1 offline (see will_set below).
LAYER1 = "gpio"
STATUS_TOPIC = f"layer1_status/{LAYER1}"
# Same as BLE: the broker publishes our Last Will 1.5x this after we stop answering, and
# lapdata pauses the race on it. Detecting a dead lane container within seconds rather
# than paho's default 90 matters: every crossing on that lane meanwhile is a lost lap.
MQTT_KEEPALIVE_S = 5

# setup GPIO pin constants
lanes = [{
    "SELECTED": 2,
    "HSHAKE": 4,
    "CARCODE1": 27,
    "CARCODE2": 22,
    "CARCODE3": 17
}, {
    "SELECTED": 19,
    "HSHAKE": 13,
    "CARCODE1": 6,
    "CARCODE2": 5,
    "CARCODE3": 26
}]

lane = lanes[lane_idx]
GPIO.setmode(GPIO.BCM)
GPIO.setwarnings(True)
GPIO.setup(lane["SELECTED"], GPIO.IN)
GPIO.setup(lane["HSHAKE"], GPIO.OUT)
GPIO.setup(lane["CARCODE1"], GPIO.IN)
GPIO.setup(lane["CARCODE2"], GPIO.IN)
GPIO.setup(lane["CARCODE3"], GPIO.IN)
GPIO.output(lane["HSHAKE"], False)
GPIO.output(lane["HSHAKE"], True)
GPIO.output(lane["HSHAKE"], False)
GPIO.output(lane["HSHAKE"], True)

client = None

def send_lap_time(car_number, crossing_counter_ms):
    lapdata = {"car": car_number, "lane": lane_idx + 1,
               "counter_ms": crossing_counter_ms, "clock": CLOCK,
               "layer1": LAYER1, "source": SOURCE, "seq": next_seq()}
    lapjson = json.dumps(lapdata)
    logger.info(lapjson)
    # QoS 1 (#78): paho holds it while the broker link is down, and the broker queues it
    # for lapdata's persistent session. lapdata drops a redelivery.
    client.publish(MQTT_TIMESTAMP_TOPIC, payload=lapjson, qos=1)

# The sensor board holds SELECTED low from a crossing until we acknowledge it (HSHAKE low,
# then high once SELECTED is released), and can't report another car until then. So
# polling can't miss a crossing, only stamp it up to POLL_INTERVAL_S late. Polling
# replaced a falling-edge callback (GPIO.add_event_detect), which on the race Pi
# (rpi-lgpio over lgpio) missed edges: a missed edge left the board waiting for an
# acknowledgement and the script waiting for an edge, and the lane counted nothing more
# (2026-12-12, testing #116).
POLL_INTERVAL_S = 0.001
# How long the board gets to release SELECTED after we acknowledge. It is immediate on
# real hardware; this only stops an unplugged board (a floating pin) hanging the loop.
HANDSHAKE_TIMEOUT_S = 0.5

def handshake_end():
    """Acknowledge a crossing. Returns whether the board released SELECTED."""
    GPIO.output(lane["HSHAKE"], False)
    deadline = time.monotonic() + HANDSHAKE_TIMEOUT_S
    released = GPIO.input(lane["SELECTED"]) == 1
    while not released and time.monotonic() < deadline:
        released = GPIO.input(lane["SELECTED"]) == 1
    GPIO.output(lane["HSHAKE"], True)
    return released

def car_detected():
    # Stamped here, first thing: this is when the car actually crossed (to within one
    # poll). Reading the car-code pins and the MQTT publish below both take time, and
    # none of it may end up in a lap.
    crossing_counter_ms = counter_ms()
    # send car id 1-6
    car_number = 1
    if GPIO.input(lane["CARCODE1"]): car_number += 1
    if GPIO.input(lane["CARCODE2"]): car_number += 2
    if GPIO.input(lane["CARCODE3"]): car_number += 4
    send_lap_time(car_number, crossing_counter_ms)
    return handshake_end()

def watch_selected():
    """Poll SELECTED and report each crossing once. `armed` means SELECTED has been high
    since the last one, so a board that doesn't release it is reported once, not on
    every poll."""
    armed = True
    while True:
        if GPIO.input(lane["SELECTED"]) == 0:
            if armed and not car_detected():
                armed = False
                logger.error("SELECTED stayed low after acknowledging a crossing: is the "
                             "sensor board plugged in? Ignoring this lane until it goes high.")
        elif not armed:
            armed = True
            logger.info("SELECTED released: lane reporting crossings again")
        time.sleep(POLL_INTERVAL_S)

logger.info(f"lane selected GPIO: {lane['SELECTED']}")
# Already latched at startup: a crossing made while we weren't running. It can't be timed
# (we don't know when it happened), so acknowledge it without publishing, or the board
# would hold the lane forever.
if GPIO.input(lane["SELECTED"]) == 0:
    logger.warning("SELECTED was already low at startup: acknowledging a crossing made "
                   "while this container was down (not published, its time is unknown)")
    handshake_end()

def layer1_status(online=True):
    # See CLAUDE.md "Layer 1 capability advertising" — nothing downstream may branch on
    # 'layer1', only on 'capabilities'. GPIO has no power control at all, so this is the
    # minimal capability set; both lane containers publish the same payload. `online` is
    # this container's own MQTT link: False only in its Last Will.
    return json.dumps({
        'layer1': LAYER1,
        'capabilities': ['lap_timing'],
        'timing_resolution_ms': 1,
        'online': online,
    })

def on_connect(_client, _userdata, _flags, _reason_code, _properties):
    # Retained: a browser or lapdata connecting mid-meet needs the answer immediately.
    # Republished on every reconnect too, since our will may have fired while the link
    # was down, or a broker restart cleared it.
    _client.publish(STATUS_TOPIC, layer1_status(), retain=True)

def on_disconnect(_client, _userdata, _flags, reason_code, _properties):
    logger.warning(f"MQTT link lost ({reason_code}); paho reconnects. Crossings meanwhile "
                   f"are held at QoS 1")

client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
client.on_connect = on_connect
client.on_disconnect = on_disconnect
# Either lane container dying sets the whole Layer 1 offline, which is right: that lane's
# crossings can't be counted. lapdata pauses the race and every display says Track
# offline, as with BLE. The container's restart republishes online.
client.will_set(STATUS_TOPIC, layer1_status(online=False), retain=True)
client.connect(mqtt_hostname, keepalive=MQTT_KEEPALIVE_S)
# create a new thread to handle the network loop. Also handles reconnecting
client.loop_start()
# Only now: a crossing publishes through `client`. (Published at QoS 1, so one made before
# the broker link is up is held by paho, not lost.)
threading.Thread(target=watch_selected, name="watch_selected", daemon=True).start()

# Keep the program running, and while we're here publish the clock heartbeat: a bare
# reading of the counter for lapdata to pair with its own arrival time. Lap 1 is timed
# from lights-out, which happens before any car has crossed, so crossings alone would
# leave lapdata with nothing to anchor against at exactly the moment it needs one.
#
# Both lane containers publish this. They carry the same clock id and the same counter,
# so the samples are interchangeable and lapdata just gets twice as many.
while True:
    time.sleep(HEARTBEAT_INTERVAL_S)
    client.publish(MQTT_CLOCK_TOPIC,
                   payload=json.dumps({"clock": CLOCK, "counter_ms": counter_ms()}))
