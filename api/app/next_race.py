import logging
import math
import traceback
import random
from collections import Counter
from datetime import date as date_type
from typing import List
from fastapi import HTTPException
from sqlmodel import select
from model import *
from itertools import permutations
from responsemodel import (
    NextRaceSetup, DriverWithLane, RaceSessionWithState, SessionDriverFastestLap, DRIVER_ATTRS,
)
from pprint import pprint


logger = logging.getLogger('uvicorn.error')
logger.setLevel(logging.DEBUG)


def get_drivers_for_next_race_sql(dbsession, race_session_id: int):
    try:
        from sqlalchemy import text
        query = text("""
            SELECT
                d.id,
                md.driver_name,
                d.sit_out_next_race,
                COALESCE(sd.disqualified, FALSE) as disqualified,
                COUNT(r.id) as completed_races,
                COUNT(CASE WHEN mr.id IS NOT NULL AND dr.lane = 1 THEN 1 END) as lane1_count,
                COUNT(CASE WHEN mr.id IS NOT NULL AND dr.lane = 2 THEN 1 END) as lane2_count,
                COUNT(CASE WHEN mr.id IS NOT NULL AND dr.lane = 3 THEN 1 END) as lane3_count,
                COUNT(CASE WHEN mr.id IS NOT NULL AND dr.lane = 4 THEN 1 END) as lane4_count,
                COUNT(CASE WHEN mr.id IS NOT NULL AND dr.lane = 5 THEN 1 END) as lane5_count,
                COUNT(CASE WHEN mr.id IS NOT NULL AND dr.lane = 6 THEN 1 END) as lane6_count,
                -- The same over this session's Finished races (#144): the cars on the
                -- lanes can change between sessions, so this is "same car again".
                COUNT(CASE WHEN r.id IS NOT NULL AND dr.lane = 1 THEN 1 END) as session_lane1_count,
                COUNT(CASE WHEN r.id IS NOT NULL AND dr.lane = 2 THEN 1 END) as session_lane2_count,
                COUNT(CASE WHEN r.id IS NOT NULL AND dr.lane = 3 THEN 1 END) as session_lane3_count,
                COUNT(CASE WHEN r.id IS NOT NULL AND dr.lane = 4 THEN 1 END) as session_lane4_count,
                COUNT(CASE WHEN r.id IS NOT NULL AND dr.lane = 5 THEN 1 END) as session_lane5_count,
                COUNT(CASE WHEN r.id IS NOT NULL AND dr.lane = 6 THEN 1 END) as session_lane6_count,
                -- Lane in the driver's most recent Finished race of this meeting.
                (SELECT ldr.lane
                   FROM driver_races ldr
                   JOIN races lr ON lr.id = ldr.race_id AND lr.state = 'Finished'
                   JOIN sessions ls ON ls.id = lr.session_id
                  WHERE ldr.driver_id = d.id
                    AND ls.meeting_id = (SELECT meeting_id FROM sessions WHERE id = :session_id)
                  -- Not started_at: a race finished by the /finish repair tool has none.
                  -- Ids follow running order (queues are built in order; only NotStarted
                  -- races are ever deleted).
                  ORDER BY lr.id DESC
                  LIMIT 1) as last_lane,
                RANDOM() as random_value
            FROM
                drivers d
            JOIN
                -- This meeting's drivers only (#19). A driver with no meeting_drivers row
                -- isn't in this meeting and has no display name: a LEFT JOIN brought them
                -- back with driver_name NULL, and building DriverWithLane then 500'd every
                -- caller (PATCH /lanes, regenerate, auto-end...). This meeting's row only,
                -- too: a driver in two meetings would otherwise appear twice, with every
                -- count below doubled.
                meeting_drivers md ON d.id = md.driver_id
                    AND NOT md.removed   -- taken out of the meeting (#142): history kept, never scheduled
                    AND md.meeting_id = (SELECT meeting_id FROM sessions WHERE id = :session_id)
            LEFT JOIN
                driver_races dr ON d.id = dr.driver_id
            LEFT JOIN
                -- completed_races: Finished races in this session (the races_per_driver target).
                races r ON dr.race_id = r.id AND r.state = 'Finished' AND r.session_id = :session_id
            LEFT JOIN
                -- Lane counts: Finished races across this meeting, so lanes (and the car
                -- fixed to each) even out over the whole meeting. Queued races, and other
                -- meetings, must not count.
                races mr ON dr.race_id = mr.id AND mr.state = 'Finished'
                    AND mr.session_id IN (
                        SELECT id FROM sessions
                        WHERE meeting_id = (SELECT meeting_id FROM sessions WHERE id = :session_id))
            LEFT JOIN
                session_drivers sd ON d.id = sd.driver_id AND sd.session_id = :session_id
            GROUP BY
                d.id, md.driver_name, d.sit_out_next_race, sd.disqualified
            ORDER BY
                sit_out_next_race ASC,
                completed_races ASC,
                random_value ASC
        """)
        rows = dbsession.exec(query.bindparams(session_id=race_session_id)).all()
        # Convert SQL rows to DriverWithLane objects
        drivers = []
        for row in rows:
            drivers.append(DriverWithLane(**{attr: getattr(row, attr) for attr in DRIVER_ATTRS}))
        return drivers
    except Exception as e:
        logger.error(f"Error retrieving drivers for next race: {str(e)}")
        logger.error(traceback.format_exc())
        error_detail = {"message": str(e), "traceback": traceback.format_exc()}
        raise HTTPException(status_code=500, detail=error_detail)


def lane_cost(driver, lane_number: int):
    """How unwelcome ``lane_number`` is for ``driver`` (#144), compared as a tuple.

    Drivers should swap lane (and so car) from race to race: first, not the lane they had
    in their last race; then the lane they have used least this session; then the one
    they have used least this meeting. Lower is better.
    """
    return (
        1 if driver.last_lane == lane_number else 0,
        getattr(driver, f'session_lane{lane_number}_count'),
        getattr(driver, f'lane{lane_number}_count'),
    )


def best_lane_order(drivers, lanes):
    """Lane numbers for ``drivers``, in their order, that minimise the summed
    ``lane_cost`` over the whole race.

    Every assignment is tried: at most 6!/(6-n)! = 720, so this is instant. Picking lane
    by lane instead let an early lane take a driver whose own best lane came later.
    Lanes are shuffled first, so ties fall randomly.
    """
    lane_numbers = [lane.lane_number for lane in lanes]
    random.shuffle(lane_numbers)
    # Each driver's cost on each lane, worked out once rather than per permutation: a
    # session start plans every race this way, on a Pi.
    cost = [{n: lane_cost(d, n) for n in lane_numbers} for d in drivers]
    best, best_cost = [], None
    for order in permutations(lane_numbers, len(drivers)):
        total = (0, 0, 0)
        for i, n in enumerate(order):
            c = cost[i][n]
            total = (total[0] + c[0], total[1] + c[1], total[2] + c[2])
        if best_cost is None or total < best_cost:
            best, best_cost = list(order), total
    return best


