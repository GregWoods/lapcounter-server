import { useCallback, useEffect, useRef, useState } from 'react';
import { API_URL } from '../../endpoints.js';
import CarPicker from '../CarPicker/CarPicker';
import { carImageUrl, onCarImgError } from '../CarPicker/carImages.js';
import '../LapCounter/DriverColors.css';  // .driverN: the same lane colours as the race screens


// The next race's lineup, edited here and nowhere else (#143; NextRace is display-only).
// Shown between races, so the operator sees who is up next as soon as a race ends:
//   lane switch - off sends that lane's driver back to the top of the queue; on brings the
//                 queue's next driver in. "The queue" is the balancer's order.
//   car         - swaps the car on a lane for the rest of the session (same as Edit Cars).
//   Sit out     - the driver misses this race (a skip toward the sit-out limit) and the
//                 lane is refilled from the queue by the API.
// Every edit goes to the API, then `onChanged` tells lapdata to re-stage the race.
export default function NextLineup({ refreshKey, onChanged }) {
    const [busy, setBusy] = useState(false);
    const inFlight = useRef(false);  // exact, unlike `busy`, which two clicks in one frame both read as false
    const [lanes, setLanes] = useState(null);
    const [error, setError] = useState(null);
    const [carLane, setCarLane] = useState(null);

    const load = useCallback(() => {
        fetch(`${API_URL}/races/pending/`)
            .then(res => res.ok ? res.json() : null)
            .then(data => { if (data?.lane_assignments) setLanes(data.lane_assignments); })
            .catch(() => {});
    }, []);
    useEffect(() => { load(); }, [load, refreshKey]);

    const edit = async (path, method, body, failure) => {
        if (inFlight.current) return;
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
            if (data) setLanes(data.lane_assignments);
            else load();
            setError(null);
            onChanged?.();
        } catch (e) {
            // The lineup moved under us (another tab): show the server's reason and re-read.
            setError(/^\d+$/.test(e.message) ? failure : e.message);
            load();
        } finally {
            inFlight.current = false;
            setBusy(false);
        }
    };

    const toggleLane = (l, enabled) =>
        edit(`/lanes/${l.lane_number}`, 'PATCH', { enabled }, `Couldn't turn lane ${l.lane_number} ${enabled ? 'on' : 'off'}.`);
    const sitOut = (l) =>
        edit(`/races/pending/lanes/${l.lane_number}?driver_id=${l.id}`, 'DELETE', null, `Couldn't sit ${l.driver_name} out.`);
    const pickCar = async (car) => {
        const lane = carLane;
        setCarLane(null);
        await edit(`/races/pending/lanes/${lane}`, 'PATCH', { car_id: car.id }, `Couldn't change lane ${lane}'s car.`);
    };
    // Stable, since CarPicker re-binds its Escape handler whenever it changes.
    const closeCarPicker = useCallback(() => setCarLane(null), []);

    if (!lanes) return null;
    const picking = lanes.find(l => l.lane_number === carLane);

    return (
        <section className="rc-lineup">
            <h2>Next race lineup</h2>
            {error && <div className="rc-modal-error">{error}</div>}
            <table className="rc-lineup-table">
                <thead>
                    <tr><th>Lane</th><th>Car</th><th>Driver</th><th>Raced</th><th /></tr>
                </thead>
                <tbody>
                    {lanes.map(l => (
                        <tr key={l.lane_number} className={`driver${l.lane_number}${l.lane_enabled ? '' : ' rc-lineup-off'}`}>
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
                                    <span>{l.lane_number}</span>
                                </label>
                            </td>
                            <td>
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
                            <td>{l.driver_name || (l.lane_enabled ? '—' : 'Lane off')}</td>
                            <td>{l.id > 0 ? l.completed_races : ''}</td>
                            <td>
                                <button className="rc-btn rc-btn--ghost" disabled={busy || !(l.id > 0)} onClick={() => sitOut(l)}>
                                    Sit out
                                </button>
                            </td>
                        </tr>
                    ))}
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
