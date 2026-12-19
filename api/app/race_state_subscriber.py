"""The API's race_state subscriber (#79): persists the race lifecycle lapdata publishes.

Every race_state, retained and republished every 2s by lapdata, goes to
race_lifecycle.reconcile(). QoS 0 and a clean session are enough: the message is a level,
not an event, so a lost one is repaired by the next beat, and on (re)connect the broker
hands over the retained current state straight away. A DB that is down is just logged;
the next beat tries again.

⚠️ One uvicorn worker only (`fastapi run` starts one). The client id is fixed, so a second
worker would keep disconnecting the first rather than quietly writing twice.

It is the API's one MQTT client, so it also publishes the powerbase chosen in Admin to
`ble` (#118): retained on `ble_config`, republished on every connect so a broker that lost
it gets it back from the DB, which owns it.
"""
import json
import logging

import paho.mqtt.client as mqtt
from sqlmodel import Session, select

from model import AppSetting

from race_lifecycle import reconcile

logger = logging.getLogger('uvicorn.error')

CLIENT_ID = 'api-race-state'

# The last race_state seen, so a request can ask what lapdata is doing without a round
# trip. None until the first message (the retained one arrives on connect).
latest_state = None


def start_lights_running():
    """True while lapdata has a race armed. Such a race is still NotStarted in the DB, so
    deleting the queue then would pull the race out from under the start lights."""
    return bool(latest_state) and latest_state.get('state') == 'ArmedForStart'


def _on_connect(client, engine, _flags, reason_code, _properties):
    logger.info(f"race_state subscriber connected to MQTT (rc={reason_code})")
    client.subscribe('race_state')
    try:
        with Session(engine) as dbsession:
            row = dbsession.get(AppSetting, 'ble_powerbase_address')
        publish_ble_config(client, row.value if row else '')
    except Exception as e:
        logger.error(f"Could not publish ble_config: {e}")


def publish_ble_config(client, address: str):
    """Retained, QoS 1: paho holds it if the broker is away, and on_connect sends it
    again anyway."""
    client.publish('ble_config', json.dumps({'powerbase_address': address}), qos=1, retain=True)


def _on_message(_client, engine, msg):
    try:
        race_state = json.loads(msg.payload.decode('utf-8', 'ignore'))
    except json.JSONDecodeError:
        logger.warning(f"race_state subscriber: unparseable message {msg.payload!r}")
        return
    global latest_state
    latest_state = race_state
    try:
        with Session(engine) as dbsession:
            reconcile(dbsession, race_state)
    except Exception as e:
        logger.error(f"race_state subscriber: reconcile failed, retrying on the next beat: {e}")


def start(engine, host: str, port: int) -> mqtt.Client:
    """Connect in the background and return the client, for stop(). Never blocks: an API
    that starts before the broker keeps serving and connects when it can."""
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=CLIENT_ID,
                         clean_session=True, userdata=engine)
    client.on_connect = _on_connect
    client.on_message = _on_message
    client.reconnect_delay_set(min_delay=1, max_delay=10)
    client.connect_async(host, port, keepalive=30)
    client.loop_start()
    logger.info(f"race_state subscriber connecting to {host}:{port}")
    return client


def stop(client: mqtt.Client):
    """Disconnect cleanly. Under `fastapi dev` this runs on every reload, and a client left
    behind with the same id would fight the new one."""
    client.disconnect()
    client.loop_stop()
