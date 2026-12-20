import { useCallback, useEffect, useRef, useState } from 'react';
import { API_URL } from '../../endpoints.js';
import CarPicker from '../CarPicker/CarPicker';
import { carImageUrl, onCarImgError } from '../CarPicker/carImages.js';
import '../LapCounter/DriverColors.css';  // .driverN: the same lane colours as the race screens


// The next race's lineup, edited here and nowhere else (#143; NextRace is display-only).
// Shown between races, so the operator sees who is up next as soon as a race ends:
//   lane switch - off sends that lane's driver back to the top of the queue; on brings the
//                 queue's next driver in. "The queue" is the balancer's order.
//   car         - swaps the car on a lane for the rest of the session.
//   Sit out     - the driver misses this race (a skip toward the sit-out limit) and the
//                 lane is refilled from the queue by the API.
// Every edit goes to the API, then `onChanged` tells lapdata to re-stage the race.
export default function NextLineup({ refreshKey, onChanged, onPendingChange }) {
    const [busy, setBusy] = useState(false);
    const inFlight = useRef(false);  // exact, unlike `busy`, which two clicks in one frame both read as false
    const [lanes, setLanes] = useState(null);
    const [canFill, setCanFill] = useState(false);  // the API: an empty lane the queue could fill
    const [emptied, setEmptied] = useState([]);  // lanes a Re-assign left with nobody in them
    const [others, setOthers] = useState([]);  // drivers not in the race, in the balancer's order
    const [error, setError] = useState(null);
    const [carLane, setCarLane] = useState(null);
    // Sit-outs staged but not yet applied: lane number -> the driver_id struck from it. Nothing
    // reaches the API (or lapdata) until Re-assign, so a slip can be undone and nobody is
    // pushed down the queue by accident.
    const [struck, setStruck] = useState({});

    const load = useCallback(() => {
        fetch(`${API_URL}/races/pending/`)
            .then(res => res.ok ? res.json() : null)
            .then(data => { if (data?.lane_assignments) { setLanes(data.lane_assignments); setOthers(data.other_drivers ?? []); setCanFill(!!data.can_fill); } })
            .catch(() => {});
    }, []);
    useEffect(() => { load(); }, [load, refreshKey]);

    // A struck driver who is no longer on that lane (the lineup changed under us) is dropped.
    useEffect(() => {
        if (!lanes) return;
        setStruck(prev => {
            const kept = Object.entries(prev).filter(([lane, id]) =>
                lanes.some(l => l.lane_number === Number(lane) && l.id === id));
            return kept.length === Object.keys(prev).length ? prev : Object.fromEntries(kept);
        });
    }, [lanes]);

    // Tell RaceControl, which keeps Start / Next Race locked while any are pending.
    const pending = Object.keys(struck).length;
    useEffect(() => { onPendingChange?.(pending); }, [pending, onPendingChange]);
    useEffect(() => () => onPendingChange?.(0), [onPendingChange]);

    const edit = async (path, method, body, failure) => {
        if (inFlight.current) return false;
        inFlight.current = true;
        setBusy(true);
        try {
            const res = await fetch(`${API_URL}${path}`, {
                method,
                headers: { 'Content-Type': 'application/json' },
                body: body ? JSON.stringify(body) : undefined,
            });
            if (!res.ok) {
                const detail = (await res.json().catch(() => null))?.detail;
                throw new Error(typeof detail === 'string' ? detail : res.status);
            }
            // null: the edit left the race with nobody, so it is gone. Not a failure.
            const data = await res.json();
            if (data) { setLanes(data.lane_assignments); setOthers(data.other_drivers ?? []); setCanFill(!!data.can_fill); }
            else load();
            setError(null);
            onChanged?.();
            return data ?? true;
        } catch (e) {
            // The lineup moved under us (another tab): show the server's reason and re-read.
            setError(/^\d+$/.test(e.message) ? failure : e.message);
            load();
            return false;
        } finally {
            inFlight.current = false;
            setBusy(false);
        }
    };

    const toggleLane = (l, enabled) =>
        edit(`/lanes/${l.lane_number}`, 'PATCH', { enabled }, `Couldn't turn lane ${l.lane_number} ${enabled ? 'on' : 'off'}.`);
    const toggleStruck = (l) => setStruck(prev => {
        const next = { ...prev };
        if (next[l.lane_number] === l.id) delete next[l.lane_number];
        else next[l.lane_number] = l.id;
        return next;
    });
    // Applies every staged sit-out, one at a time (each refills its lane from the queue).
    // One that fails stays struck, with the reason shown, so it can be retried or undone.
    const reassign = async () => {
        for (const l of lanes) {
            if (struck[l.lane_number] !== l.id) continue;
            const ok = await edit(`/races/pending/lanes/${l.lane_number}?driver_id=${l.id}`, 'DELETE', null,
                `Couldn't sit ${l.driver_name} out.`);
            if (!ok) return;
            // Nobody was left to refill it: remember, so the fill button can be offered later.
            const now = ok.lane_assignments?.find(a => a.lane_number === l.lane_number);
            if (now && !(now.id > 0)) setEmptied(prev => [...prev, l.lane_number]);
            setStruck(prev => { const next = { ...prev }; delete next[l.lane_number]; return next; });
        }
    };
    const toggleSatOut = (d) => edit(`/races/pending/withdrawals/${d.id}`, d.sat_out_of_race ? 'DELETE' : 'POST', null,
        `Couldn't change ${d.driver_name}.`);
    const fillEmpty = async () => {
        if (await edit('/races/pending/fill', 'POST', null, "Couldn't fill the empty lane.")) setEmptied([]);
    };
    const pickCar = async (car) => {
        const lane = carLane;
        setCarLane(null);
        await edit(`/races/pending/lanes/${lane}`, 'PATCH', { car_id: car.id }, `Couldn't change lane ${lane}'s car.`);
    };
    // Stable, since CarPicker re-binds its Escape handler whenever it changes.
    const closeCarPicker = useCallback(() => setCarLane(null), []);

    if (!lanes) return null;
    // Only for a lane the operator emptied (a Re-assign found nobody), not a race the plan
    // made short on purpose, where pulling someone forward would undo the plan.
    const showFill = canFill && emptied.some(n => lanes.some(l => l.lane_number === n && l.lane_enabled && !(l.id > 0)));
    const picking = lanes.find(l => l.lane_number === carLane);

    return (
        <section className="rc-lineup">
            <h2>Next race lineup</h2>
            {error && <div className="rc-modal-error">{error}</div>}
            {pending > 0 && (
                <button className="rc-btn rc-btn--regen rc-lineup-reassign" disabled={busy} onClick={reassign}>
                    Re-assign {pending === 1 ? 'the empty lane' : `${pending} empty lanes`}
                </button>
            )}
            {pending === 0 && showFill && (
                <button className="rc-btn rc-btn--regen rc-lineup-reassign" disabled={busy} onClick={fillEmpty}>
                    Re-assign the empty lane
                </button>
            )}
            <table className="rc-lineup-table">
                <thead>
                    <tr><th /><th>Car</th><th>Driver</th><th>Raced</th><th /></tr>
                </thead>
                <tbody>
                    {lanes.map(l => (
                        <tr key={l.lane_number} className={`driver${l.lane_number}${l.lane_enabled ? '' : ' rc-lineup-off'}${struck[l.lane_number] === l.id ? ' rc-lineup-struck' : ''}`}>
                            <td>
                                <label className="rc-lineup-switch">
                                    <input
                                        type="checkbox"
                                        role="switch"
                                        aria-label={`Lane ${l.lane_number}`}
                                        checked={l.lane_enabled}
                                        disabled={busy}
                                        onChange={(e) => toggleLane(l, e.target.checked)}
                                    />
                                </label>
                            </td>
                            <td className="rc-lineup-carcell">
                                {l.lane_enabled && (
                                    <img
                                        src={carImageUrl(l.car_picture)}
                                        alt="Car"
                                        className="rc-lineup-car"
                                        onClick={() => { if (!busy) setCarLane(l.lane_number); }}
                                        onError={onCarImgError}
                                    />
                                )}
                            </td>
                            <td>
                                {struck[l.lane_number] === l.id
                                    ? <s>{l.driver_name}</s>
                                    : (l.driver_name || (l.lane_enabled ? '—' : 'Lane off'))}
                            </td>
                            <td>{l.id > 0 ? l.completed_races : ''}</td>
                            <td>
                                <button className="rc-btn rc-btn--ghost" disabled={busy || !(l.id > 0)} onClick={() => toggleStruck(l)}>
                                    {struck[l.lane_number] === l.id ? 'Undo' : 'Sit out'}
                                </button>
                            </td>
                        </tr>
                    ))}
                    {others.length > 0 && (
                        <>
                            <tr className="rc-lineup-subhead"><th colSpan={4}>Other drivers</th><th>Available</th></tr>
                            {others.map(d => (
                                <tr key={`o${d.id}`} className="rc-lineup-other">
                                    <td />
                                    <td />
                                    <td>{d.sat_out_of_race ? <s>{d.driver_name}</s> : d.driver_name}</td>
                                    <td>{d.completed_races}</td>
                                    <td>
                                        <label className="rc-lineup-switch">
                                            <input
                                                type="checkbox"
                                                role="switch"
                                                aria-label={`${d.driver_name} available`}
                                                checked={!d.sat_out_of_race}
                                                disabled={busy}
                                                onChange={() => toggleSatOut(d)}
                                            />
                                        </label>
                                    </td>
                                </tr>
                            ))}
                        </>
                    )}
                </tbody>
            </table>
            {picking && (
                <CarPicker
                    lane={picking.lane_number}
                    laneColor={picking.lane_color}
                    currentCarId={picking.car_id}
                    onPick={pickCar}
                    onClose={closeCarPicker}
                />
            )}
        </section>
    );
}
