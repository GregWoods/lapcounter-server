# Plan: per-driver power limits

**Status:** proposal (2026-09-20, trimmed 2026-12-24). Not implemented. Tracked in #53.

A lower maximum power for younger or less experienced drivers, so they can use the full
trigger range without the car being uncontrollably fast.

This doc also used to plan a virtual safety car (#35). That shipped as **Yellow Flag -
Safety Car** (#73): every car runs at the session's `safety_car_power_pct`, sent as the
single `race_state.power_pct`. See CLAUDE.md, "Yellow flags". What #35 did **not** build is
the per-car plumbing below, which the driver cap needs.

**Not in scope: the ghost car** (the `+0x80` "app drives this car directly" bit). The
protocol supports it and 3 Hz would be plenty of update rate, but this hardware gives no
position feedback at all — the only position signal is a start/finish crossing, once per
lap, reaching us up to ~1.8 s late through the Slot round-robin. So an app-driven car must
run open-loop below the slowest corner's de-slot threshold everywhere, including the
straights, and a de-slot is undetectable (`0x3B0C` reports overcurrent/undervoltage, not a
car off the track). That makes it a rolling obstacle, not a competitor. Parked
deliberately; revisit only if position sensing ever appears.

## Per-car plumbing

The Command characteristic's per-car power bytes (`0x3B0A` bytes 1–6, `0…0x3f`) already
carry the power level, currently the same value for all six cars. Two things change:

- `PowerState.power` in `ble` becomes a **per-car vector** rather than one scalar.
- `race_state` gains a top-level per-car power field, so lapdata can drive it.

⚠️ **Nothing writes continuously.** Writes stay edge-triggered as today: a cap changes at a
race transition or a lineup change, not per tick.

⚠️ **No clock impact.** This is command 3 at a varying multiplier, so the powerbase counter
never stops and no new clock is started (see CLAUDE.md, "Yellow flags").

### Ownership: lapdata decides, BLE writes

`ble` sees only car IDs 1–6 and must stay dumb — it knows nothing about drivers, sessions or
handicaps, so all policy lives in lapdata, which has the lineup. lapdata's `lane` **is** the
powerbase's digital car ID (1–6), so the mapping is direct.

### Transport: a top-level `car_power` in `race_state`

`ble` already subscribes to `race_state` for its power writes:

```json
"car_power": [100, 100, 60, 100, 100, 100]
```

Six entries, indexed by car ID 1–6, **percent of full power (0–100)**, always present and
complete — including empty lanes, which get 100.

Top-level rather than a field on each `drivers[]` entry because:

- The FastestLap serialisation's `session_drivers[]` is not lane-indexed and its `lane` is
  `None` for drivers not in the current race. A top-level array works for both
  serialisations.
- `ble` should not have to parse driver records to find a byte.
- It must cover all six IDs, including lanes with no driver.

**Percent, not the raw byte.** Layers 2+ must not carry hardware units; `ble` converts
percent → `0…0x3f` in `power_pct_to_multiplier()`.

### Precedence: one resolved value, computed in one place

The Command write carries one byte per car, so limits cannot be layered as separate writes.
lapdata resolves them, **most restrictive wins**:

```
car_power[car] = min(driver_cap[car], power_pct)
```

`power_pct` is already 0 when the race is stopped and the Safety Car value under a safety
car, so both follow from the `min()`.

⚠️ **A driver cap must never be able to raise a stopped car off zero.** Do not implement
this as "apply the cap unless paused", which inverts under any future state that also stops
the cars.

⚠️ **Connect-time writes must carry the vector too.** `run()` writes the last-seen power on
every BLE connect, so a reconnect while stopped doesn't set cars moving with marshals on
track. A reconnect must likewise restore the per-car vector, not blanket full power.

## The driver cap

### Where the setting lives: on the driver

`drivers.max_power` — nullable INT, percent, `None` = full. Edited in the Admin driver form.
Needs a new numbered migration, with `model.py` kept in step.

Global rather than per-session, because unlike the proposed fuel handicap this is a property
of the person: a nine-year-old is nine years old in every session of the meeting. If a
per-session override is ever wanted, `session_drivers` already exists for that shape.

### It changes results, so it must be visible and recorded

⚠️ A silent handicap that alters finishing order is worse than no handicap:

- The leaderboard and session page should mark a capped driver. Wording should say what it
  is (e.g. "75%"), not imply a disadvantage.
- `driver_races` should record the cap in force for that race, so a result can be re-read
  after the meet. Cheap to add now, impossible to reconstruct later.

### ⚠️ A cap is not a proportional speed reduction

HW-03 measured four coarse points on one car (`0x3f` ran, `0x2f` slower, `0x20` slower
again, `0x00` stopped). The response is non-linear and untuned, and will differ per car and
with track voltage. So "75%" is a **nominal** setting, not a promise about speed, and the
Admin form should be worded accordingly until a calibration sweep exists.

**The throttle profile characteristic is probably the better mechanism.** `0xFF01`–`0xFF06`
write a 64-entry throttle→power curve per car. Scaling the multiplier flattens the top of
the trigger travel — the last third of the pull does nothing — whereas reshaping the curve
keeps the whole trigger range usable at reduced pace, which is what a young driver wants.
Recommend shipping the multiplier version first (it reuses everything above) and treating
the profile version as the refinement, since it needs a per-car write, a profile to restore
on release, and its own hardware validation.

⚠️ **A cap can be too low to move the car at all.** Static friction from a standstill is
higher than what sustains motion, so a value that keeps a rolling car going may leave it
stuck on the grid or stalled out of a corner. Measure the minimum usable value before the
Admin form decides its floor.

## Capability advertising

`max_power` only works with power control. Without `power_control` in the Layer 1's
advertised capabilities (GPIO), disable or hide the setting — on the capability, never on
the `layer1` name. See CLAUDE.md, "Layer 1 capability advertising".

## Hardware validation needed

- **A finer multiplier sweep, on more than one car**, to know whether percent→byte should be
  linear or curved, and how much cars differ.
- **The minimum usable multiplier**, from a standstill and out of a corner.

These extend the HW-03 sweep; `hardware_check.py` already steps the multiplier under a held
trigger.

## Open questions

1. **Does a driver cap apply during a safety car, or is the safety-car value absolute?**
   `min()` says the cap still applies, so a young driver is no slower than the safety car
   but never faster than their cap. Confirm that's wanted.
2. **Percent or a named level?** "75%" is honest about being nominal; "Novice / Junior /
   Full" hides the non-linearity behind a label the operator can't misread.
3. **Should the cap follow the driver or the car?** A slower *car* is the other way to
   handicap. Driver is recommended because the reason is the driver's age.
