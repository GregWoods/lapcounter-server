import pytest
from collections import Counter
from next_race import (
    assign_drivers_to_lanes,
    select_balanced_race_drivers,
    build_session_schedule,
    count_running_race,
    keep_queued_lanes,
    choose_refill_driver,
    plan_queue_behind_head,
)
from model import Lane, RaceSession
from responsemodel import DriverWithLane
from pprint import pprint


def make_session(races_per_driver=None):
    """A minimal in-memory RaceSession for the pure-logic scheduler tests."""
    return RaceSession(
        meeting_id=1, session_type='Points', end_condition='Laps',
        end_condition_info=20, races_per_driver=races_per_driver,
        scoring_method='PositionPoints',
    )


@pytest.fixture
def test_lanes():
    
    return [
        Lane(lane_number=1, color='red', enabled=True),
        Lane(lane_number=2, color='green', enabled=True),
        Lane(lane_number=3, color='blue', enabled=True),
        Lane(lane_number=4, color='yellow', enabled=True),
        Lane(lane_number=5, color='orange', enabled=True),
        Lane(lane_number=6, color="white", enabled=True)
    ]

@pytest.fixture
def test_drivers():
     return[
        DriverWithLane(id=1, driver_name='Driver AA', completed_races=18, lane1_count=3, lane2_count=3, lane3_count=3, lane4_count=3, lane5_count=3, lane6_count=3),
        DriverWithLane(id=2, driver_name='Driver BB', completed_races=18, lane1_count=3, lane2_count=3, lane3_count=3, lane4_count=3, lane5_count=3, lane6_count=3),
        DriverWithLane(id=3, driver_name='Driver CC', completed_races=18, lane1_count=3, lane2_count=3, lane3_count=3, lane4_count=3, lane5_count=3, lane6_count=3),
        DriverWithLane(id=4, driver_name='Driver DD', completed_races=18, lane1_count=3, lane2_count=3, lane3_count=3, lane4_count=3, lane5_count=3, lane6_count=3),
        DriverWithLane(id=5, driver_name='Driver EE', completed_races=18, lane1_count=3, lane2_count=3, lane3_count=3, lane4_count=3, lane5_count=3, lane6_count=3),
        DriverWithLane(id=6, driver_name='Driver FF', completed_races=18, lane1_count=3, lane2_count=3, lane3_count=3, lane4_count=3, lane5_count=3, lane6_count=3),
        DriverWithLane(id=7, driver_name='Driver GG', completed_races=18, lane1_count=3, lane2_count=3, lane3_count=3, lane4_count=3, lane5_count=3, lane6_count=3),
        DriverWithLane(id=8, driver_name='Driver HH', completed_races=18, lane1_count=3, lane2_count=3, lane3_count=3, lane4_count=3, lane5_count=3, lane6_count=3),
        DriverWithLane(id=9, driver_name='Driver JJ', completed_races=18, lane1_count=3, lane2_count=3, lane3_count=3, lane4_count=3, lane5_count=3, lane6_count=3)
     ]


def assert_common_test_conditions(result, expected_drivers_count, expected_racing_count):
    """
    Common assertions used across multiple tests
    
    Args:
        result: The NextRaceSetup result to test
        expected_drivers_count: Total number of drivers that should be accounted for
        expected_racing_count: Number of drivers expected to be racing
    """
    racing_drivers_count = len([d for d in result.lane_assignments if d.id > 0])
    assert expected_drivers_count == racing_drivers_count + len(result.other_drivers), "All drivers should be accounted for"
    assert len(result.lane_assignments) == 6, "Should still return all 6 lanes"
    assert racing_drivers_count == expected_racing_count, f"Should have {expected_racing_count} drivers racing"



def test_only_one_driver_is_racing(test_lanes, test_drivers):
    drivers = test_drivers[:1]  # Only one driver racing
    result = assign_drivers_to_lanes(drivers, test_lanes)
    assert_common_test_conditions(result, len(drivers), 1)
    assert any(d.id == 1 for d in result.lane_assignments), "Driver A should be racing in one of the lanes"
    assert len(result.other_drivers) == 0, "No drivers should be not racing"


