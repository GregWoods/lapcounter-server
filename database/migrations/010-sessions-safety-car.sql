-- Yellow flag, rethought (#73, Greg 2026-12-12). Two separate yellow flags, each its own
-- RaceControl button:
--
--   Yellow Flag - Dash Window   full power for yellow_grace_seconds (laps count), then the
--                               race stops: power 0 with power control, or a told-to-stop
--                               race with the lap penalty without it. Never a reduced power.
--   Yellow Flag - Safety Car    at once, every car at safety_car_power_pct with no
--                               overtaking, and laps count, until the operator resumes.
--                               Power control only.
--
-- So the two old percentages go: the Dash Window is always 100 then 0, and the only
-- reduced power is the Safety Car's.

ALTER TABLE sessions DROP COLUMN yellow_grace_power_pct;
ALTER TABLE sessions DROP COLUMN yellow_post_grace_power_pct;
ALTER TABLE sessions ADD COLUMN safety_car_power_pct INT NOT NULL DEFAULT 40
    CHECK (safety_car_power_pct BETWEEN 1 AND 100);
