import './FastestLapCounter.css';
import './DriverColors.css';
import { useState, useEffect, useRef } from 'react';
import { CAR_MEDIA_URL } from '../../endpoints.js';

// What a lane with no car assigned shows, same as the driver cards.
const GENERIC_CAR = 'GT_AA_Generic.jpg';

const BAR_HEIGHT_REM = 5.0;
const GAP_REM = 0.3;
const GROUP_GAP_REM = 2.2;  // blank space between the racing drivers and the rest
const MOVE_MS = 600;        // must match `transition: top` duration in CSS

// z-index tiers (kept well below the modal overlay so start lights sit on top)
const Z_RISING = 30;   // a driver actively animating upward — paints over everyone
const Z_RACING = 10;   // in the current race — always above greyed-out idle drivers
const Z_IDLE = 1;      // not in the current race

function formatTime(seconds) {
    return seconds != null ? seconds.toFixed(3) : '–';
}

// Pad single-digit-seconds lap times with a figure space (U+2007, one digit
// wide) so badges line up with tabular figures regardless of digit count.
const FIGURE_SPACE = ' ';
function formatLap(t) {
    const s = t.toFixed(3);
    const intLen = s.indexOf('.');
    return intLen < 2 ? FIGURE_SPACE.repeat(2 - intLen) + s : s;
}

function formatCountdown(secs) {
    if (secs == null) return '–';
    const s = Math.max(0, secs);
    const m = Math.floor(s / 60);
    const rem = s % 60;
    const secStr = rem.toFixed(2).padStart(5, '0');
    return `${m}:${secStr}`;
}

// A race is under way (so its drivers lead the list) from the start lights until it
// finishes, a pause included. Between races the whole session shows, in session order.
const RACE_UNDER_WAY = ['ArmedForStart', 'Running', 'Yellow', 'SafetyCar', 'Paused'];