def test_one_racing_one_sitting_out(test_lanes, test_drivers):
    drivers = test_drivers[:2]  # Only 2 drivers racing
    drivers[1].sit_out_next_race = True  # Mark the second driver as sitting out
    result = assign_drivers_to_lanes(drivers, test_lanes)
    assert_common_test_conditions(result, len(drivers), 1)
    pprint(result)
    assert any(d.id == 1 for d in result.lane_assignments), "Driver A should be racing in one of the lanes"
    assert result.other_drivers[0].id == 2, "Driver B should be not racing (sitting out)"


def test_prioritise_less_completed_races(test_lanes, test_drivers):
    drivers = list(test_drivers)    #create a copy
    # 4 drivers have raced more frequently than the 18 average, but one of them will still need to race to fill the lanes
    drivers[0].completed_races = 20     # Driver A, id=1
    drivers[2].completed_races = 20     # Driver C, id=3
    drivers[4].completed_races = 20     # Driver E, id=5
    drivers[6].completed_races = 20     # Driver G, id=7
    result = assign_drivers_to_lanes(drivers, test_lanes)
    assert_common_test_conditions(result, len(drivers), 6)

    potentially_racing_ids = {1, 3, 5, 7}       # Drivers A, C, E, G
    definitely_racing_ids = {2, 4, 6, 8, 9}     # all those who only raced 18 races
    all_possible_racing_ids = potentially_racing_ids | definitely_racing_ids

    # Check all other_drivers are in the set of all possible racing IDs
    assert all(d.id in all_possible_racing_ids for d in result.lane_assignments), "Only expected drivers should be racing"
    
    # Check that every ID in definitely_racing_ids is present in result.lane_assignments
    assert all(id in {d.id for d in result.lane_assignments} for id in definitely_racing_ids), "Some drivers will definitely be racing"



def test_all_drivers_sitting_out(test_lanes, test_drivers):
    # Create a copy of test_drivers
    drivers = list(test_drivers)
    
    # Set all drivers to sit out next race
    for driver in drivers:
        driver.sit_out_next_race = True
        
    result = assign_drivers_to_lanes(drivers, test_lanes)
    assert_common_test_conditions(result, len(drivers), 0)
    
    assert all(d.id == 0 for d in result.lane_assignments), "All lanes should have empty drivers"
    
    driver_ids = {d.id for d in drivers}
    other_driver_ids = {d.id for d in result.other_drivers}
    assert driver_ids == other_driver_ids, "All drivers should be in other_drivers"

    assert all(d.sit_out_next_race for d in result.other_drivers), "All other drivers should have sit_out_next_race=True"


# all lanes disabled
def test_all_lanes_disabled(test_lanes, test_drivers):
    drivers = list(test_drivers)
    
    for lane in test_lanes:
        lane.enabled = False
        
    result = assign_drivers_to_lanes(drivers, test_lanes)
    assert_common_test_conditions(result, len(drivers), 0)
    
    assert all(d.id == 0 for d in result.lane_assignments), "All lanes should have empty drivers"
    
    driver_ids = {d.id for d in drivers}
    other_driver_ids = {d.id for d in result.other_drivers}
    assert driver_ids == other_driver_ids, "All drivers should be in other_drivers"


# individual lanes disabled
def test_single_lane_disabled(test_lanes, test_drivers):
    drivers = list(test_drivers)
    
    # Disable lane 1
    test_lanes[0].enabled = False
    
    result = assign_drivers_to_lanes(drivers, test_lanes)
    assert_common_test_conditions(result, len(drivers), 5)

    pprint(result.lane_assignments)

    # Check that lane 1 is empty
    assert all(d.id == 0 for d in result.lane_assignments if d.lane_number == 1), "Lane 1 should have empty driver"


