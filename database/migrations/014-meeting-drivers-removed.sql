-- Meeting roster (#142): a driver can be taken out of a meeting.
--
-- meeting_drivers.removed  TRUE = no longer in this meeting: kept so the races and results
--                          they already have still show their name, but the scheduler
--                          ignores them. Not a disqualification (no session_drivers flag).
--                          Registering them again clears it.

ALTER TABLE meeting_drivers ADD COLUMN removed BOOLEAN NOT NULL DEFAULT FALSE;
