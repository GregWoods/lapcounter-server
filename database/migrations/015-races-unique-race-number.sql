-- Race numbers are unique within a session (#148). Before this, two code paths numbered
-- races independently and the Pi had two "Race 2"s and no Race 1.
--
-- First renumber what is there, in the same order next_race.plan_race_numbers() uses
-- (races that ran by start time, then the queue by number, a restart's replacement first),
-- then enforce it. Abandoned races (#124) keep their old number and are left out of both:
-- their replacement deliberately reuses it.

WITH ordered AS (
    SELECT id,
           row_number() OVER (
               PARTITION BY session_id
               ORDER BY (state = 'NotStarted'), started_at NULLS LAST, race_number NULLS LAST,
                        (replaces_race_id IS NULL), id
           ) AS n
    FROM races
    WHERE state <> 'Abandoned'
)
UPDATE races r SET race_number = o.n
FROM ordered o
WHERE r.id = o.id AND r.race_number IS DISTINCT FROM o.n;

CREATE UNIQUE INDEX races_session_race_number_key
    ON races (session_id, race_number) WHERE state <> 'Abandoned';