def test_lane_preference(test_lanes, test_drivers):
    drivers = list(test_drivers)

    # Set lane preferences for each driver
    drivers[1].lane1_count = 0  # Driver B prefers lane 1
    drivers[2].lane2_count = 0  # Driver C prefers lane 2
    drivers[5].lane3_count = 0  # Driver F prefers lane 3
    drivers[6].lane4_count = 0  # Driver G prefers lane 4
    drivers[7].lane5_count = 0  # Driver H prefers lane 5
    drivers[8].lane6_count = 0  # Driver J prefers lane 6

    # And ensure those drivers get picked first
    drivers[1].completed_races = 16
    drivers[2].completed_races = 16
    drivers[5].completed_races = 16
    drivers[6].completed_races = 16
    drivers[7].completed_races = 16
    drivers[8].completed_races = 16

    result = assign_drivers_to_lanes(drivers, test_lanes)
    assert_common_test_conditions(result, len(drivers), 6)

    # Check that each driver is in their preferred lane
    assert result.lane_assignments[0].id == 2, "Driver B should be in lane 1"
    assert result.lane_assignments[1].id == 3, "Driver C should be in lane 2"
    assert result.lane_assignments[2].id == 6, "Driver F should be in lane 3"
    assert result.lane_assignments[3].id == 7, "Driver G should be in lane 4"
    assert result.lane_assignments[4].id == 8, "Driver H should be in lane 5"
    assert result.lane_assignments[5].id == 9, "Driver J should be in lane 6"

    #Check the driver names - to make sure we are not just using first_name, but the name which we will calculate
    assert result.lane_assignments[0].driver_name == "Driver BB"
    assert result.lane_assignments[1].driver_name == "Driver CC"
    assert result.lane_assignments[2].driver_name == "Driver FF"
    assert result.lane_assignments[3].driver_name == "Driver GG"
    assert result.lane_assignments[4].driver_name == "Driver HH"
    assert result.lane_assignments[5].driver_name == "Driver JJ"


# ── Disqualification (per-session sit-out limit) ──────────────────────

def test_disqualified_driver_excluded_from_lanes(test_lanes, test_drivers):
    """A disqualified driver is treated like sitting out: never assigned a lane, always
    pushed to other_drivers — even with a free lane available."""
    drivers = test_drivers[:6]
    drivers[2].disqualified = True  # Driver CC (id=3) is out of the session
    result = assign_drivers_to_lanes(drivers, test_lanes)

    assert all(d.id != 3 for d in result.lane_assignments), "Disqualified driver should not race"
    assert any(d.id == 3 for d in result.other_drivers), "Disqualified driver should be in other_drivers"
    # 5 remaining drivers fill 5 of the 6 lanes.
    assert_common_test_conditions(result, len(drivers), 5)


def test_disqualified_excluded_from_balanced_selection(test_lanes, test_drivers):
    """select_balanced_race_drivers ignores disqualified drivers when picking a race."""
    drivers = test_drivers[:6]
    for d in drivers:
        d.completed_races = 0
    drivers[0].disqualified = True  # id=1 out

    session = make_session(races_per_driver=2)
    selected, complete = select_balanced_race_drivers(session, drivers, test_lanes)

    assert not complete
    assert all(d.id != 1 for d in selected), "Disqualified driver must never be selected"


def test_schedule_refills_after_disqualification(test_lanes, test_drivers):
    """The user's scenario: with a driver removed from the session, the remaining schedule
    covers exactly the active drivers' outstanding races and never schedules the DQ'd one.
    6 drivers, target 2, all fresh, one DQ'd -> 5 drivers x 2 slots = 10 over 6 lanes =>
    two races of 5, and each active driver races exactly twice."""
    drivers = test_drivers[:6]
    for d in drivers:
        d.completed_races = 0
    drivers[0].disqualified = True  # id=1 out

    session = make_session(races_per_driver=2)
    schedule = build_session_schedule(session, drivers, test_lanes)

    scheduled_ids = [la.id for setup in schedule for la in setup.lane_assignments if la.id != 0]
    assert 1 not in scheduled_ids, "Disqualified driver must not appear in the schedule"

    appearances = Counter(scheduled_ids)
    active_ids = {d.id for d in drivers if not d.disqualified}
    assert set(appearances) == active_ids, "Every active driver should be scheduled"
    assert all(appearances[i] == 2 for i in active_ids), "Each active driver races exactly twice"
    assert len(schedule) == 2, "10 slots over 6 lanes should be two balanced races"


def test_disqualified_not_scheduled_even_when_under_target(test_lanes, test_drivers):
    """A DQ'd driver who is behind on races is still not given make-up races."""
    drivers = test_drivers[:6]
    for d in drivers:
        d.completed_races = 2
    drivers[0].disqualified = True
    drivers[0].completed_races = 0  # behind, but disqualified

    session = make_session(races_per_driver=3)
    schedule = build_session_schedule(session, drivers, test_lanes)

    scheduled_ids = [la.id for setup in schedule for la in setup.lane_assignments if la.id != 0]
    assert 1 not in scheduled_ids, "Disqualified driver gets no make-up races"



