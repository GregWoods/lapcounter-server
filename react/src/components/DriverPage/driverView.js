// Picks one driver, and the two around them, out of race_state. Nothing here ranks or
// times anything: positions and race gaps are lapdata's.

const STATUS = {
    NotStarted: 'GET READY', ArmedForStart: 'GET READY', Running: 'LIVE', Yellow: 'YELLOW FLAG',
    SafetyCar: 'SAFETY CAR', Paused: 'PAUSED', Finished: 'FINISHED', Abandoned: 'RESTARTING',
};

// behind: the car is behind, so its gap reads "+".
function raceGap(gap, behind) {
    if (!gap) return { gap: '–' };
    if (gap.laps) return { gap: `${gap.laps} lap${gap.laps === 1 ? '' : 's'}`, gapNote: behind ? 'behind' : 'ahead' };
    return { gap: `${behind ? '+' : '−'}${gap.seconds.toFixed(1)}s`, gapNote: 'same lap' };
}

function raceView(raceState, driverId) {
    const drivers = raceState.drivers ?? [];
    const d = drivers.find(x => x.driver_id === driverId);
    if (!d) return null;
    // A staged race has positions already, but they mean nothing before the start.
    const started = !['NotStarted', 'ArmedForStart'].includes(raceState.state);

    const rival = (position, gap, behind) => {
        const r = drivers.find(x => x.position === position);
        if (!r) return null;
        // A gap is from your last crossing. If the order has changed since, it may be
        // about somebody else, so say nothing until you cross again.
        const theirs = gap?.driver_id === r.driver_id ? gap : null;
        return {
            name: r.driver_name, lane: r.lane, picture: r.car_picture, position: r.position,
            ...raceGap(theirs, behind),
        };
    };

    return {
        me: {
            name: d.driver_name, lane: d.lane, picture: d.car_picture,
            position: started ? d.position : null,
            lastLap: d.last_lap, bestLap: d.best_lap,
            countLabel: d.finished ? 'Laps done' : 'Laps left',
            count: d.finished ? d.laps_completed : d.laps_remaining,
            penalty: d.penalty_notice ? `Penalty −${d.penalty_notice.amount} lap${d.penalty_notice.amount === 1 ? '' : 's'}` : null,
        },
        ahead: started ? rival(d.position - 1, d.gap_ahead, false) : null,
        behind: started ? rival(d.position + 1, d.gap_behind, true) : null,
    };
}

// Fastest Lap: the neighbours are those in the session's ranking, and the gap is between
// best laps.
function fastestLapView(raceState, driverId) {
    const drivers = raceState.session_drivers ?? [];
    const d = drivers.find(x => x.driver_id === driverId);
    if (!d) return null;

    const rival = (position, behind) => {
        const r = position == null ? null : drivers.find(x => x.position === position);
        if (!r) return null;
        const seconds = Math.abs(r.session_fastest_lap - d.session_fastest_lap);
        return {
            name: r.driver_name, lane: r.lane, picture: r.car_picture, position: r.position,
            gap: `${behind ? '+' : '−'}${seconds.toFixed(3)}s`, gapNote: 'best lap',
        };
    };

    return {
        me: {
            name: d.driver_name, lane: d.lane ?? 6, picture: d.car_picture,
            position: d.position,
            lastLap: d.current_race_laps?.[0], bestLap: d.session_fastest_lap,
            countLabel: 'Laps this race',
            count: d.in_current_race ? d.current_race_laps.length : '–',
        },
        ahead: rival(d.position == null ? null : d.position - 1, false),
        behind: rival(d.position == null ? null : d.position + 1, true),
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
