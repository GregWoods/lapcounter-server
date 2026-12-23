import time
import uuid

import pytest
from lap_clock import ClockAnchors, Crossing, TIMING_ANCHORED, TIMING_COUNTER, TIMING_FROM_GO
from race_manager import (CROSSING_BASELINE, CROSSING_COUNTED, CROSSING_YELLOW_FLAG,
                          CROSSING_START_LINE, CROSSING_TOO_SHORT, RaceManager)

# Lights-out on lapdata's monotonic clock, and the Layer 1 clock the cars run on. The
# anchor is set up so counter 0 lands exactly on GO, which makes at(t) below read as
# "t seconds after lights-out" on both clocks at once.
GO = 1000.0
CLOCK = 'test:1'


def at(seconds_after_go, clock=CLOCK, late=0.0):
    """A crossing `seconds_after_go` after lights-out, reported `late` seconds after it
    happened. The lateness is exactly what must NOT end up in a lap time."""
    return Crossing(clock=clock,
                    counter_ms=round(seconds_after_go * 1000),
                    arrival=GO + seconds_after_go + late)


def make_lineup(n=3):
    """lane_assignments for lanes 1..n, driver_id = lane, named DriverN, in carN.jpg."""
    return [
        {'id': lane, 'driver_name': f'Driver{lane}', 'lane_number': lane, 'car_picture': f'car{lane}.jpg'}
        for lane in range(1, n + 1)
    ]


def new_race(target_laps=3, count_first_crossing=False, n_drivers=3, session_type='Points',
             race_duration_seconds=None, session_drivers=None, anchors=None,
             safety_car_power_pct=40, yellow_lap_penalty_laps=0):
    # A perfect anchor by default: counter 0 exactly at GO, so at(t) reads as t seconds
    # of lap time. Tests that care about anchor error build their own and pass it in.
    if anchors is None:
        anchors = ClockAnchors()
        anchors.observe(CLOCK, 0, GO)
    race = RaceManager(anchors)
    race.load_lineup(
        race_id=1, race_number=1, target_laps=target_laps,
        lane_assignments=make_lineup(n_drivers),
        count_first_crossing=count_first_crossing,
        session_type=session_type,
        race_duration_seconds=race_duration_seconds,
        session_drivers=session_drivers,
        safety_car_power_pct=safety_car_power_pct,
        yellow_lap_penalty_laps=yellow_lap_penalty_laps,
    )
    race.start(GO)
    return race


# --- No race loaded ---

def test_no_race_loaded_publishes_null_identities():
    """Regression: race_id and race_number must be None, not 0, before a lineup is loaded.

    lapdata publishes race_state whenever asked (the `status` command), including when it
    started against an empty queue and has no race. A 0 there is a race that doesn't exist,
    and every consumer has to know to treat it as falsy. RaceControl used `??`, which only
    falls back on null, so a 0 went through and the title read "No race of 7"."""
    race = RaceManager()
    state = race.to_dict()
    assert state['race_id'] is None
    assert state['race_number'] is None


# --- Discarded first crossing (CLAUDE.md-documented footgun) ---

def test_discarded_first_crossing_not_counted_as_lap():
    race = new_race(count_first_crossing=False)
    assert race.on_lap(1, at(0.5)) == CROSSING_START_LINE
    driver = race.drivers[1]
    assert driver.laps_completed == 0
    assert driver.crossings == 1


def test_discarded_first_crossing_still_sets_last_crossing():
    """Regression test: last_crossing must be set even when the first crossing is
    discarded, or race_time() silently returns 0.0 and position sort falls back to
    lane-number order instead of crossing order."""
    race = new_race(count_first_crossing=False)
    crossing = at(0.5)
    race.on_lap(1, crossing)
    driver = race.drivers[1]
    assert driver.last_crossing == crossing
    assert race.race_time(driver) == pytest.approx(0.5)


def test_count_first_crossing_true_counts_lap_one():
    race = new_race(count_first_crossing=True)
    assert race.on_lap(1, at(5.0)) == CROSSING_COUNTED
    driver = race.drivers[1]
    assert driver.laps_completed == 1
    assert driver.last_lap_time == pytest.approx(5.0)


# --- Lap timing ---

def test_lap_one_timed_from_race_start():
    race = new_race(count_first_crossing=True)
    race.on_lap(1, at(4.5))
    assert race.drivers[1].last_lap_time == pytest.approx(4.5)
    assert race.drivers[1].last_lap_timing == TIMING_FROM_GO


def test_subsequent_laps_timed_from_previous_crossing():
    race = new_race(count_first_crossing=True)
    race.on_lap(1, at(4.5))
    race.on_lap(1, at(9.0))
    driver = race.drivers[1]
    assert driver.laps_completed == 2
    assert driver.last_lap_time == pytest.approx(4.5)
    assert driver.lap_times == [pytest.approx(4.5), pytest.approx(4.5)]


# --- Lap 1 under the minimum lap time (#120) ---

def test_lap_one_under_min_lap_time_is_void_and_lap_one_still_runs_from_lights_out():
    """A car on the line at lights-out crosses almost at once. With the grid in front of
    the line that crossing would end lap 1 — and win fastest lap outright."""
    race = new_race(count_first_crossing=True)
    race.min_lap_time = 3.0
    assert race.on_lap(1, at(0.039)) == CROSSING_TOO_SHORT
    driver = race.drivers[1]
    assert driver.lap_times == []
    assert driver.best_lap_time == pytest.approx(999.999)
    assert race.race_fastest_lap == pytest.approx(999.999)
    assert driver.has_started

    assert race.on_lap(1, at(5.2)) == CROSSING_COUNTED
    assert driver.lap_times == [pytest.approx(5.2)]
    assert driver.last_lap_timing == TIMING_FROM_GO


def test_a_void_lap_one_still_sorts_the_car_as_started():
    """Like the start-line crossing, it takes last_crossing, or race_time() is 0.0 and the
    car sorts on lane number."""
    race = new_race(count_first_crossing=True)
    race.min_lap_time = 3.0
    crossing = at(0.4)
    race.on_lap(2, crossing)
    assert race.drivers[2].last_crossing == crossing
    assert race.race_time(race.drivers[2]) == pytest.approx(0.4)


def test_lap_one_exactly_at_min_lap_time_is_void():
    """Same rule as the phantom filter: a lap equal to the minimum is rejected."""
    race = new_race(count_first_crossing=True)
    race.min_lap_time = 3.0
    assert race.on_lap(1, at(3.0)) == CROSSING_TOO_SHORT
    assert race.on_lap(1, at(8.0)) == CROSSING_COUNTED
    assert race.drivers[1].lap_times == [pytest.approx(8.0)]


def test_lap_one_floor_falls_back_to_lapdatas_default():
    race = new_race(count_first_crossing=True)
    race.default_min_lap_time = 2.0
    assert race.on_lap(1, at(1.5)) == CROSSING_TOO_SHORT


def test_only_lap_one_is_checked_against_min_lap_time():
    """Lap 2 onwards is the phantom filter's job, between two crossings."""
    race = new_race(count_first_crossing=True)
    race.min_lap_time = 3.0
    race.on_lap(1, at(5.0))
    assert race.on_lap(1, at(6.0)) == CROSSING_COUNTED


