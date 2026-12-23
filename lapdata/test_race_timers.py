"""Tests for lapdata's own timers — start lights, time expiry, the yellow flag — and
the race between a timer callback that has already started and the race_control
command that cancelled it.

paho is not installed in the test venv, so it is stubbed before import. The module only
uses it for I/O, which sits behind an `if __name__ == '__main__'` guard.
"""
import json
import sys
import time
import types

import pytest


def _stub(name, **attrs):
    module = types.ModuleType(name)
    module.__dict__.update(attrs)
    sys.modules.setdefault(name, module)


_stub('paho')
_stub('paho.mqtt')
_stub(
    'paho.mqtt.client',
    Client=lambda *a, **k: types.SimpleNamespace(
        publish=lambda *a, **k: None, will_set=lambda *a, **k: None,
        on_connect=None, on_message=None,
    ),
    CallbackAPIVersion=types.SimpleNamespace(VERSION2=2),
)

sys.path.insert(0, str(__import__('pathlib').Path(__file__).parent))
import timestamps_to_lapdata as tsl  # noqa: E402


PENDING = {
    'race_id': 1, 'race_number': 1,
    'lane_assignments': [{'id': 1, 'driver_name': 'Driver1', 'lane_number': 1}],
}


class FakeTimer:
    """Never runs on its own — a test fires it, so timing is deterministic."""

    def __init__(self, interval, fn):
        self.interval = interval
        self.fn = fn
        self.cancelled = False
        self.daemon = False

    def start(self):
        pass

    def cancel(self):
        self.cancelled = True

    def is_alive(self):
        return not self.cancelled

    def fire(self):
        self.fn()


@pytest.fixture
def lapdata(monkeypatch):
    """A Running race with one driver, fake timers, and captured race_state messages."""
    timers = []

    def make_timer(interval, fn):
        timer = FakeTimer(interval, fn)
        timers.append(timer)
        return timer

    monkeypatch.setattr(tsl.threading, 'Timer', make_timer)
    published = []
    monkeypatch.setattr(tsl, 'client', types.SimpleNamespace(
        publish=lambda topic, payload, **k: published.append(json.loads(payload))))
    monkeypatch.setattr(tsl, 'fetch_pending_race', lambda: PENDING)
    monkeypatch.setattr(tsl, 'pending_race_cache', None)
    monkeypatch.setattr(tsl, '_light_timers', [])
    monkeypatch.setattr(tsl, '_end_timer', None)
    monkeypatch.setattr(tsl, '_yellow_timers', [])

    race = tsl.RaceManager()
    race.load_lineup(1, 1, 20, PENDING['lane_assignments'], yellow_grace_seconds=5)
    race.start()
    monkeypatch.setattr(tsl, 'race', race)
    return types.SimpleNamespace(race=race, timers=timers, published=published)


def control(command, **extra):
    """As on_message does it: arrival stamped before the lock, then handled under it."""
    arrival = tsl.time.monotonic()
    with tsl._race_lock:
        tsl.handle_race_control({'command': command, **extra}, arrival)


# --- Yellow flag ---

def test_countdown_is_published_by_lapdata_then_power_cuts(lapdata):
    control('yellow')
    assert [t.interval for t in lapdata.timers] == [1, 2, 3, 4, 5]
    for timer in lapdata.timers:
        timer.fire()

    assert [m['yellow_seconds_left'] for m in lapdata.published] == [5, 4, 3, 2, 1, None]
    assert lapdata.published[-1]['state'] == 'Paused'
    assert lapdata.published[-1]['power_pct'] == 0


@pytest.mark.parametrize('capabilities', [['lap_timing'], ['lap_timing', 'power_control']])
def test_the_dash_window_always_ends_in_a_stop(lapdata, monkeypatch, capabilities):
    """Power control or not, laps stop counting when the Dash Window ends (#73)."""
    monkeypatch.setattr(tsl, '_layer1_capabilities', capabilities)
    control('yellow')
    lapdata.timers[-1].fire()
    assert lapdata.published[-1]['state'] == 'Paused'
    assert lapdata.published[-1]['power_pct'] == 0


