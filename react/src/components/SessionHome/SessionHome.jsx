// Every race of one session (#160): the Results table, with a column for each race past,
// live and still to come. /m/<id>/s/<sessionId>, or /m/<id>/s for the current session.
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Link, useParams, useRouteLoaderData } from 'react-router-dom';
import { House } from 'lucide-react';
import MqttSubscriber from '../MqttSubscriber.jsx';
import SplitColumns from '../Results/SplitColumns.jsx';
import useLapdataAlive from '../hooks/useLapdataAlive.js';
import { API_URL, MQTT_URL } from '../../endpoints.js';
import { SESSION_TYPE_LABELS } from '../Results/resultsFormat.js';
import SessionTable from './SessionTable.jsx';
import { buildRows, currentSession, liveEntries } from './sessionData.js';
import '../Results/Results.css';
import '../LapCounter/DriverColors.css';
import './SessionHome.css';

// The API stores a result from the same race_state this page reacts to, so give it a moment.
const REFETCH_DELAY_MS = 1500;
const REFETCH_SPREAD_MS = 2000;
const POLL_MS = 30000;   // catches anything no message announced

const getJson = (path) => fetch(`${API_URL}${path}`).then(r => {
    if (!r.ok) throw new Error(`${path}: ${r.status}`);
    return r.json();
});

export default function SessionHome() {
    const meeting = useRouteLoaderData('meeting');
    const { sessionId } = useParams();
    const base = `/m/${meeting.public_id}`;
    const [data, setData] = useState(null);      // { session, sessions, schedule, results }
    const [message, setMessage] = useState('');  // why there is no data
    const [raceState, setRaceState] = useState(null);
    const [alive, noteRaceState] = useLapdataAlive();
    const latestLoad = useRef(0);
    // A finished session asked for by number can't change, so it isn't polled.
    const settledRef = useRef(false);
    settledRef.current = Boolean(sessionId) && data?.session.state === 'Finished';

    const load = useCallback(async () => {
        const thisLoad = ++latestLoad.current;
        try {
            const sessions = (await getJson(`/sessions?meeting_id=${meeting.id}`)).sort((a, b) => a.id - b.id);
            const session = sessionId ? sessions.find(s => s.id === Number(sessionId)) : currentSession(sessions);
            if (!session) {
                if (thisLoad !== latestLoad.current) return;
                setData(null);
                setMessage(sessionId ? 'Session not found.' : 'No sessions yet.');
                return;
            }
            const [schedule, results] = await Promise.all([
                getJson(`/sessions/${session.id}/races`),
                getJson(`/sessions/${session.id}/results`),
            ]);
            // A slower, older request must not overwrite a newer one.
            if (thisLoad !== latestLoad.current) return;
            setData({ session, sessions, schedule, results });
            setMessage('');
        } catch {
            // Keep what is on screen; say so only when there is nothing.
            if (thisLoad === latestLoad.current) setMessage('Could not reach the server.');
        }
    }, [meeting.id, sessionId]);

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
        setData(null);
        setMessage('');
        load();
        // Not from a tab nobody is looking at: it catches up when it is shown again.
        const poll = setInterval(() => { if (!document.hidden && !settledRef.current) load(); }, POLL_MS);
        const onShown = () => { if (!document.hidden) load(); };
        document.addEventListener('visibilitychange', onShown);
        return () => {
            clearInterval(poll);
            clearTimeout(timerRef.current);
            document.removeEventListener('visibilitychange', onShown);
        };
    }, [load]);

    const lastKeyRef = useRef(null);
    const handleRaceState = (state) => {
        noteRaceState(state);
        setRaceState(state);
        const key = `${state.race_id}:${state.state}`;
        if (lastKeyRef.current !== null && lastKeyRef.current !== key) reloadRef.current();
        lastKeyRef.current = key;
    };

    const races = data?.schedule.races ?? [];
    const live = liveEntries(races, alive ? raceState : null);
    const rows = data ? buildRows(data.schedule, data.results) : [];
    // The column to bring into view: the live race, else the next one to run.
    const currentRaceId = live.raceId ?? races.find(r => r.state !== 'Finished')?.race_id ?? null;

    // Only when that race changes, so it never fights someone scrolling.
    useLayoutEffect(() => {
        if (currentRaceId == null) return;
        document.querySelectorAll('.results-column').forEach(column => {
            const header = column.querySelector('[data-current-race]');
            if (!header) return;
            // The right edge of the frozen columns; which of them show depends on orientation.
            const frozen = [...column.querySelectorAll('thead th')]
                .filter(th => th.matches('.posn-col, .driver-col, .total-col, .avg-col, .raced-col'));
            const edge = Math.max(...frozen.map(th => th.getBoundingClientRect().right));
            const hidden = header.getBoundingClientRect().left - edge;
            // One race back stays visible, for context.
            column.scrollLeft += hidden - header.offsetWidth;
        });
    }, [currentRaceId, rows.length]);

    const number = data ? data.sessions.findIndex(s => s.id === data.session.id) + 1 : null;
    const title = data
        ? `Session ${number} — ${SESSION_TYPE_LABELS[data.session.session_type] || data.session.session_type}`
        : 'Session';

    return (
        <div className="results-page">
            <MqttSubscriber
                mqttHost={MQTT_URL}
                onRaceStateMessage={handleRaceState}
                onRaceControlMessage={() => reloadRef.current()}
                onAdminUpdateMessage={() => reloadRef.current()}
            />
            <div className="results-header">
                <Link to={base} className="home-icon-link" title="Home"><House /></Link>
                <h1>{title} — {meeting.name}</h1>
            </div>
            {!data ? (
                <p className="no-results">{message || 'Loading…'}</p>
            ) : rows.length === 0 ? (
                <p className="no-results">No races scheduled yet.</p>
            ) : (
                // Always one full-width table: split in two, neither half would show many races.
                <SplitColumns rows={rows} wideView renderTable={(tableRows, scrollRef) => (
                    <SessionTable
                        rows={tableRows}
                        races={races}
                        sessionType={data.schedule.session_type}
                        live={live}
                        currentRaceId={currentRaceId}
                        base={base}
                        scrollRef={scrollRef}
                    />
                )} />
            )}
        </div>
    );
}