def test_grid_behind_the_line_is_unchanged_by_min_lap_time():
    race = new_race(count_first_crossing=False)
    race.min_lap_time = 3.0
    assert race.on_lap(1, at(0.2)) == CROSSING_START_LINE
    assert race.on_lap(1, at(5.0)) == CROSSING_COUNTED
    assert race.drivers[1].lap_times == [pytest.approx(5.0)]


def test_a_void_lap_one_is_never_the_session_fastest_lap():
    race = new_race(count_first_crossing=True, session_type='FastestLap',
                    race_duration_seconds=300)
    race.min_lap_time = 3.0
    race.on_lap(1, at(0.039))
    assert race.to_dict()['session_fastest_lap'] is None
    race.on_lap(1, at(5.5))
    assert race.to_dict()['session_fastest_lap'] == pytest.approx(5.5)


def test_discarded_crossing_then_first_real_lap_still_timed_from_lights_out():
    """⚠️ Lap 1 is timed from lights-out in EVERY race, whatever the start grid (Greg,
    2026-09-20). The discard only affects which crossing *ends* lap 1, never the base it
    is timed from: a driver's race begins when the lights go out, not when they happen to
    reach the line. So here lap 1 is lights-out -> the SECOND crossing, part-lap
    included."""
    race = new_race(count_first_crossing=False)
    race.on_lap(1, at(0.5))   # discarded start-line crossing
    race.on_lap(1, at(5.0))   # lap 1: real
    driver = race.drivers[1]
    assert driver.laps_completed == 1
    assert driver.last_lap_time == pytest.approx(5.0)
    assert driver.last_lap_timing == TIMING_FROM_GO


def test_lap_times_ignore_reporting_lateness():
    """The point of the whole counter contract: BLE's Slot characteristic is round-robin
    across 6 cars, so a crossing can be reported up to a rotation (~1.8s on the measured
    hardware) after it happened. None of that jitter may reach a lap time."""
    race = new_race(count_first_crossing=True)
    race.on_lap(1, at(4.5, late=1.7))
    race.on_lap(1, at(9.0, late=0.05))
    driver = race.drivers[1]
    assert driver.lap_times == [pytest.approx(4.5), pytest.approx(4.5)]
    assert driver.last_lap_timing == TIMING_COUNTER


def test_lap_two_onwards_needs_no_anchor_at_all():
    """Lap 2+ is a plain counter subtraction, so a deliberately wrong anchor can't
    touch it. Only lap 1 crosses from Layer 1's clock onto ours."""
    anchors = ClockAnchors()
    anchors.observe(CLOCK, 0, GO + 30)        # 30s out
    race = new_race(count_first_crossing=True, anchors=anchors)
    race.on_lap(1, at(5.0))
    race.on_lap(1, at(9.4))
    assert race.drivers[1].lap_times[-1] == pytest.approx(4.4)


@pytest.mark.parametrize('count_first_crossing', [True, False])
def test_lap_one_always_depends_on_the_anchor(count_first_crossing):
    """Whatever the start grid, lap 1 is measured from lights-out, so it is the one lap
    in every race that crosses from Layer 1's clock onto ours. A deliberately wrong
    anchor shows up in it — which is exactly why layer1_clock exists, and why it matters
    in every race rather than only when the first crossing counts."""
    anchors = ClockAnchors()
    anchors.observe(CLOCK, 0, GO + 30)        # 30s out
    race = new_race(count_first_crossing=count_first_crossing, anchors=anchors)
    if not count_first_crossing:
        race.on_lap(1, at(0.4))               # discarded start-line crossing
    race.on_lap(1, at(5.6))                   # lap 1 either way

    assert race.drivers[1].last_lap_timing == TIMING_FROM_GO
    assert race.drivers[1].last_lap_time == pytest.approx(35.6)


def test_lap_one_error_is_identical_for_every_car():
    """Go is converted onto the counter once per race and frozen, so an anchor that
    improves between two cars' first crossings cannot change their relative lap 1s —
    it can only shift both by the same amount."""
    anchors = ClockAnchors()
    anchors.observe(CLOCK, 0, GO + 0.4)       # 400ms-late first sample
    race = new_race(count_first_crossing=True, n_drivers=2, anchors=anchors)

    race.on_lap(1, at(5.0))
    anchors.observe(CLOCK, 6_000, GO + 6.0)   # a perfect sample lands between the two
    race.on_lap(2, at(6.0))

    lap1, lap2 = race.drivers[1].last_lap_time, race.drivers[2].last_lap_time
    assert lap2 - lap1 == pytest.approx(1.0)  # the true 1.0s gap, undistorted
    assert lap1 == pytest.approx(5.4)         # both carry the same +0.4s anchor error


def test_a_lap_spanning_a_clock_change_is_anchored_and_includes_the_halt():
    """A yellow flag halts the powerbase's counter, so Layer 1 starts a new clock. The
    lap either side of it can't be a counter subtraction, and it keeps the halt in —
    which matches a stopwatch, and makes the lap far too slow to be a fastest lap."""
    anchors = ClockAnchors()
    anchors.observe(CLOCK, 0, GO)
    race = new_race(count_first_crossing=True, anchors=anchors)
    race.on_lap(1, at(5.0))

    after_halt = 'test:2'
    anchors.observe(after_halt, 0, GO + 13.0)     # 8s halted from the 5.0s crossing
    race.on_lap(1, Crossing(clock=after_halt, counter_ms=2_000, arrival=GO + 15.0))

    driver = race.drivers[1]
    # 8s from the last crossing to the new clock's zero (racing, then halted), then 2s
    # of racing on the new clock.
    assert driver.last_lap_time == pytest.approx(10.0)
    assert driver.last_lap_timing == TIMING_ANCHORED


def test_a_physical_power_cycle_mid_race_keeps_lap_times_sane():
    """⚠️ A track short sometimes forces a physical power cycle mid-race (Greg,
    2026-09-20). The powerbase zeroes its timers, so the counter after the cycle is
    SMALLER than the counter before it — the one case that would produce a negative or
    absurd lap time if anything ever subtracted across clocks. ble starts a new clock on
    reconnect (and the counter going backwards would start one anyway), so it can't.

    The spanning lap comes out as wall time including the whole outage, which is what a
    stopwatch would say: the car really did take that long to get round, because it spent
    most of it stationary while the short was fixed. Far too slow to be a fastest lap,
    and one lap is genuinely what it completed.
    """
    anchors = ClockAnchors()
    anchors.observe(CLOCK, 0, GO)
    race = new_race(target_laps=5, count_first_crossing=True, anchors=anchors)
    race.on_lap(1, at(5.0))

    # A 40s outage: power off, short cleared, powerbase back with its timers at zero.
    # The first heartbeat on the new clock anchors its zero to GO + 45.
    after_cycle = 'test:2'
    anchors.observe(after_cycle, 0, GO + 45.0)
    race.on_lap(1, Crossing(clock=after_cycle, counter_ms=3_000, arrival=GO + 48.0))

    driver = race.drivers[1]
    assert driver.last_lap_timing == TIMING_ANCHORED
    assert driver.last_lap_time == pytest.approx(43.0)   # 40s stopped + 3s of racing
    assert driver.laps_completed == 2

    # ...and racing simply continues on the new clock: the next lap is an exact counter
    # subtraction again, with the reset behind it.
    race.on_lap(1, Crossing(clock=after_cycle, counter_ms=8_000, arrival=GO + 53.0))
    assert driver.last_lap_time == pytest.approx(5.0)
    assert driver.last_lap_timing == TIMING_COUNTER
    assert all(lap > 0 for lap in driver.lap_times), driver.lap_times