def test_zero_dash_window_stops_the_race_at_once(lapdata):
    lapdata.race.yellow_grace_seconds = 0
    control('yellow')
    assert [t.interval for t in lapdata.timers] == [0]
    lapdata.timers[0].fire()
    assert lapdata.published[-1]['state'] == 'Paused'


# --- Yellow Flag - Safety Car ---

@pytest.fixture
def power_control(monkeypatch):
    monkeypatch.setattr(tsl, '_layer1_capabilities', ['lap_timing', 'power_control'])


def test_safety_car_slows_every_car_at_once(lapdata, power_control):
    lapdata.race.safety_car_power_pct = 35
    control('safety_car')
    assert lapdata.published[-1]['state'] == 'SafetyCar'
    assert lapdata.published[-1]['power_pct'] == 35
    assert lapdata.timers == []


def test_safety_car_replaces_a_dash_window(lapdata, power_control):
    control('yellow')
    control('safety_car')
    assert lapdata.race.state == 'SafetyCar'
    assert all(t.cancelled for t in lapdata.timers)


def test_no_safety_car_without_power_control(lapdata, monkeypatch):
    """On GPIO the others would race on at full speed while the "off" driver reslots."""
    monkeypatch.setattr(tsl, '_layer1_capabilities', ['lap_timing'])
    control('safety_car')
    assert lapdata.race.state == 'Running' and lapdata.published == []


def test_no_safety_car_in_a_fastest_lap_race(lapdata, power_control):
    lapdata.race.session_type = 'FastestLap'
    control('safety_car')
    assert lapdata.race.state == 'Running'


@pytest.mark.parametrize('state', ['NotStarted', 'ArmedForStart', 'Paused', 'Finished'])
def test_safety_car_only_for_a_race_that_is_racing(lapdata, power_control, state):
    lapdata.race.state = state
    control('safety_car')
    assert lapdata.race.state == state


def test_a_lost_link_stops_the_safety_car(lapdata, power_control):
    control('safety_car')
    control('pause', reason='test')
    assert lapdata.race.state == 'Paused' and lapdata.race.power_pct == 0


def test_resume_ends_the_safety_car(lapdata, power_control):
    control('safety_car')
    control('resume')
    assert lapdata.race.state == 'Running' and lapdata.race.power_pct == 100


def test_no_yellow_flag_in_a_fastest_lap_race(lapdata):
    lapdata.race.session_type = 'FastestLap'
    control('yellow')
    assert lapdata.race.state == 'Running'
    assert lapdata.timers == [] and lapdata.published == []


@pytest.mark.parametrize('state', ['NotStarted', 'ArmedForStart', 'Paused', 'Finished'])
def test_yellow_only_flags_a_race_that_is_racing(lapdata, state):
    lapdata.race.state = state
    control('yellow')
    assert lapdata.race.state == state
    assert lapdata.published == []


def test_fractional_grace_still_reaches_one_a_second_before_the_cut(lapdata):
    lapdata.race.yellow_grace_seconds = 5.5
    control('yellow')
    assert [t.interval for t in lapdata.timers] == [0.5, 1.5, 2.5, 3.5, 4.5, 5.5]
    assert lapdata.published[0]['yellow_seconds_left'] == 6


def test_resume_now_beats_an_expiry_callback_already_running(lapdata):
    """Timer.cancel() can't stop a callback that has already started. Firing the
    expiry after Resume Now simulates exactly that — power must not be cut."""
    control('yellow')
    expiry = lapdata.timers[-1]
    control('resume')
    published_before = len(lapdata.published)

    expiry.fire()

    assert lapdata.race.state == 'Running'
    assert len(lapdata.published) == published_before


def test_stale_expiry_from_an_earlier_yellow_is_ignored(lapdata):
    """Yellow, resume, yellow again: the first yellow's expiry must not cut the second
    one's grace period short."""
    control('yellow')
    stale_expiry = lapdata.timers[-1]
    control('resume')
    control('yellow')

    stale_expiry.fire()
    assert lapdata.race.state == 'Yellow'

    lapdata.timers[-1].fire()
    assert lapdata.race.state == 'Paused'


@pytest.mark.parametrize('command, state', [('pause', 'Paused'), ('end', 'Finished')])
def test_leaving_yellow_cancels_the_countdown(lapdata, command, state):
    control('yellow')
    yellow_timers = list(lapdata.timers)
    control(command)

    assert all(t.cancelled for t in yellow_timers)
    for timer in yellow_timers:
        timer.fire()
    assert lapdata.race.state == state
    assert lapdata.race.yellow_seconds_left is None


