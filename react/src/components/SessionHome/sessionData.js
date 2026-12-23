// What the session home page shows, worked out from the API's two views of a session and
// lapdata's race_state. Nothing here ranks: order and totals are the Results endpoint's,
// live positions lapdata's.

const UNDER_WAY = ['ArmedForStart', 'Running', 'Yellow', 'SafetyCar', 'Paused', 'Finished'];

// A session that has just ended stays up, with its final standings, until the next is started.
export const currentSession = (sessions) =>
    sessions.find(s => s.state === 'InProgress')
    ?? sessions.findLast(s => s.state === 'Finished')
    ?? sessions[0];

// One row per driver in any of the session's races: ranked ones first (by points per race,
// or lapdata's order for Fastest Lap), then those with no result yet, by first race and lane.
export function buildRows(schedule, results) {
    const entries = new Map();   // driver_id -> { name, byRace }
    for (const race of schedule.races) {
        for (const d of race.drivers) {
            if (!entries.has(d.driver_id)) entries.set(d.driver_id, { name: d.driver_name, byRace: {} });
            entries.get(d.driver_id).byRace[race.race_id] = d;
        }
    }
    const fastestLap = schedule.session_type === 'FastestLap';
    const ranked = (results.drivers ?? []).filter(d => entries.has(d.driver_id));
    // The API's place by average (#36 notes): null, so last, until the driver has raced.
    if (!fastestLap) ranked.sort((a, b) => (a.avg_position ?? Infinity) - (b.avg_position ?? Infinity));
    const rows = ranked.map(d => ({
        driver_id: d.driver_id,
        driver_name: d.driver_name,
        position: fastestLap || d.avg_position == null ? d.position
            : `${d.avg_position}${d.avg_position_tied ? '=' : ''}`,
        avg: d.avg_points,
        total: fastestLap ? d.total_lap_time : d.total_points,
        raced: d.races_entered,
        byRace: entries.get(d.driver_id).byRace,
    }));
    const seen = new Set(rows.map(r => r.driver_id));
    for (const [driverId, entry] of entries) {
        if (seen.has(driverId)) continue;
        rows.push({
            driver_id: driverId, driver_name: entry.name, byRace: entry.byRace,
            position: null, total: null, raced: 0,
        });
    }
    return rows;
}

// The live race's lanes and positions by driver_id. A race is live once lapdata has it under way and
// until the database has its result.
export function liveEntries(races, raceState) {
    const none = { raceId: null, state: null, drivers: {} };
    if (!raceState || !UNDER_WAY.includes(raceState.state)) return none;
    const race = races.find(r => r.race_id === raceState.race_id);
    if (!race || race.state === 'Finished') return none;

    const drivers = {};
    let lap = null;   // "3/5": the lap the leader is on. Timed races have no lap count.
    if (raceState.session_type === 'FastestLap') {
        for (const d of raceState.session_drivers ?? []) {
            if (!d.in_current_race) continue;
            drivers[d.driver_id] = { lane: d.lane, position: d.race_position };
        }
    } else {
        const completed = Math.max(0, ...(raceState.drivers ?? []).map(d => d.laps_completed));
        if (raceState.target_laps) lap = `${Math.min(completed + 1, raceState.target_laps)}/${raceState.target_laps}`;
        for (const d of raceState.drivers ?? []) {
            drivers[d.driver_id] = {
                lane: d.lane,
                position: d.has_started ? d.position : null,
            };
        }
    }
    return { raceId: race.race_id, state: raceState.state, drivers, lap };
}
