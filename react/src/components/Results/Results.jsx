import { useLoaderData, Link } from 'react-router-dom';
import { House } from 'lucide-react';
import { useRef, useState, useEffect } from 'react';
import MqttSubscriber from '../MqttSubscriber';
import './Results.css';
import SplitColumns from './SplitColumns.jsx';
import ViewToggle from './ViewToggle.jsx';
import { posClass, fmtLap, SESSION_TYPE_LABELS } from './resultsFormat.js';
import { API_URL, MQTT_URL } from '../../endpoints.js';
import { useGuestBase } from '../utils/meetingPaths';

function ResultsTable({ drivers, races, scrollRef, startIndex = 0 }) {
    return (
        <div className="results-column" ref={scrollRef}>
            <table className="results-table results-table--points">
                <thead>
                    <tr>
                        <th className="posn-col">Pos</th>
                        <th className="driver-col">Driver</th>
                        <th className="total-col">Pts</th>
                        <th className="raced-col">Raced</th>
                        {[...races].reverse().map(r => (
                            <th key={r.race_id} className="race-col">R{r.race_number}</th>
                        ))}
                    </tr>
                </thead>
                <tbody>
                    {drivers.map((d, i) => (
                        <tr key={d.driver_id}>
                            <td className="posn-cell">{startIndex + i + 1}</td>
                            <td className="driver-name-cell">{d.driver_name}</td>
                            <td className="total-cell">{d.total_points}</td>
                            <td className="raced-cell">{d.races_entered}</td>
                            {[...races].reverse().map(r => {
                                const key = String(r.race_id);
                                const pos = d.positions[key];
                                const pts = d.points?.[key];
                                return (
                                    <td key={r.race_id} className={`position-cell ${posClass(pos)}`}>
                                        {pos != null ? pts : d.dns?.includes(key) ? 'DNS' : '–'}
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

function FastestLapResultsTable({ drivers, races, scrollRef, scoringMethod }) {
    const totalLabel = scoringMethod === 'AverageFastestLap' ? 'Avg Lap' : 'Best Lap';
    return (
        <div className="results-column" ref={scrollRef}>
            <table className="results-table results-table--fastestlap">
                <thead>
                    <tr>
                        <th className="posn-col">Pos</th>
                        <th className="driver-col">Driver</th>
                        <th className="total-col">{totalLabel}</th>
                        <th className="raced-col">Raced</th>
                        {[...races].reverse().map(r => (
                            <th key={r.race_id} className="race-col">R{r.race_number}</th>
                        ))}
                    </tr>
                </thead>
                <tbody>
                    {drivers.map(d => (
                        <tr key={d.driver_id}>
                            {/* lapdata's ranking as stored (#112); a driver with no lap is unranked. */}
                            <td className="posn-cell">{d.position ?? '–'}</td>
                            <td className="driver-name-cell">{d.driver_name}</td>
                            <td className="total-cell fl-lap">{fmtLap(d.total_lap_time)}</td>
                            <td className="raced-cell">{d.races_entered}</td>
                            {[...races].reverse().map(r => {
                                const key = String(r.race_id);
                                const t = d.lap_times?.[key];
                                const empty = t == null;
                                // Its place in that race, as lapdata ranked it (#112): the medals.
                                const rank = empty ? null : d.race_positions?.[key];
                                return (
                                    <td key={r.race_id} className={`position-cell ${rank ? posClass(rank) : 'pos-other'} fl-lap${empty ? ' fl-empty' : ''}`}>
                                        {fmtLap(t)}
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

function Results() {
    const loaded = useLoaderData();
    const base = useGuestBase();
    const [results, setResults] = useState(loaded);
    const {
        races = [], drivers = [], sessions = [],
        meeting_name = null, session_id, session_type = null, scoring_method = null,
    } = results || {};
    const isFastestLap = session_type === 'FastestLap';

    useEffect(() => {
        setResults(loaded);
        setWideView(false);
    }, [loaded]);

    const tabLabel = (s, index) =>
        `Session ${index + 1} — ${SESSION_TYPE_LABELS[s.session_type] || s.session_type}`;

    const [wideView, setWideView] = useState(false);

    const refreshResults = () => {
        fetch(`${API_URL}/sessions/current/results`)
            .then(r => r.ok ? r.json() : null)
            .then(data => { if (data) setResults(data); })
            .catch(() => {});
    };

    const lastRaceStateRef = useRef(null);
    const handleRaceState = (raceState) => {
        const prev = lastRaceStateRef.current;
        lastRaceStateRef.current = raceState.state;
        if (raceState.state !== prev && raceState.state === 'Finished') {
            refreshResults();
        }
    };

    return (
        <div className="results-page">
            <MqttSubscriber
                mqttHost={MQTT_URL}
                onRaceStateMessage={handleRaceState}
            />
            <div className="results-header">
                <Link to={base || '/'} className="home-icon-link"><House /></Link>
                <h1>Results{meeting_name ? ` — ${meeting_name}` : ''}</h1>
                {races.length > 0 && <ViewToggle wideView={wideView} onToggle={() => setWideView(v => !v)} />}
            </div>
            {sessions.length > 1 && (
                <nav className="session-tabs">
                    {sessions.map((s, idx) => (
                        <Link
                            key={s.id}
                            to={`${base}/results/${s.id}`}
                            className={[
                                'session-tab',
                                s.id === session_id ? 'session-tab--active' : '',
                                s.state === 'InProgress' ? 'session-tab--inprogress' : '',
                                s.state === 'NotStarted' ? 'session-tab--notstarted' : '',
                            ].filter(Boolean).join(' ')}
                        >
                            {tabLabel(s, idx)}
                        </Link>
                    ))}
                </nav>
            )}
            {races.length === 0 ? (
                <p className="no-results">No races completed yet.</p>
            ) : (
                <SplitColumns rows={drivers} wideView={wideView} renderTable={(rows, scrollRef, startIndex) => (
                    isFastestLap
                        ? <FastestLapResultsTable drivers={rows} races={races} scrollRef={scrollRef} scoringMethod={scoring_method} />
                        : <ResultsTable drivers={rows} races={races} scrollRef={scrollRef} startIndex={startIndex} />
                )} />
            )}
        </div>
    );
}

export default Results;
