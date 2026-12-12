# Setting up the BLE powerbase (Scalextric ARC Pro)

The `ble` container is the Layer 1 that talks to an ARC Pro powerbase over Bluetooth LE.
It counts laps from the powerbase's own timer and controls track power (yellow flags,
Safety Car, stopping the cars when a link is lost). This guide covers getting it
connected. What still needs proving on real hardware is in `HARDWARE_VALIDATION.md`.

## 1. Prepare the Pi

The Pi's own Bluetooth adapter is fine; nothing else is needed.

1. **Unblock Bluetooth.** Raspberry Pi Imager often leaves it soft-blocked:
   ```
   rfkill list bluetooth           # "Soft blocked: yes" means it's off
   sudo rfkill unblock bluetooth
   ```
2. **BlueZ must be running** on the host (it is on Raspberry Pi OS): `systemctl status bluetooth`.
   The container talks to it over D-Bus, so it needs no Bluetooth stack of its own.

## 2. The compose service

`deploy/compose.race.yaml` already has it:

```yaml
ble:
  image: gregkwoods/lapcounter-server-ble:latest
  environment:
    - MQTT_HOSTNAME=mosquitto
    - BLE_ADDRESS=            # leave empty to choose the powerbase in Admin
  volumes:
    - /var/run/dbus:/var/run/dbus   # BlueZ on the host
  cap_add:
    - NET_ADMIN
```

Only one Layer 1 counts laps. `./deploy/deploy.ps1` (default `-Layer1 ble`) starts `ble`,
stops the GPIO containers and clears their status, so no display says Track offline
because of them.

## 3. Choose the powerbase

1. Switch the powerbase on, and **close the ARC app on every phone**. The powerbase takes
   only one connection, and while a phone holds it, it stops advertising.
2. Open **Settings → Track hardware** in the web app.
   - With exactly one powerbase in range, `ble` connects to it by itself: the panel
     says "Connected to Scalextric ARC (…)".
   - With more than one (a club with two tracks), `ble` never guesses. Press **Scan**,
     then **Use** next to the right one (strongest signal is usually the closest).
3. The choice is saved on the server and survives restarts. To go back to "the only one
   in range", choose **Automatic**.

Scanning and changing powerbase drop the Bluetooth link for a few seconds (a connected
powerbase doesn't advertise), so both are refused while a race is under way.

**A fixed install:** set `BLE_ADDRESS=AA:BB:CC:DD:EE:FF` in compose instead. It overrides
the Admin choice, and the panel says so. Connecting straight to a known address also needs
no scan at all.

## 4. What the messages mean

The Track hardware panel, and RaceControl's Track offline banner, say why the powerbase
isn't connected:

| Message | Code | What to do |
|---|---|---|
| Connecting to the powerbase… | `connecting` | Wait a few seconds; it retries every second at first. |
| Powerbase not found | `not_found` | Switch it on, move the Pi closer, and close the ARC app on any phone. A powerbase held by a phone looks exactly like one that is off. |
| More than one powerbase is in range | `choose_powerbase` | Choose one in Settings → Track hardware. |
| The Pi's Bluetooth is off or blocked | `adapter_unavailable` | `sudo rfkill unblock bluetooth`; check `systemctl status bluetooth`. |
| Bluetooth on the Pi still holds an old link | `in_use` | `bluetoothctl disconnect` on the Pi. ⚠️ `docker stop ble` does **not** release the link: BlueZ on the host holds it. |
| Couldn't connect | `connect_failed` | Anything else: `docker logs ble` has the detail. |

On the race screen every one of these is **Track offline**: drivers just need to stop.
Power can't be cut over a lost link (the powerbase keeps it on), so that message is what
stops the cars.

## 5. Checking it

```
docker logs ble --tail 30                                        # connect, scan, errors
docker exec mosquitto mosquitto_sub -t layer1_status/ble -C 1    # what the displays see
docker exec mosquitto mosquitto_sub -t ble_scan -C 1             # the last scan
```

In dev, `mocked-ble` runs this same code against a simulated powerbase. Set
`MOCK_EXTRA_POWERBASES=1` on it to see the "more than one in range" case: the extra one
only advertises, and connecting to it fails as not found.