def record_race_on_lane(driver, lane_number):
    """Count a race on ``lane_number`` into ``driver``'s stats, in memory: races done,
    both lane counts, and the last lane. For races the SQL doesn't see yet (the Running
    race, and races being planned)."""
    driver.completed_races += 1
    if lane_number and 1 <= lane_number <= 6:
        for attr in (f'lane{lane_number}_count', f'session_lane{lane_number}_count'):
            setattr(driver, attr, getattr(driver, attr) + 1)
        driver.last_lane = lane_number


#The unit-testable logic for sorting drivers into racing and non-racing groups
#  No dependencies on the database or the api routing magic
def assign_drivers_to_lanes(driver_list: List[DriverWithLane], lanes: List[Lane]):
    """
    Assign drivers to lanes for the next race, optimizing lane assignments.
    
    Args:
        driver_list: List of DriverWithLane objects from the database
        lanes: List of Lane objects representing physical lanes
        
    Returns:
        NextRaceSetup with racing drivers assigned to lanes and remaining drivers
    """
    # Create a copy of driver_list that we can modify
    available_drivers = list(driver_list)

    # Sort available_drivers using the same logic as the SQL query
    #   We need to do it here for the unit tests to work correctly.
    available_drivers.sort(key=lambda d: (
        d.sit_out_next_race,  # Sort by sit_out_next_race (False comes before True)
        d.completed_races,    # Then by completed_races (ascending)
        d.random_value        # Then by random value (ascending)
    ))

    # Get enabled lanes and determine how many drivers we need
    enabled_lanes = [lane for lane in lanes if lane.enabled]

    # Get all drivers who aren't sitting out or disqualified from the session
    available_racing_drivers = [d for d in available_drivers
                                if not d.sit_out_next_race and not d.disqualified]
    
    # Determine how many drivers we need (min of enabled lanes and available available_racing_drivers)
    num_racing_drivers = min(len(enabled_lanes), len(available_racing_drivers))

    # Take the top N drivers who aren't sitting out, sorted by completed_races
    # (they're already sorted by completed_races from the SQL query)
    racing_drivers = available_racing_drivers[:num_racing_drivers]

    # All other drivers go into drivers_not_racing
    racing_driver_ids = {d.id for d in racing_drivers}
    drivers_not_racing = [d for d in available_drivers if d.id not in racing_driver_ids]

    # One slot per lane, blank until a driver is put on it.
    lane_assignments = [DriverWithLane.create(lane=lane) for lane in lanes]
    slot_by_lane = {slot.lane_number: slot for slot in lane_assignments}

    for driver, lane_number in zip(racing_drivers, best_lane_order(racing_drivers, enabled_lanes)):
        slot_by_lane[lane_number].add_driver_to_lane(driver)

    lane_assignments.sort(key=lambda slot: slot.lane_number)

    # Order other_drivers by completed_races only... once we've filled all the lanes
    #   we don't care if they are sitting out or not.
    drivers_not_racing.sort(key=lambda driver: driver.completed_races)

    return NextRaceSetup(
        lane_assignments=lane_assignments,
        other_drivers=drivers_not_racing
    )


def get_session_fastest_laps(dbsession, session_id: int) -> list:
    """Every session driver with their best counted lap so far and when they first set it,
    which is what lapdata needs to rebuild its Fastest Lap ranking after a restart (#112).

    Running races count as well as Finished ones, so a lapdata recovering mid-race gets
    the current race's bests with their times too. The order is lapdata's last stored
    ranking (session_drivers.position), so a screen showing this before any race_state
    has arrived shows lapdata's order rather than one of its own; nothing is ranked here.
    """
    from sqlalchemy import text
    query = text("""
        WITH laps AS (
            SELECT dr.driver_id, dl.lap_time, dl.crossed_at
            FROM races r
            JOIN driver_races dr ON dr.race_id = r.id
            JOIN driver_laps dl ON dl.driver_race_id = dr.id AND dl.outcome = 'counted'
            WHERE r.session_id = :session_id AND r.state IN ('Finished', 'Running')
        ), best AS (
            SELECT driver_id, MIN(lap_time) AS lap_time FROM laps GROUP BY driver_id
        )
        SELECT
            d.id            AS driver_id,
            md.driver_name,
            b.lap_time      AS session_fastest_lap,
            (SELECT EXTRACT(EPOCH FROM MIN(l.crossed_at)) FROM laps l
             WHERE l.driver_id = d.id AND l.lap_time = b.lap_time) AS session_fastest_lap_at,
            sd.position
        FROM sessions s
        JOIN meeting_drivers md ON s.meeting_id = md.meeting_id
        JOIN drivers d ON d.id = md.driver_id
        LEFT JOIN best b ON b.driver_id = d.id
        LEFT JOIN session_drivers sd ON sd.session_id = s.id AND sd.driver_id = d.id
        WHERE s.id = :session_id
        ORDER BY sd.position ASC NULLS LAST, md.driver_name
    """)
    rows = dbsession.exec(query.bindparams(session_id=session_id)).all()
    return [
        SessionDriverFastestLap(
            driver_id=row.driver_id,
            driver_name=row.driver_name,
            session_fastest_lap=float(row.session_fastest_lap) if row.session_fastest_lap is not None else None,
            session_fastest_lap_at=(float(row.session_fastest_lap_at)
                                    if row.session_fastest_lap_at is not None else None),
            position=row.position,
        )
        for row in rows
    ]


def races_needed(remaining_slots: int, lanes: int, most_owed: int) -> int:
    """The fewest races that can give everyone what they owe: enough seats for all the
    slots, and at least as many races as the most any one driver owes (one race each).
    Shared by the scheduler and the "Race X of Y" count so they can't disagree."""
    if remaining_slots <= 0:
        return 0
    return max(math.ceil(remaining_slots / max(1, lanes)), most_owed)


def compute_session_progress(race_session, all_drivers, dbsession):
    """For sessions with a races_per_driver target, return (races_done, projected_total).
    Else (0, None)."""
    R = race_session.races_per_driver or 0
    if not R:
        return 0, None
    enabled_lanes = dbsession.exec(select(Lane).where(Lane.enabled == True)).all()
    L = max(1, len(enabled_lanes))
    races_done = len(dbsession.exec(
        select(Race).where(Race.session_id == race_session.id, Race.state == 'Finished')
    ).all())
    active = [d for d in all_drivers if not d.sit_out_next_race and not d.disqualified]
    remaining_slots = sum(max(0, R - d.completed_races) for d in active)
    effective_L = min(len(active), L)
    most_owed = max((max(0, R - d.completed_races) for d in active), default=0)
    races_remaining = races_needed(remaining_slots, effective_L, most_owed) if effective_L > 0 else 0
    return races_done, races_done + races_remaining


