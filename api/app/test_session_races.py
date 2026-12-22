from datetime import datetime, timezone
from types import SimpleNamespace as Row

from session_races import build_session_races

STARTED = datetime(2026, 1, 1, 19, 0, tzinfo=timezone.utc)


def session(session_type='Points'):
    return Row(id=4, meeting_id=3, session_type=session_type, state='InProgress',
               scoring_method='PositionPoints' if session_type == 'Points' else 'FastestLap',
               scoring_points='[10, 7]')


def race(id, number, state):
    return Row(id=id, race_number=number, state=state,
               started_at=None if state == 'NotStarted' else STARTED)


def entry(id, race_id, driver_id, lane, position=None, car_id=None):
    return Row(id=id, race_id=race_id, driver_id=driver_id, lane=lane, position=position, car_id=car_id)


def lap(driver_race_id, lap_time):
    return (driver_race_id, lap_time)


def stats(laps):
    times = {}
    for driver_race_id, lap_time in laps:
        times.setdefault(driver_race_id, []).append(lap_time)
    return {k: (len(v), min(v)) for k, v in times.items()}


def build(races, driver_races, laps=(), penalties=(), session_type='Points'):
    return build_session_races(session(session_type), races, driver_races, {1: 'Ann', 2: 'Bo', 3: 'Cy'},
                               {1: 'red', 2: 'green', 3: 'blue'}, {7: 'white.jpg'}, stats(laps), penalties)


def test_finished_race_has_its_result():
    out = build([race(10, 1, 'Finished')],
                [entry(101, 10, 2, 2, position=2), entry(100, 10, 1, 1, position=1, car_id=7)],
                laps=[lap(100, 5.1234), lap(100, 4.9), lap(101, 6.0)],
                penalties=[Row(race_id=10, driver_id=2, penalty_type='lap', amount=2)])
    r = out['races'][0]
    assert (r['race_id'], r['race_number'], r['state'], r['started_at']) == (10, 1, 'Finished', STARTED.isoformat())
    assert r['drivers'][0] == {
        'driver_id': 1, 'driver_name': 'Ann', 'lane': 1, 'lane_color': 'red', 'car_picture': 'white.jpg',
        'position': 1, 'points': 10, 'laps': 2, 'best_lap': 4.9, 'dns': False}
    bo = r['drivers'][1]
    assert (bo['points'], bo['laps'], bo['car_picture']) == (7, -1, None)


def test_only_finished_races_carry_results():
    out = build([race(11, 2, 'Running'), race(12, 3, 'NotStarted')],
                [entry(110, 11, 1, 1, position=1), entry(120, 12, 2, 3)],
                laps=[lap(110, 5.0)])
    for r in out['races']:
        d = r['drivers'][0]
        assert [d[k] for k in ('position', 'points', 'laps', 'best_lap', 'dns')] == [None] * 4 + [False]
    assert out['races'][1]['started_at'] is None


def test_non_starter_is_dns_only_when_the_race_has_results():
    out = build([race(10, 1, 'Finished'), race(11, 2, 'Finished')],
                [entry(100, 10, 1, 1, position=1), entry(101, 10, 2, 2), entry(110, 11, 1, 1)])
    assert [d['dns'] for d in out['races'][0]['drivers']] == [False, True]
    assert out['races'][0]['drivers'][1]['points'] == 0
    assert out['races'][1]['drivers'][0]['dns'] is False


def test_fastest_lap_session_has_no_points():
    out = build([race(10, 1, 'Finished')], [entry(100, 10, 1, 1, position=1)], session_type='FastestLap')
    assert out['races'][0]['drivers'][0]['points'] is None
    assert out['races'][0]['drivers'][0]['position'] == 1


def test_fastest_lap_driver_without_a_lap_is_not_dns():
    out = build([race(10, 1, 'Finished')], [entry(100, 10, 1, 1, position=1), entry(101, 10, 2, 2)],
                laps=[lap(100, 5.0)], session_type='FastestLap')
    bo = out['races'][0]['drivers'][1]
    assert (bo['position'], bo['laps'], bo['dns']) == (None, 0, False)


def test_race_with_no_stored_result_has_no_points():
    out = build([race(10, 1, 'Finished')], [entry(100, 10, 1, 1)])
    assert out['races'][0]['drivers'][0]['points'] is None


def test_races_are_in_order_without_abandoned_ones():
    out = build([race(14, 2, 'NotStarted'), race(12, 2, 'Abandoned'), race(13, 1, 'Finished')], [])
    assert [r['race_id'] for r in out['races']] == [13, 14]
    assert (out['session_id'], out['meeting_id'], out['session_state']) == (4, 3, 'InProgress')