const FastestLapCounter = ({ raceState, pendingRace }) => {
    const [timeRemaining, setTimeRemaining] = useState(null);
    const prevSlotRef = useRef({});      // driver_id -> previous visible slot index
    const elevatedUntilRef = useRef({}); // driver_id -> timestamp the upward animation ends

    // Already ranked, in order, with each driver's position: lapdata's (#112), or before
    // any race_state the API's copy of what lapdata last stored. Nothing is sorted here.
    const sessionDrivers = raceState?.session_drivers ?? pendingRace?.session_drivers ?? [];

    // Name column width: fixed across all bars so every tile is identical
    const longestNameLen = sessionDrivers.reduce((m, d) => Math.max(m, d.driver_name.length), 6);
    const nameColWidth = `${Math.max(10, longestNameLen * 1.7)}rem`;

    // While a race is under way (#126): the drivers in it first, then the rest, each group
    // still in session order, with a gap between. A driver's number stays their session
    // position, never a race one. Otherwise every driver, in session order: lapdata still
    // marks the staged or just-finished race's drivers `in_current_race`, so that flag
    // alone must not reorder anything (the one exception is a new session, below). With no racer known (the pre-race payload omits
    // it) the two layouts are the same.
    const racers = sessionDrivers.filter(d => d.in_current_race);
    // A new session has no lap times to rank by, so its first race's drivers lead too,
    // rather than sitting wherever the tie-break put them.
    const newSession = sessionDrivers.every(d => d.session_fastest_lap == null);
    const groupByRacing = (RACE_UNDER_WAY.includes(raceState?.state) || newSession) && racers.length > 0;
    const idle = groupByRacing ? sessionDrivers.filter(d => !d.in_current_race) : [];
    const visible = groupByRacing ? [...racers, ...idle] : sessionDrivers;

    // Lay out rows top-to-bottom with a running y-cursor, so the gap adds real space.
    let cursor = 0;
    const placed = [];
    visible.forEach((driver, idx) => {
        if (groupByRacing && idx === racers.length && idle.length > 0) cursor += GROUP_GAP_REM;
        placed.push({ driver, top: cursor, slot: idx });
        cursor += BAR_HEIGHT_REM + GAP_REM;
    });
    const containerHeightRem = cursor > 0 ? cursor - GAP_REM : 0;

    // Detect upward moves vs the previous render and time-stamp them. Using a
    // timestamp (not a per-render delta) keeps a driver elevated for the whole
    // slide even if more MQTT messages arrive mid-animation — that stale delta
    // was the cause of rows "popping" behind their neighbours.
    const now = Date.now();
    placed.forEach((entry) => {
        const oldSlot = prevSlotRef.current[entry.driver.driver_id];
        if (oldSlot != null && entry.slot < oldSlot) {
            elevatedUntilRef.current[entry.driver.driver_id] = now + MOVE_MS;
        }
    });
    prevSlotRef.current = Object.fromEntries(placed.map(e => [e.driver.driver_id, e.slot]));

    const zIndexFor = (driver) => {
        const until = elevatedUntilRef.current[driver.driver_id];
        if (until && now < until) return Z_RISING;
        return driver.in_current_race ? Z_RACING : Z_IDLE;
    };

    const fastestSessionLap = raceState?.session_fastest_lap ?? null;
    const fastestRaceLap = raceState?.race_fastest_lap ?? null;
    const isFinished = raceState?.state === 'Finished';

    // A driver's personal best goes in a pill in the colour of the record they hold, as
    // in the sidebar: purple for the session's fastest lap, else green for this race's.
    // Compared at the 3 dp shown, since the race's lap list isn't rounded.
    const sameTime = (a, b) => a != null && b != null && a.toFixed(3) === b.toFixed(3);
    const recordClass = (driver) => {
        if (sameTime(driver.session_fastest_lap, fastestSessionLap)) return 'flc-record flc-record-session';
        const laps = driver.current_race_laps ?? [];
        if (laps.length && sameTime(Math.min(...laps), fastestRaceLap)) return 'flc-record flc-record-race';
        return undefined;
    };

    useEffect(() => {
        const endTime = raceState?.race_end_time;
        if (!endTime || raceState?.state !== 'Running') {
            setTimeRemaining(null);
            return;
        }
        const tick = () => setTimeRemaining(Math.max(0, endTime - Date.now() / 1000));
        tick();
        const id = setInterval(tick, 10);
        return () => clearInterval(id);
    }, [raceState?.race_end_time, raceState?.state]);

    return (
        <div id="flc-layout">
            <div id="flc-main" style={{ '--name-col-width': nameColWidth }}>
                <div id="flc-col-headers">
                    <div className="flc-ch-pos">Session Posn</div>
                    <div className="flc-ch-car" />
                    <div className="flc-ch-name" />
                    <div className="flc-ch-session-best">Session Fastest Lap</div>
                    <div className="flc-ch-laps">Race Lap Times</div>
                </div>
                <div
                    id="flc-driver-list"
                    style={{ height: `${containerHeightRem}rem` }}
                >
                    {placed.map(({ driver, top }) => {
                        const colorClass = driver.in_current_race
                            ? `driver${driver.lane}`
                            : 'flc-inactive';
                        const laps = driver.current_race_laps ?? [];
                        // Newest lap on the left — stable keys so React mounts only the new element
                        const displayLaps = [...laps].reverse();
                        return (
                            <div
                                key={driver.driver_id}
                                className={`flc-driver-bar ${colorClass}`}
                                style={{
                                    top: `${top}rem`,
                                    zIndex: zIndexFor(driver),
                                }}
                            >
                                <div className="flc-pos">
                                    {driver.position ?? '–'}
                                </div>
                                <div className="flc-car">
                                    {driver.in_current_race && (
                                        <img alt="" src={`${CAR_MEDIA_URL}/${driver.car_picture || GENERIC_CAR}`}
                                            onError={(e) => { e.target.onerror = null; e.target.src = `${CAR_MEDIA_URL}/${GENERIC_CAR}`; }} />
                                    )}
                                </div>
                                <div className={`flc-name${driver.in_current_race ? ' emphasized' : ''}`}>
                                    {driver.driver_name}
                                </div>
                                <div className="flc-session-best">
                                    <span className={recordClass(driver)}>
                                        {formatTime(driver.session_fastest_lap)}
                                    </span>
                                </div>
                                <div className="flc-lap-times">
                                    {displayLaps.map((t, i) => (
                                        <span
                                            key={laps.length - 1 - i}
                                            className={`flc-lap${i === 0 ? ' flc-lap-enter' : ''}`}
                                        >
                                            {formatLap(t)}
                                        </span>
                                    ))}
                                </div>
                                {/* Keyed by lap count: remounts on each new lap, replaying the
                                    one-shot glow that signals a fresh line crossing. */}
                                {laps.length > 0 && (
                                    <div key={`glow-${laps.length}`} className="flc-row-glow" />
                                )}
                            </div>
                        );
                    })}
                </div>
            </div>

            <div id="flc-sidebar">
                <div className="flc-stat-card">
                    <div className="flc-stat-label">Fastest<br />Session Lap</div>
                    <div className="flc-stat-value flc-purple">
                        {formatTime(fastestSessionLap)}
                    </div>
                </div>
                <div className="flc-stat-card">
                    <div className="flc-stat-label">Fastest<br />Race Lap</div>
                    <div className="flc-stat-value flc-green">
                        {formatTime(fastestRaceLap)}
                    </div>
                </div>
                <div className="flc-stat-card">
                    <div className="flc-stat-label">
                        {isFinished ? 'Race Finished' : <>Race Time<br />Remaining</>}
                    </div>
                    <div className={`flc-stat-value ${isFinished ? 'flc-finished' : 'flc-countdown'}`}>
                        {isFinished ? '🏁' : formatCountdown(timeRemaining)}
                    </div>
                </div>
            </div>
        </div>
    );
};

export default FastestLapCounter;