def select_balanced_race_drivers(race_session, drivers, lanes):
    """Pick the drivers for the next race so the session ends with every driver having
    raced exactly ``races_per_driver`` times, without a tiny final race.

    Returns ``(selected_drivers, session_complete)``. When ``session_complete`` is True
    every active driver has reached the target and no race should be staged.

    Strategy "balance race sizes": spread the remaining driver-slots over the fewest
    races (``races_needed()``: ``ceil(slots / lanes)``, or the most races any one driver
    still owes if that is larger) and make each remaining race as equal as possible,
    so later races shrink evenly instead of draining down to one or two stragglers.
    Drivers are taken fewest-raced first (``drivers`` arrives pre-sorted from SQL).
    """
    R = race_session.races_per_driver or 0
    if not R:
        return drivers, False

    active_under = [d for d in drivers
                    if not d.sit_out_next_race and not d.disqualified and d.completed_races < R]
    if not active_under:
        return [], True

    L = max(1, len([l for l in lanes if l.enabled]))
    remaining_slots = sum(R - d.completed_races for d in active_under)
    # Never fewer races than the most any one driver still owes: they can only race once per
    # race. Counting slots alone left a driver 1 race short after the others were done, and a
    # tiny final race to give it to them.
    most_owed = max(R - d.completed_races for d in active_under)
    remaining_races = races_needed(remaining_slots, L, most_owed)
    size = math.ceil(remaining_slots / remaining_races)
    size = min(size, len(active_under), L)
    return active_under[:size], False


def get_active_meeting(dbsession):
    """Return the earliest meeting that has not been ended. Raises 404 if none found.

    Ending is manual (POST /meetings/{id}/end), not a function of the date, so a meeting
    that runs past its date — or was set up a day early — stays usable."""
    meeting = dbsession.exec(
        select(Meeting).where(Meeting.ended_at.is_(None)).order_by(Meeting.date.asc(), Meeting.id.asc())
    ).first()
    if not meeting:
        raise HTTPException(status_code=404, detail="No active or upcoming meetings found")
    return meeting


def get_active_meeting_id(dbsession):
    return get_active_meeting(dbsession).id


def get_active_session(dbsession):
    """Return the active race session for the active meeting.

    Priority:
    1. Most recent InProgress session (race day is underway).
    2. Earliest NotStarted session (next one coming up — multiple may be pre-planned).
    Finished sessions are never returned.
    """
    meeting_id = get_active_meeting_id(dbsession)

    in_progress = dbsession.exec(
        select(RaceSession)
        .where(RaceSession.meeting_id == meeting_id, RaceSession.state == 'InProgress')
        .order_by(RaceSession.id.desc())
    ).first()
    if in_progress:
        return in_progress

    not_started = dbsession.exec(
        select(RaceSession)
        .where(RaceSession.meeting_id == meeting_id, RaceSession.state == 'NotStarted')
        .order_by(RaceSession.id.asc())
    ).first()
    if not_started:
        return not_started

    raise HTTPException(status_code=404, detail="No active or upcoming sessions found for this meeting")


def get_session_for_results(dbsession):
    """Return the session whose results should be shown by default.

    Prefers the active session (InProgress / NotStarted). Once a meeting is over
    and every session is Finished, falls back to the most recently finished
    session so results stay viewable after the session ends.
    """
    try:
        return get_active_session(dbsession)
    except HTTPException:
        meeting_id = get_active_meeting_id(dbsession)
        finished = dbsession.exec(
            select(RaceSession)
            .where(RaceSession.meeting_id == meeting_id, RaceSession.state == 'Finished')
            .order_by(RaceSession.id.desc())
        ).first()
        if finished:
            return finished
        raise


def compute_session_state(races) -> str:
    # An Abandoned race (#124) was replaced by another, so it says nothing about progress.
    races = [r for r in races if r.state != 'Abandoned']
    if not races:
        return 'NotStarted'
    if all(r.state == 'Finished' for r in races):
        return 'Finished'
    if all(r.state == 'NotStarted' for r in races):
        return 'NotStarted'
    return 'InProgress'


def session_with_state(race_session, dbsession) -> RaceSessionWithState:
    return RaceSessionWithState(**race_session.model_dump())


def find_pending_race(dbsession):
    """Return the *next* NotStarted race in the active session, or None.

    A session now holds an ordered queue of NotStarted races (the whole session is
    pre-populated when it starts). The earliest by race_number is the one to run
    next — the "current" race once nothing is Running.
    """
    try:
        active_session = get_active_session(dbsession)
    except HTTPException:
        return None
    return dbsession.exec(
        select(Race)
        .where(Race.state == 'NotStarted', Race.session_id == active_session.id)
        .order_by(Race.race_number, Race.id)
    ).first()


def load_race_queue(dbsession):
    """Read-only: the ordered list of upcoming (NotStarted) race setups for the active
    session — the head is the next race, the tail is the lookahead the session page
    previews. Empty when no session is in progress or the queue is exhausted."""
    try:
        active_session = get_active_session(dbsession)
    except HTTPException:
        return []
    races = dbsession.exec(
        select(Race)
        .where(Race.state == 'NotStarted', Race.session_id == active_session.id)
        .order_by(Race.race_number, Race.id)
    ).all()
    return [setup for setup in (_build_race_setup(dbsession, r) for r in races) if setup]


def load_pending_race(dbsession):
    """Load the existing NotStarted race from DB. Returns NextRaceSetup or None."""
    pending_race = find_pending_race(dbsession)
    if not pending_race:
        return None

    has_lineup = dbsession.exec(
        select(DriverRace).where(DriverRace.race_id == pending_race.id)
    ).first()

    # Stale race with no lineup (e.g. from sample data) — delete and recalculate
    if not has_lineup:
        session_id = pending_race.session_id
        # An operator can sit out a race's only driver (#143): its withdrawal rows
        # reference the race, so they go first. The race never ran, so the skip isn't kept.
        for w in dbsession.exec(
            select(RaceWithdrawal).where(RaceWithdrawal.race_id == pending_race.id)
        ).all():
            dbsession.delete(w)
        dbsession.flush()  # no ORM relationship, so the unit of work wouldn't order these
        dbsession.delete(pending_race)
        dbsession.commit()
        renumber_session_races(dbsession, session_id)
        return None

    return _build_race_setup(dbsession, pending_race)


def find_current_race(dbsession):
    """Return the Running race in the active session, or None.

    The DB is authoritative for *which* race is current; lapdata's race_state is a
    live overlay the client applies only when its race_id matches.
    """
    try:
        active_session = get_active_session(dbsession)
    except HTTPException:
        return None
    return dbsession.exec(
        select(Race)
        .where(Race.state == 'Running', Race.session_id == active_session.id)
        .order_by(Race.id.desc())
    ).first()


