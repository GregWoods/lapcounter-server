from typing import Optional
from decimal import Decimal
from datetime import date, datetime, time
from sqlmodel import Field, SQLModel, create_engine, UniqueConstraint

# The driver half of a DriverWithLane, copied when a driver is put on a lane slot.
DRIVER_ATTRS = (
    'id', 'driver_name', 'completed_races', 'sit_out_next_race', 'disqualified',
    *(f'lane{n}_count' for n in range(1, 7)),
    *(f'session_lane{n}_count' for n in range(1, 7)),
    'last_lane', 'random_value',
)


class DriverWithLane(SQLModel):
    id: int = 0
    driver_name: str = ""
    completed_races: int = 0
    sit_out_next_race: bool = False
    sat_out_of_race: bool = False  # withdrawn from the pending race (RaceControl's Other drivers)
    disqualified: bool = False   # removed from the rest of this session (per-session, not the global sit_out flag)
    lane1_count: int = 0
    lane2_count: int = 0
    lane3_count: int = 0
    lane4_count: int = 0
    lane5_count: int = 0
    lane6_count: int = 0
    # The same counts over this session's races only (#144). A session can put different
    # cars on the lanes, so these are what a driver notices: "same car again".
    session_lane1_count: int = 0
    session_lane2_count: int = 0
    session_lane3_count: int = 0
    session_lane4_count: int = 0
    session_lane5_count: int = 0
    session_lane6_count: int = 0
    # Lane in the driver's most recent race of this meeting; None if they haven't raced.
    last_lane: Optional[int] = None
    random_value: float = 0.0
    lane_number: int = 0
    lane_color: str = ""
    lane_enabled: bool = True
    car_picture: str = ""  # car image filename for this lane, e.g. "GT_Porsche_Black.jpg"
    car_id: Optional[int] = None  # the car on this lane, so a car picker can mark it


    @classmethod
    def create(cls, *, driver=None, lane=None):
        """Factory method to create a new driver with lane
        
        Args:
            lane: Lane information to add
            driver: Driver information to copy
        """
        driver_with_lane = cls()

        if driver is not None:
            driver_with_lane.add_driver_to_lane(driver)

        if lane is not None:
            driver_with_lane.lane_number = lane.lane_number
            driver_with_lane.lane_color = lane.color
            driver_with_lane.lane_enabled = lane.enabled

        return driver_with_lane


    @classmethod
    def create_blank(cls):
        """Factory method to create a blank driver"""
        return cls()
    

    def add_lane(self, lane):
        """Add lane to driver"""
        if lane is not None:
            self.lane_number = lane.lane_number
            self.lane_color = lane.color
            self.lane_enabled = lane.enabled
    

    def add_driver_to_lane(self, driver):
        for attr in DRIVER_ATTRS:
            setattr(self, attr, getattr(driver, attr))


class RaceSessionWithState(SQLModel):
    id: Optional[int]
    meeting_id: Optional[int]
    session_type: str
    end_condition: str
    end_condition_info: Optional[int]
    races_per_driver: Optional[int] = None
    max_sit_outs: Optional[int] = None
    # These four were previously missing here, so re-opening a session to edit it always
    # showed the Admin form's hardcoded defaults instead of what was actually saved — and
    # saving again silently reset the DB back to those defaults. Added alongside the new
    # power/penalty fields so all four round-trip correctly.
    yellow_grace_seconds: int = 5
    safety_car_power_pct: int = 40
    yellow_lap_penalty_laps: int = 0
    min_lap_time: float = 3.0  # seconds; crossings closer than this are phantom triggers
    start_grid: str = 'BehindLine'  # 'InFrontOfLine' or 'BehindLine' — which crossing ends lap 1
    timing_source: Optional[str] = None  # Layer 1 whose crossings count; None = lapdata decides (#116)
    scoring_method: str
    scoring_points: Optional[str]
    start_time: Optional[time]
    end_time: Optional[time]
    state: str  # 'NotStarted', 'InProgress', 'Finished'


class RaceSessionSummary(RaceSessionWithState):
    # Projected total races for the session ("X races"); None for sessions with no
    # races_per_driver target (total is open-ended / operator-ended).
    races_total: Optional[int] = None


class SessionDriverFastestLap(SQLModel):
    driver_id: int
    driver_name: str
    session_fastest_lap: Optional[float] = None
    # When that lap was set (unix seconds, driver_laps.crossed_at): lapdata's tie-break.
    session_fastest_lap_at: Optional[float] = None
    # lapdata's ranking as stored (session_drivers.position); None = unranked.
    position: Optional[int] = None


class NextRaceSetup(SQLModel):
    race_id: int = 0
    race_number: int = 1
    # Set on a restarted race's replacement (#124): lapdata, holding that race Abandoned,
    # stages the queue head only once it names it here.
    replaces_race_id: Optional[int] = None
    session_number: Optional[int] = None  # 1-based ordinal of the session within its meeting
    count_first_crossing: bool = False
    can_fill: bool = False  # an empty enabled lane has someone the queue would put on it
    lane_assignments: list[DriverWithLane] = []
    other_drivers: list[DriverWithLane] = []
    session_races_done: int = 0
    session_races_total: Optional[int] = None  # None for non-RacesPerDriver sessions
    session_type: str = 'Points'
    race_duration_seconds: Optional[int] = None  # seconds; set for time-limited races
    target_laps: Optional[int] = None  # laps; set for lap-limited races. The counterpart of
    # race_duration_seconds: without it lapdata has to guess a lap target for a staged race,
    # and a session set to 5 laps still showed 20 until the race was armed.
    yellow_grace_seconds: int = 5  # full-power seconds after a yellow flag before power cuts
    safety_car_power_pct: int = 40  # % power under Yellow Flag - Safety Car (power_control only)
    yellow_lap_penalty_laps: int = 0  # laps deducted for crossing after grace expiry (GPIO-only, Points sessions only)
    min_lap_time: float = 3.0  # seconds; lapdata drops crossings closer together than this
    timing_source: Optional[str] = None  # Layer 1 name whose crossings count; None = lapdata decides (#116)
    session_drivers: list[SessionDriverFastestLap] = []  # FastestLap sessions only


