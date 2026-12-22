import { posClass, fmtLap } from '../Results/resultsFormat.js';

// Lane colour is how a driver finds their car, so upcoming races show it. No lane number:
// drivers don't know it, and it reads like the points in the finished races' cells.
function LaneChip({ lane }) {
    return (
        <span className={`driver${lane} lane-chip-wrap`}>
            <span className="emphasized lane-chip" />
        </span>
    );
}

function LiveCell({ entry, running, fastestLap }) {
    if (!entry) return <td className="position-cell session-live" />;
    // On the grid there is nothing to report yet but which car is theirs.
    if (!running) return <td className="position-cell session-live"><LaneChip lane={entry.lane} /></td>;
    return (
        <td className="position-cell session-live">
            <LaneChip lane={entry.lane} />
            <span className={`live-position ${posClass(entry.position)}`}>
                {entry.position ? `P${entry.position}` : '–'}
            </span>
            <span className="live-detail">
                {fastestLap ? fmtLap(entry.bestLap) : `${entry.laps} lap${entry.laps === 1 ? '' : 's'}`}
            </span>
        </td>
    );
}

function RaceCell({ race, entry, fastestLap }) {
    const fl = fastestLap ? ' fl-lap' : '';
    if (!entry) return <td className={`position-cell${fl}`} />;
    if (race.state !== 'Finished') {
        return <td className="position-cell session-upcoming"><LaneChip lane={entry.lane} /></td>;
    }
    if (fastestLap) {
        return (
            <td className={`position-cell ${entry.position ? posClass(entry.position) : 'pos-other'}${fl}`}>
                {fmtLap(entry.best_lap)}
            </td>
        );
    }
    return (
        <td className={`position-cell ${posClass(entry.position)}`}>
            {entry.position != null ? entry.points : entry.dns ? 'DNS' : '–'}
        </td>
    );
}

export default function SessionTable({ rows, races, sessionType, live, currentRaceId, scrollRef }) {
    const fastestLap = sessionType === 'FastestLap';
    const running = live.state !== null && live.state !== 'ArmedForStart';
    return (
        <div className="results-column" ref={scrollRef}>
            <table className={`results-table session-table ${fastestLap ? 'results-table--fastestlap' : 'results-table--points'}`}>
                <thead>
                    <tr>
                        <th className="posn-col">Pos</th>
                        <th className="driver-col">Driver</th>
                        <th className="total-col">{fastestLap ? 'Best Lap' : 'Pts'}</th>
                        <th className="raced-col">Raced</th>
                        {races.map(r => (
                            <th
                                key={r.race_id}
                                className={`race-col${r.race_id === live.raceId ? ' session-live' : ''}${r.state !== 'Finished' ? ' session-upcoming' : ''}`}
                                data-current-race={r.race_id === currentRaceId ? '' : undefined}
                            >
                                R{r.race_number}
                                {r.race_id === live.raceId && <span className="live-badge">{live.state === 'Paused' ? 'Paused' : 'Live'}</span>}
                            </th>
                        ))}
                    </tr>
                </thead>
                <tbody>
                    {rows.map(d => (
                        <tr key={d.driver_id}>
                            <td className="posn-cell">{d.position ?? '–'}</td>
                            <td className="driver-name-cell">{d.driver_name}</td>
                            <td className={`total-cell${fastestLap ? ' fl-lap' : ''}`}>
                                {fastestLap ? fmtLap(d.total) : d.total ?? '–'}
                            </td>
                            <td className="raced-cell">{d.raced}</td>
                            {races.map(r => r.race_id === live.raceId
                                ? <LiveCell key={r.race_id} entry={live.drivers[d.driver_id]} running={running} fastestLap={fastestLap} />
                                : <RaceCell key={r.race_id} race={r} entry={d.byRace[r.race_id]} fastestLap={fastestLap} />)}
                        </tr>
                    ))}
                </tbody>
            </table>
        </div>
    );
}
