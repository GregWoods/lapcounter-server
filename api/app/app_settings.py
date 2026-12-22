"""Installation-wide settings (the app_settings table): WiFi details for the Welcome page
QR code, an optional public base URL, and which BLE powerbase to use (#118). DB-free
validation lives here so it is testable."""

import re
from typing import Optional

from pydantic import BaseModel

WIFI_SECURITY_VALUES = ("WPA", "WEP", "nopass")

DEFAULTS = {
    "wifi_ssid": "",
    "wifi_password": "",
    "wifi_security": "WPA",
    "public_base_url": "",
    # The powerbase `ble` connects to, chosen in Admin (Settings → Track hardware). Empty
    # means "the only one in range". Published to `ble` on the retained ble_config topic.
    "ble_powerbase_address": "",
}

MAC_ADDRESS = re.compile(r"^[0-9A-F]{2}(:[0-9A-F]{2}){5}$")


class AppSettingsUpdate(BaseModel):
    """Partial update: only the fields sent are changed."""
    wifi_ssid: Optional[str] = None
    wifi_password: Optional[str] = None
    wifi_security: Optional[str] = None
    public_base_url: Optional[str] = None
    ble_powerbase_address: Optional[str] = None


def detected_base_url(path: str) -> str:
    """The https address of this installation, as written by deploy/https/renew-cert.sh
    while it holds a certificate that works. Empty when there is none. Not a stored
    setting: public_base_url, typed by the operator, still wins."""
    try:
        with open(path, encoding="utf-8") as f:
            url = f.read().strip().rstrip("/")
    except OSError:
        return ""
    return url if url.startswith("https://") and len(url) <= 255 else ""


def validate_update(update: AppSettingsUpdate) -> dict:
    """Return the {key: value} pairs to store, or raise ValueError describing the problem."""
    changes = {k: v for k, v in update.model_dump().items() if v is not None}
    if "wifi_security" in changes and changes["wifi_security"] not in WIFI_SECURITY_VALUES:
        raise ValueError(f"wifi_security must be one of {', '.join(WIFI_SECURITY_VALUES)}")
    if "public_base_url" in changes:
        url = changes["public_base_url"].strip().rstrip("/")
        if url and not url.lower().startswith(("http://", "https://")):
            raise ValueError("public_base_url must start with http:// or https://")
        changes["public_base_url"] = url
    if "ble_powerbase_address" in changes:
        address = changes["ble_powerbase_address"].strip().upper()
        if address and not MAC_ADDRESS.match(address):
            raise ValueError("ble_powerbase_address must look like AA:BB:CC:DD:EE:FF")
        changes["ble_powerbase_address"] = address
    for key, value in changes.items():
        if len(value) > 255:
            raise ValueError(f"{key} is too long (max 255 characters)")
    return changes
