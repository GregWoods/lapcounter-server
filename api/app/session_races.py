"""The shape of GET /sessions/{id}/races (#159): every race of a session with its lineup
and, once Finished, its result. DB-free, so it is testable; main.py does the queries.

Nothing here ranks: positions are lapdata's, as stored from the Finished race_state (#81),
and points are only looked up, as on the Results page."""

from collections import defaultdict

from points import calculate_race_points


def build_session_races(race_session, races, driver_races, names: dict, lane_colors: dict,
                        car_pictures: dict, lap_stats: dict, penalties) -> dict:
    """races: the session's Race rows. driver_races: their DriverRace rows. names:
    driver_id -> meeting display name. lap_stats:
    driver_race_id -> (counted laps, best lap), absent for none. penalties: their RacePenalty rows.

    An Abandoned race (#124) was replaced by another with the same number, so it is left
    out. A result (position, points, laps, best_lap, dns) is given for Finished races
    only: a Running race's numbers come from race_state over MQTT. DNS is for Points
    sessions only: in Fastest Lap an unranked driver may well have started, without
    setting a lap."""

    penalty_laps = defaultdict(int)
    for penalty in penalties:
        if penalty.penalty_type == 'lap':
            penalty_laps[(penalty.race_id, penalty.driver_id)] += int(penalty.amount)

    lineups = defaultdict(list)
    for dr in driver_races:
        lineups[dr.race_id].append(dr)

    scored = race_session.session_type != 'FastestLap'
    shown = sorted((r for r in races if r.state != 'Abandoned'),
                   key=lambda r: (r.race_number is None, r.race_number or 0, r.id))

    races_out = []
    for race in shown:
        finished = race.state == 'Finished'
        lineup = sorted(lineups[race.id], key=lambda dr: dr.lane)
        # A race with no stored positions at all never had its result recorded, which is
        # not the same as nobody starting.
        has_results = finished and any(dr.position is not None for dr in lineup)

        drivers = []
        for dr in lineup:
            lap_count, best_lap = lap_stats.get(dr.id, (0, None))
            position = dr.position if finished else None
            drivers.append({
                "driver_id": dr.driver_id,
                "driver_name": names.get(dr.driver_id, ""),
                "lane": dr.lane,
                "lane_color": lane_colors.get(dr.lane),
                "car_picture": car_pictures.get(dr.car_id),
                "position": position,
                "points": calculate_race_points(race_session.scoring_method, race_session.scoring_points,
                                                position) if has_results and scored else None,
                # Net of lap penalties, as race_state counts them, so it can be negative.
                "laps": lap_count - penalty_laps[(race.id, dr.driver_id)] if finished else None,
                "best_lap": round(float(best_lap), 3) if finished and best_lap is not None else None,
                "dns": scored and has_results and dr.position is None,
            })

        races_out.append({
            "race_id": race.id,
            "race_number": race.race_number,
            "state": race.state,
            "started_at": race.started_at.isoformat() if race.started_at else None,
            "drivers": drivers,
        })

    return {
        "session_id": race_session.id,
        "meeting_id": race_session.meeting_id,
        "session_type": race_session.session_type,
        "session_state": race_session.state,
        "scoring_method": race_session.scoring_method,
        "races": races_out,
    }
