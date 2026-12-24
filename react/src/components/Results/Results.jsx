// The meeting's results (#36): a row for each driver, a column for each session, each cell
// the driver's place in that session. A column header opens that session's page.
import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useRouteLoaderData } from 'react-router-dom';
import { House } from 'lucide-react';
import MqttSubscriber from '../MqttSubscriber.jsx';
import SplitColumns from './SplitColumns.jsx';
import ViewToggle from './ViewToggle.jsx';
import { posClass, SESSION_TYPE_LABELS } from './resultsFormat.js';
import { API_URL, MQTT_URL } from '../../endpoints.js';
import './Results.css';

// The API stores a result from the same race_state this page reacts to, so give it a moment.
const REFETCH_DELAY_MS = 1500;
const REFETCH_SPREAD_MS = 2000;
const POLL_MS = 30000;   // catches anything no message announced, and retries a failed load

function MeetingTable({ drivers, sessions, base, scrollRef, hovered, onHover }) {
    const columnClass = (session) => (session.id === hovered ? ' col-hover' : '');
    return (
        <div className="results-column" ref={scrollRef}>
            <table className="results-table results-table--meeting">
                <thead>
                    <tr>
                        <th className="driver-col">Driver</th>
                        {sessions.map((session, i) => {
                            const type = SESSION_TYPE_LABELS[session.session_type] || session.session_type;
                            return (
                                <th
                                    key={session.id}
                                    className={`session-col${session.state === 'InProgress' ? ' session-col--inprogress' : ''}${columnClass(session)}`}
                                    onMouseEnter={() => onHover(session.id)}
                                    onMouseLeave={() => onHover(null)}
                                >
                                    <Link to={`${base}/s/${session.id}`} title={`Session ${i + 1} — ${type}`}>
                                        S{i + 1}
                                        <span>{type}</span>
                                    </Link>
                                </th>
                            );
                        })}
                    </tr>
                </thead>
                <tbody>
                    {drivers.map(d => (
                        <tr key={d.driver_id}>
                            <td className="driver-name-cell">{d.driver_name}</td>
                            {sessions.map(session => {
                                const place = d.places[session.id];
                                return (
                                    <td key={session.id} className={`position-cell ${posClass(place?.position)}${columnClass(session)}`}>
                                        {place ? `${place.position}${place.tied ? '=' : ''}` : '–'}
                                    </td>
                                );
                            })}
                        </tr>
                    ))}
                </tbody>
            </table>
        </div>
    );
}

export default function Results() {
    const meeting = useRouteLoaderData('meeting');
    const base = `/m/${meeting.public_id}`;
    const [data, setData] = useState(null);      // { sessions, drivers }
    const [failed, setFailed] = useState(false);
    const [wideView, setWideView] = useState(false);
    const [hovered, setHovered] = useState(null);   // the session column under the pointer
    const latestLoad = useRef(0);

    const load = useCallback(async () => {
        const thisLoad = ++latestLoad.current;
        try {
            const res = await fetch(`${API_URL}/meetings/${meeting.id}/results`);
            if (!res.ok) throw new Error(res.status);
            const results = await res.json();
            // A slower, older request must not overwrite a newer one.
            if (thisLoad !== latestLoad.current) return;
            setData(results);
            setFailed(false);
        } catch {
            // Keep what is on screen; say so only when there is nothing.
            if (thisLoad === latestLoad.current) setFailed(true);
        }
    }, [meeting.id]);

    const timerRef = useRef(null);
    const reloadSoon = useCallback(() => {
        clearTimeout(timerRef.current);
        // Spread out, so every phone at a meeting doesn't ask the Pi at the same instant.
        timerRef.current = setTimeout(load, REFETCH_DELAY_MS + Math.random() * REFETCH_SPREAD_MS);
    }, [load]);
    // MqttSubscriber keeps the callbacks it first got, so they go through a ref.
    const reloadRef = useRef(reloadSoon);
    reloadRef.current = reloadSoon;

    useEffect(() => {
        load();
        // Not from a tab nobody is looking at: it catches up when it is shown again.
        const poll = setInterval(() => { if (!document.hidden) load(); }, POLL_MS);
        const onShown = () => { if (!document.hidden) load(); };
        document.addEventListener('visibilitychange', onShown);
        return () => {
            clearInterval(poll);
            clearTimeout(timerRef.current);
            document.removeEventListener('visibilitychange', onShown);
        };
    }, [load]);

    // Places only change when a race finishes, or has been left behind for another.
    const lastRaceRef = useRef(null);
    const handleRaceState = ({ race_id, state }) => {
        const last = lastRaceRef.current;
        lastRaceRef.current = { race_id, state };
        if (!last) return;
        if (last.race_id !== race_id || (state === 'Finished' && last.state !== 'Finished')) reloadRef.current();
    };

    return (
        <div className="results-page">
            <MqttSubscriber
                mqttHost={MQTT_URL}
                onRaceStateMessage={handleRaceState}
                onAdminUpdateMessage={() => reloadRef.current()}
            />
            <div className="results-header">
                <Link to={base} className="home-icon-link" title="Home"><House /></Link>
                <h1>Results — {meeting.name}</h1>
                {data?.drivers.length > 0 && <ViewToggle wideView={wideView} onToggle={() => setWideView(v => !v)} />}
            </div>
            {!data ? (
                <p className="no-results">{failed ? 'Could not reach the server.' : 'Loading…'}</p>
            ) : data.sessions.length === 0 ? (
                <p className="no-results">No sessions yet.</p>
            ) : (<>
                {/* The column headers still show: they are the way to each session's page. */}
                {data.drivers.length === 0 && <p className="no-results">No results yet.</p>}
                <SplitColumns rows={data.drivers} wideView={wideView} renderTable={(rows, scrollRef) => (
                    <MeetingTable
                        drivers={rows}
                        sessions={data.sessions}
                        base={base}
                        scrollRef={scrollRef}
                        hovered={hovered}
                        onHover={setHovered}
                    />
                )} />
            </>)}
        </div>
    );
}
