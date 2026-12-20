# UI checks to make

Things to look at by eye that unit tests can't cover. Add a line when a change needs
one; tick it off (`[x]`) and note the date once checked.

## Pending

- [ ] **#126 Fastest Lap currentrace, racing first.** Run a Fastest Lap race with some drivers
  on track and some idle. While it is `ArmedForStart`/`Running`/`Yellow`/`SafetyCar`/`Paused`
  the racing drivers lead, a blank gap follows, then the others, each group in session order,
  and the first column is the *session* position. Before the race and after `Finished`
  everyone shows in session order, except in a new session with no lap times yet, where
  the first race's drivers lead. Check a pause mid-race does not reshuffle, and that rows
  still slide smoothly when a driver moves up.