def load_current_race(dbsession):
    """Setup for the Running race if one exists, else None (the caller falls back
    to the pending race)."""
    running = find_current_race(dbsession)
    if not running:
        return None
    return _build_race_setup(dbsession, running)


def _build_race_setup(dbsession, race):
    """Build a NextRaceSetup response from a Race (pending or running).

    Returns None if the race has no lineup. Shared by load_pending_race and
    load_current_race so the pending and running views are built identically.
    """
    driver_races = dbsession.exec(
        select(DriverRace).where(DriverRace.race_id == race.id)
    ).all()
    if not driver_races:
        return None

    lanes_list = dbsession.exec(select(Lane).order_by(Lane.lane_number)).all()

    assigned_driver_ids = {dr.driver_id for dr in driver_races}
    driver_race_by_lane = {dr.lane: dr for dr in driver_races}

    # Map car_id → picture for the cars assigned to this race's lanes
    car_ids = {dr.car_id for dr in driver_races if dr.car_id is not None}
    car_pictures = {}
    if car_ids:
        car_rows = dbsession.exec(select(Car).where(Car.id.in_(car_ids))).all()
        car_pictures = {c.id: c.picture for c in car_rows}

    # Reuse existing SQL for driver stats (lane counts, completed_races, etc.)
    all_drivers = get_drivers_for_next_race_sql(dbsession, race_session_id=race.session_id)
    all_drivers_map = {d.id: d for d in all_drivers}

    # Get meeting-specific display names
    race_session = dbsession.get(RaceSession, race.session_id)
    md_rows = dbsession.exec(
        select(MeetingDriver).where(MeetingDriver.meeting_id == race_session.meeting_id)
    ).all()
    meeting_driver_names = {md.driver_id: md.driver_name for md in md_rows}

    # Build lane_assignments — one slot per lane
    lane_assignments = []
    for lane in lanes_list:
        if lane.lane_number in driver_race_by_lane:
            dr = driver_race_by_lane[lane.lane_number]
            driver_stats = all_drivers_map.get(dr.driver_id)
            if driver_stats:
                dwl = DriverWithLane.create(driver=driver_stats, lane=lane)
                dwl.driver_name = meeting_driver_names.get(dr.driver_id, driver_stats.driver_name)
            else:
                dwl = DriverWithLane.create(lane=lane)
                dwl.id = dr.driver_id
                dwl.driver_name = meeting_driver_names.get(dr.driver_id, "")
            dwl.car_picture = car_pictures.get(dr.car_id, "")
            dwl.car_id = dr.car_id
        else:
            dwl = DriverWithLane.create(lane=lane)
        lane_assignments.append(dwl)

    other_drivers = [d for d in all_drivers if d.id not in assigned_driver_ids]
    # Ties by name, so a row doesn't jump when its availability is toggled.
    other_drivers.sort(key=lambda d: (d.completed_races, d.driver_name or ''))
    withdrawn = {w.driver_id for w in dbsession.exec(
        select(RaceWithdrawal).where(RaceWithdrawal.race_id == race.id)).all()}
    for d in other_drivers:
        d.sat_out_of_race = d.id in withdrawn
    taken = {dr.lane for dr in driver_races}
    # Whether anyone could take a free lane doesn't depend on which lane (that only picks
    # among candidates), so ask once, with the drivers already loaded.
    free_lane = next((l.lane_number for l in lanes_list if l.enabled and l.lane_number not in taken), None)
    can_fill = (race.state == 'NotStarted' and free_lane is not None
                and choose_refill_driver(
                    all_drivers, free_lane, assigned_driver_ids | withdrawn,
                    race_session.races_per_driver,
                    running_race_lineup(dbsession, race.session_id)) is not None)

    count_first_crossing = race_session.start_grid == 'InFrontOfLine'

    # 1-based ordinal of this session within its meeting (matches the Results tabs).
    meeting_session_ids = list(dbsession.exec(
        select(RaceSession.id)
        .where(RaceSession.meeting_id == race_session.meeting_id)
        .order_by(RaceSession.id)
    ).all())
    session_number = (meeting_session_ids.index(race_session.id) + 1
                      if race_session.id in meeting_session_ids else None)

    races_done, races_total = compute_session_progress(race_session, all_drivers, dbsession)

    race_duration_seconds = None
    target_laps = None
    if race_session.end_condition == 'Time' and race_session.end_condition_info:
        race_duration_seconds = race_session.end_condition_info * 60
    elif race_session.end_condition == 'Laps' and race_session.end_condition_info:
        target_laps = race_session.end_condition_info

    session_drivers = []
    if race_session.session_type == 'FastestLap':
        session_drivers = get_session_fastest_laps(dbsession, race_session.id)

    return NextRaceSetup(
        race_id=race.id,
        race_number=race.race_number or 1,
        replaces_race_id=race.replaces_race_id,
        session_number=session_number,
        count_first_crossing=count_first_crossing,
        lane_assignments=lane_assignments,
        other_drivers=other_drivers,
        can_fill=can_fill,
        session_races_done=races_done,
        session_races_total=races_total,
        session_type=race_session.session_type,
        race_duration_seconds=race_duration_seconds,
        target_laps=target_laps,
        yellow_grace_seconds=race_session.yellow_grace_seconds,
        safety_car_power_pct=race_session.safety_car_power_pct,
        yellow_lap_penalty_laps=race_session.yellow_lap_penalty_laps,
        min_lap_time=race_session.min_lap_time,
        timing_source=race_session.timing_source,
        session_drivers=session_drivers,
    )


def get_car_id_for_lane(dbsession, lane_number: int, race_session):
    """Return car_id for a lane in this session (see _lane_to_car_map)."""
    return _lane_to_car_map(dbsession, race_session).get(lane_number)


def set_session_lane_car(dbsession, race_session, lane_number: int, car_id: int):
    """Put a car on a lane for the rest of a session (#111).

    Recorded in session_cars, so races built later (regenerate, a lane enabled, a driver
    added) use it too, and applied to every queued race in the session. Finished and
    Running races keep the car they were raced with: a race is edited only while queued.
    """
    if not 1 <= lane_number <= 6:
        raise HTTPException(status_code=400, detail="Lane must be 1-6")
    if car_id is None or not dbsession.get(Car, car_id):
        raise HTTPException(status_code=404, detail="Car not found")
    session_car = dbsession.get(SessionCar, (race_session.id, lane_number))
    if session_car:
        session_car.car_id = car_id
    else:
        session_car = SessionCar(session_id=race_session.id, lane=lane_number, car_id=car_id)
    dbsession.add(session_car)
    queued_ids = [r.id for r in dbsession.exec(
        select(Race).where(Race.session_id == race_session.id, Race.state == 'NotStarted')
    ).all()]
    if queued_ids:
        for dr in dbsession.exec(
            select(DriverRace).where(DriverRace.race_id.in_(queued_ids), DriverRace.lane == lane_number)
        ).all():
            dr.car_id = car_id
            dbsession.add(dr)
    dbsession.commit()


