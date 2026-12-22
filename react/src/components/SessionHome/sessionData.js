// What the session home page shows, worked out from the API's two views of a session and
// lapdata's race_state. Nothing here ranks: order and totals are the Results endpoint's,
// live positions lapdata's.

const UNDER_WAY = ['ArmedForStart', 'Running', 'Yellow', 'SafetyCar', 'Paused', 'Finished'];

export const currentSession = (sessions) =>
    sessions.find(s => s.state === 'InProgress')
    ?? sessions.find(s => s.state === 'NotStarted')
    ?? sessions.at(-1);

// One row per driver in any of the session's races: ranked ones first, in Results order,
// then those with no result yet, by their first race and lane.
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
    const rows = ranked.map((d, i) => ({
        driver_id: d.driver_id,
        driver_name: d.driver_name,
        position: fastestLap ? d.position : i + 1,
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

// The live race's numbers by driver_id. A race is live once lapdata has it under way and
// until the database has its result.
export function liveEntries(races, raceState) {
    const none = { raceId: null, state: null, drivers: {} };
    if (!raceState || !UNDER_WAY.includes(raceState.state)) return none;
    const race = races.find(r => r.race_id === raceState.race_id);
    if (!race || race.state === 'Finished') return none;

    const drivers = {};
    if (raceState.session_type === 'FastestLap') {
        for (const d of raceState.session_drivers ?? []) {
            if (!d.in_current_race) continue;
            const laps = d.current_race_laps ?? [];
            drivers[d.driver_id] = {
                lane: d.lane, position: d.race_position,
                bestLap: laps.length ? Math.min(...laps) : null,
            };
        }
    } else {
        for (const d of raceState.drivers ?? []) {
            drivers[d.driver_id] = {
                lane: d.lane,
                position: d.has_started ? d.position : null,
                laps: Math.max(0, d.laps_completed),
            };
        }
    }
    return { raceId: race.race_id, state: raceState.state, drivers };
}
