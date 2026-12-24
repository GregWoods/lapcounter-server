import { Link } from 'react-router-dom';
import { posClass, fmtLap } from '../Results/resultsFormat.js';

// Lane colour is how a driver finds their car. No lane number: drivers don't know it, and it
// reads like points. A finished race is a dark box of points with a lane-colour bar under it;
// a race still to come is a lane-colour pill, a large solid one for the next or live race.
function ResultBox({ lane, children }) {
    return (
        <span className={`res-box lane-c${lane}`}>
            <span className="res-num">{children}</span>
            <span className="lane-bar" />
        </span>
    );
}

function Pill({ lane, big, children }) {
    return <span className={`lane-pill lane-c${lane}${big ? ' lane-pill--big' : ''}`}>{children}</span>;
}

// The next race's pill, filled in with the positions once it is live. Empty until a driver
// has one: on the grid, and before their first crossing.
function LiveCell({ entry, running }) {
    if (!entry) return <td className="position-cell session-live" />;
    return (
        <td className="position-cell session-live">
            <Pill lane={entry.lane} big>{running && entry.position ? `P${entry.position}` : null}</Pill>
        </td>
    );
}

function RaceCell({ race, entry, fastestLap, next }) {
    const fl = fastestLap ? ' fl-lap' : '';
    const nextClass = next ? ' session-next' : '';
    if (!entry) return <td className={`position-cell${fl}${nextClass}`} />;
    if (race.state !== 'Finished') {
        return <td className={`position-cell${nextClass}`}><Pill lane={entry.lane} big={next} /></td>;
    }
    if (fastestLap) {
        return (
            <td className={`position-cell ${entry.position ? posClass(entry.position) : 'pos-other'}${fl}`}>
                <ResultBox lane={entry.lane}>{fmtLap(entry.best_lap)}</ResultBox>
            </td>
        );
    }
    return (
        <td className={`position-cell ${posClass(entry.position)}`}>
            <ResultBox lane={entry.lane}>
                {entry.position != null ? entry.points : entry.dns ? 'DNS' : '–'}
            </ResultBox>
        </td>
    );
}

export default function SessionTable({ rows, races, sessionType, live, currentRaceId, scrollRef, base }) {
    const fastestLap = sessionType === 'FastestLap';
    const running = live.state !== null && live.state !== 'ArmedForStart';
    // No race is live: the current one is the next to run, unless it has already started and
    // lapdata has gone quiet.
    const notStarted = races.find(r => r.race_id === currentRaceId)?.state === 'NotStarted';
    const nextRaceId = live.raceId == null && notStarted ? currentRaceId : null;
    return (
        <div className="results-column" ref={scrollRef}>
            <table className={`results-table session-table ${fastestLap ? 'results-table--fastestlap' : 'results-table--points'}`}>
                <thead>
                    <tr>
                        <th className="posn-col">Pos</th>
                        <th className="driver-col">Driver</th>
                        <th className="total-col">{fastestLap ? 'Best Lap' : 'Pts'}</th>
                        {!fastestLap && <th className="avg-col" title="Points per race: the standings order">Avg ▾</th>}
                        <th className="raced-col">Raced</th>
                        {races.map(r => (
                            <th
                                key={r.race_id}
                                className={`race-col${r.race_id === live.raceId ? ' session-live' : ''}${r.state !== 'Finished' ? ' session-upcoming' : ''}${r.race_id === nextRaceId ? ' session-next' : ''}`}
                                data-current-race={r.race_id === currentRaceId ? '' : undefined}
                            >
                                R{r.race_number}
                                {r.race_id === live.raceId && <span className="live-badge">{live.state === 'Paused' ? 'Paused' : live.lap ? `Lap ${live.lap}` : 'Live'}</span>}
                                {r.race_id === nextRaceId && <span className="next-badge">NEXT</span>}
                            </th>
                        ))}
                    </tr>
                </thead>
                <tbody>
                    {rows.map(d => (
                        <tr key={d.driver_id}>
                            <td className="posn-cell">{d.position ?? '–'}</td>
                            <td className="driver-name-cell">
                                {/* The race screen highlights nobody in a Fastest Lap session. */}
                                {fastestLap ? d.driver_name : (
                                    <Link className="driver-link" to={`${base}/currentrace?driver=${d.driver_id}`}>{d.driver_name}</Link>
                                )}
                                {/* Portrait only, where the Pts and Raced columns are hidden. */}
                                {!fastestLap && <span className="driver-sub">{d.total ?? 0} pts · {d.raced} raced</span>}
                            </td>
                            <td className={`total-cell${fastestLap ? ' fl-lap' : ''}`}>
                                {fastestLap ? fmtLap(d.total) : d.total ?? '–'}
                            </td>
                            {!fastestLap && <td className="avg-cell">{d.avg == null ? '–' : d.avg.toFixed(1)}</td>}
                            <td className="raced-cell">{d.raced}</td>
                            {races.map(r => r.race_id === live.raceId
                                ? <LiveCell key={r.race_id} entry={live.drivers[d.driver_id]} running={running} />
                                : <RaceCell key={r.race_id} race={r} entry={d.byRace[r.race_id]} fastestLap={fastestLap} next={r.race_id === nextRaceId} />)}
                        </tr>
                    ))}
                </tbody>
            </table>
        </div>
    );
}
