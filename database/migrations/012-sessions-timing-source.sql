-- Run BLE and GPIO together, with each session choosing which one counts laps (#116).
--
-- sessions.timing_source  the Layer 1 name ('ble', 'gpio') whose crossings count. NULL =
--                         no choice: lapdata counts the only Layer 1 running, or, with
--                         more than one, the one with the finest timing_resolution_ms.
--
-- A new void crossing outcome:
--   other_source  a crossing from a Layer 1 that isn't the race's timing source. Stored
--                 with its own clock and counter for comparing the two (#117); never a lap.

ALTER TABLE sessions ADD COLUMN timing_source VARCHAR(20);

ALTER TABLE driver_laps DROP CONSTRAINT driver_laps_outcome_valid;
ALTER TABLE driver_laps ADD CONSTRAINT driver_laps_outcome_valid
    CHECK (outcome IN ('counted', 'start_line', 'yellow_flag', 'baseline', 'too_short',
                       'other_source'));
