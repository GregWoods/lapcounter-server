import './RaceControl.css';
import { useState, useEffect, useRef, useCallback } from 'react';
import { Link } from 'react-router-dom';
import { useGuestBase } from '../utils/meetingPaths';
import { House, Flag, Pause, Play, CarFront, RotateCcw } from 'lucide-react';
import MqttSubscriber from '../MqttSubscriber';
import useLapdataAlive from '../hooks/useLapdataAlive.js';
import useLayer1Status from '../hooks/useLayer1Status.js';
import { describeLayer1Error } from '../utils/layer1Errors.js';
import ChequeredFlagIcon from '../ChequeredFlagIcon';
import EditCarsModal from './EditCarsModal';
import NextLineup from './NextLineup';
import { API_URL, MQTT_URL } from '../../endpoints.js';


const STATE_LABELS = {
    NotStarted: 'Staged',
    ArmedForStart: 'Starting…',
    Running: 'Running',
    Yellow: 'Yellow Flag - Dash Window',
    Paused: 'Paused',
    SafetyCar: 'Yellow Flag - Safety Car',
    Finished: 'Finished',
    Abandoned: 'Restarting…',
    Orphaned: 'Not tracked',
    Connecting: 'Connecting…',
};

export default function RaceControl() {
    const base = useGuestBase();
    const [lastRaceState, setRaceState] = useState(null);
    // race_state is retained and heartbeated (#76), so there's no `status` to ask on load.
    // Gone silent, or its Offline will retained: lapdata is down, and its last state
    // (it may well say Running) no longer describes anything.
    const [lapdataAlive, noteLapdataRaceState] = useLapdataAlive();
    const raceState = lapdataAlive ? lastRaceState : null;
    // Same rule as LapCounter: Layer 1's Last Will, or BLE's powerbase link down, counting
    // only the Layer 1 that times laps and the one controlling power (#116).
    const layer1 = useLayer1Status(raceState?.timing_source ?? null);
    const trackOnline = layer1.trackOnline;
    const [infoLoaded, setInfoLoaded] = useState(false);
    const [info, setInfo] = useState({
        meetingName: '', sessionType: null, sessionNumber: null, raceNumber: null,
        racesTotal: null, targetLaps: 20, pendingRaceId: null,
        sessionInProgress: false, nextSessionAvailable: false, activeSessionId: null,
        needsRegen: false, missingDrivers: [], sitOutCandidates: [],
        runningRaceId: null, runningRaceNumber: null,
        noCars: false, lanesWithoutCar: [],
    });
    const clientRef = useRef(null);
    const [editingCars, setEditingCars] = useState(false);
    // Bumped on every lineup change, so the lineup panel re-reads it (Edit Cars, another tab).
    const [lineupVersion, setLineupVersion] = useState(0);
    // Sit-outs staged in the lineup but not yet re-assigned: lapdata still has the old lineup,
    // so nothing may start from it until they are applied or undone.
    const [lineupPending, setLineupPending] = useState(0);

    // Pull session / next-race details the MQTT race_state doesn't carry. Pending and
    // regen-status are read-only (races are pre-populated when a session starts); a 404
    // on pending just means no session is in progress, not that one should be created.
    const loadInfo = useCallback(async () => {
        setLineupVersion(v => v + 1);
        try {
            const [pendingRes, meetingRes, regenRes, runningRes, laneCarsRes, carsRes] = await Promise.all([
                fetch(`${API_URL}/races/pending/`),
                fetch(`${API_URL}/meetings/active`),
                fetch(`${API_URL}/sessions/active/regen-status`),
                fetch(`${API_URL}/races/running/`),
                fetch(`${API_URL}/sessions/active/cars`),
                fetch(`${API_URL}/api/cars`),
            ]);
            const pending = pendingRes.ok ? await pendingRes.json() : null;
            const meeting = meetingRes.ok ? await meetingRes.json() : null;
            const regen = regenRes.ok ? await regenRes.json() : null;
            const running = runningRes.ok ? await runningRes.json() : null;
            // Cars not set up (#147): a lane racing with no car records no car for any of
            // its races, and every screen shows the generic picture.
            const laneCars = laneCarsRes.ok ? (await laneCarsRes.json()).lanes : [];
            const noCars = carsRes.ok && (await carsRes.json()).length === 0;
            const lanesWithoutCar = laneCars.filter(l => l.lane_enabled && l.car_id == null).map(l => l.lane);

            let targetLaps = 20;
            let sessionInProgress = false, nextSessionAvailable = false, activeSessionId = null;
            let sessionNumber = pending?.session_number ?? null;
            if (meeting?.id) {
                const sRes = await fetch(`${API_URL}/sessions?meeting_id=${meeting.id}`);
                if (sRes.ok) {
                    const sessions = await sRes.json();
                    const inProgress = sessions.find(s => s.state === 'InProgress');
                    const upcoming = sessions.find(s => s.state === 'NotStarted');
                    sessionInProgress = !!inProgress;
                    nextSessionAvailable = !!upcoming;
                    activeSessionId = inProgress?.id ?? null;
                    const active = inProgress ?? upcoming;
                    if (active?.end_condition === 'Laps' && active.end_condition_info) {
                        targetLaps = active.end_condition_info;
                    }
                    // /races/pending/ 404s once a session's last race finishes, so `pending`
                    // (and its session_number) is null right when a completed session's name
                    // still needs to show — fall back to the last session that actually ran
                    // (ordinal = its index, sessions come back ordered by id, same as
                    // next_race.py's session_number calculation) rather than showing "—".
                    if (sessionNumber == null) {
                        const lastRun = [...sessions].reverse().find(s => s.state !== 'NotStarted');
                        if (lastRun) sessionNumber = sessions.indexOf(lastRun) + 1;
                    }
                    // Nothing has run yet: name the session the Start Session button will begin.
                    if (sessionNumber == null && upcoming) sessionNumber = sessions.indexOf(upcoming) + 1;
                }
            }
            setInfo({
                meetingName: meeting?.name ?? '',
                sessionType: pending?.session_type ?? null,
                sessionNumber,
                raceNumber: pending?.race_number ?? null,
                racesTotal: pending?.session_races_total ?? null,
                targetLaps,
                pendingRaceId: pending?.race_id ?? null,
                sessionInProgress, nextSessionAvailable, activeSessionId,
                needsRegen: regen?.needs_regeneration ?? false,
                missingDrivers: regen?.missing_driver_names ?? [],
                sitOutCandidates: regen?.sit_out_candidates ?? [],
                runningRaceId: running?.race_id ?? null,
                runningRaceNumber: running?.race_number ?? null,
                noCars, lanesWithoutCar,
            });
        } catch {
            /* leave previous info in place */
        } finally {
            setInfoLoaded(true);
        }
    }, []);

    useEffect(() => { loadInfo(); }, [loadInfo]);

    const publish = (command, extra = {}) => {
        clientRef.current?.publish('race_control', JSON.stringify({ command, ...extra }));
    };

    // Session / next-race details only move when the race changes or transitions — not
    // on every lap crossing or yellow countdown tick — so refetch (4 requests) only then.
    const lastRaceKeyRef = useRef(null);
    const onRaceState = (rs) => {
        noteLapdataRaceState(rs);
        if (rs.state === 'Offline') return;
        setRaceState(rs);
        const raceKey = `${rs.race_id}:${rs.state}`;
        if (raceKey !== lastRaceKeyRef.current) {
            lastRaceKeyRef.current = raceKey;
            loadInfo();
        }
    };

    // A live race_state can legitimately lag one prepare/arm cycle behind `info` — e.g.
    // it still names the just-finished race while /races/pending/ already answers with
    // the next one — and that's fine, because `race_number` falls back through the live
    // value first below. But race numbers reset per session, so a race_state naming a
    // number higher than the current session's own total can only be a leftover from a
    // DIFFERENT, older session — "Next Session" (POST /sessions/start-next) starts a new
    // one through the API alone, with no MQTT message telling lapdata, so its last
    // broadcast can sit there naming a race from the session that just ended. Mixing
    // that stale race_number with the new session's fresh racesTotal produced the
    // impossible "Race 5 of 4" — a race number can never exceed its own session's total,
    // which is exactly the tell. Discard the whole stale message rather than one field,
    // the same way `info.pendingRaceId` is treated as "no live message yet".
    // ⚠️ That only catches a number past the total. A staged (NotStarted) race must also be
    // the queue head: if race_state names any other one, it was deleted under lapdata —
    // its session was ended, so "Race 5 of 5" of a session whose race 5 is gone (#106) —
    // or the queue was just rebuilt and lapdata hasn't re-staged yet. Either way the API
    // knows better, and Start Race must not send that race's id.
    const stagedRaceGone = raceState?.state === 'NotStarted' && raceState.race_id != null
        && infoLoaded && raceState.race_id !== info.pendingRaceId;
    const raceStateStale = raceState && (stagedRaceGone
        || (info.racesTotal != null && raceState.race_number > info.racesTotal));
    // lapdata also publishes an empty NotStarted state (race_id null) whenever no race is
    // loaded — before a session is started, or between sessions. That is "nothing staged",
    // not a race to start, so treat it like no message and let `info` decide what to offer.
    const noRaceLoaded = raceState && !raceState.race_id && raceState.state === 'NotStarted';
    const liveRaceState = raceStateStale || noRaceLoaded ? null : raceState;

    // The DB says a race is Running but lapdata isn't running it — it restarted mid-race
    // (lapdata recovers a Running race itself now, so this is the fallback for when it
    // can't, or hasn't yet). Every button below hangs off lapdata's state, so none would
    // show. End Race sends `end` naming the race: lapdata loads it and publishes it
    // Finished, and the API persists that from race_state, session auto-end included (#79).
    // A Finished race_state for that same race is not this: the API simply hasn't
    // persisted it yet.
    // ⚠️ Judged on the raw message, not liveRaceState: that one is nulled for a stale or
    // empty message too, and neither means lapdata has lost anything.
    // Until the retained race_state arrives, "no race_state" means "not heard yet", not
    // "lapdata has nothing" — so a stuck-race check can't be made. Once lapdata is known to
    // be down, stop waiting so the End Race fallback for a stuck race still shows.
    const lapdataHeard = raceState != null || !lapdataAlive;
    const orphanedRaceId = info.runningRaceId != null && lapdataHeard && raceState?.race_id !== info.runningRaceId
        ? info.runningRaceId : null;
    // lapdata has a race of its own under way. Its controls must stay — a stuck race is
    // a DB record to clean up, not a reason to lose the yellow flag mid-race — and
    // nothing may stage the next race over it. Nor is there anything to offer: the API
    // finishes a stuck race by itself once it sees a different one under way (#79).
    // Abandoned too (#124): the API queues its replacement, which lapdata stages itself;
    // staging or regenerating the queue meanwhile would replace it.
    const lapdataRaceUnderWay = ['ArmedForStart', 'Running', 'Yellow', 'SafetyCar', 'Paused', 'Abandoned'].includes(raceState?.state);
    const restarting = raceState?.state === 'Abandoned';

    // Live values win; fall back to the API snapshot before the first MQTT message. An
    // orphaned race takes over when lapdata is idle: offering Start Race or Next Race while
    // the DB still has another race Running would stack a second one on top. With a race
    // Running in the DB and no word from lapdata yet, show nothing rather than guess.
    const state = orphanedRaceId != null && !lapdataRaceUnderWay
        ? 'Orphaned'
        : liveRaceState?.state ?? (
            info.runningRaceId != null && !lapdataHeard ? 'Connecting'
                : info.pendingRaceId ? 'NotStarted' : null);
    // ⚠️ `||`, not `??`. lapdata now publishes `race_number: null` when no race is loaded, so
    // `??` would be correct against current lapdata — but an older lapdata image publishes 0
    // (it used to default to 0), and `??` passes a 0 straight through. 0 is falsy, so the title
    // rendered "No race" even though the API had already supplied the number. Race numbers are
    // 1-based, so treating 0 as "no race" can never discard a real one, and this keeps the page
    // right against a Pi whose lapdata hasn't been redeployed yet.
    const raceNumber = state === 'Orphaned'
        ? info.runningRaceNumber
        : liveRaceState?.race_number || info.raceNumber;
    const raceId = liveRaceState?.race_id ?? info.pendingRaceId;

    const live = state === 'Running' || state === 'ArmedForStart';

    // Seconds until a yellow flag's Dash Window ends. lapdata ticks this down and
    // publishes it (like the start lights), so no viewer depends on its own clock.
    const yellowSecondsLeft = raceState?.yellow_seconds_left ?? null;
    // No yellow flag in a Fastest Lap race (#73): a marshal reslots a deslotted car
    // without stopping drivers on hot laps. lapdata refuses it there too. Only a race
    // that is racing can be flagged, not one still under the start lights.
    const sessionType = liveRaceState?.session_type ?? info.sessionType;
    const canYellowFlag = state === 'Running' && sessionType !== 'FastestLap';
    // Yellow Flag - Safety Car slows every car instead of stopping them, so it needs a
    // Layer 1 that can limit power: on GPIO the others would race on at full speed while
    // the "off" driver reslots. Also offered during a Dash Window, to switch to it.
    const hasPowerControl = layer1.capabilities.includes('power_control');
    const canSafetyCar = ['Running', 'Yellow'].includes(state) && sessionType !== 'FastestLap'
        && hasPowerControl;
    const safetyCarButton = canSafetyCar && (
        <button className="rc-btn rc-btn--yellow" onClick={() => publish('safety_car')}>
            <CarFront size={32} /> Yellow Flag - Safety Car
        </button>
    );
    const stateLabel = STATE_LABELS[state];

    const apiPost = async (path) => {
        try { await fetch(`${API_URL}${path}`, { method: 'POST' }); } catch { /* ignore */ }
    };

    const nextRace = () => { publish('prepare', { race_id: info.pendingRaceId }); setTimeout(loadInfo, 300); };
    const startRace = () => publish('arm', { race_id: raceId, target_laps: info.targetLaps });
    const yellowFlag = () => publish('yellow');
    const resumeRace = () => publish('resume');
    // Restart Race (#124), behind a confirmation: lapdata abandons the race (or, during the
    // start lights, just cancels the start) and the same lineup is staged again.
    const [confirmingRestart, setConfirmingRestart] = useState(false);
    const canRestart = ['ArmedForStart', 'Running', 'Yellow', 'SafetyCar', 'Paused'].includes(state);
    const restartRace = () => { publish('restart', { race_id: raceId }); setConfirmingRestart(false); };
    // End Race, behind a confirmation: the buttons move when the state changes (a Dash Window
    // expiring puts End Race where another button was), and a Finished race can't be resumed.
    // Holds the race being asked about, so the question goes away if that race ends by itself
    // and can never end the next one. `source` is for lapdata's log.
    const [confirmingEndId, setConfirmingEndId] = useState(null);
    const confirmingEnd = canRestart && confirmingEndId != null && confirmingEndId === raceId;
    // Forget the question once it stops applying, or it would pop back up by itself if the
    // same race became under way again (an aborted start re-armed, a recovered race).
    useEffect(() => { if (!confirmingEnd) setConfirmingEndId(null); }, [confirmingEnd]);
    const endRace = () => { publish('end', { source: 'racecontrol' }); setConfirmingEndId(null); };
    const restartButton = canRestart && (
        <button className="rc-btn rc-btn--ghost" onClick={() => setConfirmingRestart(true)}>
            <RotateCcw size={24} /> Restart Race
        </button>
    );

    // Close a race lapdata has lost, through lapdata like any other End: it comes back as a
    // Finished race_state for that race, which refreshes this page, and Next Race stages
    // whatever is next as usual.
    const endOrphanedRace = () => publish('end', { race_id: orphanedRaceId, source: 'racecontrol' });

    // Stable, since EditCarsModal re-binds its Escape handler whenever it changes.
    const closeEditCars = useCallback(() => setEditingCars(false), []);

    // "Next Session": begin the next NotStarted session and pre-populate its queue.
    const nextSession = async () => { await apiPost('/sessions/start-next'); await loadInfo(); };

    // A session with every race run can still be InProgress (e.g. races_per_driver unset,
    // or the target was met some other way), so the operator ends it from here too, same
    // endpoint and admin_update ping as the Admin Sessions page.
    const endSession = async () => {
        if (!info.activeSessionId) return;
        await apiPost(`/sessions/${info.activeSessionId}/finish`);
        clientRef.current?.publish('admin_update', JSON.stringify({
            reason: 'session_finished', session_id: info.activeSessionId,
        }));
        // The queue is deleted with the session: lapdata unstages a race it had staged.
        publish('reload_lineup');
        await loadInfo();
    };

    // Regenerate the upcoming queue after the roster changed. If a race is staged but
    // not yet running, re-stage the new head so the display reflects the new lineup.
    const regenerate = async () => {
        if (!info.activeSessionId) return;
        await apiPost(`/sessions/${info.activeSessionId}/regenerate-races`);
        await loadInfo();
        if (!lapdataRaceUnderWay) publish('prepare', {});
    };

    // Disqualify a driver who has sat out too many races: drops them from the rest of the
    // session and rebuilds the upcoming queue so remaining races refill without them.
    const disqualify = async (driverId) => {
        if (!info.activeSessionId) return;
        await apiPost(`/sessions/${info.activeSessionId}/drivers/${driverId}/disqualify`);
        await loadInfo();
        if (!lapdataRaceUnderWay) publish('prepare', {});
    };

    return (
        <div className="rc-page">
            <MqttSubscriber
                mqttHost={MQTT_URL}
                onRaceStateMessage={onRaceState}
                onAdminUpdateMessage={loadInfo}
                onLayer1StatusMessage={layer1.onLayer1Status}
                clientRef={clientRef}
            />

            <header className="rc-header">
                <Link to={base || '/'} className="rc-home"><House size={22} /></Link>
                <h1>Race Control</h1>
            </header>

            <section className="rc-info">
                <div className="rc-meeting">{info.meetingName || '—'}</div>
                <div className="rc-session">
                    {info.sessionNumber != null ? `Session ${info.sessionNumber}` : '—'}
                </div>
                <div className="rc-racenum">
                    {/* "of N" hangs off the race number rather than standing alone, or a missing
                        number leaves the nonsense "No race of 7" — same rule as LapCounter's Header. */}
                    {raceNumber
                        ? `Race ${raceNumber}${info.racesTotal ? ` of ${info.racesTotal}` : ''}`
                        : 'No race'}
                </div>
                <div className={`rc-state rc-state--${(state ?? 'unknown').toLowerCase()}`}>
                    {/* No state with info loaded means nothing is staged, not that we're offline. */}
                    {stateLabel ?? (infoLoaded ? 'Not started' : 'Connecting…')}
                </div>
            </section>

            {!lapdataAlive && (
                <div className="rc-regen-banner">
                    <span>The lap counter (lapdata) has stopped responding — race commands won&apos;t be acted on.</span>
                </div>
            )}

            {lapdataAlive && !trackOnline && (
                <div className="rc-regen-banner">
                    <span>
                        Track offline — laps aren&apos;t being counted. The race pauses when the track is back; resume it from here.
                        {layer1.errors.map(code => <span key={code}> {describeLayer1Error(code)}</span>)}
                    </span>
                </div>
            )}

            {/* Not mid-race: a race's cars are fixed once it's under way, so it can only be
                fixed before the next one. */}
            {(info.sessionInProgress || info.nextSessionAvailable) && !lapdataRaceUnderWay
                && (info.noCars ? (
                <div className="rc-regen-banner">
                    <span>No cars set up — races won&apos;t record which car anyone drove. Add your cars first.</span>
                    <Link to="/cars" className="rc-btn rc-btn--regen rc-btn--link">Cars</Link>
                </div>
            ) : info.lanesWithoutCar.length > 0 && (
                <div className="rc-regen-banner">
                    <span>
                        Lane{info.lanesWithoutCar.length === 1 ? '' : 's'} {info.lanesWithoutCar.join(', ')}
                        {' '}{info.lanesWithoutCar.length === 1 ? 'has' : 'have'} no car.
                    </span>
                    <button className="rc-btn rc-btn--regen" onClick={() => setEditingCars(true)}>Edit Cars</button>
                </div>
            ))}

            {info.needsRegen && !restarting && (
                <div className="rc-regen-banner">
                    <span>
                        New driver added{info.missingDrivers.length ? ` (${info.missingDrivers.join(', ')})` : ''},
                        {' '}regenerate upcoming races?
                    </span>
                    <button className="rc-btn rc-btn--regen" onClick={regenerate}>Regenerate</button>
                </div>
            )}

            {!restarting && info.sitOutCandidates.map((c) => (
                <div key={c.driver_id} className="rc-regen-banner rc-sitout-banner">
                    <span>
                        {c.driver_name} has sat out {c.sit_outs} race{c.sit_outs === 1 ? '' : 's'} —
                        {' '}disqualify from the rest of the session?
                    </span>
                    <button className="rc-btn rc-btn--regen" onClick={() => disqualify(c.driver_id)}>
                        Disqualify
                    </button>
                </div>
            ))}


            <section className="rc-actions">
                {/* Any time there's a session to race: a change only reaches queued races. */}
                {(info.sessionInProgress || info.nextSessionAvailable) && (
                    <button className="rc-btn rc-btn--ghost rc-btn--editcars" onClick={() => setEditingCars(true)}>
                        Edit Cars
                    </button>
                )}

                {state === 'Connecting' && <p className="rc-connecting">Connecting…</p>}

                {live && (
                    <>
                        {canYellowFlag && (
                            <button className="rc-btn rc-btn--yellow" onClick={yellowFlag}>
                                <Pause size={32} /> Yellow Flag - Dash Window
                            </button>
                        )}
                        {safetyCarButton}
                        <button className="rc-btn rc-btn--end" onClick={() => setConfirmingEndId(raceId)}>
                            <ChequeredFlagIcon /> End Race
                        </button>
                        {restartButton}
                    </>
                )}

                {state === 'Yellow' && (
                    <>
                        <div className="rc-yellow-countdown">
                            Dash Window ends in {yellowSecondsLeft}s
                        </div>
                        <button className="rc-btn rc-btn--start" onClick={resumeRace}>
                            <Play size={32} /> Resume Now
                        </button>
                        {safetyCarButton}
                        <button className="rc-btn rc-btn--end" onClick={() => setConfirmingEndId(raceId)}>
                            <ChequeredFlagIcon /> End Race
                        </button>
                        {restartButton}
                    </>
                )}

                {(state === 'Paused' || state === 'SafetyCar') && (
                    <>
                        <button className="rc-btn rc-btn--start" onClick={resumeRace}>
                            <Play size={32} /> Resume Race
                        </button>
                        <button className="rc-btn rc-btn--end" onClick={() => setConfirmingEndId(raceId)}>
                            <ChequeredFlagIcon /> End Race
                        </button>
                        {restartButton}
                    </>
                )}

                {state === 'Abandoned' && (
                    <p className="rc-session-complete">
                        Race {raceNumber} was stopped. Getting it ready to run again with the same
                        drivers…
                    </p>
                )}

                {state === 'Orphaned' && (
                    <>
                        <p className="rc-session-complete">
                            Race {info.runningRaceNumber} is still marked Running, but the lap counter
                            has lost track of it (it was restarted mid-race).
                        </p>
                        <button className="rc-btn rc-btn--end" onClick={endOrphanedRace}>
                            <ChequeredFlagIcon /> End Race
                        </button>
                    </>
                )}

                {state === 'NotStarted' && (
                    <>
                        <button className="rc-btn rc-btn--start" disabled={lineupPending > 0} onClick={startRace}>
                            <Play size={32} /> Start Race
                        </button>
                        <button className="rc-btn rc-btn--ghost" disabled={lineupPending > 0} onClick={nextRace}>
                            Reload Lineup
                        </button>
                    </>
                )}

                {/* Idle (Finished / not connected): advance the race queue, start the
                    next session, or report completion. */}
                {!live && !['Yellow', 'SafetyCar', 'Paused', 'NotStarted', 'Orphaned', 'Connecting', 'Abandoned'].includes(state) && (
                    info.pendingRaceId ? (
                        <button className="rc-btn rc-btn--next" disabled={lineupPending > 0} onClick={nextRace}>
                            <Flag size={32} /> Next Race
                        </button>
                    ) : info.nextSessionAvailable ? (
                        <button className="rc-btn rc-btn--next" onClick={nextSession}>
                            <Flag size={32} /> Start Session
                        </button>
                    ) : info.sessionInProgress ? (
                        <>
                            <p className="rc-session-complete">
                                Session complete — every driver has run all their races.
                            </p>
                            <button className="rc-btn rc-btn--next" onClick={endSession}>
                                <Flag size={32} /> End Session
                            </button>
                        </>
                    ) : infoLoaded ? (
                        <p className="rc-session-complete">Meeting complete — no more sessions.</p>
                    ) : (
                        <p className="rc-connecting">Connecting…</p>
                    )
                )}
            </section>

            {/* Between races: the next lineup, edited here (#143). Not while lapdata has a race
                under way, nor once an orphaned one needs closing. */}
            {info.pendingRaceId && !lapdataRaceUnderWay && !['Orphaned', 'Connecting'].includes(state) && (
                <NextLineup
                    refreshKey={`${info.pendingRaceId}:${state}:${lineupVersion}`}
                    onChanged={() => { publish('reload_lineup'); loadInfo(); }}
                    onPendingChange={setLineupPending}
                />
            )}

            {/* The staged race's cars changed under lapdata: it re-stages it (only while
                that race is NotStarted and still the queue head). */}
            {confirmingRestart && (
                <div className="rc-modal">
                    <div className="rc-confirm">
                        <h2>Restart race {raceNumber}?</h2>
                        <p>
                            {state === 'ArmedForStart'
                                ? 'The start is cancelled. Start the race again when the cars are ready.'
                                : 'The cars stop, and this race is thrown away: its laps and results won’t count. The same drivers then race it again from the start.'}
                        </p>
                        <div className="rc-confirm-actions">
                            <button className="rc-btn rc-btn--end" onClick={restartRace}>
                                <RotateCcw size={28} /> Restart Race
                            </button>
                            <button className="rc-btn rc-btn--ghost" onClick={() => setConfirmingRestart(false)}>
                                Cancel
                            </button>
                        </div>
                    </div>
                </div>
            )}

            {confirmingEnd && (
                <div className="rc-modal">
                    <div className="rc-confirm">
                        <h2>End race {raceNumber}?</h2>
                        <p>
                            {state === 'ArmedForStart'
                                ? 'The race hasn’t started: ending it now records every driver as a non-starter, and it can’t be run again. To start again instead, use Restart Race.'
                                : 'The race finishes now, as it stands. It can’t be resumed.'}
                        </p>
                        <div className="rc-confirm-actions">
                            <button className="rc-btn rc-btn--end" onClick={endRace}>
                                <ChequeredFlagIcon /> End Race
                            </button>
                            <button className="rc-btn rc-btn--ghost" onClick={() => setConfirmingEndId(null)}>
                                Cancel
                            </button>
                        </div>
                    </div>
                </div>
            )}

            {editingCars && (
                <EditCarsModal onClose={closeEditCars} onChanged={() => { publish('reload_lineup'); loadInfo(); }} />
            )}
        </div>
    );
}
