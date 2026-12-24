import json
from collections import defaultdict
from typing import Optional


def calculate_race_points(
    scoring_method: Optional[str],
    scoring_points_json: Optional[str],
    position: Optional[int],
) -> int:
    # Finishing Position races always score by position ('PositionPoints').
    # (The old 'LapPoints' concept has been removed.)
    if scoring_method != 'PositionPoints':
        return 0

    if position is None or not scoring_points_json:
        return 0
    table = json.loads(scoring_points_json)
    idx = position - 1
    return table[idx] if 0 <= idx < len(table) else 0


def session_points_rows(race_ids: list, driver_races: list, driver_names: dict,
                        scoring_method: Optional[str], scoring_points_json: Optional[str]) -> list:
    """A Points session's results table from the stored driver_races.position values.

    lapdata is the one authority on finishing position (#81) and the race_state
    subscriber stores what it published, lap penalties included, so nothing here ranks
    or subtracts anything: it only looks up points. A driver in a race with results but
    no position never started, and is listed under `dns`. A race with no stored results
    at all (its Finished race_state never reached the API) shows no positions.

    Rows are in total-points order. Each also carries its
    place by points per race (add_average_ranking), for the session page."""
    positions = defaultdict(dict)
    dns = defaultdict(list)
    races_with_results = {dr.race_id for dr in driver_races if dr.position is not None}
    for dr in driver_races:
        if dr.position is not None:
            positions[dr.race_id][dr.driver_id] = dr.position
        elif dr.race_id in races_with_results:
            dns[dr.driver_id].append(str(dr.race_id))

    rows = []
    for did, name in driver_names.items():
        pos_map = {str(race_id): positions[race_id].get(did) for race_id in race_ids}
        pts_map = {key: calculate_race_points(scoring_method, scoring_points_json, pos)
                   for key, pos in pos_map.items()}
        rows.append({
            "driver_id": did, "driver_name": name,
            "positions": pos_map, "points": pts_map, "dns": dns[did],
            "total_points": sum(pts_map.values()),
            "races_entered": sum(1 for p in pos_map.values() if p is not None),
        })
    rows.sort(key=lambda d: (-d["total_points"], d["races_entered"]))
    add_average_ranking(rows)
    return rows


def add_average_ranking(rows: list) -> None:
    """Adds avg_points (points per race raced), avg_position and avg_position_tied to each
    row. Mid-session drivers have raced different numbers of races, so totals aren't like
    for like: the higher average ranks higher, then more races raced. Drivers equal on both
    share a position ("2=") and the next one is skipped. A driver yet to race has no
    average and no position."""
    def key(row):
        # Compared unrounded: 20 from 3 and 40 from 6 are equal, 6.67 and 6.7 need not be.
        return (row["total_points"] / row["races_entered"], row["races_entered"])

    raced = [row for row in rows if row["races_entered"]]
    keys = [key(row) for row in raced]
    for row in rows:
        if not row["races_entered"]:
            row.update(avg_points=None, avg_position=None, avg_position_tied=False)
            continue
        own = key(row)
        row.update(avg_points=round(own[0], 3),
                   avg_position=1 + sum(1 for other in keys if other > own),
                   avg_position_tied=keys.count(own) > 1)


def meeting_rankings(session_results: list) -> list:
    """The drivers x sessions table (#36): each driver's place in each session, taken from
    the sessions' own results as the session page shows them, so nothing is ranked here.
    Points sessions use the place by points per race, Fastest Lap lapdata's position. Rows
    are by name; a driver with no place in any session is left out."""
    drivers = {}
    for results in session_results:
        fastest_lap = results["session_type"] == 'FastestLap'
        for row in results["drivers"]:
            position = row["position"] if fastest_lap else row["avg_position"]
            if position is None:
                continue
            driver = drivers.setdefault(row["driver_id"], {
                "driver_id": row["driver_id"], "driver_name": row["driver_name"], "places": {}})
            driver["places"][str(results["session_id"])] = {
                "position": position,
                "tied": False if fastest_lap else row["avg_position_tied"],
            }
    return sorted(drivers.values(), key=lambda d: (d["driver_name"].casefold(), d["driver_id"]))
