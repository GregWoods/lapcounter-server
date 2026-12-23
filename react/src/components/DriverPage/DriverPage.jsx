// One driver's own view of the race, for their phone (#11): their card, large, between the
// cars directly ahead and behind. /m/<id>/driver/<driverId>, linked from the session page.
// Display only: positions and gaps are lapdata's, from race_state.
import { useEffect, useRef, useState } from 'react';
import { Link, useParams, useRouteLoaderData } from 'react-router-dom';
import MqttSubscriber from '../MqttSubscriber.jsx';
import useLapdataAlive from '../hooks/useLapdataAlive.js';
import useLayer1Status from '../hooks/useLayer1Status.js';
import { currentSession } from '../SessionHome/sessionData.js';
import { API_URL, MQTT_URL, CAR_MEDIA_URL } from '../../endpoints.js';
import { driverView } from './driverView.js';
import '../LapCounter/DriverColors.css';
import './DriverPage.css';

const getJson = (path) => fetch(`${API_URL}${path}`).then(r => {
    if (!r.ok) throw new Error(`${path}: ${r.status}`);
    return r.json();
});

const fmt = (t) => (t ? t.toFixed(3) : '–');

// The mockup's house, drawn here: lucide's current one is a different shape.
function HomeIcon() {
    return (
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="m3 9 9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" />
            <path d="M9 22V12h6v10" />
        </svg>
    );
}

function CarImage({ picture }) {
    const generic = `${CAR_MEDIA_URL}/GT_AA_Generic.jpg`;
    return (
        <div className="dp-car">
            <img alt="" src={picture ? `${CAR_MEDIA_URL}/${picture}` : generic}
                onError={(e) => { e.target.onerror = null; e.target.src = generic; }} />
        </div>
    );
}

// A Fastest Lap driver who isn't in this race has no lane, so no lane colour.
const laneClass = (lane) => (lane ? `driver${lane}` : 'dp-nolane');

// 5 by 4 squares of 8 units in a black frame, all in one drawing so that they scale as one
// and stay square at any size.
const FLAG_SQUARES = [...Array(20).keys()]
    .map(i => ({ col: i % 5, row: Math.floor(i / 5) }))
    .filter(({ col, row }) => (col + row) % 2 === 0);

// `frame` is in the same units: the small flag's is thicker for its size.
function Flag({ frame }) {
    const width = 40 + 2 * frame;
    const height = 32 + 2 * frame;
    return (
        <svg className="dp-flag" viewBox={`0 0 ${width} ${height}`} shapeRendering="crispEdges" role="img" aria-label="Finished">
            <rect width={width} height={height} />
            {FLAG_SQUARES.map(({ col, row }) => (
                <rect key={`${col}-${row}`} x={frame + col * 8} y={frame + row * 8} width="8" height="8" fill="#fff" />
            ))}
        </svg>
    );
}

// The car ahead or behind. An empty one holds the space when there is nobody there.
function Rival({ rival, empty }) {
    if (!rival) return <section className="dp-rival dp-rival--empty">{empty}</section>;
    return (
        <section className={`dp-rival ${laneClass(rival.lane)}`}>
            <CarImage picture={rival.picture} />
            <div className="dp-rival-info emphasized">
                <div className="dp-rival-name">{rival.name}</div>
                <div className="dp-rival-foot">
                    <span className="dp-rival-pos">P{rival.position}</span>
                    {rival.finished ? <Flag frame={2} /> : (
                        <span className="dp-gap">
                            {rival.gap}
                            {rival.gapNote && <small>{rival.gapNote}</small>}
                        </span>
                    )}
                </div>
            </div>
        </section>
    );
}

