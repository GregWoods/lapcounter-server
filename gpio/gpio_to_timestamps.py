# Non-docker, local Ubuntu, run with the following commands:
#
#   export LANE_NUMBER=1
#   export MQTT_HOSTNAME=mosquitto
#   sudo -E python3 gpio_to_timestamps.py
#
# Note: -E is needed to pass the environment variables to sudo

import json
import logging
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

def handshake_end(_):
    GPIO.output(lane["HSHAKE"], False)
    flag1 = GPIO.input(lane["SELECTED"])
    while flag1 != 1:
        flag1 = GPIO.input(lane["SELECTED"])
    GPIO.output(lane["HSHAKE"], True)

def car_detected(_):
    # Stamped here, first thing: this is when the car actually crossed. Reading the
    # car-code pins and the MQTT publish below both take time, and none of it may end
    # up in a lap.
    crossing_counter_ms = counter_ms()
    # send car id 1-6
    car_number = 1
    if GPIO.input(lane["CARCODE1"]): car_number += 1
    if GPIO.input(lane["CARCODE2"]): car_number += 2
    if GPIO.input(lane["CARCODE3"]): car_number += 4
    send_lap_time(car_number, crossing_counter_ms)
    handshake_end(lane)

# utilises a new thread to handle the GPIO event detection
logger.info(f"lane selected GPIO: {lane['SELECTED']}")
GPIO.add_event_detect(lane["SELECTED"], GPIO.FALLING, callback=car_detected)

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