def test_positions_follow_the_counters_even_when_arrivals_are_out_of_order():
    """Two cars crossing 100ms apart must not be reordered by which car's round-robin
    Slot packet happened to arrive first."""
    race = new_race(target_laps=5, count_first_crossing=True, n_drivers=2)
    race.on_lap(1, at(5.10, late=0.05))    # lane 1 crossed second, reported first
    race.on_lap(2, at(5.00, late=0.30))

    by_lane = {d['lane']: d for d in race.to_dict()['drivers']}
    assert by_lane[2]['position'] == 1
    assert by_lane[1]['position'] == 2


# --- Fastest lap tracking ---

def test_best_lap_and_race_fastest_lap_tracked():
    race = new_race(count_first_crossing=True, n_drivers=2)
    race.on_lap(1, at(5.0))
    race.on_lap(2, at(4.0))
    race.on_lap(1, at(5.0 + 4.5))
    assert race.drivers[1].best_lap_time == pytest.approx(4.5)
    assert race.drivers[2].best_lap_time == pytest.approx(4.0)
    assert race.race_fastest_lap == pytest.approx(4.0)


def test_a_crossing_with_no_recorded_lights_out_does_not_fabricate_a_lap():
    """resume() sets Running without a start(), so a 'resume' sent to a freshly started
    lapdata gets here. A fabricated 0.0s lap would win fastest lap outright and stand for
    the whole session."""
    race = RaceManager(ClockAnchors())
    race.load_lineup(1, 1, 5, make_lineup(1), count_first_crossing=True)
    race.resume()
    assert race.state == 'Running' and race.race_start is None

    assert race.on_lap(1, at(5.0)) == CROSSING_BASELINE
    assert race.drivers[1].laps_completed == 0
    assert race.race_fastest_lap == 999.999

    race.on_lap(1, at(9.5))                      # now there is something to measure from
    assert race.drivers[1].last_lap_time == pytest.approx(4.5)


# --- Ignored crossings ---

def test_on_lap_ignored_when_not_running():
    race = new_race(count_first_crossing=True)
    race.pause()
    updated = race.on_lap(1, at(5.0))
    assert updated is None
    assert race.drivers[1].laps_completed == 0


def test_on_lap_ignored_for_unknown_lane():
    race = new_race(count_first_crossing=True, n_drivers=2)
    updated = race.on_lap(5, at(5.0))
    assert updated is None


def test_on_lap_ignored_once_driver_finished():
    race = new_race(target_laps=1, count_first_crossing=True, n_drivers=2)
    race.on_lap(1, at(5.0))
    assert race.drivers[1].finished is True
    updated = race.on_lap(1, at(10.0))
    assert updated is None
    assert race.drivers[1].laps_completed == 1


# --- Yellow flag (grace period, then power cut) ---

@pytest.mark.parametrize('grace, expected', [(8.0, 8), (7.5, 8), (1, 1)])
def test_yellow_sets_state_and_seconds_left(grace, expected):
    """A whole-second countdown lapdata publishes, not a deadline a display has to
    compare against its own (possibly wrong) clock."""
    race = new_race(count_first_crossing=True)
    race.yellow_grace_seconds = grace
    race.yellow()
    assert race.state == 'Yellow'
    assert race.yellow_seconds_left == expected
    assert race.to_dict()['yellow_seconds_left'] == expected


def test_laps_are_counted_during_yellow():
    """⚠️ Regression (Greg, 2026-09-20): Yellow used to be treated like Paused, so every
    crossing in the grace window was silently thrown away — while the powerbase was still
    at full power and the cars were still racing. The grace period exists so drivers can
    finish the corner and get clear; those are real laps."""
    race = new_race(count_first_crossing=True)
    race.yellow()
    updated = race.on_lap(1, at(5.0))
    assert updated == CROSSING_COUNTED
    assert race.drivers[1].laps_completed == 1
    assert race.drivers[1].last_lap_time == pytest.approx(5.0)


def test_laps_not_counted_once_paused():
    """The power cut is what stops the counting, not the yellow flag."""
    race = new_race(count_first_crossing=True)
    race.yellow()
    race.pause()
    updated = race.on_lap(1, at(5.0))
    assert updated is None
    assert race.drivers[1].laps_completed == 0


def test_laps_count_under_the_safety_car_with_no_penalty():
    """Yellow Flag - Safety Car slows the race but doesn't stop it (Greg, 2026-12-12): a
    lap made under it is a real lap, and is never a yellow-flag penalty."""
    race = new_race(count_first_crossing=True, yellow_lap_penalty_laps=1, safety_car_power_pct=35)
    race.on_lap(1, at(5.0))
    race.safety_car()
    assert race.state == 'SafetyCar'
    assert race.power_pct == 35
    assert race.to_dict()['power_pct'] == 35
    assert race.on_lap(1, at(14.0)) == CROSSING_COUNTED
    assert race.drivers[1].laps_completed == 2
    assert race.drivers[1].last_lap_time == pytest.approx(9.0)
    assert race.drivers[1].penalty_notice is None

    race.resume()
    assert race.state == 'Running' and race.power_pct == 100


def test_a_race_can_finish_under_the_safety_car():
    race = new_race(target_laps=1, count_first_crossing=True, n_drivers=1)
    race.safety_car()
    race.on_lap(1, at(5.0))
    assert race.state == 'Finished'
    assert race.power_pct == 100


def test_a_race_can_finish_during_the_yellow_grace_period():
    """A driver taking the chequered flag before the power cut ends the race there — and
    the countdown must not still be running in the published state."""
    race = new_race(target_laps=1, count_first_crossing=True, n_drivers=1)
    race.yellow()
    race.on_lap(1, at(5.0))
    assert race.drivers[1].finished is True
    assert race.state == 'Finished'
    assert race.yellow_seconds_left is None
    assert race.to_dict()['yellow_seconds_left'] is None


def test_pause_from_yellow_clears_countdown():
    """The grace-expiry timer calls pause() directly (see timestamps_to_lapdata.py's
    _yellow_expiry) — it must land on a clean Paused state, not a stale countdown."""
    race = new_race(count_first_crossing=True)
    race.yellow()
    race.pause()
    assert race.state == 'Paused'
    assert race.yellow_seconds_left is None


def test_resume_from_yellow_clears_countdown():
    """'Resume Now' during the grace window goes straight back to Running, cancelling
    the countdown (the caller is responsible for cancelling the actual timer)."""
    race = new_race(count_first_crossing=True)
    race.yellow()
    race.resume()
    assert race.state == 'Running'
    assert race.yellow_seconds_left is None


# --- Yellow flag power percentages ---

def test_power_pct_through_start_dash_window_pause_resume():
    """The Dash Window is always full power, then a stop: no reduced power (#73)."""
    race = new_race(count_first_crossing=True)
    assert race.power_pct == 100   # start()
    race.yellow()
    assert race.power_pct == 100
    race.pause(from_yellow_expiry=True)
    assert race.power_pct == 0
    assert race.to_dict()['power_pct'] == 0
    race.resume()
    assert race.power_pct == 100


def test_manual_pause_is_always_a_hard_stop():
    race = new_race(count_first_crossing=True, safety_car_power_pct=50)
    race.pause()
    assert race.power_pct == 0


# --- Yellow-flag lap penalty (GPIO-only substitute for a real power cut) ---

