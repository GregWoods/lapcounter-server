import { useEffect, useRef, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import MqttSubscriber from '../MqttSubscriber.jsx';
import useLayer1Status from '../hooks/useLayer1Status.js';
import { describeLayer1Error } from '../utils/layer1Errors.js';
import { API_URL, MQTT_URL } from '../../endpoints.js';
import './TrackHardware.css';

// Not while cars may be on track: changing powerbase or scanning drops the link, and a
// different powerbase mid-race would be a different track's laps. `ble` refuses too.
const UNDER_WAY = ['ArmedForStart', 'Running', 'Yellow', 'SafetyCar', 'Paused'];

const signal = (rssi) => (rssi == null ? '' : rssi >= -65 ? 'Strong' : rssi >= -80 ? 'Fair' : 'Weak');

// Settings → Track hardware (#118): which BLE powerbase `ble` uses, and how it's going.
// ble publishes what it sees (retained ble_scan) and its link (layer1_status/ble); the
// choice is saved through the API, which hands it to ble on the retained ble_config
// topic. This page never talks to ble directly, except to ask for a scan.
export default function TrackHardware() {
    const layer1 = useLayer1Status();
    const ble = layer1.statuses?.ble;
    const [scan, setScan] = useState(null);
    const [raceState, setRaceState] = useState(null);
    const [chosen, setChosen] = useState(null);   // the saved choice; '' = automatic
    const [message, setMessage] = useState('');
    const clientRef = useRef(null);

    useEffect(() => {
        fetch(`${API_URL}/settings`)
            .then(r => r.json())
            .then(s => setChosen(s.ble_powerbase_address ?? ''))
            .catch(() => setMessage('Could not load settings'));
    }, []);

    const raceUnderWay = UNDER_WAY.includes(raceState);
    const fixed = !!ble?.address_fixed;

    const choose = async (address) => {
        setMessage('Saving…');
        try {
            const res = await fetch(`${API_URL}/settings`, {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ ble_powerbase_address: address }),
            });
            const body = await res.json().catch(() => ({}));
            if (res.ok) {
                setChosen(body.ble_powerbase_address ?? '');
                setMessage('');
            } else {
                setMessage(body.detail || 'Save failed');
            }
        } catch {
            setMessage('Could not reach the server');
        }
    };

    const startScan = () => {
        clientRef.current?.publish('ble_command', JSON.stringify({ command: 'scan' }));
        setMessage('');
    };

    const status = !layer1.seen ? 'Waiting for the track…'
        : !ble ? 'No powerbase (BLE) container is running.'
        : ble.online === false ? 'The powerbase (BLE) container is offline.'
        : ble.powerbase ? `Connected to ${ble.powerbase.name} (${ble.powerbase.address})`
        : ble.error === 'choose_powerbase' ? 'More than one powerbase is in range: choose one below.'
        : describeLayer1Error(ble.error) ?? 'Not connected.';
    const powerbases = scan?.powerbases ?? [];
    const connectedAddress = ble?.powerbase?.address;

    return (
        <div className="admin-card track-hardware">
            <MqttSubscriber
                mqttHost={MQTT_URL}
                clientRef={clientRef}
                onLayer1StatusMessage={layer1.onLayer1Status}
                onBleScanMessage={setScan}
                onRaceStateMessage={rs => setRaceState(rs?.state ?? null)}
            />
            <h2 className="admin-card-title">Track hardware</h2>
            <p className={`track-hardware-status ${ble?.powerbase ? 'is-connected' : ''}`}>{status}</p>
            {fixed && (
                <p className="admin-form-hint">
                    The powerbase is fixed by BLE_ADDRESS on the Pi ({ble.chosen_address}), so a choice here is ignored.
                </p>
            )}
            {ble && ble.online !== false && (
                <>
                    <table className="track-hardware-table">
                        <thead>
                            <tr><th>Powerbase</th><th>Address</th><th>Signal</th><th /></tr>
                        </thead>
                        <tbody>
                            <tr>
                                <td colSpan={3}>Automatic: the only one in range</td>
                                <td>
                                    {chosen === '' ? <span className="track-hardware-chosen">Selected</span> : (
                                        <button className="admin-btn-ghost admin-btn-sm" disabled={fixed || raceUnderWay || chosen == null} onClick={() => choose('')}>Use</button>
                                    )}
                                </td>
                            </tr>
                            {powerbases.map(p => (
                                <tr key={p.address}>
                                    <td>{p.name}</td>
                                    <td>{p.address}</td>
                                    <td>{signal(p.rssi)}{p.rssi != null && ` (${p.rssi} dBm)`}</td>
                                    <td>
                                        {chosen === p.address ? <span className="track-hardware-chosen">Selected</span> : (
                                            <button className="admin-btn-ghost admin-btn-sm" disabled={fixed || raceUnderWay} onClick={() => choose(p.address)}>Use</button>
                                        )}
                                    </td>
                                </tr>
                            ))}
                            {chosen && !powerbases.some(p => p.address === chosen) && (
                                <tr>
                                    <td>{connectedAddress === chosen ? ble.powerbase.name : 'Chosen powerbase'}</td>
                                    <td>{chosen}</td>
                                    <td>{connectedAddress === chosen ? 'Connected' : 'Not in the last scan'}</td>
                                    <td><span className="track-hardware-chosen">Selected</span></td>
                                </tr>
                            )}
                        </tbody>
                    </table>
                    <div className="admin-form-actions">
                        <span className="admin-form-hint">
                            {message || (raceUnderWay ? 'Finish the race first: scanning and changing powerbase drop the link.'
                                : scan?.refused === 'race_under_way' ? 'Scan refused: a race is under way.'
                                : 'A connected powerbase stops advertising, so scanning drops the link for a few seconds.')}
                        </span>
                        <button className="admin-btn-primary" disabled={raceUnderWay || scan?.scanning} onClick={startScan}>
                            <RefreshCw size={16} /> {scan?.scanning ? 'Scanning…' : 'Scan'}
                        </button>
                    </div>
                </>
            )}
        </div>
    );
}