def test_regenerate_during_running_race_does_not_reschedule_it(test_lanes, test_drivers):
    """Regenerating while a race is on track: its drivers have already got that race, so
    they must not be scheduled for it again. 6 drivers, target 1, all 6 in the running
    race -> nothing left to schedule."""
    drivers = test_drivers[:6]
    for d in drivers:
        d.completed_races = 0
    running = [(d.id, lane) for lane, d in enumerate(drivers, start=1)]

    session = make_session(races_per_driver=1)
    schedule = build_session_schedule(session, count_running_race(drivers, running), test_lanes)

    assert schedule == [], "The running race already covers every driver's target"


def test_count_running_race_counts_race_and_lane_without_mutating(test_drivers):
    drivers = test_drivers[:2]
    counted = count_running_race(drivers, [(1, 4)])

    assert counted[0].completed_races == 19 and counted[0].lane4_count == 4
    assert counted[0].session_lane4_count == 1 and counted[0].last_lane == 4
    assert counted[1].completed_races == 18, "Drivers not in the running race are unchanged"
    assert drivers[0].completed_races == 18, "Input must not be mutated"


# ── Lane fairness: drivers swap lane (car) from race to race (#144) ───

def only_lanes(test_lanes, *numbers):
    for lane in test_lanes:
        lane.enabled = lane.lane_number in numbers
    return test_lanes


def lane_of(result, driver_id):
    return next(s.lane_number for s in result.lane_assignments if s.id == driver_id)


def test_driver_does_not_repeat_last_lane(test_lanes, test_drivers):
    """Two drivers, two lanes, equal counts everywhere: whoever had lane 1 last time
    gets lane 2 now, every time (not just when the shuffle happens to suit)."""
    lanes = only_lanes(test_lanes, 1, 2)
    a, b = test_drivers[0], test_drivers[1]
    a.last_lane, b.last_lane = 1, 2
    for _ in range(50):
        result = assign_drivers_to_lanes([a, b], lanes)
        assert lane_of(result, a.id) == 2 and lane_of(result, b.id) == 1


def test_whole_race_assignment_beats_lane_by_lane(test_lanes, test_drivers):
    """X doesn't mind which lane; Y has used lane 2 a lot. Picking lane 1 first, the old
    lane-by-lane pass could give it to X and leave Y on lane 2 again. Choosing for the
    whole race always puts Y on lane 1."""
    lanes = only_lanes(test_lanes, 1, 2)
    x, y = test_drivers[0], test_drivers[1]
    y.session_lane2_count = 5
    for _ in range(50):
        result = assign_drivers_to_lanes([x, y], lanes)
        assert lane_of(result, y.id) == 1


def test_last_lane_now_turned_off_is_harmless(test_lanes, test_drivers):
    """A last lane that is now off weighs on neither enabled lane: with everything else
    equal, both come up."""
    lanes = only_lanes(test_lanes, 1, 2)
    d = test_drivers[0]
    d.last_lane = 4
    seen = {lane_of(assign_drivers_to_lanes([d], lanes), d.id) for _ in range(60)}
    assert seen == {1, 2}


def test_session_counts_come_before_meeting_counts(test_lanes, test_drivers):
    """The session's lane use decides (that's the car this session); the meeting's only
    breaks a tie."""
    lanes = only_lanes(test_lanes, 1, 2)
    d = test_drivers[0]
    d.session_lane1_count, d.session_lane2_count = 0, 1
    d.lane1_count, d.lane2_count = 9, 1  # lane 1 heavily used in earlier sessions
    for _ in range(20):
        assert lane_of(assign_drivers_to_lanes([d], lanes), d.id) == 1


def test_meeting_counts_break_a_session_tie(test_lanes, test_drivers):
    lanes = only_lanes(test_lanes, 1, 2)
    d = test_drivers[0]
    d.lane1_count, d.lane2_count = 4, 2
    for _ in range(20):
        assert lane_of(assign_drivers_to_lanes([d], lanes), d.id) == 2


def test_schedule_alternates_lanes_for_drivers_in_consecutive_races(test_lanes, test_drivers):
    """The test-session complaint: a driver racing race after race kept the same car.
    Two drivers on two lanes for four races must swap every race."""
    lanes = only_lanes(test_lanes, 1, 2)
    drivers = test_drivers[:2]
    for d in drivers:
        d.completed_races = 0
    schedule = build_session_schedule(make_session(races_per_driver=4), drivers, lanes)

    assert len(schedule) == 4
    for driver in drivers:
        used = [lane_of(setup, driver.id) for setup in schedule]
        assert all(a != b for a, b in zip(used, used[1:])), f"driver {driver.id} repeated a lane: {used}"