def test_lap_penalty_fires_once_after_grace_expiry():
    race = new_race(count_first_crossing=True, yellow_lap_penalty_laps=1)
    race.on_lap(1, at(5.0))
    assert race.drivers[1].laps_completed == 1

    race.yellow()
    race.pause(power_pct=0, from_yellow_expiry=True)
    updated = race.on_lap(1, at(10.0))

    assert updated == CROSSING_YELLOW_FLAG
    assert race.drivers[1].laps_completed == 0    # 1 - penalty(1)
    assert race.drivers[1].lap_times == [pytest.approx(5.0)]   # the void crossing isn't a lap
    assert race.drivers[1].penalty_notice == {'type': 'lap', 'amount': 1}


def test_lap_penalty_does_not_fire_twice_in_the_same_incident():
    race = new_race(count_first_crossing=True, yellow_lap_penalty_laps=1)
    race.on_lap(1, at(5.0))
    race.yellow()
    race.pause(power_pct=0, from_yellow_expiry=True)
    race.on_lap(1, at(10.0))

    updated = race.on_lap(1, at(15.0))
    assert updated == CROSSING_YELLOW_FLAG        # still void, and still recorded
    assert race.drivers[1].laps_completed == 0    # but no second penalty
    assert len(race.pending_penalty_records) == 1


def test_a_yellow_flag_crossing_is_void_even_with_no_penalty_configured():
    """An outcome says why a crossing didn't count, not what it cost (Greg, 2026-10-25):
    with yellow_lap_penalty_laps at 0 (the BLE default) a crossing after the grace is
    still void, it just costs nothing."""
    race = new_race(count_first_crossing=True)
    race.on_lap(1, at(5.0))
    race.yellow()
    race.pause(power_pct=0, from_yellow_expiry=True)

    assert race.on_lap(1, at(10.0)) == CROSSING_YELLOW_FLAG
    driver = race.drivers[1]
    assert driver.laps_completed == 1 and driver.penalty_laps == 0
    assert race.pending_penalty_records == []
    assert driver.penalty_notice is None


def test_a_yellow_flag_first_crossing_gives_the_driver_a_race_time():
    """Without it a car that has plainly started sorts on 0.0 and is never suspended."""
    race = new_race(count_first_crossing=True, yellow_lap_penalty_laps=1)
    race.yellow()
    race.pause(power_pct=0, from_yellow_expiry=True)
    crossing = at(7.0)
    race.on_lap(1, crossing)
    driver = race.drivers[1]
    assert driver.has_started
    assert driver.last_crossing == crossing
    assert race.race_time(driver) == pytest.approx(7.0)


def test_a_lap_penalty_before_any_laps_is_carried_forward():
    """⚠️ Not floored at 0 (Greg, 2026-10-25): the penalty is still owed, and the
    leaderboard shows it as laps remaining above the race length."""
    race = new_race(target_laps=3, count_first_crossing=True, yellow_lap_penalty_laps=5)
    race.yellow()
    race.pause(power_pct=0, from_yellow_expiry=True)
    race.on_lap(1, at(5.0))
    assert race.drivers[1].laps_completed == -5
    by_lane = {d['lane']: d for d in race.to_dict()['drivers']}
    assert by_lane[1]['laps_remaining'] == 8


def test_a_carried_forward_penalty_is_driven_off_before_the_driver_finishes():
    """A driver finishes on the net target, so a penalty charged at 0 laps costs a real
    lap at the end — the floor used to void it, and the leaderboard then showed a win
    that results took away (#86)."""
    race = new_race(target_laps=3, count_first_crossing=True, n_drivers=1,
                    yellow_lap_penalty_laps=1)
    race.yellow()
    race.pause(power_pct=0, from_yellow_expiry=True)
    race.on_lap(1, at(2.0))        # penalty crossing, nothing to take yet
    race.resume()
    for t in (7.0, 12.0, 17.0):
        race.on_lap(1, at(t))
    driver = race.drivers[1]
    assert len(driver.lap_times) == 3 and driver.laps_completed == 2
    assert not driver.finished

    race.on_lap(1, at(22.0))
    assert driver.laps_completed == 3 and driver.finished


def test_the_lap_after_a_penalty_crossing_is_timed_from_the_last_counted_crossing():
    """A penalty crossing is void for timing too (Greg, 2026-10-25): the next lap runs
    from the last counted crossing, across the penalty crossing — a lap of at least two
    trips round the track, so it can never take fastest lap."""
    race = new_race(count_first_crossing=True, yellow_lap_penalty_laps=1)
    race.on_lap(1, at(5.0))        # lap 1, from lights-out
    race.yellow()
    race.pause(power_pct=0, from_yellow_expiry=True)
    race.on_lap(1, at(10.0))       # penalty crossing: 1 - 1 = 0
    assert race.drivers[1].laps_completed == 0

    race.resume()
    race.on_lap(1, at(16.0))
    driver = race.drivers[1]
    assert driver.last_lap_timing == TIMING_COUNTER
    assert driver.last_lap_time == pytest.approx(11.0)   # from 5.0, not the penalty crossing
    assert driver.laps_completed == 1
    assert len(driver.lap_times) == 2


def test_a_penalty_crossing_does_not_move_the_drivers_position_crossing():
    race = new_race(count_first_crossing=True, yellow_lap_penalty_laps=1)
    counted = at(5.0)
    race.on_lap(1, counted)
    race.yellow()
    race.pause(power_pct=0, from_yellow_expiry=True)
    race.on_lap(1, at(10.0))
    assert race.drivers[1].last_crossing == counted


@pytest.mark.parametrize('count_first_crossing', [True, False])
def test_a_penalty_as_the_first_crossing_leaves_lap_1_timed_from_lights_out(count_first_crossing):
    """Greg, 2026-10-25: if the penalty crossing was the driver's first, their first
    counted lap is timed from lights-out. With the grid behind the line the penalty
    crossing was also the start-line part-lap, so the next crossing ends lap 1 — it must
    not be discarded as a second start-line crossing."""
    race = new_race(count_first_crossing=count_first_crossing, yellow_lap_penalty_laps=1)
    race.yellow()
    race.pause(power_pct=0, from_yellow_expiry=True)
    assert race.on_lap(1, at(2.0)) == CROSSING_YELLOW_FLAG
    race.resume()

    assert race.on_lap(1, at(9.0)) == CROSSING_COUNTED
    driver = race.drivers[1]
    assert driver.last_lap_timing == TIMING_FROM_GO
    assert driver.last_lap_time == pytest.approx(9.0)
    assert driver.laps_completed == 0     # 1 counted - 1 penalty


def test_lap_penalty_resets_on_a_new_yellow_flag_incident():
    race = new_race(count_first_crossing=True, yellow_lap_penalty_laps=1)
    race.yellow()
    race.pause(power_pct=0, from_yellow_expiry=True)
    race.on_lap(1, at(5.0))
    assert race.drivers[1].laps_completed == -1    # carried forward

    race.resume()
    race.on_lap(1, at(10.0))   # a real lap
    assert race.drivers[1].laps_completed == 0

    race.yellow()
    race.pause(power_pct=0, from_yellow_expiry=True)
    updated = race.on_lap(1, at(15.0))
    assert updated == CROSSING_YELLOW_FLAG
    assert race.drivers[1].laps_completed == -1    # penalized again, a fresh incident