def test_a_manual_end_is_logged_with_its_source_and_the_state_it_ended(lapdata, caplog):
    """A race that stopped short has to be explainable from the log afterwards."""
    control('yellow')
    control('end', source='racecontrol')

    assert 'MANUAL RACE END: race 1, from racecontrol, while Yellow (laps: Driver1 0)' in caplog.text


def test_a_manual_end_without_a_source_still_ends_the_race(lapdata, caplog):
    control('end')

    assert lapdata.race.state == 'Finished'
    assert 'MANUAL RACE END: race 1, from unknown client, while Running (laps: Driver1 0)' in caplog.text


def test_an_end_with_nothing_under_way_is_not_logged_as_a_manual_end(lapdata, caplog):
    """A second tab's End after the race finished on laps didn't end anything."""
    lapdata.race.end()
    control('end', source='racecontrol')

    assert 'MANUAL RACE END' not in caplog.text


def test_a_race_finished_by_time_logs_no_manual_end(lapdata, caplog):
    lapdata.race.race_end_time = time.time() + 60
    tsl._schedule_end_timer()
    lapdata.timers[-1].fire()

    assert lapdata.race.state == 'Finished'
    assert 'MANUAL RACE END' not in caplog.text


def test_ending_a_stuck_race_logs_it_only_once_it_is_ended(lapdata, caplog, monkeypatch):
    monkeypatch.setattr(tsl, 'fetch_running_recovery', lambda: None)
    monkeypatch.setattr(tsl, '_api_reachable', True)
    lapdata.race.end()  # nothing of our own under way
    control('end', race_id=7, source='racecontrol')

    assert "MANUAL RACE END: race 7, which wasn't loaded here, from racecontrol" in caplog.text


def test_an_ignored_end_for_another_race_is_not_logged_as_a_manual_end(lapdata, caplog):
    """Our own race is under way, so the end for the stuck one is ignored: it never happened."""
    control('end', race_id=7, source='racecontrol')

    assert lapdata.race.state == 'Running'
    assert 'MANUAL RACE END' not in caplog.text


# --- Start lights ---

def test_rearm_ignores_the_previous_arms_lights_out(lapdata):
    """Re-arming while the first countdown's lights-out callback is already running
    must not start the new countdown early."""
    control('arm')
    stale_lights_out = lapdata.timers[-1]
    control('arm')

    stale_lights_out.fire()
    assert lapdata.race.state == 'ArmedForStart'

    lapdata.timers[-1].fire()
    assert lapdata.race.state == 'Running'


def test_end_during_the_countdown_is_not_undone_by_lights_out(lapdata):
    control('arm')
    sequence = list(lapdata.timers)
    control('end')

    for timer in sequence:
        timer.fire()
    assert lapdata.race.state == 'Finished'
    assert lapdata.race.start_lights == 0


# --- Time expiry ---

@pytest.mark.parametrize('command', ['yellow', 'pause'])
def test_time_expiry_ends_a_race_under_a_yellow_flag(lapdata, command):
    """The race clock doesn't stop for a yellow flag, and the expiry timer fires only
    once — skipping a Yellow or Paused race would leave it with no end at all."""
    lapdata.race.race_end_time = time.time() + 60
    tsl._schedule_end_timer()
    end_timer = lapdata.timers[0]
    control(command)
    yellow_timers = lapdata.timers[1:]

    end_timer.fire()

    assert lapdata.race.state == 'Finished'
    assert all(t.cancelled for t in yellow_timers)


def test_stale_end_timer_from_a_previous_race_is_ignored(lapdata):
    lapdata.race.race_end_time = time.time() + 60
    tsl._schedule_end_timer()
    stale = lapdata.timers[-1]
    tsl._schedule_end_timer()      # the next race's start reschedules it

    stale.fire()
    assert lapdata.race.state == 'Running'


# --- Broker (re)connect ---

