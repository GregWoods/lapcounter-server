-- The Cars page (#147): cars are created and edited in the UI, so one that has raced can't
-- simply be deleted (driver_races, session_cars and meeting_cars point at it).
--
-- cars.retired  TRUE = no longer in use: kept for the races it ran in, but left out of
--               every car picker. Deleting is allowed only for a car nothing refers to.

ALTER TABLE cars ADD COLUMN retired BOOLEAN NOT NULL DEFAULT FALSE;