def test_lap_penalty_never_fires_for_a_manual_pause():
    """A manual, no-grace pause is unrelated to the yellow flag — never eligible for
    the penalty, however the session is configured."""
    race = new_race(count_first_crossing=True, yellow_lap_penalty_laps=1)
    race.on_lap(1, at(5.0))
    race.pause()   # immediate manual pause, not from a yellow-grace expiry
    updated = race.on_lap(1, at(10.0))
    assert updated is None
    assert race.drivers[1].laps_completed == 1


def test_lap_penalty_never_fires_for_fastest_lap_sessions():
    """FastestLap ranks by personal best, so a lap made through a yellow flag is already
    effectively self-penalizing — no extra mechanism needed."""
    race = new_race(count_first_crossing=True, n_drivers=1, session_type='FastestLap',
                     yellow_lap_penalty_laps=1)
    race.yellow()
    race.pause(power_pct=0, from_yellow_expiry=True)
    updated = race.on_lap(1, at(5.0))
    assert updated == CROSSING_YELLOW_FLAG    # void, but never a penalty
    assert race.drivers[1].penalty_laps == 0
    assert race.pending_penalty_records == []


def test_penalty_is_queued_with_the_crossing_that_incurred_it():
    race = new_race(count_first_crossing=True, yellow_lap_penalty_laps=1)
    race.yellow()
    race.pause(power_pct=0, from_yellow_expiry=True)
    crossing = at(5.0)
    before = time.time()
    race.on_lap(1, crossing)

    [record] = race.pending_penalty_records
    penalty_id = record.pop('penalty_id')
    issued_at = record.pop('issued_at')
    assert record == {
        'driver_id': 1, 'penalty_type': 'lap', 'amount': 1,
        'reason': 'yellow_flag_grace_expired',
        'clock': crossing.clock, 'counter_ms': crossing.counter_ms,
    }
    assert uuid.UUID(penalty_id).version == 4
    assert before <= issued_at <= time.time()


def test_every_penalty_gets_its_own_id():
    """#94: penalty_id is race_penalties' dedup key, so two genuine penalties — two
    drivers, or one driver in two yellow-flag incidents — must never share one."""
    race = new_race(count_first_crossing=True, yellow_lap_penalty_laps=1)
    for incident in range(2):
        race.yellow()
        race.pause(power_pct=0, from_yellow_expiry=True)
        race.on_lap(1, at(10.0 + incident * 10))
        race.on_lap(2, at(10.5 + incident * 10))
        race.resume()

    ids = [record['penalty_id'] for record in race.pending_penalty_records]
    assert len(ids) == 4 and len(set(ids)) == 4


def test_penalty_notice_clears_on_resume():
    race = new_race(count_first_crossing=True, yellow_lap_penalty_laps=1)
    race.yellow()
    race.pause(power_pct=0, from_yellow_expiry=True)
    race.on_lap(1, at(5.0))
    assert race.drivers[1].penalty_notice is not None

    race.resume()
    assert race.drivers[1].penalty_notice is None


# --- Chequered flag / race end ---

def test_other_drivers_finish_on_their_next_crossing_after_winner():
    """A driver who has already started (crossed at least once) keeps the race
    open until their next crossing, even after someone else hits the target —
    this is what gives trailing-but-running drivers one more lap."""
    race = new_race(target_laps=2, count_first_crossing=True, n_drivers=2)
    race.on_lap(2, at(5.0))    # driver 2 has started (lap 1)
    race.on_lap(1, at(5.0))
    race.on_lap(1, at(10.0))   # driver 1 wins, finishes
    assert race.drivers[1].finished is True
    assert race.drivers[2].finished is False
    assert race.state == 'Running'                # driver 2 has started, not yet finished

    race.on_lap(2, at(9.0))     # driver 2's next crossing
    assert race.drivers[2].finished is True
    assert race.drivers[2].laps_completed == 2
    assert race.state == 'Finished'


def test_race_ends_when_all_started_drivers_finished():
    race = new_race(target_laps=2, count_first_crossing=True, n_drivers=2)
    race.on_lap(2, at(5.0))    # driver 2 has started
    race.on_lap(1, at(5.0))
    race.on_lap(1, at(10.0))   # driver 1 finishes
    assert race.state == 'Running'                # driver 2 started, hasn't finished yet
    race.on_lap(2, at(9.0))
    assert race.state == 'Finished'


def test_race_ends_when_remaining_drivers_never_started():
    """A driver who never crosses the line at all doesn't block race end."""
    race = new_race(target_laps=1, count_first_crossing=True, n_drivers=2)
    race.on_lap(1, at(5.0))
    assert race.drivers[1].finished is True
    assert race.state == 'Finished'  # driver 2 never started, doesn't block


# --- to_dict / position sorting ---

def test_to_dict_sorted_by_laps_then_started_then_race_time_but_output_sorted_by_lane():
    race = new_race(target_laps=5, count_first_crossing=True, n_drivers=3)
    race.on_lap(1, at(5.0))   # lane 1: 1 lap
    race.on_lap(2, at(5.0))   # lane 2: 1 lap
    race.on_lap(2, at(9.0))   # lane 2: 2 laps (ahead)
    # lane 3 never crosses

    state = race.to_dict()
    by_lane = {d['lane']: d for d in state['drivers']}
    assert by_lane[2]['position'] == 1
    assert by_lane[1]['position'] == 2
    assert by_lane[3]['position'] == 3
    # driver_list itself is sorted back to lane order for React
    assert [d['lane'] for d in state['drivers']] == [1, 2, 3]


def positions(race):
    return {d['lane']: d['position'] for d in race.to_dict()['drivers']}


def test_a_tie_on_laps_is_split_by_race_time():
    race = new_race(target_laps=5, count_first_crossing=True, n_drivers=2)
    race.on_lap(1, at(5.0))
    race.on_lap(2, at(4.8))
    race.on_lap(1, at(10.2))
    race.on_lap(2, at(10.1))   # two laps each; lane 2 got there first
    assert positions(race) == {1: 2, 2: 1}


def test_an_exact_race_time_tie_is_split_by_fastest_lap():
    """Real at BLE's 10 ms resolution (#24)."""
    race = new_race(target_laps=5, count_first_crossing=True, n_drivers=2)
    race.on_lap(1, at(5.0))
    race.on_lap(2, at(4.5))
    race.on_lap(1, at(10.0))   # laps 5.0, 5.0
    race.on_lap(2, at(10.0))   # laps 4.5, 5.5: the faster single lap
    assert positions(race) == {1: 2, 2: 1}


def test_a_complete_tie_falls_back_to_lane_order():
    race = new_race(target_laps=5, count_first_crossing=True, n_drivers=2)
    race.on_lap(2, at(5.0))
    race.on_lap(1, at(5.0))
    assert positions(race) == {1: 1, 2: 2}


def test_a_driver_who_never_started_is_behind_a_penalised_starter():
    """The penalty takes lane 1 to -1 net laps, below lane 2's 0 — but lane 2 never crossed."""
    race = new_race(target_laps=5, count_first_crossing=True, n_drivers=2,
                    yellow_lap_penalty_laps=2)
    race.on_lap(1, at(5.0))
    race.yellow()
    race.pause(from_yellow_expiry=True)
    race.on_lap(1, at(10.0))
    assert race.drivers[1].laps_completed == -1
    assert positions(race) == {1: 1, 2: 2}