def test_broker_reconnect_does_not_replace_the_loaded_race(lapdata, monkeypatch):
    """on_connect fires on every reconnect. Reloading the lineup then would swap a
    running race for the next one in the queue."""
    monkeypatch.setattr(tsl, 'fetch_pending_race', lambda: {**PENDING, 'race_id': 2})
    tsl.on_connect(types.SimpleNamespace(subscribe=lambda topic, qos=0: None), None, None, None, None)

    assert lapdata.race.race_id == 1
    assert lapdata.race.state == 'Running'
    assert lapdata.published[-1]['state'] == 'Running'


def test_first_connect_loads_the_pending_race(lapdata, monkeypatch):
    fresh = tsl.RaceManager()
    monkeypatch.setattr(tsl, 'race', fresh)
    monkeypatch.setattr(tsl, '_api_reachable', True)
    monkeypatch.setattr(tsl, 'fetch_running_recovery', lambda: None)
    monkeypatch.setattr(tsl, 'fetch_pending_race', lambda: PENDING)
    tsl.on_connect(types.SimpleNamespace(subscribe=lambda topic, qos=0: None), None, None, None, None)

    assert fresh.race_id == 1
    assert fresh.state == 'NotStarted'


RECOVERY = {
    'race_id': 1, 'session_id': 1, 'race_number': 1, 'started_at': time.time() - 30,
    'laps': {'1': [5.0, 4.8]}, 'setup': PENDING,
}


def test_restart_mid_race_recovers_the_running_race_paused(lapdata, monkeypatch):
    fresh = tsl.RaceManager()
    monkeypatch.setattr(tsl, 'race', fresh)
    monkeypatch.setattr(tsl, '_api_reachable', True)
    monkeypatch.setattr(tsl, 'fetch_running_recovery', lambda: RECOVERY)
    # The queue head must NOT be loaded in its place.
    monkeypatch.setattr(tsl, 'fetch_pending_race', lambda: {**PENDING, 'race_id': 2})
    tsl.on_connect(types.SimpleNamespace(subscribe=lambda topic, qos=0: None), None, None, None, None)

    assert fresh.race_id == 1
    assert fresh.state == 'Paused'
    assert fresh.drivers[1].laps_completed == 2
    assert lapdata.published[-1]['state'] == 'Paused'


def test_a_recovered_race_that_is_over_is_published_finished(lapdata, monkeypatch):
    """The whole point: the finish that never happened is what auto-ends the session. The
    API's race_state subscriber persists it from this message (#79)."""
    monkeypatch.setattr(tsl, 'race', tsl.RaceManager())
    expired = {**RECOVERY, 'started_at': time.time() - 600,
               'setup': {**PENDING, 'session_type': 'FastestLap', 'race_duration_seconds': 60}}
    with tsl._race_lock:
        tsl.recover_running_race(expired)
    assert (lapdata.published[-1]['race_id'], lapdata.published[-1]['state']) == (1, 'Finished')


# --- end naming a stuck race (RaceControl's End Race for a race lapdata isn't running) ---

@pytest.fixture
def idle_on_race_2(lapdata, monkeypatch):
    """lapdata has the queue head (race 2) staged; the DB still holds race 1 Running."""
    staged = tsl.RaceManager()
    staged.load_lineup(2, 2, 20, PENDING['lane_assignments'])
    monkeypatch.setattr(tsl, 'race', staged)
    monkeypatch.setattr(tsl, '_api_reachable', True)
    monkeypatch.setattr(tsl, 'fetch_running_recovery', lambda: RECOVERY)
    return lapdata


def test_end_for_a_stuck_race_loads_and_finishes_it(idle_on_race_2):
    control('end', race_id=1)
    last = idle_on_race_2.published[-1]
    assert (last['race_id'], last['state']) == (1, 'Finished')
    assert last['drivers'][0]['laps_completed'] == 2


def test_end_for_a_stuck_race_with_no_lineup_still_finishes_it(idle_on_race_2, monkeypatch):
    """Only the race id matters to the subscriber that persists it."""
    monkeypatch.setattr(tsl, 'fetch_running_recovery', lambda: {**RECOVERY, 'setup': None})
    control('end', race_id=1)
    last = idle_on_race_2.published[-1]
    assert (last['race_id'], last['state'], last['drivers']) == (1, 'Finished', [])