def session_lane_cars(dbsession, race_session):
    """Each lane's car for a session, and who drives it in the next race: what RaceControl's
    the car picker shows. The next race's own car wins over the session mapping, so this shows
    what will actually be raced."""
    lane_to_car = _lane_to_car_map(dbsession, race_session)
    head = dbsession.exec(
        select(Race)
        .where(Race.state == 'NotStarted', Race.session_id == race_session.id)
        .order_by(Race.race_number, Race.id)
    ).first()
    head_by_lane = {}
    if head:
        head_by_lane = {dr.lane: dr for dr in dbsession.exec(
            select(DriverRace).where(DriverRace.race_id == head.id)
        ).all()}
    names = {md.driver_id: md.driver_name for md in dbsession.exec(
        select(MeetingDriver).where(MeetingDriver.meeting_id == race_session.meeting_id)
    ).all()}
    cars = {c.id: c for c in dbsession.exec(select(Car)).all()}

    result = []
    for lane in dbsession.exec(select(Lane).order_by(Lane.lane_number)).all():
        dr = head_by_lane.get(lane.lane_number)
        car_id = dr.car_id if dr and dr.car_id is not None else lane_to_car.get(lane.lane_number)
        car = cars.get(car_id)
        result.append({
            "lane": lane.lane_number,
            "lane_color": lane.color,
            "lane_enabled": lane.enabled,
            "driver_name": names.get(dr.driver_id, "") if dr else "",
            "car_id": car_id,
            "car_name": car.name if car else None,
            "car_picture": car.picture if car else None,
        })
    return result


def add_driver_to_pending_lineup(dbsession, pending_race, driver_id: int):
    """Add a driver to the pending race on their best available enabled lane."""
    existing = dbsession.exec(
        select(DriverRace).where(DriverRace.race_id == pending_race.id)
    ).all()
    if any(dr.driver_id == driver_id for dr in existing):
        raise HTTPException(status_code=400, detail="Driver already in this race")
    occupied_lanes = {dr.lane for dr in existing}
    lanes = dbsession.exec(select(Lane).order_by(Lane.lane_number)).all()
    free_lanes = [l for l in lanes if l.enabled and l.lane_number not in occupied_lanes]
    if not free_lanes:
        raise HTTPException(status_code=400, detail="No free lanes available")
    all_drivers = get_drivers_for_next_race_sql(dbsession, race_session_id=pending_race.session_id)
    driver_data = next((d for d in all_drivers if d.id == driver_id), None)
    if not driver_data:
        raise HTTPException(status_code=404, detail="Driver not found")
    stats = lane_stats_with_running_race(dbsession, pending_race.session_id, [driver_data])[driver_id]
    best_lane = min(free_lanes, key=lambda l: lane_cost(stats, l.lane_number))
    race_session = dbsession.get(RaceSession, pending_race.session_id)
    car_id = get_car_id_for_lane(dbsession, best_lane.lane_number, race_session)
    dbsession.add(DriverRace(
        driver_id=driver_id,
        race_id=pending_race.id,
        car_id=car_id,
        lane=best_lane.lane_number,
    ))
    dbsession.commit()
    # Re-adding a driver to this race cancels any earlier withdrawal (it wasn't a skip).
    clear_withdrawal(dbsession, pending_race.id, driver_id)
    # Re-instating a disqualified driver undoes their session DQ and resets their skip
    # tally, so the "sat out too many races" prompt doesn't fire again on a deliberate return.
    if driver_data.disqualified:
        set_driver_disqualified(dbsession, pending_race.session_id, driver_id, False)
        clear_session_withdrawals(dbsession, pending_race.session_id, driver_id)
    return load_pending_race(dbsession)


def record_withdrawal(dbsession, race_id: int, driver_id: int):
    """Record that the operator removed a driver from a race (RaceControl's Sit out). Idempotent."""
    existing = dbsession.get(RaceWithdrawal, (race_id, driver_id))
    if not existing:
        dbsession.add(RaceWithdrawal(race_id=race_id, driver_id=driver_id))
        dbsession.commit()


def clear_withdrawal(dbsession, race_id: int, driver_id: int):
    """Undo a withdrawal — the driver has been re-added to that race, so it isn't a skip."""
    existing = dbsession.get(RaceWithdrawal, (race_id, driver_id))
    if existing:
        dbsession.delete(existing)
        dbsession.commit()


def fill_empty_lanes(dbsession, pending_race) -> int:
    """Fill every empty enabled lane of the pending race from the queue (#143). Returns how
    many were filled. Drivers withdrawn from this race are skipped (fill_lane_from_queue)."""
    lanes = dbsession.exec(select(Lane).where(Lane.enabled == True).order_by(Lane.lane_number)).all()  # noqa: E712
    filled = sum(1 for lane in lanes if fill_lane_from_queue(dbsession, pending_race, lane.lane_number))
    if filled:
        rebuild_queue_behind_head(dbsession, pending_race)
    return filled


def clear_session_withdrawals(dbsession, session_id: int, driver_id: int):
    """Drop every withdrawal a driver has accrued in a session — resets their skip tally.

    Used when the operator deliberately brings a driver back (reinstate, or re-adding them
    to the lineup) so the "sat out too many races" prompt doesn't immediately fire again on
    what is now an intentional return."""
    race_ids = [r.id for r in dbsession.exec(
        select(Race).where(Race.session_id == session_id)
    ).all()]
    if not race_ids:
        return
    withdrawals = dbsession.exec(
        select(RaceWithdrawal).where(
            RaceWithdrawal.driver_id == driver_id,
            RaceWithdrawal.race_id.in_(race_ids),
        )
    ).all()
    for w in withdrawals:
        dbsession.delete(w)
    if withdrawals:
        dbsession.commit()


def session_skip_counts(dbsession, session_id: int) -> dict:
    """Map driver_id -> cumulative skips for a session: withdrawals attached to the
    session's *Finished* races. A withdrawal on a NotStarted race doesn't count yet (the
    race hasn't run), which is what makes skips effectively counted at race-finish time."""
    from sqlalchemy import text
    query = text("""
        SELECT w.driver_id AS driver_id, COUNT(*) AS skips
        FROM race_withdrawals w
        JOIN races r ON r.id = w.race_id
        WHERE r.session_id = :session_id AND r.state = 'Finished'
        GROUP BY w.driver_id
    """)
    rows = dbsession.exec(query.bindparams(session_id=session_id)).all()
    return {row.driver_id: row.skips for row in rows}