def test_full_schedule_gives_every_driver_every_lane_once(test_lanes, test_drivers):
    """Six drivers, six lanes, six races: each driver drives each lane (car) exactly once."""
    drivers = test_drivers[:6]
    for d in drivers:
        d.completed_races = 0
    schedule = build_session_schedule(make_session(races_per_driver=6), drivers, test_lanes)

    assert len(schedule) == 6
    for driver in drivers:
        used = [lane_of(setup, driver.id) for setup in schedule]
        assert sorted(used) == [1, 2, 3, 4, 5, 6], f"driver {driver.id} lanes: {used}"


# --- keep_queued_lanes (#142): a rebuilt queue mustn't shuffle drivers who haven't moved ---

def _setup(lane_by_driver):
    from responsemodel import NextRaceSetup
    slots = [DriverWithLane(id=d, lane_number=n) for d, n in lane_by_driver.items()]
    return NextRaceSetup(lane_assignments=slots, other_drivers=[])


def _lanes(setup):
    return {la.id: la.lane_number for la in setup.lane_assignments}


def test_drivers_keep_their_old_lanes():
    setup = keep_queued_lanes(_setup({1: 1, 2: 2, 3: 3}), {1: 3, 2: 1, 3: 2})
    assert _lanes(setup) == {1: 3, 2: 1, 3: 2}


def test_new_driver_takes_the_lane_left_by_a_removed_one():
    # Driver 2 was removed and 9 added: 1 and 3 stay put, 9 gets the freed lane.
    setup = keep_queued_lanes(_setup({1: 1, 9: 2, 3: 3}), {1: 3, 2: 1, 3: 2})
    assert _lanes(setup) == {1: 3, 3: 2, 9: 1}


def test_old_lane_not_used_by_this_race_is_not_forced():
    # Lane 5 isn't one of this race's lanes (e.g. since disabled), so driver 1 is re-planned.
    setup = keep_queued_lanes(_setup({1: 1, 2: 2}), {1: 5, 2: 2})
    assert _lanes(setup) == {1: 1, 2: 2}


def test_no_previous_lanes_leaves_the_plan_alone():
    setup = keep_queued_lanes(_setup({1: 4, 2: 2}), {})
    assert _lanes(setup) == {1: 4, 2: 2}


def test_rebuilt_first_race_avoids_each_drivers_last_lane(test_lanes):
    """Review of #152: the old queue head's lanes are not kept if a driver's last race (from
    the DB) was on that lane."""
    lanes = [la.model_copy(update={'enabled': la.lane_number <= 3}) for la in test_lanes]
    drivers = [DriverWithLane(id=i, driver_name=f'D{i}', last_lane=i, completed_races=1) for i in (1, 2, 3)]
    first = build_session_schedule(make_session(races_per_driver=2), drivers, lanes,
                                   [{1: 1, 2: 2, 3: 3}])[0]
    for la in first.lane_assignments:
        if la.id:
            assert la.lane_number != la.id


def test_rebuilt_schedule_never_repeats_a_lane_back_to_back(test_lanes):
    """#142 review: keeping old lanes must be planned in, or a driver can land on the same
    lane (the same car) in two races running (#144)."""
    import random
    lanes = [la.model_copy(update={'enabled': la.lane_number <= 3}) for la in test_lanes]
    session = make_session(races_per_driver=4)

    def fresh(n):
        return [DriverWithLane(id=i, driver_name=f'D{i}', random_value=random.random()) for i in range(1, n + 1)]

    def lanes_of(setup):
        return {la.id: la.lane_number for la in setup.lane_assignments if la.id != 0}

    for _ in range(100):
        before = [lanes_of(s) for s in build_session_schedule(session, fresh(5), lanes)]
        after = [lanes_of(s) for s in build_session_schedule(session, fresh(4), lanes, before)]
        for prev, nxt in zip(after, after[1:]):
            for driver, lane in nxt.items():
                assert prev.get(driver) != lane


# --- race numbering (#148) ---------------------------------------------------------
from datetime import datetime, timezone
from next_race import plan_race_numbers


