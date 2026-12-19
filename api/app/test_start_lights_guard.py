"""A roster change, disqualify or reinstate during the start lights is refused before it
writes anything (#142 review): a refused rebuild must not leave the flag half saved."""
import sys
from types import ModuleType

import pytest
from fastapi import HTTPException

# paho lives in the api image, not in the test venv. Stub it only while importing, and
# remove the stub again so the ble/lapdata suites, which bring their own, aren't affected.
_stubbed = [n for n in ('paho', 'paho.mqtt', 'paho.mqtt.client') if n not in sys.modules]
try:
    import paho.mqtt.client  # noqa: F401
except ImportError:
    for _name in _stubbed:
        sys.modules[_name] = ModuleType(_name)
    sys.modules['paho.mqtt.client'].Client = object
import race_state_subscriber as sub  # noqa: E402

for _name in _stubbed:
    if _name in sys.modules and not hasattr(sys.modules[_name], '__file__'):
        del sys.modules[_name]


def test_start_lights_running_follows_the_last_race_state(monkeypatch):
    monkeypatch.setattr(sub, 'latest_state', None)
    assert not sub.start_lights_running()
    monkeypatch.setattr(sub, 'latest_state', {'state': 'Running'})
    assert not sub.start_lights_running()
    monkeypatch.setattr(sub, 'latest_state', {'state': 'ArmedForStart'})
    assert sub.start_lights_running()


class _Session:
    """Stands in for the DB session: any read or write other than the session lookup fails."""
    def get(self, model, key):
        return type('S', (), {'state': 'InProgress'})()

    def __getattr__(self, name):
        raise AssertionError(f'touched the database ({name}) before refusing')


@pytest.mark.parametrize('call', ['disqualify_driver', 'reinstate_driver'])
def test_disqualify_and_reinstate_refuse_before_writing(monkeypatch, tmp_path, call):
    (tmp_path / 'cars').mkdir()
    for k, v in dict(DB_DATABASE='x', DB_HOST='localhost', DB_USER='x', DB_PASSWORD='x', DB_PORT='5432',
                     MEDIA_FOLDER=str(tmp_path), CARS_MEDIA_FOLDER=str(tmp_path / 'cars')).items():
        monkeypatch.setenv(k, v)
    try:
        import main
    except Exception as e:  # needs the API's env vars (settings.py)
        pytest.skip(f'main not importable here: {e}')
    monkeypatch.setattr(sub, 'latest_state', {'state': 'ArmedForStart'})
    with pytest.raises(HTTPException) as err:
        getattr(main, call)(1, 2, _Session())
    assert err.value.status_code == 409