def test_a_penalised_driver_drops_behind_on_net_laps():
    race = new_race(target_laps=10, count_first_crossing=True, n_drivers=2,
                    yellow_lap_penalty_laps=1)
    race.on_lap(1, at(5.0))
    race.on_lap(2, at(5.5))
    race.on_lap(1, at(10.0))
    race.on_lap(2, at(11.0))   # two laps each, lane 1 ahead on time
    race.yellow()
    race.pause(from_yellow_expiry=True)
    race.on_lap(1, at(15.0))   # costs lane 1 a lap
    assert positions(race) == {1: 2, 2: 1}


def test_to_dict_standard_fields():
    race = new_race(target_laps=5, count_first_crossing=True, n_drivers=1)
    race.on_lap(1, at(4.321))
    state = race.to_dict()
    assert state['race_id'] == 1
    assert state['state'] == 'Running'
    d = state['drivers'][0]
    assert d['laps_completed'] == 1
    assert d['laps_remaining'] == 4
    assert d['last_lap'] == pytest.approx(4.321)
    assert d['best_lap'] == pytest.approx(4.321)
    assert d['has_started'] is True
    assert d['finished'] is False
    assert d['is_race_fastest_lap'] is True


def test_suspended_flag_set_when_far_behind_leader():
    race = new_race(target_laps=10, count_first_crossing=True, n_drivers=2)
    race.on_lap(1, at(5.0))
    race.on_lap(2, at(5.0))
    race.on_lap(2, at(20.0))   # lane 2 pulls well ahead in race_time

    state = race.to_dict()
    by_lane = {d['lane']: d for d in state['drivers']}
    assert by_lane[1]['suspended'] is True
    assert by_lane[2]['suspended'] is False


def test_driver_never_crossed_not_suspended():
    race = new_race(target_laps=10, count_first_crossing=True, n_drivers=2)
    race.on_lap(2, at(20.0))
    state = race.to_dict()
    by_lane = {d['lane']: d for d in state['drivers']}
    assert by_lane[1]['has_started'] is False
    assert by_lane[1]['suspended'] is False


# --- FastestLap session type ---

def test_fastest_lap_session_target_laps_forced_high():
    race = new_race(target_laps=5, session_type='FastestLap', n_drivers=1)
    assert race.target_laps == 9999


def test_fastest_lap_session_tracks_session_fastest_per_driver():
    race = new_race(count_first_crossing=True, session_type='FastestLap', n_drivers=1)
    race.on_lap(1, at(5.0))
    race.on_lap(1, at(5.0 + 4.0))
    assert race.session_drivers[1]['session_fastest_lap'] == pytest.approx(4.0)


def test_fastest_lap_to_dict_includes_all_session_drivers_sorted_by_best():
    prior = [
        {'driver_id': 9, 'driver_name': 'Bench', 'session_fastest_lap': 3.5},
    ]
    race = new_race(count_first_crossing=True, session_type='FastestLap', n_drivers=1,
                     session_drivers=prior)
    race.on_lap(1, at(5.0))   # Driver1 laps in 5.0s, slower than Bench

    state = race.to_dict()
    assert state['session_type'] == 'FastestLap'
    names_in_order = [d['driver_name'] for d in state['session_drivers']]
    assert names_in_order == ['Bench', 'Driver1']

    bench = next(d for d in state['session_drivers'] if d['driver_name'] == 'Bench')
    assert bench['in_current_race'] is False
    assert bench['lane'] is None

    driver1 = next(d for d in state['session_drivers'] if d['driver_name'] == 'Driver1')
    assert driver1['in_current_race'] is True
    assert driver1['lane'] == 1
    assert driver1['current_race_laps'] == [pytest.approx(5.0)]
    # A car belongs to a race: only a driver in this one has one.
    assert (driver1['car_picture'], bench['car_picture']) == ('car1.jpg', None)


# --- Car pictures ---

def test_each_drivers_car_picture_is_published():
    """So a screen can show the cars for any race lapdata holds, including a Finished
    one after its session has ended and the DB has no current race."""
    state = new_race(n_drivers=2).to_dict()
    assert [d['car_picture'] for d in state['drivers']] == ['car1.jpg', 'car2.jpg']


def test_a_lane_with_no_car_publishes_an_empty_picture():
    race = RaceManager(ClockAnchors())
    race.load_lineup(1, 1, 3, [{'id': 1, 'driver_name': 'A', 'lane_number': 1, 'car_picture': None}])
    assert race.to_dict()['drivers'][0]['car_picture'] == ''


def test_fastest_lap_merge_preserves_better_in_memory_best_over_db_value():
    """_merge_session_drivers should keep the better of in-memory vs DB best,
    not blindly overwrite with whatever the API supplies."""
    race = new_race(count_first_crossing=True, session_type='FastestLap', n_drivers=1)
    race.on_lap(1, at(3.0))   # in-memory best = 3.0
    assert race.session_drivers[1]['session_fastest_lap'] == pytest.approx(3.0)

    # Reload lineup as if lapdata restarted mid-session and the API reports a
    # worse (higher) db_best for the same driver — in-memory value must win.
    race.load_lineup(
        race_id=2, race_number=2, target_laps=5,
        lane_assignments=make_lineup(1),
        count_first_crossing=True, session_type='FastestLap',
        session_drivers=[{'driver_id': 1, 'driver_name': 'Driver1', 'session_fastest_lap': 3.0}],
    )
    assert race.session_drivers[1]['session_fastest_lap'] == pytest.approx(3.0)


def test_fastest_lap_session_is_ranked_by_personal_best():
    """lapdata publishes the positions and the session's best (#112); displays and results
    take them as sent rather than sorting for themselves."""
    prior = [{'driver_id': 9, 'driver_name': 'Bench', 'session_fastest_lap': 4.5,
              'session_fastest_lap_at': 50.0}]
    race = new_race(count_first_crossing=True, session_type='FastestLap', n_drivers=2,
                    session_drivers=prior)
    race.on_lap(1, at(5.0), crossed_at=100.0)
    race.on_lap(2, at(4.0), crossed_at=101.0)

    state = race.to_dict()
    ranked = [(d['driver_name'], d['position']) for d in state['session_drivers']]
    assert ranked == [('Driver2', 1), ('Bench', 2), ('Driver1', 3)]
    assert state['session_fastest_lap'] == 4.0


def test_an_exact_fastest_lap_tie_goes_to_whoever_set_it_first():
    """Real at BLE's 10 ms resolution. Driver2 is in the lower lane and has the lower id,
    so neither of those can be what puts Driver3 ahead."""
    race = new_race(count_first_crossing=True, session_type='FastestLap', n_drivers=3)
    race.on_lap(3, at(4.5), crossed_at=100.0)
    race.on_lap(2, at(4.5), crossed_at=100.2)

    ranked = [(d['driver_name'], d['position']) for d in race.to_dict()['session_drivers']]
    assert ranked[:2] == [('Driver3', 1), ('Driver2', 2)]


def test_equalling_your_own_best_later_does_not_lose_a_tie():
    race = new_race(count_first_crossing=True, session_type='FastestLap', n_drivers=2)
    race.on_lap(1, at(4.0), crossed_at=100.0)
    race.on_lap(2, at(4.0), crossed_at=101.0)
    race.on_lap(1, at(8.0), crossed_at=104.0)   # Driver1 equals their 4.0 again

    assert race.session_drivers[1]['session_fastest_lap_at'] == 100.0
    assert race.to_dict()['session_drivers'][0]['driver_name'] == 'Driver1'