def test_end_for_a_stuck_race_the_db_no_longer_has_running_still_finishes_it(idle_on_race_2, monkeypatch):
    monkeypatch.setattr(tsl, 'fetch_running_recovery', lambda: None)
    control('end', race_id=1)
    assert (idle_on_race_2.published[-1]['race_id'], idle_on_race_2.published[-1]['state']) == (1, 'Finished')


def test_end_for_a_stuck_race_waits_for_the_api(idle_on_race_2, monkeypatch):
    def unreachable():
        tsl._api_reachable = False
        return None

    monkeypatch.setattr(tsl, 'fetch_running_recovery', unreachable)
    control('end', race_id=1)
    assert (tsl.race.race_id, tsl.race.state) == (2, 'NotStarted')


@pytest.mark.parametrize('command', [None, 'yellow', 'pause'])
def test_end_for_another_race_never_ends_ours_under_way(lapdata, monkeypatch, command):
    monkeypatch.setattr(tsl, 'fetch_running_recovery', lambda: {**RECOVERY, 'race_id': 7})
    if command:
        control(command)
    control('end', race_id=7)
    assert lapdata.race.race_id == 1
    assert lapdata.race.state != 'Finished'


# --- reload_lineup never touches a race under way: it is edited only while queued ---

@pytest.mark.parametrize('command', [None, 'end'])
def test_reload_lineup_leaves_a_race_under_way_alone(lapdata, monkeypatch, command):
    """Not even a re-read: Running or Finished, the lineup is fixed."""
    fetched = []
    monkeypatch.setattr(tsl, 'fetch_pending_race', lambda: fetched.append(1) or PENDING)
    if command:
        control(command)
    state, published = lapdata.race.state, len(lapdata.published)

    control('reload_lineup')
    assert fetched == []
    assert (lapdata.race.state, len(lapdata.published)) == (state, published)


def test_end_naming_our_own_race_ends_it(lapdata):
    control('end', race_id=1)
    assert lapdata.race.state == 'Finished'


def test_api_down_at_startup_is_retried_not_forgotten(lapdata, monkeypatch):
    fresh = tsl.RaceManager()
    monkeypatch.setattr(tsl, 'race', fresh)
    monkeypatch.setattr(tsl, '_api_reachable', False)
    monkeypatch.setattr(tsl, '_startup_load_pending', False)
    monkeypatch.setattr(tsl, 'fetch_running_recovery', lambda: None)
    tsl.on_connect(types.SimpleNamespace(subscribe=lambda topic, qos=0: None), None, None, None, None)
    assert tsl._startup_load_pending is True
    assert fresh.race_id is None

    monkeypatch.setattr(tsl, '_api_reachable', True)
    monkeypatch.setattr(tsl, 'fetch_running_recovery', lambda: RECOVERY)
    tsl.load_on_startup()
    assert tsl._startup_load_pending is False
    assert fresh.race_id == 1


def test_recovery_payload_without_a_lineup_still_stages_the_queue_head(lapdata, monkeypatch):
    fresh = tsl.RaceManager()
    monkeypatch.setattr(tsl, 'race', fresh)
    monkeypatch.setattr(tsl, '_api_reachable', True)
    monkeypatch.setattr(tsl, 'fetch_running_recovery', lambda: {**RECOVERY, 'setup': None})
    monkeypatch.setattr(tsl, 'fetch_pending_race', lambda: {**PENDING, 'race_id': 2})
    assert tsl.load_on_startup() is True
    assert fresh.race_id == 2
    assert fresh.state == 'NotStarted'


def test_api_lost_between_the_startup_reads_is_retried(lapdata, monkeypatch):
    def pending_unreachable():
        tsl._api_reachable = False
        return None

    monkeypatch.setattr(tsl, 'race', tsl.RaceManager())
    monkeypatch.setattr(tsl, '_api_reachable', True)
    monkeypatch.setattr(tsl, '_startup_load_pending', False)
    monkeypatch.setattr(tsl, 'fetch_running_recovery', lambda: None)
    monkeypatch.setattr(tsl, 'fetch_pending_race', pending_unreachable)
    assert tsl.load_on_startup() is False
    assert tsl._startup_load_pending is True


