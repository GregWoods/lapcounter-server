// Picks one driver, and the two around them, out of race_state. Nothing here ranks or
// times anything: positions and gaps are lapdata's.

const STATUS = {
    NotStarted: 'GET READY', ArmedForStart: 'GET READY', Running: 'LIVE', Yellow: 'YELLOW FLAG',
    SafetyCar: 'SAFETY CAR', Paused: 'PAUSED', Finished: 'FINISHED', Abandoned: 'RESTARTING',
};

// behind: the car is behind, so its gap reads "+".
function raceGap(gap, behind) {
    if (gap?.laps) return { gap: `${behind ? '+' : '−'}${gap.laps} lap${gap.laps === 1 ? '' : 's'}` };
    if (gap?.seconds == null) return { gap: '–' };
    return { gap: `${behind ? '+' : '−'}${gap.seconds.toFixed(1)}s`, gapNote: 'same lap' };
}

function raceView(raceState, driverId) {
    const drivers = raceState.drivers ?? [];
    const d = drivers.find(x => x.driver_id === driverId);
    if (!d) return null;
    const finished = raceState.state === 'Finished';
    // A car that hasn't crossed the line has a place in the list, but not in the race.
    const position = (x) => (x.has_started ? x.position : null);
    // While racing, everything comes from where you stood when you last crossed, so it
    // only changes when you do. A finished race shows the result.
    const standing = finished ? null : d.standing;
    const mine = standing?.position ?? position(d);

    const rival = (side, offset) => {
        const snapshot = standing?.[side];
        const r = standing
            ? drivers.find(x => x.driver_id === snapshot?.driver_id)
            : drivers.find(x => x.position === d.position + offset && x.has_started);
        if (!r) return null;
        const own = d.standing?.[side];
        return {
            name: r.driver_name, lane: r.lane, picture: r.car_picture,
            position: standing ? mine + offset : r.position,
            finished: r.finished,
            ...raceGap(own?.driver_id === r.driver_id ? own : null, side === 'behind'),
        };
    };

    return {
        me: {
            name: d.driver_name, lane: d.lane, picture: d.car_picture,
            position: mine,
            finished: d.finished,
            noPosition: finished ? 'DNS' : '–',
            lastLap: d.last_lap, bestLap: d.best_lap,
            raceBest: d.is_race_fastest_lap,
            countLabel: d.finished ? 'Laps done' : 'Laps left',
            count: d.finished ? d.laps_completed : d.laps_remaining,
            penalty: d.penalty_notice ? `Penalty −${d.penalty_notice.amount} lap${d.penalty_notice.amount === 1 ? '' : 's'}` : null,
        },
        ahead: mine ? rival('ahead', -1) : null,
        behind: mine ? rival('behind', 1) : null,
        // Others may still be behind who hadn't crossed the line when you last did.
        noneBehind: mine && (!standing || mine === drivers.length) ? 'Nobody behind' : '–',
    };
}

// Fastest Lap: the neighbours are those in the session's ranking, and the gap is between
// best laps.
function fastestLapView(raceState, driverId) {
    const drivers = raceState.session_drivers ?? [];
    const d = drivers.find(x => x.driver_id === driverId);
    if (!d) return null;

    const rival = (gap, behind) => {
        const r = gap && drivers.find(x => x.driver_id === gap.driver_id);
        if (!r) return null;
        return {
            name: r.driver_name, lane: r.lane, picture: r.car_picture, position: r.position,
            finished: raceState.state === 'Finished' && r.in_current_race,
            gap: `${behind ? '+' : '−'}${gap.seconds.toFixed(3)}s`, gapNote: 'best lap',
        };
    };

    return {
        me: {
            name: d.driver_name, lane: d.lane, picture: d.car_picture,
            position: d.position,
            finished: raceState.state === 'Finished' && d.in_current_race,
            noPosition: '–',
            lastLap: d.current_race_laps?.[0], bestLap: d.session_fastest_lap,
            raceBest: d.position === 1,
            countLabel: 'Laps this race',
            count: d.in_current_race ? d.current_race_laps.length : '–',
        },
        ahead: rival(d.gap_ahead, false),
        behind: rival(d.gap_behind, true),
        noneBehind: 'Nobody behind',
    };
}

// null when the driver isn't in what race_state shows.
export function driverView(raceState, driverId) {
    if (!raceState) return null;
    const view = raceState.session_type === 'FastestLap'
        ? fastestLapView(raceState, driverId)
        : raceView(raceState, driverId);
    return view && { ...view, status: STATUS[raceState.state] ?? '' };
}