def set_driver_disqualified(dbsession, session_id: int, driver_id: int, disqualified: bool):
    """Upsert the per-session disqualified flag for a driver."""
    sd = dbsession.get(SessionDriver, (session_id, driver_id))
    if sd:
        sd.disqualified = disqualified
        dbsession.add(sd)
    else:
        dbsession.add(SessionDriver(
            session_id=session_id, driver_id=driver_id, disqualified=disqualified
        ))
    dbsession.commit()


def choose_refill_driver(drivers, lane_number: int, excluded_ids, quota, running_lineup=()):
    """Pick who fills a free lane in the pending race (#143). Pure.

    ``drivers`` is the session's drivers as the SQL returns them (completed_races counts
    Finished races only); ``running_lineup`` is ``(driver_id, lane)`` for the Running race,
    which is counted as raced. The queue is the balancer's order: fewest races first, and
    among those level, the driver this lane suits best (#144). Skipped: anyone in
    ``excluded_ids`` (already in the race, or withdrawn from it: a driver sat out must not
    come straight back into the lane they left), anyone sitting the session or the next
    race out, and anyone who already has ``quota`` races (None = no limit). The races
    queued behind aren't counted: the caller re-plans them (rebuild_queue_behind_head),
    which takes this race off whoever is brought in. Returns the driver, or None.
    """
    counted = count_running_race(drivers, running_lineup)
    candidates = sorted(
        (d for d in counted
         if not d.sit_out_next_race
         and not d.disqualified
         and d.id not in excluded_ids
         and (quota is None or d.completed_races < quota)),
        key=lambda d: d.completed_races)  # stable: ties keep the SQL's order
    if not candidates:
        return None
    level = [d for d in candidates if d.completed_races == candidates[0].completed_races]
    return min(level, key=lambda d: lane_cost(d, lane_number))


def refill_candidate(dbsession, pending_race, lane_number: int):
    """Who fill_lane_from_queue would put on this lane, or None (lane taken, or nobody
    left: everyone is in the race, sat out of it, at quota or disqualified)."""
    existing = dbsession.exec(
        select(DriverRace).where(DriverRace.race_id == pending_race.id)
    ).all()
    if any(dr.lane == lane_number for dr in existing):
        return None
    excluded = {dr.driver_id for dr in existing}
    excluded |= {w.driver_id for w in dbsession.exec(
        select(RaceWithdrawal).where(RaceWithdrawal.race_id == pending_race.id)
    ).all()}
    race_session = dbsession.get(RaceSession, pending_race.session_id)
    quota = race_session.races_per_driver if race_session else None
    return choose_refill_driver(
        get_drivers_for_next_race_sql(dbsession, race_session_id=pending_race.session_id),
        lane_number, excluded, quota,
        running_race_lineup(dbsession, pending_race.session_id))


def fill_lane_from_queue(dbsession, pending_race, lane_number: int):
    """Put the next driver in the queue on a free lane of the pending race (#143).

    "The queue" is the balancer's order: fewest races first, then (among those level) the
    driver this lane suits best (#144). Skipped: anyone already in the race, anyone sitting
    the session or the next race out, anyone past their races_per_driver quota, and anyone
    the operator withdrew from this very race (a driver sat out must not come straight
    back into the lane they just left). Returns the driver_id placed, or None when nobody
    is left, so the lane stays empty.
    """
    race_session = dbsession.get(RaceSession, pending_race.session_id)
    next_driver = refill_candidate(dbsession, pending_race, lane_number)
    if next_driver is None:
        return None
    dbsession.add(DriverRace(
        driver_id=next_driver.id,
        race_id=pending_race.id,
        car_id=get_car_id_for_lane(dbsession, lane_number, race_session),
        lane=lane_number,
    ))
    dbsession.commit()
    return next_driver.id


def sit_out_pending_lane(dbsession, pending_race, lane_number: int, driver_id: int | None = None):
    """Sit the driver on a lane out of the pending race and refill the lane (#143).

    Recorded as a withdrawal, so it counts as a skip toward max_sit_outs once the race
    finishes. The lane is then filled with the next driver in the queue who isn't sitting
    out, rather than left empty for manual reassignment.
    """
    driver_race = dbsession.exec(
        select(DriverRace).where(
            DriverRace.race_id == pending_race.id,
            DriverRace.lane == lane_number,
        )
    ).first()
    if not driver_race:
        return
    if driver_id is not None and driver_race.driver_id != driver_id:
        # The operator's view is stale (a double click, another tab): who they meant to sit
        # out is already gone, and sitting out whoever is there now would be a mistake.
        raise HTTPException(status_code=409, detail="That lane's driver has changed. Check the lineup and try again.")
    sat_out_id = driver_race.driver_id
    dbsession.delete(driver_race)
    dbsession.commit()
    record_withdrawal(dbsession, pending_race.id, sat_out_id)
    fill_lane_from_queue(dbsession, pending_race, lane_number)
    rebuild_queue_behind_head(dbsession, pending_race)


def plan_queue_behind_head(race_session, drivers, running_lineup, head_lineup, lanes, previous_lanes=()):
    """The schedule for the races behind an edited head race (#143). Pure.

    ``drivers`` as the SQL returns them (Finished races counted); ``running_lineup`` and
    ``head_lineup`` are ``(driver_id, lane)`` pairs, both counted as raced so their drivers
    aren't scheduled for them again. ``previous_lanes`` is queued_lanes() for the races
    behind the head, so drivers keep their lane at the same queue position (#142).
    No races_per_driver means no queue behind the head: nothing to plan.
    """
    if not race_session.races_per_driver:
        return []
    counted = count_running_race(drivers, list(running_lineup) + list(head_lineup))
    return build_session_schedule(race_session, counted, lanes, previous_lanes)


def rebuild_queue_behind_head(dbsession, pending_race):
    """Re-plan the races queued behind the head after the head was edited (#143).

    A lane turned off, or a driver sat out, changes who still owes races and which lanes
    exist, so the later races would otherwise keep a driver on a lane that is off (and
    nobody on one turned on). The head is kept exactly as edited and counted as raced, so
    its drivers aren't scheduled for it twice; everything behind it is regenerated, each
    driver keeping the lane they had at the same place in the queue where possible (#142).
    Sessions with no races_per_driver have no queue behind the head to rebuild.
    """
    race_session = dbsession.get(RaceSession, pending_race.session_id)
    if not race_session or not race_session.races_per_driver:
        return 0
    previous = queued_lanes(dbsession, race_session.id)[1:]
    remove_pending_races(dbsession, race_session.id, keep_race_id=pending_race.id)
    head_lineup = [(dr.driver_id, dr.lane) for dr in dbsession.exec(
        select(DriverRace).where(DriverRace.race_id == pending_race.id)).all()]
    schedule = plan_queue_behind_head(
        race_session,
        get_drivers_for_next_race_sql(dbsession, race_session_id=race_session.id),
        running_race_lineup(dbsession, race_session.id), head_lineup,
        dbsession.exec(select(Lane).order_by(Lane.lane_number)).all(), previous)
    return save_session_schedule(dbsession, schedule, race_session)