def test_a_tie_with_a_best_from_an_earlier_race_goes_to_the_earlier_one():
    """The API's session bests carry when they were set (driver_laps.crossed_at), on the
    same unix scale as a live crossing, so the tie-break holds across races and restarts."""
    prior = [{'driver_id': 9, 'driver_name': 'Bench', 'session_fastest_lap': 4.0,
              'session_fastest_lap_at': 50.0}]
    race = new_race(count_first_crossing=True, session_type='FastestLap', n_drivers=1,
                    session_drivers=prior)
    race.on_lap(1, at(4.0), crossed_at=100.0)

    assert [d['driver_name'] for d in race.to_dict()['session_drivers']] == ['Bench', 'Driver1']


def test_a_driver_with_no_counted_lap_is_unranked_and_listed_last():
    race = new_race(count_first_crossing=False, session_type='FastestLap', n_drivers=3)
    race.on_lap(3, at(0.5))                      # start-line part-lap: not a lap
    race.on_lap(3, at(5.0), crossed_at=100.0)    # Driver3's lap 1

    state = race.to_dict()
    ranked = [(d['driver_name'], d['position']) for d in state['session_drivers']]
    assert ranked == [('Driver3', 1), ('Driver1', None), ('Driver2', None)]


def test_each_race_is_ranked_on_its_own_best_laps():
    """The per-race medals on Results. Bench's better session best is from another race,
    so it neither ranks here nor moves anyone's place in this one."""
    prior = [{'driver_id': 9, 'driver_name': 'Bench', 'session_fastest_lap': 3.0,
              'session_fastest_lap_at': 50.0}]
    race = new_race(count_first_crossing=True, session_type='FastestLap', n_drivers=3,
                    session_drivers=prior)
    race.on_lap(1, at(5.0), crossed_at=100.0)
    race.on_lap(2, at(4.0), crossed_at=101.0)

    by_name = {d['driver_name']: d['race_position'] for d in race.to_dict()['session_drivers']}
    assert by_name == {'Driver2': 1, 'Driver1': 2, 'Bench': None, 'Driver3': None}


def test_an_exact_tie_within_a_race_goes_to_whoever_set_it_first():
    race = new_race(count_first_crossing=True, session_type='FastestLap', n_drivers=3)
    race.on_lap(3, at(4.5), crossed_at=100.0)
    race.on_lap(2, at(4.5), crossed_at=100.2)
    race.on_lap(2, at(9.0), crossed_at=104.7)   # Driver2 equals their 4.5 again: no help

    by_name = {d['driver_name']: d['race_position'] for d in race.to_dict()['session_drivers']}
    assert (by_name['Driver3'], by_name['Driver2']) == (1, 2)


def test_no_laps_at_all_publishes_no_session_best():
    state = new_race(session_type='FastestLap', n_drivers=2).to_dict()
    assert state['session_fastest_lap'] is None
    assert all(d['position'] is None for d in state['session_drivers'])


# --- Recovery after a lapdata restart ---

def recovered_race(laps, started_at=5000.0, now=5010.0, **kwargs):
    """A race rebuilt by restore() from `laps` (driver_id -> lap times), as lapdata does
    when it restarts and the DB still says Running."""
    race = RaceManager()
    lap_penalties = kwargs.pop('lap_penalties', None)
    crossings = kwargs.pop('crossings', None)
    race.load_lineup(
        race_id=9, race_number=3, target_laps=kwargs.pop('target_laps', 5),
        lane_assignments=make_lineup(kwargs.pop('n_drivers', 3)), **kwargs,
    )
    race.restore(started_at, laps, now, lap_penalties, crossings)
    return race


def test_recovery_knows_a_car_that_never_left_the_grid_from_its_stored_crossings():
    """Grid behind the line: the start-line crossing is in driver_laps now (#86), so a car
    with no rows at all never started and can't hold the race open."""
    race = recovered_race({1: [5.0, 4.8]}, count_first_crossing=False, n_drivers=2,
                          crossings={1: 3})
    assert race.drivers[1].crossings == 3
    assert not race.drivers[2].has_started


def test_recovery_counts_a_start_line_crossing_with_no_laps_after_it():
    race = recovered_race({}, count_first_crossing=False, n_drivers=2, crossings={2: 1})
    assert race.drivers[2].has_started
    assert not race.drivers[1].has_started


def test_recovery_without_crossing_counts_still_assumes_the_start_line_crossing():
    """An API that predates the crossing counts: the old, safe guess."""
    race = recovered_race({}, count_first_crossing=False, n_drivers=2)
    assert race.drivers[1].has_started and race.drivers[2].has_started


def test_a_recovered_race_comes_back_paused_with_power_off():
    race = recovered_race({1: [5.0, 4.8], 2: [5.2]})
    assert race.state == 'Paused'
    assert race.power_pct == 0


def test_recovery_restores_laps_and_fastest_laps_from_the_db():
    race = recovered_race({1: [5.0, 4.8], 2: [5.2]})
    d1, d2, d3 = race.drivers[1], race.drivers[2], race.drivers[3]
    assert (d1.laps_completed, d2.laps_completed, d3.laps_completed) == (2, 1, 0)
    assert d1.best_lap_time == 4.8 and d1.last_lap_time == 4.8
    assert race.race_fastest_lap == 4.8


def test_recovery_assumes_a_lapless_driver_made_the_discarded_start_crossing():
    """Grid behind the line: driver_laps can't say whether a driver still on lap 1 had
    crossed. Treating them as never started could end the race under them."""
    race = recovered_race({1: [5.0, 4.8], 2: [5.2]})
    assert race.drivers[3].has_started


def test_recovery_with_the_grid_in_front_leaves_a_lapless_driver_unstarted():
    race = recovered_race({1: [5.0, 4.8], 2: [5.2]}, count_first_crossing=True)
    assert race.drivers[1].has_started and not race.drivers[3].has_started


def test_recovery_keeps_lap_penalties_already_applied():
    race = recovered_race({1: [5.0, 4.8, 4.9], 2: [5.2]}, lap_penalties={1: 1})
    assert race.drivers[1].laps_completed == 2
    assert race.drivers[1].lap_times == [5.0, 4.8, 4.9]


def test_recovery_agrees_with_the_live_count_when_a_penalty_came_before_any_laps():
    """The case the old floor got wrong: live voided the penalty, recovery charged it."""
    live = new_race(target_laps=5, count_first_crossing=True, n_drivers=1,
                    yellow_lap_penalty_laps=1)
    live.yellow()
    live.pause(power_pct=0, from_yellow_expiry=True)
    live.on_lap(1, at(2.0))
    live.resume()
    for t in (7.0, 12.0, 17.0):
        live.on_lap(1, at(t))

    race = recovered_race({1: live.drivers[1].lap_times}, lap_penalties={1: 1}, n_drivers=1)
    assert race.drivers[1].laps_completed == live.drivers[1].laps_completed == 2


def test_recovery_marks_drivers_who_took_the_chequered_flag_below_target():
    """The leader reached 5 laps at t=25. Driver 2's 4th lap ended at t=24, before the
    flag; driver 3's ended at t=28, after it, so on_lap would have finished them there."""
    race = recovered_race(
        {1: [5.0] * 5, 2: [6.0] * 4, 3: [7.0] * 4},
        target_laps=5,
    )
    assert race.drivers[1].finished
    assert not race.drivers[2].finished      # last crossing t=24, before the flag at 25
    assert race.drivers[3].finished          # last crossing t=28, after it
    assert race.state == 'Paused'            # driver 2 still owes a lap