def test_a_recovery_server_error_does_not_mark_the_api_unreachable(lapdata, monkeypatch):
    """A 500 means the API answered. Treating it as down would retry forever and never
    stage the queue head."""
    def urlopen(url, timeout):
        raise tsl.urllib.error.HTTPError(url, 500, 'boom', {}, None)

    monkeypatch.setattr(tsl.urllib.request, 'urlopen', urlopen)
    monkeypatch.setattr(tsl, '_api_reachable', True)
    assert tsl.fetch_running_recovery() is None
    assert tsl._api_reachable is True


def test_recovery_passes_lap_penalties_to_the_race(lapdata, monkeypatch):
    monkeypatch.setattr(tsl, 'race', tsl.RaceManager())
    with tsl._race_lock:
        tsl.recover_running_race({**RECOVERY, 'lap_penalties': {'1': 1}})
    assert tsl.race.drivers[1].laps_completed == 1


# --- prepare must never replace a race that is under way ---

@pytest.mark.parametrize('command', [None, 'yellow', 'pause'])
def test_prepare_is_ignored_while_a_race_is_under_way(lapdata, monkeypatch, command):
    monkeypatch.setattr(tsl, 'fetch_pending_race', lambda: {**PENDING, 'race_id': 2})
    if command:
        control(command)
    control('prepare')
    assert lapdata.race.race_id == 1
    assert lapdata.race.state != 'NotStarted'


def test_prepare_stages_the_next_race_once_the_race_has_ended(lapdata, monkeypatch):
    monkeypatch.setattr(tsl, 'fetch_pending_race', lambda: {**PENDING, 'race_id': 2})
    control('end')
    control('prepare')
    assert lapdata.race.race_id == 2
    assert lapdata.race.state == 'NotStarted'


# --- Lineup edited in RaceControl after the race was staged ---

EDITED = {**PENDING, 'lane_assignments': PENDING['lane_assignments'] + [
    {'id': 2, 'driver_name': 'Driver2', 'lane_number': 5},
]}


@pytest.fixture
def staged(lapdata, monkeypatch):
    """Race 1 staged (NotStarted) with one driver, then a second added via the API."""
    staged_race = tsl.RaceManager()
    staged_race.load_lineup(1, 1, 20, PENDING['lane_assignments'])
    monkeypatch.setattr(tsl, 'race', staged_race)
    monkeypatch.setattr(tsl, 'pending_race_cache', PENDING)
    monkeypatch.setattr(tsl, 'fetch_pending_race', lambda: EDITED)
    lapdata.race = staged_race
    return lapdata


def test_arm_races_the_lineup_as_edited_not_as_cached(staged):
    """A stale cache would leave the added driver's laps uncounted."""
    with tsl._race_lock:
        tsl.handle_race_control({'command': 'arm', 'race_id': 1}, tsl.time.monotonic())

    assert sorted(staged.race.drivers) == [1, 5]
    assert staged.race.state == 'ArmedForStart'


def test_arm_falls_back_to_the_cache_when_the_api_is_down(staged, monkeypatch):
    monkeypatch.setattr(tsl, 'fetch_pending_race', lambda: None)
    with tsl._race_lock:
        tsl.handle_race_control({'command': 'arm', 'race_id': 1}, tsl.time.monotonic())

    assert sorted(staged.race.drivers) == [1]
    assert staged.race.state == 'ArmedForStart'


def test_reload_lineup_restages_a_not_started_race(staged):
    control('reload_lineup')

    assert sorted(staged.race.drivers) == [1, 5]
    assert [d['lane'] for d in staged.published[-1]['drivers']] == [1, 5]
    assert [d['position'] for d in staged.published[-1]['drivers']] == [1, 2]


def test_reload_lineup_does_not_advance_to_a_different_race(staged, monkeypatch):
    monkeypatch.setattr(tsl, 'fetch_pending_race', lambda: {**EDITED, 'race_id': 2})
    control('reload_lineup')

    assert staged.race.race_id == 1
    assert sorted(staged.race.drivers) == [1]


# --- The queue has gone (its session was ended): the staged race goes with it (#106) ---