def set_lane_enabled(dbsession, lane_number: int, enabled: bool):
    """Enable or disable a lane and update the pending race lineup accordingly."""
    lane = dbsession.get(Lane, lane_number)
    if not lane:
        raise HTTPException(status_code=404, detail="Lane not found")

    lane.enabled = enabled
    dbsession.add(lane)
    dbsession.commit()

    pending_race = find_pending_race(dbsession)
    if not pending_race:
        return load_pending_race(dbsession)

    if not enabled:
        driver_race = dbsession.exec(
            select(DriverRace).where(
                DriverRace.race_id == pending_race.id,
                DriverRace.lane == lane_number
            )
        ).first()
        if driver_race:
            dbsession.delete(driver_race)
            dbsession.commit()
    else:
        fill_lane_from_queue(dbsession, pending_race, lane_number)
    rebuild_queue_behind_head(dbsession, pending_race)

    return load_pending_race(dbsession)


def recalculate_meeting_driver_names(dbsession, meeting_id: int):
    """Recompute disambiguated driver_name for every driver in a meeting.

    Normally just first_name. Adds last initial when two drivers share a first name,
    e.g. two drivers named Jake become 'Jake W' and 'Jake H'.
    """
    meeting_drivers = dbsession.exec(
        select(MeetingDriver).where(MeetingDriver.meeting_id == meeting_id,
                                    MeetingDriver.removed == False)  # noqa: E712
    ).all()
    if not meeting_drivers:
        return

    driver_ids = [md.driver_id for md in meeting_drivers]
    drivers = dbsession.exec(select(Driver).where(Driver.id.in_(driver_ids))).all()
    driver_map = {d.id: d for d in drivers}

    first_name_counts = Counter(
        driver_map[md.driver_id].first_name.lower()
        for md in meeting_drivers
        if md.driver_id in driver_map
    )

    for md in meeting_drivers:
        driver = driver_map.get(md.driver_id)
        if not driver:
            continue
        if first_name_counts[driver.first_name.lower()] > 1 and driver.last_name:
            md.driver_name = f"{driver.first_name} {driver.last_name[0].upper()}"
        else:
            md.driver_name = driver.first_name
        dbsession.add(md)

    dbsession.commit()


def _lane_to_car_map(dbsession, race_session):
    """Resolve lane → car_id for a new race lineup in this session.

    The operator's choice for the session (session_cars, #111) wins; then the meeting's
    last completed race (cars stay on their lanes between races); then the meeting_cars
    defaults for lanes not yet seen. Returns one dict with each layered over the next.
    """
    meeting_id = race_session.meeting_id
    session_ids = [s.id for s in dbsession.exec(
        select(RaceSession).where(RaceSession.meeting_id == meeting_id)
    ).all()]
    last_race = dbsession.exec(
        select(Race)
        .where(Race.session_id.in_(session_ids), Race.state == 'Finished')
        .order_by(Race.id.desc())
    ).first()
    last_race_lane_to_car = {}
    if last_race:
        last_driver_races = dbsession.exec(
            select(DriverRace).where(DriverRace.race_id == last_race.id)
        ).all()
        last_race_lane_to_car = {
            dr.lane: dr.car_id for dr in last_driver_races if dr.car_id is not None
        }

    meeting_cars = dbsession.exec(
        select(MeetingCar).where(MeetingCar.meeting_id == meeting_id)
    ).all()
    meeting_lane_to_car = {mc.lane: mc.car_id for mc in meeting_cars if mc.lane is not None}

    session_lane_to_car = {sc.lane: sc.car_id for sc in dbsession.exec(
        select(SessionCar).where(SessionCar.session_id == race_session.id)
    ).all()}

    # Session choice wins over the last race, which wins over the meeting default.
    return {**meeting_lane_to_car, **last_race_lane_to_car, **session_lane_to_car}


def _persist_race(dbsession, setup, race_session, race_number, lane_to_car):
    """Persist one NextRaceSetup as a NotStarted Race + DriverRace rows. No commit of
    the surrounding transaction beyond what's needed to obtain the race id."""
    race = Race(state='NotStarted', session_id=race_session.id, race_number=race_number)
    dbsession.add(race)
    dbsession.commit()
    dbsession.refresh(race)
    for lane_assignment in setup.lane_assignments:
        if lane_assignment.id == 0:
            continue
        dbsession.add(DriverRace(
            driver_id=lane_assignment.id,
            race_id=race.id,
            car_id=lane_to_car.get(lane_assignment.lane_number),
            lane=lane_assignment.lane_number,
        ))
    dbsession.commit()
    return race


def plan_race_numbers(rows):
    """The one place race numbers are decided (#148). `rows` is (id, state, race_number,
    started_at, replaces_race_id) for every race in a session; returns {id: number} for the
    races that count, numbered 1, 2, 3... with no gaps or repeats. Abandoned races are
    left out: they keep their old number, and the unique index ignores them.

    Order: races that have run (Finished/Running) first, then the queue. Within each, the
    existing number is the truth: a race that has run keeps its place (``started_at`` only
    breaks a tie, and can be NULL for a race ended during the start lights or loaded from
    sample data), and in the queue a restart's replacement (#124) goes ahead of anything
    else with its number. A race with no number yet (just inserted) sorts last."""
    INF = float('inf')
    ran = [r for r in rows if r[1] in ('Finished', 'Running')]
    queued = [r for r in rows if r[1] == 'NotStarted']
    ran.sort(key=lambda r: (r[2] if r[2] is not None else INF, r[3] is None,
                            r[3].timestamp() if r[3] else 0, r[0]))
    queued.sort(key=lambda r: (r[2] if r[2] is not None else INF, r[4] is None, r[0]))
    return {r[0]: n for n, r in enumerate(ran + queued, start=1)}


def renumber_session_races(dbsession, session_id):
    """Apply plan_race_numbers() to a session. Call after anything that adds, removes or
    reorders its races. The numbers are unique per session, so a changed row first moves
    to a negative placeholder, otherwise two rows swapping numbers would collide."""
    races = dbsession.exec(select(Race).where(Race.session_id == session_id)).all()
    plan = plan_race_numbers([(r.id, r.state, r.race_number, r.started_at, r.replaces_race_id)
                              for r in races])
    changed = [r for r in races if r.id in plan and r.race_number != plan[r.id]]
    if not changed:
        return
    for r in changed:
        r.race_number = -r.id
        dbsession.add(r)
    dbsession.flush()
    for r in changed:
        r.race_number = plan[r.id]
        dbsession.add(r)
    dbsession.commit()

