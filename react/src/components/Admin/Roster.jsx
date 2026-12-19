import { useEffect, useRef, useState } from 'react';
import { useRouteLoaderData, Link } from 'react-router-dom';
import { House, LogOut } from 'lucide-react';
import { useAdminAuth } from '../../contexts/adminAuth';
import MqttSubscriber from '../MqttSubscriber.jsx';
import './Admin.css';
import { API_URL, MQTT_URL } from '../../endpoints.js';


// The meeting's drivers (/m/:publicId/roster) (#142). Tapping a driver only stages the change
// (remove, or add back); nothing is saved until Apply, which rebuilds the queue once. The
// action bar is fixed at the top so it can't be scrolled out of sight. Removing is not a
// disqualification: finished races and results stay, the driver just isn't scheduled.
const Roster = () => {
    const { logout } = useAdminAuth();
    const meeting = useRouteLoaderData('meeting');
    const [roster, setRoster] = useState([]);       // [{driver_id, driver_name}]
    const [others, setOthers] = useState([]);       // [{driver_id, driver_name}] not in the meeting
    const [toRemove, setToRemove] = useState(() => new Set());
    const [toAdd, setToAdd] = useState(() => new Set());
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState(null);
    const [done, setDone] = useState(null);

    const mqttClientRef = useRef(null);
    const senderId = useRef(Math.random().toString(36).slice(2));
    const base = `/m/${meeting.public_id}`;

    const load = async () => {
        const r = await fetch(`${API_URL}/meetings/${meeting.id}/drivers`);
        if (!r.ok) throw new Error('Could not load the drivers');
        // /drivers/ returns at most 100 a page, so keep asking until a short page.
        const everyone = [];
        for (let offset = 0; ; offset += 100) {
            const d = await fetch(`${API_URL}/drivers/?offset=${offset}&limit=100`);
            if (!d.ok) throw new Error('Could not load the drivers');
            const page = await d.json();
            everyone.push(...page);
            if (page.length < 100) break;
        }
        const members = await r.json();
        const ids = new Set(members.map(m => m.driver_id));
        setRoster(members);
        setOthers(everyone.filter(x => !ids.has(x.id))
            .map(x => ({ driver_id: x.id, driver_name: `${x.first_name} ${x.last_name ?? ''}`.trim() }))
            .sort((a, b) => a.driver_name.localeCompare(b.driver_name)));
    };
    useEffect(() => { load().catch(err => setError(err.message)); }, []); // eslint-disable-line react-hooks/exhaustive-deps

    const toggle = (set, setSet, id) => {
        setDone(null);
        setSet(prev => { const n = new Set(prev); if (n.has(id)) n.delete(id); else n.add(id); return n; });
    };
    const pending = toRemove.size + toAdd.size;
    const stageAll = (setSet, list) => { setDone(null); setSet(new Set(list.map(d => d.driver_id))); };
    const revert = () => { setToRemove(new Set()); setToAdd(new Set()); setError(null); };

    const apply = async () => {
        setBusy(true);
        setError(null);
        try {
            const res = await fetch(`${API_URL}/meetings/${meeting.id}/roster`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ add: [...toAdd], remove: [...toRemove] }),
            });
            if (!res.ok) throw new Error((await res.json().catch(() => null))?.detail || 'The change failed');
            const { races_generated } = await res.json();
            // Tell an open RaceControl to re-fetch. A rebuilt queue has new race ids, so lapdata's
            // staged race is no longer the head and would ignore reload_lineup: ask it to
            // prepare the new head instead, as RaceControl does after regenerating. lapdata
            // ignores prepare while a race is armed or under way.
            mqttClientRef.current?.publish('admin_update', JSON.stringify({
                reason: 'roster_changed', meeting_id: meeting.id, sender: senderId.current }));
            if (races_generated != null) {
                mqttClientRef.current?.publish('race_control', JSON.stringify({ command: 'prepare' }));
            }
            setDone(races_generated != null
                ? `Saved. The queue was rebuilt: ${races_generated} races.`
                : 'Saved.');
            revert();
            await load();
        } catch (err) {
            setError(err.message);
        } finally {
            setBusy(false);
        }
    };

    const row = (d, staged, onClick, label, removing) => (
        <button key={d.driver_id} type="button" onClick={onClick} disabled={busy}
            className={`roster-row${staged ? ' roster-row-staged' : ''}${staged && removing ? ' roster-row-removing' : ''}`}>
            <span className="roster-name">{d.driver_name}</span>
            <span className="roster-action">{label}</span>
        </button>
    );

    return (
        <div className="admin-page roster-page">
            <MqttSubscriber mqttHost={MQTT_URL} clientRef={mqttClientRef} />
            <div className="roster-fixed">
                <div className="admin-header">
                    <div className="admin-header-left">
                        <Link to={base} className="home-icon-link"><House /></Link>
                        <h1 className="admin-title">{meeting.name} — Drivers</h1>
                    </div>
                    <button className="admin-btn-ghost admin-btn-sm" onClick={logout} title="Lock admin">
                        <LogOut size={16} />
                    </button>
                </div>
                <div className="roster-bar">
                    <span className="roster-summary">
                        {pending === 0
                            ? (done || '')
                            : [toRemove.size && `${toRemove.size} to remove`, toAdd.size && `${toAdd.size} to add`]
                                .filter(Boolean).join(', ')}
                    </span>
                    <button className="admin-btn-ghost" onClick={revert} disabled={busy || pending === 0}>Cancel</button>
                    <button className="admin-btn-primary" onClick={apply} disabled={busy || pending === 0}>
                        {busy ? 'Applying…' : 'Apply and rebuild races'}
                    </button>
                </div>
                {error && <p className="admin-error">{error}</p>}
            </div>

            <div className="roster-scroll">
                <div className="roster-heading">
                    <span>In this meeting ({roster.length - toRemove.size + toAdd.size})</span>
                    <button type="button" className="admin-btn-ghost admin-btn-sm" disabled={busy || roster.length === 0}
                        onClick={() => stageAll(setToRemove, roster)}>Remove all</button>
                </div>
                {roster.map(d => row(d, toRemove.has(d.driver_id),
                    () => toggle(toRemove, setToRemove, d.driver_id),
                    toRemove.has(d.driver_id) ? 'Will be removed — tap to keep' : 'Remove', true))}
                {others.length > 0 && (
                    <div className="roster-heading">
                        <span>Not in this meeting</span>
                        <button type="button" className="admin-btn-ghost admin-btn-sm" disabled={busy}
                            onClick={() => stageAll(setToAdd, others)}>Add all</button>
                    </div>
                )}
                {others.map(d => row(d, toAdd.has(d.driver_id),
                    () => toggle(toAdd, setToAdd, d.driver_id),
                    toAdd.has(d.driver_id) ? 'Will be added — tap to undo' : 'Add'))}
            </div>
        </div>
    );
};

export default Roster;