@pytest.mark.parametrize('command', ['reload_lineup', 'prepare'])
def test_a_staged_race_whose_queue_has_gone_is_unloaded(staged, monkeypatch, command):
    monkeypatch.setattr(tsl, 'fetch_pending_race', lambda: None)
    monkeypatch.setattr(tsl, '_api_reachable', True)   # a 404: nothing queued
    control(command)

    assert (staged.race.race_id, staged.race.state, staged.race.drivers) == (None, 'NotStarted', {})
    last = staged.published[-1]
    assert (last['race_id'], last['race_number'], last['drivers']) == (None, None, [])


@pytest.mark.parametrize('command', ['reload_lineup', 'prepare'])
def test_a_staged_race_is_kept_while_the_api_is_down(staged, monkeypatch, command):
    """Unreachable is not empty: the race may well still be queued."""
    monkeypatch.setattr(tsl, 'fetch_pending_race', lambda: None)
    monkeypatch.setattr(tsl, '_api_reachable', False)
    control(command)

    assert (staged.race.race_id, sorted(staged.race.drivers)) == (1, [1])


def test_a_finished_race_stays_on_screen_when_the_queue_empties(lapdata, monkeypatch):
    """The last race of a session: its session auto-ended, and its results stay."""
    control('end')
    monkeypatch.setattr(tsl, 'fetch_pending_race', lambda: None)
    monkeypatch.setattr(tsl, '_api_reachable', True)
    control('prepare')

    assert (lapdata.race.race_id, lapdata.race.state) == (1, 'Finished')


def test_reload_lineup_never_touches_a_running_race(lapdata, monkeypatch):
    """Mid-race the queue head is the next race; RaceControl edits to it must not
    replace the race being run."""
    monkeypatch.setattr(tsl, 'fetch_pending_race', lambda: {**EDITED, 'race_id': 2})
    control('reload_lineup')

    assert lapdata.race.race_id == 1
    assert lapdata.race.state == 'Running'
    assert lapdata.published == []


# --- Restart Race (#124) ---

def test_restart_abandons_a_running_race_and_stops_the_cars(lapdata):
    control('yellow')
    control('restart', race_id=1)
    assert lapdata.race.state == 'Abandoned'
    assert lapdata.published[-1]['state'] == 'Abandoned'
    assert lapdata.published[-1]['power_pct'] == 0
    assert lapdata.published[-1]['yellow_seconds_left'] is None
    assert all(t.cancelled for t in lapdata.timers)


def test_restart_during_the_start_lights_just_stages_the_race_again(lapdata):
    lapdata.race.state = 'ArmedForStart'
    control('restart', race_id=1)
    assert lapdata.race.state == 'NotStarted'
    assert lapdata.race.race_id == 1


def test_restart_from_a_stale_page_naming_another_race_is_ignored(lapdata):
    control('restart', race_id=7)
    assert lapdata.race.state == 'Running'
    assert lapdata.published == []


@pytest.mark.parametrize('state', ['NotStarted', 'Finished', 'Abandoned'])
def test_restart_needs_a_race_that_has_started(lapdata, state):
    lapdata.race.state = state
    control('restart')
    assert lapdata.race.state == state
    assert lapdata.published == []


@pytest.mark.parametrize('command', ['prepare', 'end', 'resume'])
def test_an_abandoned_race_waits_for_its_replacement(lapdata, command):
    """Nothing may stage the next race, finish this one, or set it Running meanwhile."""
    control('restart')
    lapdata.published.clear()
    control(command)
    assert lapdata.race.state == 'Abandoned'
    assert lapdata.race.race_id == 1
    assert lapdata.published == []


def test_the_replacement_is_staged_once_the_api_has_queued_it(lapdata, monkeypatch):
    control('restart')
    # The API hasn't seen Abandoned yet: the head is the race after this one.
    monkeypatch.setattr(tsl, 'fetch_pending_race', lambda: {**PENDING, 'race_id': 3, 'race_number': 2})
    tsl._stage_replacement()
    assert lapdata.race.state == 'Abandoned' and lapdata.race.race_id == 1

    monkeypatch.setattr(tsl, 'fetch_pending_race', lambda: {**PENDING, 'race_id': 4, 'replaces_race_id': 1})
    tsl._stage_replacement()
    assert lapdata.race.state == 'NotStarted'
    assert lapdata.race.race_id == 4
    assert lapdata.published[-1]['race_id'] == 4
    assert lapdata.published[-1]['power_pct'] == 100