def test_a_race_everyone_had_finished_comes_back_finished():
    race = recovered_race({1: [5.0] * 5, 2: [6.0] * 5, 3: [7.0] * 4}, target_laps=5)
    assert race.state == 'Finished'


def test_recovery_keeps_the_original_start_time():
    race = recovered_race({1: [5.0]}, started_at=5000.0)
    assert race.race_start_time == 5000.0


def test_the_first_crossing_after_recovery_is_a_baseline_not_a_lap():
    """The clock anchors and last-crossing counters died with the old process, so the lap
    straddling the restart can't be timed. It must not be invented — a fabricated lap time
    would stand for the whole session."""
    race = recovered_race({1: [5.0, 4.8]})
    race.resume()
    race.on_lap(1, at(100))
    assert race.drivers[1].laps_completed == 2          # unchanged
    race.on_lap(1, at(105))
    assert race.drivers[1].laps_completed == 3
    assert race.drivers[1].last_lap_time == pytest.approx(5.0)


def test_a_timed_race_that_ran_out_while_lapdata_was_away_comes_back_finished():
    race = recovered_race({1: [5.0]}, session_type='FastestLap',
                          race_duration_seconds=60, started_at=5000.0, now=5100.0)
    assert race.state == 'Finished'


def test_a_timed_race_with_time_left_comes_back_paused_with_its_end_time():
    race = recovered_race({1: [5.0]}, session_type='FastestLap',
                          race_duration_seconds=600, started_at=5000.0, now=5100.0)
    assert race.state == 'Paused'
    assert race.race_end_time == 5600.0


def test_a_driver_already_at_target_laps_is_finished_on_recovery():
    race = recovered_race({1: [5.0] * 5, 2: [5.0] * 3, 3: [5.0] * 2}, target_laps=5)
    assert race.drivers[1].finished
    assert not race.drivers[2].finished


def test_recovery_rebuilds_the_fastest_lap_session_leaderboard():
    race = recovered_race({1: [5.0, 4.5]}, session_type='FastestLap', race_duration_seconds=600)
    assert race.session_drivers[1]['session_fastest_lap'] == 4.5


def test_recovered_race_serialises():
    race = recovered_race({1: [5.0, 4.8], 2: [5.2]})
    state = race.to_dict()
    assert state['state'] == 'Paused'
    assert state['race_id'] == 9
    assert [d['laps_completed'] for d in state['drivers']] == [2, 1, 0]


# --- A driver's standing and gaps, as of their own last lap (#11) ---

def standing(race, lane):
    return next(d for d in race.to_dict()['drivers'] if d['lane'] == lane)['standing']


def near(driver_id, seconds=None, laps=0):
    return {'driver_id': driver_id, 'laps': laps, 'seconds': seconds}


def gap_race(**kwargs):
    return new_race(target_laps=20, count_first_crossing=True, n_drivers=2, **kwargs)


def cross(race, *crossings):
    for lane, seconds in crossings:
        race.on_lap(lane, at(seconds))


def test_gap_ahead_is_between_the_two_cars_completing_the_same_lap():
    race = gap_race()
    cross(race, (1, 5.0), (2, 6.2))

    assert standing(race, 2) == {'position': 2, 'ahead': near(1, 1.2), 'behind': None}


def test_a_standing_only_changes_when_you_cross_the_line():
    race = gap_race()
    cross(race, (1, 5.0), (2, 6.2))
    before = standing(race, 2)
    cross(race, (1, 10.0))   # the leader is momentarily a lap count up

    assert standing(race, 2) == before


def test_being_passed_shows_only_when_you_next_cross():
    race = gap_race()
    cross(race, (1, 5.0), (2, 5.5), (1, 10.0), (2, 10.5))
    before = standing(race, 1)
    cross(race, (2, 15.0))
    assert standing(race, 1) == before

    cross(race, (1, 15.5))
    assert standing(race, 1) == {'position': 2, 'ahead': near(2, 0.5), 'behind': None}


def test_crossings_delivered_out_of_order_give_the_true_standing():
    race = gap_race()
    cross(race, (1, 5.0), (2, 5.5), (1, 10.0), (2, 10.5))
    cross(race, (2, 15.5), (1, 15.0))   # lane 1 crossed first, reported second

    assert standing(race, 1) == {'position': 1, 'ahead': None, 'behind': near(2, 0.5)}


def test_gap_behind_uses_the_last_lap_both_had_completed():
    race = gap_race()
    cross(race, (1, 5.0), (2, 6.2), (1, 10.0))

    assert standing(race, 1)['behind'] == near(2, 1.2)


def test_the_car_behind_is_named_without_a_gap_on_lap_one():
    race = gap_race()
    cross(race, (1, 5.0), (2, 6.2))

    assert standing(race, 1) == {'position': 1, 'ahead': None, 'behind': None}


def test_a_lapped_car_is_a_lap_behind_for_both():
    race = gap_race()
    cross(race, (1, 5.0), (2, 9.0), (1, 10.0), (1, 15.0), (2, 18.0))
    assert standing(race, 2)['ahead'] == near(1, laps=1)

    cross(race, (1, 20.0))
    assert standing(race, 1)['behind'] == near(2, laps=1)


def test_a_rivals_penalty_does_not_change_your_standing_until_you_cross():
    race = gap_race(yellow_lap_penalty_laps=1)
    cross(race, (1, 5.0), (2, 6.0), (1, 10.0), (2, 11.2))
    before = standing(race, 2)
    race.pause(from_yellow_expiry=True)
    cross(race, (1, 14.0))
    assert race.drivers[1].penalty_laps == 1

    assert standing(race, 2) == before


def test_no_standing_after_a_recovery():
    race = gap_race()
    cross(race, (1, 5.0), (2, 6.0))
    race.recovered = True

    assert standing(race, 2) is None


def test_fastest_lap_gaps_are_between_neighbouring_best_laps():
    race = new_race(count_first_crossing=True, n_drivers=3, session_type='FastestLap')
    cross(race, (1, 5.0), (2, 5.4))

    by_id = {d['driver_id']: d for d in race.to_dict()['session_drivers']}
    assert by_id[1]['gap_behind'] == {'driver_id': 2, 'seconds': 0.4}
    assert by_id[2]['gap_ahead'] == {'driver_id': 1, 'seconds': 0.4}
    assert by_id[3]['gap_ahead'] is None and by_id[3]['gap_behind'] is None


def three_cars(**kwargs):
    return new_race(target_laps=20, n_drivers=3, **kwargs)


def test_the_leaders_car_behind_does_not_change_as_others_finish_lap_one():
    race = three_cars(count_first_crossing=True)
    cross(race, (1, 5.0))
    before = standing(race, 1)
    cross(race, (3, 5.2), (2, 5.8))
    assert standing(race, 1) == before

    cross(race, (1, 10.0))
    assert standing(race, 1)['behind']['driver_id'] == 3


def test_cars_on_no_laps_are_ordered_by_when_they_crossed_the_start_line():
    race = three_cars(count_first_crossing=False)
    cross(race, (1, 1.0), (3, 1.2), (2, 1.8), (1, 6.0))

    assert standing(race, 1)['behind']['driver_id'] == 3


def test_a_car_that_never_starts_is_nobodys_neighbour():
    race = three_cars(count_first_crossing=True)
    cross(race, (1, 5.0), (2, 5.5), (1, 10.0), (2, 10.5))

    assert standing(race, 2)['behind'] is None
