-- Restart Race (#124): an operator abandons a race and runs it again with the same lineup.
--
--   Abandoned        a new terminal race state, reached only from NotStarted or Running.
--                    The race keeps its driver_laps and race_penalties for traceability,
--                    but counts for nothing: races_per_driver, sit-out skips, lane balance,
--                    results and Fastest Lap bests all read Finished (or Running) races only.
--   replaces_race_id the race an operator restarted, on its replacement. The replacement
--                    takes the abandoned race's place at the head of the queue (same
--                    race_number, same lineup and cars), and lapdata waits for a queue head
--                    that names its abandoned race before staging it.

ALTER TABLE races DROP CONSTRAINT races_state_check;
ALTER TABLE races ADD CONSTRAINT races_state_check
    CHECK (state IN ('NotStarted', 'Running', 'Finished', 'Abandoned'));

ALTER TABLE races ADD COLUMN replaces_race_id INT REFERENCES races(id);
CREATE UNIQUE INDEX races_replaces_race_id_key ON races (replaces_race_id);