def _t(h):
    return datetime(2026, 1, 1, h, tzinfo=timezone.utc)


def test_race_numbers_close_gaps_and_repeats():
    # session 4 on the Pi: two "Race 2"s, no Race 1
    rows = [(23, 'NotStarted', 2, None, None), (24, 'NotStarted', 2, None, None),
            (25, 'NotStarted', 3, None, None)]
    assert plan_race_numbers(rows) == {23: 1, 24: 2, 25: 3}


def test_race_numbers_ran_before_queued_and_abandoned_left_out():
    rows = [(1, 'Finished', 1, _t(9), None), (2, 'Abandoned', 2, _t(10), None),
            (3, 'Running', 2, _t(11), 2), (4, 'NotStarted', 3, None, None)]
    assert plan_race_numbers(rows) == {1: 1, 3: 2, 4: 3}


def test_restart_replacement_goes_ahead_of_same_numbered_queue():
    rows = [(1, 'Finished', 1, _t(9), None), (9, 'NotStarted', 2, None, 2),
            (3, 'NotStarted', 2, None, None)]
    assert plan_race_numbers(rows) == {1: 1, 9: 2, 3: 3}


def test_new_race_without_number_goes_last():
    rows = [(5, 'NotStarted', 1, None, None), (6, 'NotStarted', None, None, None)]
    assert plan_race_numbers(rows) == {5: 1, 6: 2}


def test_races_that_ran_keep_their_number_even_with_no_start_time():
    # sample data, and a race ended during the start lights, have started_at NULL
    rows = [(1, 'Finished', 1, None, None), (2, 'Finished', 2, None, None),
            (3, 'Running', 3, _t(9), None), (4, 'NotStarted', 4, None, None)]
    assert plan_race_numbers(rows) == {1: 1, 2: 2, 3: 3, 4: 4}
    rows = [(1, 'Finished', 1, _t(8), None), (2, 'Finished', 2, _t(9), None),
            (3, 'Finished', 3, None, None), (4, 'Running', 4, _t(10), None)]
    assert plan_race_numbers(rows) == {1: 1, 2: 2, 3: 3, 4: 4}


# ── Editing the next race from RaceControl (#143) ───

def _fresh(test_drivers, n, **kw):
    """The first n drivers, none raced, with any fields in kw set on each."""
    drivers = test_drivers[:n]
    for d in drivers:
        d.completed_races = 0
        for k in [f'lane{i}_count' for i in range(1, 7)]:
            setattr(d, k, 0)
        for k, v in kw.items():
            setattr(d, k, v)
    return drivers


def _ids(setup):
    return [la.id for la in setup.lane_assignments if la.id != 0]


def _lanes_used(setup):
    return {la.lane_number for la in setup.lane_assignments if la.id != 0}


# choose_refill_driver

def test_refill_takes_the_driver_with_fewest_races(test_drivers):
    drivers = _fresh(test_drivers, 4)
    drivers[0].completed_races = 2
    drivers[1].completed_races = 1
    drivers[2].completed_races = 1
    drivers[3].completed_races = 3
    # 2 and 3 are level on one race; the SQL's order breaks the tie before lane cost does.
    assert choose_refill_driver(drivers, 1, set(), None).id in (2, 3)


def test_refill_among_level_drivers_prefers_the_lane_that_suits(test_drivers):
    drivers = _fresh(test_drivers, 3)
    drivers[0].last_lane = 4          # just raced on 4
    drivers[1].session_lane4_count = 2  # has used 4 a lot this session
    assert choose_refill_driver(drivers, 4, set(), None).id == 3


def test_refill_skips_excluded_sitting_out_and_disqualified(test_drivers):
    drivers = _fresh(test_drivers, 5)
    drivers[1].sit_out_next_race = True
    drivers[2].disqualified = True
    # 1 is in the race or was withdrawn from it, 2 sits out, 3 is disqualified.
    assert choose_refill_driver(drivers, 1, {1}, None).id == 4
    assert choose_refill_driver(drivers[:3], 1, {1}, None) is None


def test_refill_never_returns_the_driver_just_sat_out(test_drivers):
    drivers = _fresh(test_drivers, 2)
    assert choose_refill_driver(drivers, 1, {1}, None).id == 2
    assert choose_refill_driver(drivers, 1, {1, 2}, None) is None


