# Session points page: design handoff (option B)

Target: the "Session N — Points — <event>" page (landscape grid; portrait variant "C" below).
Mockup: https://claude.ai/artifact/7qNUtBKRkNhDdDMcVt9mXr (page "Session points", boards P-B landscape, P-C portrait). Match B visually. Ignore A, B2, C2.

## Decisions

1. **Past, current and future races must be obviously different.**
   - Past race: dark rounded box (`#262626`, radius ~10px) holding the points number.
   - Current / next race: its own highlighted column with a "NEXT" badge under the header (e.g. "R6 / NEXT"). Slightly lighter column background than the rest.
   - Future race: no box, just a small lane pill.
2. **Points are primary, lane colour is secondary.**
   - The lane colour is NOT a cell border or background in past races. It is a small bar (about 22x5px) under the number, inside the dark box.
   - Number is 26px. Bold white if the driver finished on the podium (6+ points, i.e. 1st-3rd), otherwise regular `#cfcfcf`.
   - Future races: pill about 24x10px at ~50% opacity in the lane colour.
   - Next race: pill about 42x20px, solid, full lane colour.
3. **Lane colours.** Vivid set for pills and bars: red `#e5484d`, green `#30a46c`, blue `#5b6cff`, yellow `#f5d02e`, orange `#f59e1b`, white `#f0f0f0`. Use the app's existing lane colours if they differ, but keep them consistent across the page. Do not reuse the same palette for gold/silver/bronze text.
4. **Ordering is by points per race (Avg), not total.** Drivers have raced different numbers of races at any point (3 of 10 vs 4 of 10), so total points is not like for like.
   - Sort key: average = points / races raced, descending.
   - **Tie-break: more races raced ranks higher.**
   - Ties show as `2=` in the Pos column when avg AND races are equal.
   - Once everyone has raced the same number of races, Avg order equals total order.
5. **Columns, left to right:** Pos, Driver, Pts (total, secondary: 20px/600/`#d8d8d8`), **Avg** (bold, 22px, with a ▾ in the header to mark the sort key; 1 decimal place), Races (`3/10`, muted), then R1..R15.
   - Avg REPLACES the old "Gap" column. Do not show gap.
6. **Legend/footer line:** "Dark block = result (pill shows the lane) · Pill alone = lane still to race, larger for the next race · Bold = podium · Ordered by Avg (points per race), ties to whoever has raced more · Pts = total".
7. Sit-outs are blank cells (3 of 9 drivers sit out each race). Points per finishing position: 10, 8, 6, 4, 3, 2.

## Portrait variant (C)

- Sticky left columns: Pos, Driver (name with a sub-line `28 pts · 3/10`), big **Avg** number on the right of the sticky block.
- The race grid scrolls sideways and opens scrolled so the last result and the NEXT column are visible.
- Same cell styles as B (dark box + lane bar, pills, highlighted NEXT column).
- Header: title on one line, event name and "after race 5 of 15" as a sub-line.

## Sample data used in the mockup (for checking)

After race 5 of 15, R6 next. Expected order: Olivia 28 pts 9.3 (3/10), Dave 20 pts 6.7 (3/10), Greg 20 pts 6.7 (3/10), Bob 24 pts 6.0 (4/10), Alice 17 pts 5.7, Frank 15 pts 5.0, Hannah 13 pts 4.3, Eve 16 pts 4.0 (4/10), Charlie 12 pts 3.0 (4/10).
Dave and Greg show `2=`; Bob is 4th.
