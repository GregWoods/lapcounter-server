import pytest

from app_settings import AppSettingsUpdate, detected_base_url, validate_update


def test_only_sent_fields_are_returned():
    assert validate_update(AppSettingsUpdate(wifi_ssid="Track")) == {"wifi_ssid": "Track"}


def test_empty_string_is_a_real_value():
    # Clearing the password must be possible, so "" is kept (only None means "not sent").
    assert validate_update(AppSettingsUpdate(wifi_password="")) == {"wifi_password": ""}


def test_bad_security_rejected():
    with pytest.raises(ValueError):
        validate_update(AppSettingsUpdate(wifi_security="WPA3-ish"))


def test_base_url_normalised():
    out = validate_update(AppSettingsUpdate(public_base_url=" http://10.0.0.5:8088/ "))
    assert out == {"public_base_url": "http://10.0.0.5:8088"}


def test_base_url_needs_scheme():
    with pytest.raises(ValueError):
        validate_update(AppSettingsUpdate(public_base_url="10.0.0.5"))


def test_too_long_rejected():
    with pytest.raises(ValueError):
        validate_update(AppSettingsUpdate(wifi_ssid="x" * 256))


def test_powerbase_address_is_normalised():
    out = validate_update(AppSettingsUpdate(ble_powerbase_address=" ef:2a:00:11:22:33 "))
    assert out == {"ble_powerbase_address": "EF:2A:00:11:22:33"}


def test_powerbase_address_can_be_cleared():
    assert validate_update(AppSettingsUpdate(ble_powerbase_address="")) == {"ble_powerbase_address": ""}


def test_powerbase_address_must_be_a_mac():
    with pytest.raises(ValueError):
        validate_update(AppSettingsUpdate(ble_powerbase_address="EF:2A"))


def test_detected_base_url(tmp_path):
    file = tmp_path / "public_url"
    assert detected_base_url(str(file)) == ""
    file.write_text("https://race.example.com\n")
    assert detected_base_url(str(file)) == "https://race.example.com"
    file.write_text("http://race.example.com")
    assert detected_base_url(str(file)) == ""