def test_refill_skips_drivers_who_have_their_races(test_drivers):
    drivers = _fresh(test_drivers, 3)
    drivers[0].completed_races = 2
    drivers[1].completed_races = 2
    assert choose_refill_driver(drivers, 1, set(), 2).id == 3
    drivers[2].completed_races = 2
    assert choose_refill_driver(drivers, 1, set(), 2) is None


def test_refill_counts_the_running_race(test_drivers):
    drivers = _fresh(test_drivers, 2)
    drivers[0].completed_races = 1
    # Driver 1 has one finished race and is running another: two, which is their quota.
    assert choose_refill_driver(drivers, 3, set(), 2, running_lineup=[(1, 2)]).id == 2
    assert choose_refill_driver(drivers[:1], 3, set(), 2, running_lineup=[(1, 2)]) is None


def test_refill_with_no_quota_is_unlimited(test_drivers):
    drivers = _fresh(test_drivers, 1)
    drivers[0].completed_races = 50
    assert choose_refill_driver(drivers, 1, set(), None).id == 1


def test_refill_does_not_mutate_its_input(test_drivers):
    drivers = _fresh(test_drivers, 2)
    choose_refill_driver(drivers, 1, set(), 3, running_lineup=[(1, 1)])
    assert drivers[0].completed_races == 0 and drivers[0].lane1_count == 0


# plan_queue_behind_head

def _head(drivers, lanes):
    return [(d.id, n) for d, n in zip(drivers, lanes)]


def _totals(head_lineup, schedule):
    """races per driver across the (already edited) head and the planned queue."""
    return Counter([i for i, _ in head_lineup] + [i for s in schedule for i in _ids(s)])


def test_queue_behind_head_covers_every_drivers_target(test_lanes, test_drivers):
    drivers = _fresh(test_drivers, 8)
    head = _head(drivers[:6], [1, 2, 3, 4, 5, 6])
    schedule = plan_queue_behind_head(make_session(2), drivers, [], head, test_lanes)
    assert _totals(head, schedule) == Counter({d.id: 2 for d in drivers})


def test_head_drivers_are_not_scheduled_for_the_head_again(test_lanes, test_drivers):
    drivers = _fresh(test_drivers, 6)
    head = _head(drivers, [1, 2, 3, 4, 5, 6])
    assert plan_queue_behind_head(make_session(1), drivers, [], head, test_lanes) == []


def test_lane_turned_off_is_unused_behind_the_head(test_lanes, test_drivers):
    """The reported bug: a lane switched off in the head race stayed in use further back."""
    drivers = _fresh(test_drivers, 9)
    only_lanes(test_lanes, 1, 2, 3, 4, 5)       # lane 6 just turned off
    head = _head(drivers[:5], [1, 2, 3, 4, 5])  # its driver is back in the queue
    schedule = plan_queue_behind_head(make_session(2), drivers, [], head, test_lanes)
    assert schedule
    assert all(6 not in _lanes_used(s) for s in schedule)
    assert _totals(head, schedule) == Counter({d.id: 2 for d in drivers})


def test_all_lanes_are_used_behind_the_head(test_lanes, test_drivers):
    drivers = _fresh(test_drivers, 9)
    head = _head(drivers[:6], [1, 2, 3, 4, 5, 6])
    schedule = plan_queue_behind_head(make_session(2), drivers, [], head, test_lanes)
    assert any(6 in _lanes_used(s) for s in schedule)
    assert _totals(head, schedule) == Counter({d.id: 2 for d in drivers})


def test_driver_sat_out_of_the_head_is_owed_a_make_up_race(test_lanes, test_drivers):
    drivers = _fresh(test_drivers, 7)
    # Driver 1 sat out; driver 7 was brought in on their lane.
    head = _head([drivers[6]] + drivers[1:6], [1, 2, 3, 4, 5, 6])
    schedule = plan_queue_behind_head(make_session(2), drivers, [], head, test_lanes)
    totals = _totals(head, schedule)
    assert totals == Counter({d.id: 2 for d in drivers})
    assert totals[1] == 2, "the driver who sat out still gets all their races"


def test_sat_out_driver_with_nobody_to_fill_the_lane(test_lanes, test_drivers):
    """Six drivers, one sits out and the lane stays empty: they race it later instead."""
    drivers = _fresh(test_drivers, 6)
    head = _head(drivers[1:], [2, 3, 4, 5, 6])
    schedule = plan_queue_behind_head(make_session(1), drivers, [], head, test_lanes)
    assert [_ids(s) for s in schedule] == [[1]]