def keep_queued_lanes(setup, old_lanes, avoid=None):
    """Let each driver keep the lane they already had in this queue position (#142).

    A rebuilt queue is planned from scratch, which shuffles lanes by the fairness rules even
    for a race whose driver is unchanged and hasn't started. ``old_lanes`` is
    ``{driver_id: lane}`` for the same position in the queue before the rebuild. A driver in
    both, the best arrangement of the lanes this race uses is chosen: first never putting a
    driver on ``avoid[driver]`` (the lane they have in the race just before, which #144 says
    they must not repeat), then as many drivers as possible on their old lane, else the order
    planned. Only ``lane_number`` moves. Mutates and returns ``setup``.
    """
    from itertools import permutations
    avoid = avoid or {}
    racing = [la for la in setup.lane_assignments if la.id != 0]
    lanes_in_use = [la.lane_number for la in racing]

    def cost(order):
        # A repeat of the previous race's lane outweighs any number of moves.
        return sum(100 * (avoid.get(la.id) == n) + (old_lanes.get(la.id) != n)
                   for la, n in zip(racing, order))

    # permutations() yields the planned order first, and min() keeps the first of equals.
    best = min(permutations(lanes_in_use), key=cost)
    for la, n in zip(racing, best):
        la.lane_number = n
    return setup


def queued_lanes(dbsession, session_id):
    """``[{driver_id: lane}, ...]``: each queued (NotStarted) race's lanes, in running order."""
    races = dbsession.exec(
        select(Race).where(Race.session_id == session_id, Race.state == 'NotStarted')
        .order_by(Race.race_number, Race.id)
    ).all()
    out = []
    for race in races:
        out.append({dr.driver_id: dr.lane for dr in dbsession.exec(
            select(DriverRace).where(DriverRace.race_id == race.id)).all()})
    return out


def remove_pending_races(dbsession, session_id, keep_race_id=None):
    """Delete every NotStarted race (and its lineup) for a session — the whole queue.

    Used when a session ends (no dangling pending race may survive a Finished session)
    and when regenerating the schedule after the driver roster changes.
    """
    pending = [r for r in dbsession.exec(
        select(Race).where(Race.session_id == session_id, Race.state == 'NotStarted')
    ).all() if r.id != keep_race_id]
    for race in pending:
        for dr in dbsession.exec(
            select(DriverRace).where(DriverRace.race_id == race.id)
        ).all():
            dbsession.delete(dr)
        # Withdrawals only count once their race has run (Finished). A NotStarted race
        # being discarded never ran, so its withdrawals must not survive as phantom skips.
        for w in dbsession.exec(
            select(RaceWithdrawal).where(RaceWithdrawal.race_id == race.id)
        ).all():
            dbsession.delete(w)
        # No ORM relationship, so the unit of work won't order the deletes: send the
        # children first, or the race's DELETE can run before them and break the FK.
        dbsession.flush()
        dbsession.delete(race)
    if pending:
        dbsession.commit()
    return len(pending)


def count_running_race(drivers, running_lineup):
    """Return copies of ``drivers`` with the Running race counted as raced.

    The SQL only counts Finished races, so regenerating while a race is on track would
    otherwise schedule its drivers for that race a second time. ``running_lineup`` is
    ``(driver_id, lane)`` pairs. Deliberately not done in the SQL: "Race X of Y" must
    keep treating the running race as not yet done.
    """
    work = [d.model_copy() for d in drivers]
    by_id = {d.id: d for d in work}
    for driver_id, lane in running_lineup:
        d = by_id.get(driver_id)
        if d is not None:
            record_race_on_lane(d, lane)
    return work


def lane_stats_with_running_race(dbsession, session_id, drivers):
    """``{driver_id: copy}`` of ``drivers`` with the Running race counted, for ``lane_cost``.

    The SQL counts Finished races only, so a driver on track now would otherwise look free
    to get the same lane again in the next race. Only for lane costs: which drivers race
    next still follows the SQL's race counts.
    """
    return {d.id: d for d in count_running_race(drivers, running_race_lineup(dbsession, session_id))}


def running_race_lineup(dbsession, session_id):
    """``(driver_id, lane)`` for every driver in the session's Running race, if any."""
    running_ids = [r.id for r in dbsession.exec(
        select(Race).where(Race.session_id == session_id, Race.state == 'Running')
    ).all()]
    if not running_ids:
        return []
    return [(dr.driver_id, dr.lane) for dr in dbsession.exec(
        select(DriverRace).where(DriverRace.race_id.in_(running_ids))
    ).all()]


def build_session_schedule(race_session, drivers, lanes, previous_lanes=()):
    """Compute the full *remaining* race schedule for a session as a list of
    NextRaceSetup, one per race, in running order.

    Iterates the single-race balancer (select_balanced_race_drivers +
    assign_drivers_to_lanes) over in-memory copies of the driver stats — incrementing
    each chosen driver's completed_races and lane counts after every race — so the
    whole schedule balances exactly as the lazy one-at-a-time path did: every active
    driver ends on `races_per_driver` races, lanes are spread evenly, and the final
    races shrink rather than draining to a single straggler.

    `drivers` already reflects completed (Finished, plus any Running — see
    count_running_race) races, so regenerating mid-session
    only schedules each driver's *outstanding* races. Sessions with no
    races_per_driver target return a single race (manual-end → stage one at a time).
    """
    work = [d.model_copy() for d in drivers]
    by_id = {d.id: d for d in work}

    schedule = []

    def plan(selected):
        # ``previous_lanes`` (see queued_lanes) keeps drivers on the lane they had at the
        # same queue position (#142). Applied here, before the lanes are recorded, so every
        # later race is planned against the lanes drivers really got (#144's no-repeat rule).
        setup = assign_drivers_to_lanes(selected, lanes)
        if len(schedule) < len(previous_lanes):
            # last_lane is the lane each driver had in their previous race: from the DB for
            # the first one, then kept current by record_race_on_lane() as races are planned.
            keep_queued_lanes(setup, previous_lanes[len(schedule)],
                              {d.id: d.last_lane for d in selected})
        return setup

    if not race_session.races_per_driver:
        return [plan(work)]

    # Defensive cap: at most one race per driver-target plus a margin.
    max_races = len(work) * race_session.races_per_driver + 1
    for _ in range(max_races):
        work.sort(key=lambda d: (d.sit_out_next_race, d.completed_races, d.random_value))
        selected, complete = select_balanced_race_drivers(race_session, work, lanes)
        if complete:
            break
        setup = plan(selected)
        schedule.append(setup)
        for la in setup.lane_assignments:
            if la.id != 0:
                record_race_on_lane(by_id[la.id], la.lane_number)
    return schedule


def save_session_schedule(dbsession, schedule, race_session):
    """Persist a list of NextRaceSetup as consecutively-numbered NotStarted races,
    appended after any existing finished/running/queued races. Returns the count."""
    lane_to_car = _lane_to_car_map(dbsession, race_session)
    for setup in schedule:
        _persist_race(dbsession, setup, race_session, None, lane_to_car)
    renumber_session_races(dbsession, race_session.id)
    return len(schedule)
