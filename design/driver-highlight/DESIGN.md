# Race screen, portrait: tap your name to highlight yourself

Agreed with Greg on 23 Dec 2026. A change to the portrait **Race screen** (all drivers), not a new page.
Pictures: `1-nobody-highlighted.png`, `2-highlighted.png`, `3-some-finished.png`.
`mockup-source.html` holds the mockup's markup and tap logic, for reference only; do not port its hard-coded
colours, sizes or data. Use the app's existing lane colour variables and components.

## Behaviour
- Tap a driver to highlight them; tap them again to return to the normal list. Tapping another driver moves the highlight.
- Remember the pick on that phone, keyed by **driver, not lane**, so it applies when the next race loads.
  If that driver is not in the race, show the normal list.
- Height changes animate (about 0.2 s).

## Nobody highlighted
As the current Race screen, except: no P1-P6 during the race (row order is the position), and the right column
reads "Laps left" with the number.

## Highlighted driver (446 of 844 px in the mockup; take the space the others leave)
- Name strip in the lane colour, about 80 px; white 3 px outline round the card.
- Three columns below:
  1. Car photo (about 176 px high), with **Fastest lap** underneath, filling the rest.
  2. **Lap times**, newest at the top and larger. No lap numbers. As many as fit (10 in the mockup).
  3. "Laps left" and a large number; the chequered flag once finished.
- Lap time colours: green = the driver's own fastest, purple = fastest of the race, otherwise plain.
- Greg will experiment with animating a new time arriving, so give list items stable keys.

## Other drivers while someone is highlighted (about 64 px each)
Small car photo, name on the lane colour, and the gap **relative to the highlighted driver**. No lap times.
- Different lap count: their laps left minus the highlighted driver's. Ahead is minus ("-1 lap"),
  behind is plus ("+2 laps"). Large and bold.
- Same lap: seconds, "-1.4 sec" / "+1.4 sec". Deliberately quieter: smaller, regular weight, slightly faded.
- Finished: chequered flag instead of a gap.

## Already in the code (check before building)
- A separate driver page exists (`components/DriverPage`, route `driver/:driverId`). This design came after it.
  **Ask Greg whether to keep, change or remove that page.** Its gap logic may be reusable.
- A finished flag already exists on the Race screen. Reuse it; the mockup's flag is only a stand-in.

## Check or ask; not settled
- Is each driver's full lap history for the race available to this page, including after a reload?
  The mockup's older lap times are invented.
- Where the same-lap seconds gap comes from (it changes at most once a lap).
- What the others show once the highlighted driver has finished.
- Layout with fewer than six drivers.
- Finished-race view: show the chequered flag where finishing position was shown.