def test_refill_driver_loses_a_later_race(test_lanes, test_drivers):
    """A driver brought into the head is taken off the end of their own queue, so nobody
    races more than races_per_driver (the extra points a first review found)."""
    drivers = _fresh(test_drivers, 7)
    head = _head([drivers[6]] + drivers[1:6], [1, 2, 3, 4, 5, 6])
    schedule = plan_queue_behind_head(make_session(3), drivers, [], head, test_lanes)
    assert max(_totals(head, schedule).values()) == 3


def test_running_race_is_counted_too(test_lanes, test_drivers):
    drivers = _fresh(test_drivers, 6)
    running = [(d.id, n) for d, n in zip(drivers, range(1, 7))]
    head = _head(drivers, [1, 2, 3, 4, 5, 6])
    schedule = plan_queue_behind_head(make_session(2), drivers, running, head, test_lanes)
    assert schedule == [], "running + head are each driver's two races"


def test_no_races_per_driver_means_no_queue_to_plan(test_lanes, test_drivers):
    drivers = _fresh(test_drivers, 8)
    head = _head(drivers[:6], [1, 2, 3, 4, 5, 6])
    assert plan_queue_behind_head(make_session(None), drivers, [], head, test_lanes) == []


def test_disqualified_driver_gets_no_races_behind_the_head(test_lanes, test_drivers):
    drivers = _fresh(test_drivers, 8)
    drivers[7].disqualified = True
    head = _head(drivers[:6], [1, 2, 3, 4, 5, 6])
    schedule = plan_queue_behind_head(make_session(2), drivers, [], head, test_lanes)
    assert 8 not in {i for s in schedule for i in _ids(s)}


def test_previous_lanes_are_accepted_and_change_no_totals(test_lanes, test_drivers):
    """Lane keeping itself is keep_queued_lanes' job (tested above); here the old queue
    only has to leave every driver's number of races alone."""
    drivers = _fresh(test_drivers, 8)
    head = _head(drivers[:6], [1, 2, 3, 4, 5, 6])
    first = plan_queue_behind_head(make_session(2), drivers, [], head, test_lanes)
    previous = [{la.id: la.lane_number for la in s.lane_assignments if la.id != 0} for s in first]
    again = plan_queue_behind_head(make_session(2), drivers, [], head, test_lanes, previous)
    assert _totals(head, again) == Counter({d.id: 2 for d in drivers})


def test_planning_does_not_mutate_the_drivers(test_lanes, test_drivers):
    drivers = _fresh(test_drivers, 8)
    head = _head(drivers[:6], [1, 2, 3, 4, 5, 6])
    plan_queue_behind_head(make_session(2), drivers, [], head, test_lanes)
    assert all(d.completed_races == 0 and d.lane1_count == 0 for d in drivers)


def test_laggard_sets_the_number_of_races_so_the_tail_is_not_tiny(test_drivers):
    """One driver far behind (a long sit-out) owes 6 races, so at least 6 races are needed.
    Sizing by slots alone (25 over 5 lanes = 5 races) left a 4-race and then a 1-driver
    final race; the fewest races must be max(ceil(slots / lanes), most any driver owes), and
    they must stay level: 5,4,4,4,4,4."""
    lanes = [Lane(lane_number=n, color='c', enabled=True) for n in range(1, 6)]
    done = [0, 1, 1, 4, 4, 4, 5, 5, 5]
    drivers = test_drivers[:9]
    for d, n in zip(drivers, done):
        d.completed_races = n
    schedule = build_session_schedule(make_session(races_per_driver=6), drivers, lanes)

    sizes = [sum(1 for la in s.lane_assignments if la.id != 0) for s in schedule]
    assert len(schedule) == 6
    assert max(sizes) - min(sizes) <= 1, sizes
    appearances = Counter(la.id for s in schedule for la in s.lane_assignments if la.id != 0)
    assert all(appearances[d.id] == 6 - n for d, n in zip(drivers, done))


def test_races_needed_counts_the_driver_who_owes_most():
    from next_race import races_needed
    assert races_needed(25, 5, 6) == 6   # 25 seats fit in 5 races, but one driver owes 6
    assert races_needed(25, 5, 4) == 5
    assert races_needed(0, 5, 0) == 0
