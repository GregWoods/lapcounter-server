// What layer1_status/ble's `error` code means, worded for the operator (#118). The codes
// come from classify_ble_error() in ble/ble_to_timestamps.py; ble/SETUP.md explains each.
// ⚠️ A powerbase held by a phone's ARC app stops advertising, so it looks exactly like one
// that is switched off: both are not_found.
export const LAYER1_ERRORS = {
    connecting: 'Connecting to the powerbase…',
    not_found: 'Powerbase not found. Check it is switched on and in range, and close the ARC app on any phone: the powerbase takes only one connection.',
    choose_powerbase: 'More than one powerbase is in range. Choose one in Settings → Track hardware.',
    adapter_unavailable: "The Pi's Bluetooth is off or blocked. On the Pi: rfkill unblock bluetooth (see ble/SETUP.md).",
    in_use: 'Bluetooth on the Pi still holds an old link. On the Pi: bluetoothctl disconnect, then wait for the reconnect.',
    connect_failed: "Couldn't connect to the powerbase. The ble container's log says why (docker logs ble).",
};

export const describeLayer1Error = (code) => LAYER1_ERRORS[code] ?? (code ? `Powerbase problem: ${code}` : null);
