import { useState, useEffect } from 'react';
import mqtt from 'mqtt';


const MqttSubscriber = ({ mqttHost, onRaceStateMessage, onRaceControlMessage, onAdminUpdateMessage, onLayer1StatusMessage, onBleScanMessage, clientRef, debug }) => {

    const [client, setClient] = useState(null);

    useEffect(() => {
        if (debug) console.log("Attempting mqtt connection");
        const newClient = mqtt.connect(mqttHost);
        if (clientRef) clientRef.current = newClient;
        setClient(newClient);

        // Every page (LapCounter, RaceControl, SessionHome, Results, Admin) mounts its own
        // MqttSubscriber. Without this, navigating away leaves this WebSocket connection
        // and its listeners running forever in the background — each still-open client
        // keeps receiving every race_state/lap message, so an operator's normal page
        // hopping over the course of a meet silently stacks up duplicate live connections
        // until the tab chokes under the accumulated work.
        return () => {
            if (clientRef) clientRef.current = null;
            newClient.end(true);
        };
    }, []); // eslint-disable-line react-hooks/exhaustive-deps


    useEffect(() => {
        if (!client) return;

        client.subscribe('race_state', { qos: 0 }, (error) => {
            if (error) console.log('Subscribe error', error);
            else if (debug) console.log('Subscribed to race_state');
        });

        if (onRaceControlMessage) {
            client.subscribe('race_control', { qos: 0 }, (error) => {
                if (error) console.log('Subscribe error (race_control)', error);
                else if (debug) console.log('Subscribed to race_control');
            });
        }

        if (onAdminUpdateMessage) {
            client.subscribe('admin_update', { qos: 0 }, (error) => {
                if (error) console.log('Subscribe error (admin_update)', error);
                else if (debug) console.log('Subscribed to admin_update');
            });
        }

        if (onLayer1StatusMessage) {
            // Retained, one topic per Layer 1 (layer1_status/ble, layer1_status/gpio; #116),
            // so a subscriber joining mid-meet gets every one at once. Called as
            // (name, status), with status null when a topic is cleared; collect them
            // with useLayer1Status.
            client.subscribe('layer1_status/+', { qos: 0 }, (error) => {
                if (error) console.log('Subscribe error (layer1_status)', error);
                else if (debug) console.log('Subscribed to layer1_status');
            });
        }

        if (onBleScanMessage) {
            // Retained: the powerbases BLE last saw, for Settings → Track hardware (#118).
            client.subscribe('ble_scan', { qos: 0 }, (error) => {
                if (error) console.log('Subscribe error (ble_scan)', error);
            });
        }

        const handleConnect = () => {
            if (debug) console.log('Mqtt Connected');
        };
        const handleError = (err) => {
            console.error('Mqtt Connection error: ', err);
            client.end();
        };
        const handleReconnect = () => {
            if (debug) console.log('Mqtt Reconnecting');
        };
        const handleMessage = (topic, message) => {
            if (topic.startsWith('layer1_status/')) {
                // An empty retained message clears the topic: that Layer 1 is gone.
                const text = message.toString();
                onLayer1StatusMessage?.(topic.slice('layer1_status/'.length), text ? JSON.parse(text) : null);
                return;
            }
            const parsed = JSON.parse(message.toString());
            if (topic === 'race_state' && onRaceStateMessage) {
                onRaceStateMessage(parsed);
            }
            if (topic === 'race_control' && onRaceControlMessage) {
                onRaceControlMessage(parsed);
            }
            if (topic === 'ble_scan' && onBleScanMessage) {
                onBleScanMessage(parsed);
            }
            if (topic === 'admin_update' && onAdminUpdateMessage) {
                onAdminUpdateMessage(parsed);
            }
        };

        client.on('connect', handleConnect);
        client.on('error', handleError);
        client.on('reconnect', handleReconnect);
        client.on('message', handleMessage);

        return () => {
            client.off('connect', handleConnect);
            client.off('error', handleError);
            client.off('reconnect', handleReconnect);
            client.off('message', handleMessage);
        };
    }, [client]); // eslint-disable-line react-hooks/exhaustive-deps

    return null;
}

export default MqttSubscriber;