export default function DriverPage() {
    const meeting = useRouteLoaderData('meeting');
    const driverId = Number(useParams().driverId);
    const base = `/m/${meeting.public_id}`;
    const [raceState, setRaceState] = useState(null);
    const [session, setSession] = useState(null);   // { number, races, name }
    const [alive, noteRaceState] = useLapdataAlive();
    const layer1 = useLayer1Status(raceState?.timing_source ?? null);

    // Only the header needs the API, so it is asked again just when the race changes.
    const raceId = raceState?.race_id ?? null;
    const loadedRef = useRef(false);
    useEffect(() => {
        let stale = false;
        const load = async () => {
            try {
                const sessions = (await getJson(`/sessions?meeting_id=${meeting.id}`)).sort((a, b) => a.id - b.id);
                const current = currentSession(sessions);
                if (!current) return;
                const { races } = await getJson(`/sessions/${current.id}/races`);
                const name = races.flatMap(r => r.drivers).find(d => d.driver_id === driverId)?.driver_name;
                if (stale) return;
                setSession({ number: sessions.indexOf(current) + 1, races, name });
                loadedRef.current = true;
            } catch { /* the header just shows less */ }
        };
        // Spread out after the first, so every phone doesn't ask the Pi at the same instant.
        const timer = setTimeout(load, loadedRef.current ? Math.random() * 3000 : 0);
        return () => { stale = true; clearTimeout(timer); };
    }, [meeting.id, driverId, raceId]);

    // MqttSubscriber keeps the callbacks it first got, so this goes through a ref.
    const handlerRef = useRef();
    handlerRef.current = (state) => {
        noteRaceState(state);
        // lapdata's Last Will says nothing about the race: keep the last one on screen.
        if (state.state !== 'Offline') setRaceState(state);
    };

    const view = driverView(raceState, driverId);
    const me = view?.me;
    const bestClass = me?.bestLap ? (me.raceBest ? 'dp-race-best' : 'dp-best') : '';
    const name = me?.name ?? session?.name ?? 'Driver';
    const total = session ? Math.max(0, ...session.races.map(r => r.race_number)) : 0;
    const subtitle = session
        ? `Session ${session.number}${raceState?.race_number ? ` · Race ${raceState.race_number} of ${total}` : ''}`
        : '';
    const fault = !alive ? 'Not updating' : !layer1.trackOnline ? 'Track offline' : null;
    const status = fault ?? view?.status ?? '';

    return (
        <div className="driver-page">
            <MqttSubscriber
                mqttHost={MQTT_URL}
                onRaceStateMessage={(state) => handlerRef.current(state)}
                onLayer1StatusMessage={layer1.onLayer1Status}
            />
            <header className="dp-header">
                <Link to={`${base}/s`} title="Session"><HomeIcon /></Link>
                <div>
                    <div className="dp-title">{name}</div>
                    <div className="dp-subtitle">{subtitle}</div>
                </div>
                <span className={`dp-status${fault ? ' dp-status--fault' : status === 'LIVE' ? ' dp-status--live' : ''}`}>
                    {status}
                </span>
            </header>
            {!me ? (
                <p className="dp-message">{raceState ? 'You’re not in this race.' : 'Waiting for the race…'}</p>
            ) : (
                <>
                    <Rival rival={view.ahead} empty={me.position ? 'Nobody ahead' : ''} />
                    <section className={`dp-me ${laneClass(me.lane)}`}>
                        <div className="dp-me-name emphasized">{me.name}</div>
                        <div className="dp-me-left">
                            <CarImage picture={me.picture} />
                            <div className="dp-times">
                                <span>Last lap</span>
                                <strong className={me.lastLap && me.lastLap === me.bestLap ? bestClass : ''}>{fmt(me.lastLap)}</strong>
                                <span>Fastest lap</span>
                                <strong className={bestClass}>{fmt(me.bestLap)}</strong>
                            </div>
                        </div>
                        <div className="dp-me-right">
                            <strong className="dp-pos">{me.position ? `P${me.position}` : me.noPosition}</strong>
                            <div className="dp-me-gap">
                                {me.penalty && <span className="dp-penalty">{me.penalty}</span>}
                            </div>
                            {me.finished ? <Flag frame={1} /> : (
                                <>
                                    <span className="dp-me-label">{me.countLabel}</span>
                                    <strong className="dp-count">{me.count}</strong>
                                </>
                            )}
                        </div>
                    </section>
                    <Rival rival={view.behind} empty={me.position ? view.noneBehind : ''} />
                </>
            )}
        </div>
    );
}
