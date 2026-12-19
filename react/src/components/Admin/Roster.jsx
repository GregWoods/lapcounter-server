import { useEffect, useRef, useState } from 'react';
import { useRouteLoaderData, Link } from 'react-router-dom';
import { House, LogOut, X } from 'lucide-react';
import { useAdminAuth } from '../../contexts/adminAuth';
import MqttSubscriber from '../MqttSubscriber.jsx';
import './Admin.css';
import { API_URL, MQTT_URL } from '../../endpoints.js';


// The meeting's drivers (/m/:publicId/roster): add a driver who is already known, or take
// one out (#142). Removing is not a disqualification. The driver's finished races and
// results stay; they just aren't scheduled any more.
const Roster = () => {
    const { logout } = useAdminAuth();
    const meeting = useRouteLoaderData('meeting');
    const [roster, setRoster] = useState([]);
    const [allDrivers, setAllDrivers] = useState([]);
    const [removing, setRemoving] = useState(null);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState(null);

    const mqttClientRef = useRef(null);
    const senderId = useRef(Math.random().toString(36).slice(2));
    const base = `/m/${meeting.public_id}`;

    const load = async () => {
        const [r, d] = await Promise.all([
            fetch(`${API_URL}/meetings/${meeting.id}/drivers`),
            fetch(`${API_URL}/drivers/`),
        ]);
        if (r.ok) setRoster(await r.json());
        if (d.ok) setAllDrivers(await d.json());
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
    useEffect(() => { load().catch(() => setError('Could not load the drivers')); }, []);

    // The queue changed: tell an open RaceControl to re-fetch and lapdata to re-stage the
    // head race, as NextRace does after a lineup edit.
    const announce = () => {
        mqttClientRef.current?.publish('admin_update', JSON.stringify({
            reason: 'roster_changed', meeting_id: meeting.id, sender: senderId.current }));
        mqttClientRef.current?.publish('race_control', JSON.stringify({ command: 'reload_lineup' }));
    };

    const change = async (request) => {
        setBusy(true);
        setError(null);
        try {
            const res = await request();
            if (!res.ok) {
                const body = await res.json().catch(() => null);
                throw new Error(body?.detail || 'The change failed');
            }
            await load();
            announce();
            setRemoving(null);
        } catch (err) {
            setError(err.message);
        } finally {
            setBusy(false);
        }
    };

    const remove = () => change(() => fetch(
        `${API_URL}/meetings/${meeting.id}/drivers/${removing.driver_id}`, { method: 'DELETE' }));
    const add = (driverId) => change(() => fetch(`${API_URL}/meetings/${meeting.id}/drivers`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ driver_id: driverId }),
    }));

    const inRoster = new Set(roster.map(d => d.driver_id));
    const others = allDrivers.filter(d => !inRoster.has(d.id));

    return (
        <div className="admin-page">
            <MqttSubscriber mqttHost={MQTT_URL} clientRef={mqttClientRef} />
            <div className="admin-header">
                <div className="admin-header-left">
                    <Link to={base} className="home-icon-link"><House /></Link>
                    <h1 className="admin-title">{meeting.name} — Drivers</h1>
                </div>
                <button className="admin-btn-ghost admin-btn-sm" onClick={logout} title="Lock admin">
                    <LogOut size={16} />
                </button>
            </div>

            <div className="admin-card">
                {error && <p className="admin-error">{error}</p>}
                <p className="admin-sessions-empty">{roster.length} in this meeting</p>
                {roster.map(d => (
                    <div key={d.driver_id} className="admin-session-row">
                        <div className="admin-session-display">
                            <span className="admin-session-title">{d.driver_name}</span>
                            <div className="admin-session-actions">
                                <button
                                    className="admin-btn-ghost admin-btn-sm"
                                    onClick={() => { setRemoving(d); setError(null); }}
                                    title={`Remove ${d.driver_name} from this meeting`}
                                >
                                    <X size={16} /> Remove
                                </button>
                            </div>
                        </div>
                    </div>
                ))}

                {others.length > 0 && <>
                    <p className="admin-sessions-empty">Not in this meeting</p>
                    {others.map(d => (
                        <div key={d.id} className="admin-session-row">
                            <div className="admin-session-display">
                                <span className="admin-session-title">{d.first_name} {d.last_name ?? ''}</span>
                                <div className="admin-session-actions">
                                    <button className="admin-btn-ghost admin-btn-sm" disabled={busy} onClick={() => add(d.id)}>
                                        Add
                                    </button>
                                </div>
                            </div>
                        </div>
                    ))}
                </>}
            </div>

            {removing && (
                <div className="admin-modal-overlay" onClick={() => setRemoving(null)}>
                    <div className="admin-modal" onClick={e => e.stopPropagation()}>
                        <p className="admin-modal-title">Remove {removing.driver_name}?</p>
                        <p className="admin-modal-body">
                            They are taken out of every race still to come, and the queue is rebuilt without them.
                            Races they have already run, and their results, are kept. This is not a disqualification.
                        </p>
                        {error && <p className="admin-error">{error}</p>}
                        <div className="admin-modal-actions">
                            <button className="admin-btn-ghost" onClick={() => setRemoving(null)}>Cancel</button>
                            <button className="admin-btn-primary" onClick={remove} disabled={busy}>
                                {busy ? 'Removing…' : 'Remove'}
                            </button>
                        </div>
                    </div>
                </div>
            )}
        </div>
    );
};

export default Roster;
