import os
import subprocess
import time as time_module
import logging
import traceback
import uuid
from contextlib import asynccontextmanager
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from fastapi.staticfiles import StaticFiles
from sqlmodel import Field, Session, SQLModel, create_engine, func, select
from typing import Annotated, Optional
from datetime import datetime, timezone
from fastapi import Body, Depends, FastAPI, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field as PydanticField
from sqlalchemy.exc import IntegrityError
from settings import Settings
from model import *
from responsemodel import RaceSessionWithState, RaceSessionSummary
from next_race import _build_race_setup, get_drivers_for_next_race_sql, assign_drivers_to_lanes, load_pending_race, load_current_race, find_pending_race, get_active_meeting, get_active_meeting_id, get_active_session, session_with_state, set_lane_enabled, sit_out_pending_lane, add_driver_to_pending_lineup, recalculate_meeting_driver_names, select_balanced_race_drivers, compute_session_progress, load_race_queue, remove_pending_races, queued_lanes, build_session_schedule, save_session_schedule, record_withdrawal, clear_withdrawal, session_skip_counts, set_driver_disqualified, clear_session_withdrawals, count_running_race, running_race_lineup
from next_race import set_session_lane_car, session_lane_cars, rebuild_queue_behind_head, fill_empty_lanes
from points import session_points_rows, meeting_rankings
import app_settings
import session_races
import cars as cars_module
import race_lifecycle
import race_state_subscriber

settings = Settings()

logger = logging.getLogger('uvicorn.error')
logger.setLevel(logging.DEBUG)

#asyncio_engine = create_async_engine(
#engine = create_engine(f"postgresql://{settings.DB_USER}:{settings.DB_PASSWORD}@{settings.DB_HOST}:{settings.DB_PORT}/{settings.DB_DATABASE}")
#    connect_args={"check_same_thread": False},
#    echo=True)
try:
    connection_string = f"postgresql://{settings.DB_USER}:{settings.DB_PASSWORD}@{settings.DB_HOST}:{settings.DB_PORT}/{settings.DB_DATABASE}"
    print(f"Connection string: {connection_string}")
    engine = create_engine(connection_string)
except Exception as e:
    print(f"Error creating engine: {e}")
    raise



def get_session():
    with Session(engine) as dbsession:
        yield dbsession

SessionDep = Annotated[Session, Depends(get_session)]

@asynccontextmanager
async def lifespan(_app: FastAPI):
    # The race lifecycle (Running, Finished, session auto-end) is persisted from lapdata's
    # race_state, not POSTed by lapdata (#79). See race_lifecycle.py.
    client = race_state_subscriber.start(engine, settings.MQTT_HOSTNAME, settings.MQTT_PORT)
    _app.state.mqtt_client = client   # PUT /settings publishes the powerbase choice on it
    try:
        yield
    finally:
        race_state_subscriber.stop(client)


# No create_all here, deliberately: migrate.py (the `migrate` compose service, which this
# container waits for) is the only thing that builds the schema. A create_all-built table
# differs from the migrated one — it lost every lap once (#84).
app = FastAPI(lifespan=lifespan)

@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    error_detail = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    logger.error(f"Unhandled exception: {error_detail}")
    return JSONResponse(
        status_code=500,
        content={"message": str(exc), "detail": error_detail},
    )

app.mount("/media", StaticFiles(directory=settings.MEDIA_FOLDER), name="media")


async def limit_photo_upload(request: Request, call_next):
    """Refuse an oversized car photo upload (#147) before its body is read: the multipart
    parser would otherwise spool the whole thing to the Pi's SD card first."""
    if request.method == 'PUT' and request.url.path.startswith('/cars/') and request.url.path.endswith('/photo'):
        length = request.headers.get('content-length')
        if length is None or not length.isdigit():
            return JSONResponse(status_code=411, content={"detail": "Upload needs a Content-Length"})
        if int(length) > cars_module.MAX_PHOTO_BYTES + 64 * 1024:   # room for the multipart framing
            return JSONResponse(status_code=413, content={"detail": "Photo is too large (10 MB at most)"})
    return await call_next(request)

# Added before CORS, so it sits inside it and its refusals still carry CORS headers (the
# last middleware added is the outermost).
app.add_middleware(BaseHTTPMiddleware, dispatch=limit_photo_upload)

# Any origin. CORS is an EXACT match on scheme+host+port, so a fixed list means the API
# only works when the browser reached React on the one address it was built for — which is
# what tied this stack to 192.168.8.3. React now derives its API address from whatever host
# served the page, so the origin is whatever the Pi's address happens to be, and the API
# can't know it in advance. Safe here: the API is unauthenticated anyway and lives on a
# private, offline race network. allow_origin_regex (not allow_origins=["*"]) because the
# wildcard is rejected by browsers when credentials are allowed; this echoes the origin back.
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"https?://.*",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

GENERIC_CAR_PICTURE = 'GT_AA_Generic.jpg'


def car_picture_url(request: Request, picture: Optional[str]) -> str:
    # From the request, not a configured address: the browser must fetch these images from
    # the same host it reached the API on. A car with no photo shows the generic one.
    base = f"{str(request.base_url).rstrip('/')}/{settings.CARS_MEDIA_FOLDER}"
    return f"{base}/{picture or GENERIC_CAR_PICTURE}"


@app.get("/api/cars")
def get_cars(dbsession: SessionDep, request: Request):
    """The cars a picker offers (RaceControl's lineup): every car not retired,
    photo or not. Cars without a photo used to be left out, so a car added without one
    could never be put on a lane."""
    cars = dbsession.exec(select(Car).where(Car.retired == False).order_by(Car.name)).all()  # noqa: E712
    return [
        {"id": c.id, "name": c.name, "picture": c.picture, "url": car_picture_url(request, c.picture)}
        for c in cars
    ]


# ── The Cars page (#147) ──────────────────────────────────────────────

class CarIn(BaseModel):
    """A car as the Cars page edits it. Every field optional, so PATCH sends only changes."""
    name: Optional[str] = None
    car_model_id: Optional[int] = None
    tyre_id: Optional[int] = None
    magnet: Optional[bool] = None
    weight_added: Optional[float] = PydanticField(default=None, ge=0)
    modifications_notes: Optional[str] = None
    chip_hardware_id: Optional[int] = None
    chip_firmware_id: Optional[int] = None
    rfid: Optional[str] = None
    retired: Optional[bool] = None


def _car_out(car: Car, request: Request, uses: dict) -> dict:
    return {
        **car.model_dump(),
        "weight_added": float(car.weight_added or 0),
        "url": car_picture_url(request, car.picture),
        "has_photo": bool(car.picture),
        # Why it can't be deleted (empty = it can); the page offers Retire instead.
        "delete_blockers": cars_module.delete_blockers(*uses.get(car.id, (0, 0, 0))),
    }


def _car_uses(dbsession, car_ids=None) -> dict:
    """car_id -> (races, sessions with it on a lane, meetings listing it)."""
    def counts(column):
        q = select(column, func.count()).group_by(column)
        if car_ids is not None:
            q = q.where(column.in_(car_ids))
        return dict(dbsession.exec(q).all())
    races = counts(DriverRace.car_id)
    sessions = counts(SessionCar.car_id)
    meetings = counts(MeetingCar.car_id)
    ids = set(races) | set(sessions) | set(meetings)
    return {i: (races.get(i, 0), sessions.get(i, 0), meetings.get(i, 0)) for i in ids if i is not None}


def _get_car_or_404(dbsession, car_id: int) -> Car:
    car = dbsession.get(Car, car_id)
    if not car:
        raise HTTPException(status_code=404, detail="Car not found")
    return car


@app.get("/cars")
def list_cars(dbsession: SessionDep, request: Request):
    """Every car, retired ones included (the Cars page shows them apart)."""
    cars = dbsession.exec(select(Car).order_by(Car.retired, Car.name)).all()
    uses = _car_uses(dbsession)
    return [_car_out(c, request, uses) for c in cars]


@app.get("/cars/options")
def car_options(dbsession: SessionDep):
    """The lists the car form chooses from: models (with make and category), tyres and chips.
    These are reference data (migration 002)."""
    makes = {m.id: m.name for m in dbsession.exec(select(CarManufacturer)).all()}
    categories = {c.id: c.name for c in dbsession.exec(select(CarCategory)).all()}
    return {
        "models": [
            {"id": m.id, "name": m.name, "make": makes.get(m.manufacturer_id),
             "category": categories.get(m.car_category_id)}
            for m in dbsession.exec(select(CarModel).order_by(CarModel.name)).all()
        ],
        "tyres": [
            {"id": t.id, "name": " ".join(p for p in (t.brand, (t.compound or '').strip(), t.size) if p)}
            for t in dbsession.exec(select(CarTyre).order_by(CarTyre.id)).all()
        ],
        "chip_hardwares": [{"id": c.id, "name": c.name}
                           for c in dbsession.exec(select(ChipHardware).order_by(ChipHardware.id)).all()],
        "chip_firmwares": [{"id": c.id, "name": c.name}
                           for c in dbsession.exec(select(ChipFirmware).order_by(ChipFirmware.id)).all()],
    }


@app.post("/cars", status_code=201)
def create_car(car_in: CarIn, dbsession: SessionDep, request: Request):
    fields = car_in.model_dump(exclude_none=True)
    if not (fields.get("name") or "").strip():
        raise HTTPException(status_code=422, detail="A car needs a name")
    fields["name"] = fields["name"].strip()
    car = Car(magnet=False, weight_added=0, **fields)
    dbsession.add(car)
    _commit_car(dbsession)
    dbsession.refresh(car)
    return _car_out(car, request, {})


def _commit_car(dbsession):
    # An unknown model, tyre or chip id is the caller's mistake, not a server error.
    try:
        dbsession.commit()
    except IntegrityError:
        dbsession.rollback()
        raise HTTPException(status_code=422, detail="Unknown model, tyre or chip")


def _active_session_lanes_with_car(dbsession, car_id: int) -> list:
    """The enabled lanes the active session races this car on, or [] (no session too)."""
    try:
        race_session = get_active_session(dbsession)
    except HTTPException:
        return []
    return [l["lane"] for l in session_lane_cars(dbsession, race_session)
            if l["car_id"] == car_id and l["lane_enabled"]]


@app.patch("/cars/{car_id}")
def update_car(car_id: int, car_in: CarIn, dbsession: SessionDep, request: Request):
    car = _get_car_or_404(dbsession, car_id)
    # exclude_unset, not exclude_none: the form clears an optional field (no tyre) with null.
    fields = car_in.model_dump(exclude_unset=True)
    if "name" in fields:
        if not (fields["name"] or "").strip():
            raise HTTPException(status_code=422, detail="A car needs a name")
        fields["name"] = fields["name"].strip()
    for required in ("magnet", "weight_added", "retired"):
        if required in fields and fields[required] is None:
            del fields[required]
    if fields.get("retired") and not car.retired:
        # Retiring only hides a car from the pickers: it would carry on racing on its lane,
        # recorded in every race, while the car picker could no longer offer it back.
        lanes = _active_session_lanes_with_car(dbsession, car.id)
        if lanes:
            raise HTTPException(status_code=409, detail=(
                f"{car.name} is on lane {', '.join(map(str, lanes))} this session: put another car "
                f"there first (tap its picture in Race Control's lineup), then retire it."))
    for key, value in fields.items():
        setattr(car, key, value)
    dbsession.add(car)
    _commit_car(dbsession)
    dbsession.refresh(car)
    return _car_out(car, request, _car_uses(dbsession, [car.id]))


@app.delete("/cars/{car_id}", status_code=204)
def delete_car(car_id: int, dbsession: SessionDep):
    """Only a car nothing refers to: one that has raced is retired instead, so its races
    keep their car."""
    car = _get_car_or_404(dbsession, car_id)
    blockers = cars_module.delete_blockers(*_car_uses(dbsession, [car.id]).get(car.id, (0, 0, 0)))
    if blockers:
        raise HTTPException(status_code=409, detail=f"Can't delete {car.name}: {'; '.join(blockers)}. Retire it instead.")
    picture = car.picture
    dbsession.delete(car)
    dbsession.commit()
    _remove_uploaded_photo(picture)


def _remove_uploaded_photo(picture):
    # Built-in pictures are never deleted (other cars may use them); see cars.is_uploaded_photo.
    if cars_module.is_uploaded_photo(picture):
        try:
            os.remove(os.path.join(settings.CARS_MEDIA_FOLDER, picture))
        except FileNotFoundError:
            pass


@app.put("/cars/{car_id}/photo")
def upload_car_photo(car_id: int, photo: UploadFile, dbsession: SessionDep, request: Request):
    """Replace a car's photo. Saved under a new name in CARS_MEDIA_FOLDER, which on the Pi is
    the car_images volume, so it survives image updates; a replaced upload is deleted.

    A plain def, so its file and DB work runs in the threadpool rather than stalling every
    other request. An oversized body is refused before it is parsed, by limit_photo_upload."""
    car = _get_car_or_404(dbsession, car_id)
    data = photo.file.read(cars_module.MAX_PHOTO_BYTES + 1)
    if len(data) > cars_module.MAX_PHOTO_BYTES:
        raise HTTPException(status_code=413, detail="Photo is too large (10 MB at most)")
    try:
        filename = cars_module.photo_filename(car.id, cars_module.sniff_photo_type(data))
    except ValueError as e:
        raise HTTPException(status_code=415, detail=str(e))
    path = os.path.join(settings.CARS_MEDIA_FOLDER, filename)
    os.makedirs(settings.CARS_MEDIA_FOLDER, exist_ok=True)
    with open(path, 'wb') as f:
        f.write(data)
    old = car.picture
    car.picture = filename
    try:
        dbsession.add(car)
        dbsession.commit()
    except Exception:
        os.remove(path)   # never leave a photo no car points at
        raise
    dbsession.refresh(car)
    _remove_uploaded_photo(old)
    return _car_out(car, request, _car_uses(dbsession, [car.id]))


@app.get("/meetings")
def get_all_meetings(dbsession: SessionDep):
    try:
        meetings = dbsession.exec(select(Meeting)).all()
        return meetings
    except Exception as e:
        logger.error(f"Error retrieving meetings: {str(e)}")
        logger.error(traceback.format_exc())
        error_detail = { "message": str(e), "traceback": traceback.format_exc(), "model": str(Meeting.__dict__) }
        raise HTTPException(status_code=500, detail=error_detail)

@app.get("/meetings/active", response_model=Meeting)
def get_active_meeting_endpoint(dbsession: SessionDep):
    return get_active_meeting(dbsession)


@app.get("/meetings/by-public-id/{public_id}", response_model=Meeting)
def get_meeting_by_public_id(public_id: uuid.UUID, dbsession: SessionDep):
    meeting = dbsession.exec(select(Meeting).where(Meeting.public_id == public_id)).first()
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")
    return meeting


@app.get("/meetings/upcoming")
def get_upcoming_meetings(dbsession: SessionDep):
    try:
        meetings = dbsession.exec(select(Meeting).where(Meeting.date >= date.today())).all()
        return meetings
    except Exception as e:
        logger.error(f"Error retrieving meetings: {str(e)}")
        logger.error(traceback.format_exc())
        error_detail = { "message": str(e), "traceback": traceback.format_exc(), "model": str(Meeting.__dict__) }
        raise HTTPException(status_code=500, detail=error_detail)


@app.post("/meetings/", response_model=Meeting)
def create_meeting(meeting: MeetingCreate, dbsession: SessionDep) -> Meeting:
    db_meeting = Meeting(**meeting.model_dump())
    dbsession.add(db_meeting)
    dbsession.commit()
    dbsession.refresh(db_meeting)
    return db_meeting


@app.patch("/meetings/{meeting_id}", response_model=Meeting)
def update_meeting(meeting_id: int, update: MeetingUpdate, dbsession: SessionDep) -> Meeting:
    meeting = dbsession.get(Meeting, meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")
    for field, value in update.model_dump(exclude_unset=True).items():
        setattr(meeting, field, value)
    dbsession.add(meeting)
    dbsession.commit()
    dbsession.refresh(meeting)
    return meeting


@app.post("/meetings/{meeting_id}/end", response_model=Meeting)
def end_meeting(meeting_id: int, dbsession: SessionDep) -> Meeting:
    meeting = dbsession.get(Meeting, meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")
    in_progress = dbsession.exec(
        select(RaceSession).where(RaceSession.meeting_id == meeting_id, RaceSession.state == 'InProgress')
    ).first()
    if in_progress:
        raise HTTPException(status_code=409, detail="A session is still in progress — end it first")
    if meeting.ended_at is None:
        meeting.ended_at = datetime.now(timezone.utc)
        dbsession.add(meeting)
        dbsession.commit()
        dbsession.refresh(meeting)
    return meeting


@app.post("/meetings/{meeting_id}/reopen", response_model=Meeting)
def reopen_meeting(meeting_id: int, dbsession: SessionDep) -> Meeting:
    meeting = dbsession.get(Meeting, meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")
    meeting.ended_at = None
    dbsession.add(meeting)
    dbsession.commit()
    dbsession.refresh(meeting)
    return meeting


@app.get("/sessions",
         summary="Get race sessions",
         description="Retrieve all race sessions, or filter by meeting ID",
         response_model=list[RaceSessionSummary])
def get_sessions_by_meeting_id(
    dbsession: SessionDep,
    meeting_id: int = Query(None,
        description="Filter sessions by meeting ID",
    )
):
    try:
        query = select(RaceSession).order_by(RaceSession.id)
        if meeting_id is not None:
            query = query.where(RaceSession.meeting_id == meeting_id)
        race_sessions = dbsession.exec(query).all()
        result = []
        for s in race_sessions:
            races_total = None
            if s.races_per_driver:
                all_drivers = get_drivers_for_next_race_sql(dbsession, race_session_id=s.id)
                _done, races_total = compute_session_progress(s, all_drivers, dbsession)
            result.append(RaceSessionSummary(**s.model_dump(), races_total=races_total))
        return result
    except Exception as e:
        logger.error(f"Error retrieving sessions: {str(e)}")
        logger.error(traceback.format_exc())
        error_detail = { "message": str(e), "traceback": traceback.format_exc(), "model": str(RaceSession.__dict__) }
        raise HTTPException(status_code=500, detail=error_detail)


def get_lanes(dbsession: SessionDep):
    try:
        lanes = dbsession.exec(select(Lane).order_by(Lane.lane_number)).all()
        return lanes
    except Exception as e:
        logger.error(f"Error retrieving lanes: {str(e)}")
        logger.error(traceback.format_exc())
        error_detail = {"message": str(e), "traceback": traceback.format_exc()}
        raise HTTPException(status_code=500, detail=error_detail)
    

@app.post("/sessions/", response_model=RaceSession)
def create_session(session: RaceSessionCreate, dbsession: SessionDep) -> RaceSession:
    db_session = RaceSession(**session.model_dump())
    dbsession.add(db_session)
    dbsession.commit()
    dbsession.refresh(db_session)
    return db_session


@app.get("/sessions/active", response_model=RaceSessionWithState)
def get_active_session_endpoint(dbsession: SessionDep):
    return session_with_state(get_active_session(dbsession), dbsession)


@app.get("/sessions/{session_id}", response_model=RaceSessionWithState)
def get_session(session_id: int, dbsession: SessionDep):
    race_session = dbsession.get(RaceSession, session_id)
    if not race_session:
        raise HTTPException(status_code=404, detail="Session not found")
    return session_with_state(race_session, dbsession)


@app.patch("/sessions/{session_id}", response_model=RaceSession)
def update_session(session_id: int, session_update: RaceSessionUpdate, dbsession: SessionDep):
    race_session = dbsession.get(RaceSession, session_id)
    if not race_session:
        raise HTTPException(status_code=404, detail="Session not found")
    update_data = session_update.model_dump(exclude_unset=True)
    race_session.sqlmodel_update(update_data)
    dbsession.add(race_session)
    dbsession.commit()
    dbsession.refresh(race_session)
    return race_session


@app.get("/races/current/")
def get_current_race(dbsession: SessionDep):
    """The race the UI should show now: the Running race if one exists, else the next
    queued (NotStarted) race. Read-only — the DB is authoritative for *which* race is
    current; lapdata's race_state is a live overlay applied only when race_ids match.
    Returns 404 when no session is in progress (nothing to show until one is started).
    """
    current = load_current_race(dbsession)
    if current:
        return current
    pending = load_pending_race(dbsession)
    if pending:
        return pending
    raise HTTPException(status_code=404, detail="No current race — no session in progress")


@app.get("/races/{race_id}/setup")
def get_race_setup(race_id: int, dbsession: SessionDep):
    """The setup (lineup, car pictures, session labels) of one race, whatever its state —
    the same payload /races/current/ sends. /currentrace reads it for the race lapdata's
    race_state names, so a Finished race keeps its car pictures after its session has
    ended and there is no current race any more. 404 if there is no such race or it has
    no lineup."""
    race = dbsession.get(Race, race_id)
    setup = _build_race_setup(dbsession, race) if race else None
    if not setup:
        raise HTTPException(status_code=404, detail="Race not found or has no lineup")
    return setup


@app.get("/races/running/")
def get_running_race(dbsession: SessionDep):
    """Just the id and number of the race marked Running, or 404. RaceControl polls this on
    every transition to spot a race lapdata has lost; the full /recovery/ payload (lineup,
    session progress, every lap) is far more work than it needs."""
    running = dbsession.exec(
        select(Race).where(Race.state == 'Running').order_by(Race.id.desc())
    ).first()
    if not running:
        raise HTTPException(status_code=404, detail="No race is marked Running")
    return {"race_id": running.id, "race_number": running.race_number}


@app.get("/races/running/recovery/")
def get_running_race_recovery(dbsession: SessionDep):
    """What lapdata needs to pick a race back up after a restart: the Running race, when
    it started, every counted lap per driver and how many crossings each made in all
    (from dbwriter's driver_laps). The DB is
    the durable record; lapdata's race state is in memory only.

    Deliberately not limited to the active session: a Running race whose session was
    ended by hand is exactly the stuck case this exists to surface. 404 when nothing is
    marked Running. Lap times only — the clock anchors and last-crossing counters that
    timed them are gone, which is why lapdata comes back Paused."""
    running = dbsession.exec(
        select(Race).where(Race.state == 'Running').order_by(Race.id.desc())
    ).first()
    if not running:
        raise HTTPException(status_code=404, detail="No race is marked Running")
    rows = dbsession.exec(
        select(DriverRace.driver_id, DriverLap.lap_time)
        .join(DriverLap, DriverLap.driver_race_id == DriverRace.id)
        .where(DriverRace.race_id == running.id, DriverLap.outcome == 'counted')
        .order_by(DriverLap.id)
    ).all()
    laps: dict[str, list[float]] = {}
    for driver_id, lap_time in rows:
        laps.setdefault(str(driver_id), []).append(float(lap_time))
    # Every stored crossing per driver, void ones included (#86). With the grid behind the
    # line, the start-line crossing is what says a driver with no laps has started at all.
    # Not other_source (#116): those are the other Layer 1's view, which the race manager
    # never saw, so counting them would have a driver crossing twice as often.
    crossings: dict[str, int] = {
        str(driver_id): n for driver_id, n in dbsession.exec(
            select(DriverRace.driver_id, func.count(DriverLap.id))
            .join(DriverLap, DriverLap.driver_race_id == DriverRace.id)
            .where(DriverRace.race_id == running.id, DriverLap.outcome != 'other_source')
            .group_by(DriverRace.driver_id)
        ).all()
    }
    # Lap penalties lapdata had already applied live (the GPIO yellow-flag deterrent).
    # driver_laps doesn't reflect them, so without these a restart would hand the laps back.
    lap_penalties: dict[str, int] = {}
    for p in dbsession.exec(
        select(RacePenalty).where(RacePenalty.race_id == running.id, RacePenalty.penalty_type == 'lap')
    ).all():
        lap_penalties[str(p.driver_id)] = lap_penalties.get(str(p.driver_id), 0) + int(p.amount)
    # The same payload /races/pending/ sends, so lapdata loads it through its normal path.
    setup = _build_race_setup(dbsession, running)
    return {
        "race_id": running.id,
        "session_id": running.session_id,
        "race_number": running.race_number,
        "started_at": running.started_at.timestamp() if running.started_at else None,
        "laps": laps,
        "crossings": crossings,
        "lap_penalties": lap_penalties,
        "setup": setup.model_dump() if setup else None,
    }


@app.get("/races/pending/")
def get_pending_race(dbsession: SessionDep):
    """Read-only: the next race to run (head of the session's queue), or 404 if none.

    Races are no longer created on read — the whole session is pre-populated when it
    is started (POST /sessions/start-next) and topped up by regeneration. A 404 here
    means there is no in-progress session with a queued race (e.g. between sessions),
    not that one should be conjured.
    """
    existing = load_pending_race(dbsession)
    if existing:
        return existing
    raise HTTPException(status_code=404, detail="No pending race — start a session first")


@app.get("/races/queue/")
def get_race_queue(dbsession: SessionDep):
    """Read-only: the ordered list of upcoming (NotStarted) races for the active
    session. The head is the next race; the tail is the lookahead.
    Empty list when no session is in progress."""
    return load_race_queue(dbsession)


def refuse_during_start_lights():
    """409 while a race is on its start lights. Such a race is still NotStarted in the DB,
    so deleting the queue would delete it. Call this *before* any write, so a refusal
    leaves nothing half done. (An `arm` arriving mid-request can still slip through, a
    window of milliseconds.)"""
    if race_state_subscriber.start_lights_running():
        raise HTTPException(status_code=409,
                            detail="A race is on its start lights. Wait for it to start, then try again.")


def rebuild_session_queue(dbsession: SessionDep, race_session):
    """Discard and regenerate a session's queued races, keeping each driver on the lane they
    already had at the same place in the queue (#142). Returns the number of races.
    Also refuses during the start lights (see refuse_during_start_lights), as a backstop;
    callers that write first must call that before their write."""
    refuse_during_start_lights()
    previous = queued_lanes(dbsession, race_session.id)
    remove_pending_races(dbsession, race_session.id)
    return generate_session_schedule(dbsession, race_session, previous)


def generate_session_schedule(dbsession: SessionDep, race_session, previous_lanes=()):
    """Pre-populate (or top up) a session's race queue: compute the full balanced
    schedule for every outstanding race and persist them as NotStarted races. Assumes
    any stale queue has already been cleared. Returns the number of races created."""
    lanes = get_lanes(dbsession)
    drivers = count_running_race(
        get_drivers_for_next_race_sql(dbsession, race_session_id=race_session.id),
        running_race_lineup(dbsession, race_session.id))
    schedule = build_session_schedule(race_session, drivers, lanes, previous_lanes)
    return save_session_schedule(dbsession, schedule, race_session)


@app.post("/sessions/start-next")
def start_next_session(dbsession: SessionDep):
    """Operator action ("Next Session"): begin the next NotStarted session in the
    active meeting and pre-populate its full race queue. Ending is automatic; starting
    a session is always this manual step (directive: no race exists until a session is
    started). 409 if a session is already in progress, 404 if none is queued."""
    meeting_id = get_active_meeting_id(dbsession)
    in_progress = dbsession.exec(
        select(RaceSession)
        .where(RaceSession.meeting_id == meeting_id, RaceSession.state == 'InProgress')
    ).first()
    if in_progress:
        raise HTTPException(status_code=409, detail="A session is already in progress")
    nxt = dbsession.exec(
        select(RaceSession)
        .where(RaceSession.meeting_id == meeting_id, RaceSession.state == 'NotStarted')
        .order_by(RaceSession.id)
    ).first()
    if not nxt:
        raise HTTPException(status_code=404, detail="No upcoming session to start")
    nxt.state = 'InProgress'
    dbsession.add(nxt)
    dbsession.commit()
    count = generate_session_schedule(dbsession, nxt)
    return {"session_id": nxt.id, "races_generated": count}


@app.get("/sessions/active/regen-status")
def session_regen_status(dbsession: SessionDep):
    """Whether the active session's upcoming queue is stale — i.e. an eligible driver
    (still under the race target, not sitting out) appears in no upcoming race. That
    only happens when the roster changed after the schedule was built (a late arrival),
    so it drives the RaceControl "New driver added, regenerate?" prompt. Returns
    needs_regeneration=False for manual-end sessions (no fixed schedule to be stale)."""
    quiet = {"needs_regeneration": False, "missing_driver_names": [], "session_id": None,
             "sit_out_candidates": []}
    try:
        session = get_active_session(dbsession)
    except HTTPException:
        return quiet
    if session.state != 'InProgress':
        return quiet

    drivers = get_drivers_for_next_race_sql(dbsession, race_session_id=session.id)

    # Drivers who have sat out too many races and could be disqualified from the rest of
    # the session. Only offered when the session sets a max_sit_outs limit; already-DQ'd
    # drivers are excluded. Cumulative skips = withdrawals on the session's finished races.
    sit_out_candidates = []
    if session.max_sit_outs:
        skips = session_skip_counts(dbsession, session.id)
        sit_out_candidates = [
            {"driver_id": d.id, "driver_name": d.driver_name, "sit_outs": skips[d.id]}
            for d in drivers
            if not d.disqualified and skips.get(d.id, 0) >= session.max_sit_outs
        ]

    if not session.races_per_driver:
        return {**quiet, "session_id": session.id, "sit_out_candidates": sit_out_candidates}

    target = session.races_per_driver
    # The Running race counts as scheduled: completed_races only counts Finished races,
    # so without it every driver whose last race is the one on track looks unscheduled.
    queued_race_ids = [r.id for r in dbsession.exec(
        select(Race).where(Race.session_id == session.id,
                           Race.state.in_(['NotStarted', 'Running']))
    ).all()]
    queued_driver_ids = set()
    if queued_race_ids:
        for dr in dbsession.exec(
            select(DriverRace).where(DriverRace.race_id.in_(queued_race_ids))
        ).all():
            queued_driver_ids.add(dr.driver_id)
    missing = [d for d in drivers
               if not d.sit_out_next_race
               and not d.disqualified
               and d.completed_races < target
               and d.id not in queued_driver_ids]
    return {
        "session_id": session.id,
        "needs_regeneration": len(missing) > 0,
        "missing_driver_names": [d.driver_name for d in missing],
        "sit_out_candidates": sit_out_candidates,
    }


@app.post("/sessions/{session_id}/regenerate-races")
def regenerate_session_races(session_id: int, dbsession: SessionDep):
    """Rebuild the queue of upcoming races for an in-progress session — used after the
    driver roster changes mid-session (e.g. a late arrival is added). Finished/running
    races are untouched; the NotStarted queue is discarded and recomputed from each
    driver's *outstanding* race count. 409 unless the session is in progress."""
    race_session = dbsession.get(RaceSession, session_id)
    if not race_session:
        raise HTTPException(status_code=404, detail="Session not found")
    if race_session.state != 'InProgress':
        raise HTTPException(status_code=409, detail="Can only regenerate races for an in-progress session")
    count = rebuild_session_queue(dbsession, race_session)
    return {"races_generated": count}


@app.post("/sessions/{session_id}/drivers/{driver_id}/disqualify")
def disqualify_driver(session_id: int, driver_id: int, dbsession: SessionDep):
    """Remove a driver from the rest of a session (they've sat out too many races). Sets
    the per-session disqualified flag and rebuilds the upcoming queue so the remaining
    races refill without them. 409 unless the session is in progress."""
    race_session = dbsession.get(RaceSession, session_id)
    if not race_session:
        raise HTTPException(status_code=404, detail="Session not found")
    if race_session.state != 'InProgress':
        raise HTTPException(status_code=409, detail="Can only disqualify from an in-progress session")
    refuse_during_start_lights()
    set_driver_disqualified(dbsession, session_id, driver_id, True)
    count = rebuild_session_queue(dbsession, race_session)
    return {"races_generated": count}


@app.post("/sessions/{session_id}/drivers/{driver_id}/reinstate")
def reinstate_driver(session_id: int, driver_id: int, dbsession: SessionDep):
    """Undo a disqualification and rebuild the upcoming queue so the driver is scheduled
    again for their outstanding races. 409 unless the session is in progress."""
    race_session = dbsession.get(RaceSession, session_id)
    if not race_session:
        raise HTTPException(status_code=404, detail="Session not found")
    if race_session.state != 'InProgress':
        raise HTTPException(status_code=409, detail="Can only reinstate for an in-progress session")
    refuse_during_start_lights()
    set_driver_disqualified(dbsession, session_id, driver_id, False)
    # A deliberate reinstate forgives past sit-outs, else the disqualify prompt fires again.
    clear_session_withdrawals(dbsession, session_id, driver_id)
    count = rebuild_session_queue(dbsession, race_session)
    return {"races_generated": count}


@app.post("/races/{race_id}/start")
def start_race(
    race_id: int, dbsession: SessionDep,
    started_at: Optional[float] = Body(default=None, embed=True),
):
    """Manual repair only: nothing in the system calls this any more. The race lifecycle
    follows lapdata's race_state through the API's own subscriber (#79). Monotonic, like
    the subscriber: only a NotStarted race is started. started_at is lights-out, unix
    seconds."""
    if not race_lifecycle.start_race(dbsession, race_id, started_at):
        raise HTTPException(status_code=404, detail="Race not found")
    return {"ok": True}


@app.post("/races/{race_id}/finish")
def finish_race(race_id: int, dbsession: SessionDep):
    """Manual repair only, as for /start: finishes the race and runs the session
    auto-end. RaceControl closes a stuck race through lapdata (race_control `end` with a
    race_id) instead."""
    if not race_lifecycle.finish_race(dbsession, race_id):
        raise HTTPException(status_code=404, detail="Race not found")
    return {"ok": True}


@app.post("/drivers/")
def create_driver(driver: Driver, dbsession: SessionDep) -> Driver:
    dbsession.add(driver)
    dbsession.commit()
    dbsession.refresh(driver)
    return driver

@app.get("/drivers/")
def get_all_drivers(
    dbsession: SessionDep,
    offset: int = 0,
    limit: Annotated[int, Query(le=100)] = 100,
) -> list[Driver]:
    drivers = dbsession.exec(select(Driver).order_by(Driver.id).offset(offset).limit(limit)).all()
    return drivers

@app.get("/drivers/search")
def search_drivers(q: str, dbsession: SessionDep) -> list[Driver]:
    """Case-insensitive first-name search for the self-registration flow."""
    return dbsession.exec(
        select(Driver).where(Driver.first_name.ilike(q))
    ).all()

@app.get("/drivers/{driver_id}/meetings")
def get_driver_meeting_ids(driver_id: int, dbsession: SessionDep) -> list[int]:
    """Return the meeting IDs the driver is registered for."""
    rows = dbsession.exec(
        select(MeetingDriver.meeting_id).where(MeetingDriver.driver_id == driver_id,
                                               MeetingDriver.removed == False)  # noqa: E712
    ).all()
    return list(rows)

@app.get("/drivers/{driver_id}")
def get_driver(driver_id: int, dbsession: SessionDep) -> Driver:
    driver = dbsession.get(Driver, driver_id)
    if not driver:
        raise HTTPException(status_code=404, detail="Driver not found")
    return driver

@app.patch("/drivers/{driver_id}")
def update_driver(driver_id: int, body: dict, dbsession: SessionDep) -> Driver:
    driver = dbsession.get(Driver, driver_id)
    if not driver:
        raise HTTPException(status_code=404, detail="Driver not found")
    for field in ("first_name", "last_name", "sit_out_next_race"):
        if field in body:
            setattr(driver, field, body[field])
    dbsession.add(driver)
    dbsession.commit()
    dbsession.refresh(driver)
    return driver

@app.delete("/drivers/{driver_id}")
def delete_driver(driver_id: int, dbsession: SessionDep):
    driver = dbsession.get(Driver, driver_id)
    if not driver:
        raise HTTPException(status_code=404, detail="Driver not found")
    dbsession.delete(driver)
    dbsession.commit()
    return {"ok": True}


@app.post("/meetings/{meeting_id}/drivers")
def add_driver_to_meeting(meeting_id: int, body: PendingRaceAddDriver, dbsession: SessionDep):
    """Register a driver for a meeting and recompute all display names."""
    meeting = dbsession.get(Meeting, meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")
    driver = dbsession.get(Driver, body.driver_id)
    if not driver:
        raise HTTPException(status_code=404, detail="Driver not found")

    existing = dbsession.exec(
        select(MeetingDriver).where(
            MeetingDriver.meeting_id == meeting_id,
            MeetingDriver.driver_id == body.driver_id,
        )
    ).first()
    if existing and not existing.removed:
        raise HTTPException(status_code=409, detail="Driver already registered for this meeting")

    if existing:
        # Coming back after a removal (#142): the row, and so their history, is still here.
        existing.removed = False
        dbsession.add(existing)
    else:
        dbsession.add(MeetingDriver(
            meeting_id=meeting_id,
            driver_id=body.driver_id,
            driver_name=driver.first_name,  # recalculated below
        ))
    dbsession.commit()
    recalculate_meeting_driver_names(dbsession, meeting_id)
    return {"ok": True}


@app.get("/meetings/{meeting_id}/drivers")
def get_meeting_drivers(meeting_id: int, dbsession: SessionDep):
    """The meeting's roster: every driver registered and not removed (#142)."""
    if not dbsession.get(Meeting, meeting_id):
        raise HTTPException(status_code=404, detail="Meeting not found")
    rows = dbsession.exec(
        select(MeetingDriver, Driver)
        .join(Driver, Driver.id == MeetingDriver.driver_id)
        .where(MeetingDriver.meeting_id == meeting_id, MeetingDriver.removed == False)  # noqa: E712
        .order_by(MeetingDriver.driver_name)
    ).all()
    return [{"driver_id": md.driver_id, "driver_name": md.driver_name,
             "first_name": d.first_name, "last_name": d.last_name} for md, d in rows]


class RosterChanges(SQLModel):
    add: list[int] = []
    remove: list[int] = []


def _apply_roster_changes(dbsession, meeting_id: int, add: list, remove: list):
    """Add and remove drivers (#142), then rebuild the in-progress session's queue once.
    Returns races_generated, or None when nothing changed or no session is in progress."""
    refuse_during_start_lights()
    changed = False
    for driver_id in remove:
        md = dbsession.get(MeetingDriver, (meeting_id, driver_id))
        if md and not md.removed:
            md.removed = True
            dbsession.add(md)
            changed = True
    for driver_id in add:
        driver = dbsession.get(Driver, driver_id)
        if not driver:
            raise HTTPException(status_code=404, detail=f"Driver {driver_id} not found")
        md = dbsession.get(MeetingDriver, (meeting_id, driver_id))
        if md and md.removed:
            md.removed = False
            dbsession.add(md)
            changed = True
        elif not md:
            dbsession.add(MeetingDriver(meeting_id=meeting_id, driver_id=driver_id,
                                        driver_name=driver.first_name))  # recalculated below
            changed = True
    if not changed:
        return None
    dbsession.commit()
    recalculate_meeting_driver_names(dbsession, meeting_id)

    race_session = dbsession.exec(
        select(RaceSession).where(RaceSession.meeting_id == meeting_id,
                                  RaceSession.state == 'InProgress')
    ).first()
    if not race_session:
        return None
    generated = rebuild_session_queue(dbsession, race_session)
    if generated == 0 and not running_race_lineup(dbsession, race_session.id):
        # Nobody owes a race any more, and no race finishing will notice.
        race_lifecycle.end_session_if_complete(dbsession, race_session)
    return generated


@app.post("/meetings/{meeting_id}/roster")
def change_meeting_roster(meeting_id: int, body: RosterChanges, dbsession: SessionDep):
    """Apply several roster changes at once (#142), rebuilding the queue a single time.
    Removing is not a disqualification: the row is kept, marked removed, so finished races
    and results still show the driver; the scheduler and the races_per_driver auto-end check
    ignore them. A race on track is left alone. Adding a removed driver clears the mark."""
    if not dbsession.get(Meeting, meeting_id):
        raise HTTPException(status_code=404, detail="Meeting not found")
    return {"races_generated": _apply_roster_changes(dbsession, meeting_id, body.add, body.remove)}


@app.delete("/meetings/{meeting_id}/drivers/{driver_id}")
def remove_driver_from_meeting(meeting_id: int, driver_id: int, dbsession: SessionDep):
    """Take one driver out of a meeting (#142); see change_meeting_roster."""
    md = dbsession.get(MeetingDriver, (meeting_id, driver_id))
    if not md or md.removed:
        raise HTTPException(status_code=404, detail="Driver is not in this meeting")
    return {"races_generated": _apply_roster_changes(dbsession, meeting_id, [], [driver_id])}




@app.patch("/lanes/{lane_number}")
def patch_lane(lane_number: int, update: LaneUpdate, dbsession: SessionDep):
    refuse_during_start_lights()
    return set_lane_enabled(dbsession, lane_number, update.enabled)


@app.delete("/races/pending/lanes/{lane_number}")
def remove_driver_from_pending_lane(lane_number: int, dbsession: SessionDep, driver_id: int | None = None):
    refuse_during_start_lights()
    pending_race = find_pending_race(dbsession)
    if not pending_race:
        raise HTTPException(status_code=404, detail="No pending race")
    # Sit the driver out and refill the lane from the queue (#143).
    sit_out_pending_lane(dbsession, pending_race, lane_number, driver_id)
    return load_pending_race(dbsession)


@app.post("/races/pending/drivers")
def add_driver_to_pending_race(body: PendingRaceAddDriver, dbsession: SessionDep):
    pending_race = find_pending_race(dbsession)
    if not pending_race:
        raise HTTPException(status_code=404, detail="No pending race")
    refuse_during_start_lights()
    result = add_driver_to_pending_lineup(dbsession, pending_race, body.driver_id)
    # Re-plan the races behind the edited head, as every other lineup edit does (#143).
    rebuild_queue_behind_head(dbsession, pending_race)
    return load_pending_race(dbsession) if result is not None else result


@app.post("/races/pending/withdrawals/{driver_id}")
def withdraw_driver_from_pending_race(driver_id: int, dbsession: SessionDep):
    """Mark a driver not racing in the pending race, so no refill brings them in (an undoable
    sit-out for a driver who isn't in the lineup)."""
    refuse_during_start_lights()
    pending_race = find_pending_race(dbsession)
    if not pending_race:
        raise HTTPException(status_code=404, detail="No pending race")
    if not any(d.id == driver_id for d in get_drivers_for_next_race_sql(dbsession, race_session_id=pending_race.session_id)):
        raise HTTPException(status_code=404, detail="Driver not found in this session")
    if dbsession.exec(select(DriverRace).where(DriverRace.race_id == pending_race.id,
                                               DriverRace.driver_id == driver_id)).first():
        raise HTTPException(status_code=409, detail="That driver is in the lineup. Sit them out there.")
    record_withdrawal(dbsession, pending_race.id, driver_id)
    return load_pending_race(dbsession)


@app.delete("/races/pending/withdrawals/{driver_id}")
def undo_withdrawal_from_pending_race(driver_id: int, dbsession: SessionDep):
    """Make a sat-out driver available again for the pending race's empty lanes."""
    refuse_during_start_lights()
    pending_race = find_pending_race(dbsession)
    if not pending_race:
        raise HTTPException(status_code=404, detail="No pending race")
    clear_withdrawal(dbsession, pending_race.id, driver_id)
    return load_pending_race(dbsession)


@app.post("/races/pending/fill")
def fill_pending_empty_lanes(dbsession: SessionDep):
    """Fill the pending race's empty enabled lanes from the queue."""
    refuse_during_start_lights()
    pending_race = find_pending_race(dbsession)
    if not pending_race:
        raise HTTPException(status_code=404, detail="No pending race")
    if not fill_empty_lanes(dbsession, pending_race):
        raise HTTPException(status_code=409, detail="Nobody is available for the empty lane (everyone is racing, sat out or has done their races).")
    return load_pending_race(dbsession)


@app.patch("/races/pending/lanes/{lane_number}")
def update_pending_race_lane_car(lane_number: int, update: LaneCarUpdate, dbsession: SessionDep):
    refuse_during_start_lights()
    # RaceControl's lineup car picker. A car goes on a lane for the rest of the session, not just
    # this race (#111): the same change as RaceControl's lineup car picker.
    pending_race = find_pending_race(dbsession)
    if not pending_race:
        raise HTTPException(status_code=404, detail="No pending race")
    race_session = dbsession.get(RaceSession, pending_race.session_id)
    set_session_lane_car(dbsession, race_session, lane_number, update.car_id)
    return load_pending_race(dbsession)


@app.get("/sessions/active/cars")
def get_active_session_cars(dbsession: SessionDep):
    """Each lane's car for the active session (InProgress, else the next NotStarted one),
    with the next race's driver on it. 404 when there is no such session."""
    race_session = get_active_session(dbsession)
    return {"session_id": race_session.id, "lanes": session_lane_cars(dbsession, race_session)}


@app.put("/sessions/active/lanes/{lane_number}/car")
def put_active_session_lane_car(lane_number: int, update: LaneCarUpdate, dbsession: SessionDep):
    """Put a car on a lane for the rest of the active session: every queued race, and any
    race built later. Finished and Running races keep their car (#111)."""
    race_session = get_active_session(dbsession)
    set_session_lane_car(dbsession, race_session, lane_number, update.car_id)
    return {"session_id": race_session.id, "lanes": session_lane_cars(dbsession, race_session)}


@app.patch("/races/{race_id}/lanes/{lane_number}")
def update_race_lane_car(race_id: int, lane_number: int, update: LaneCarUpdate, dbsession: SessionDep):
    driver_race = dbsession.exec(
        select(DriverRace).where(
            DriverRace.race_id == race_id,
            DriverRace.lane == lane_number
        )
    ).first()
    if not driver_race:
        raise HTTPException(status_code=404, detail="No driver assigned to that lane")
    driver_race.car_id = update.car_id
    dbsession.add(driver_race)
    dbsession.commit()
    return {"ok": True}


@app.post("/sessions/{session_id}/finish")
def finish_session(session_id: int, dbsession: SessionDep):
    race_session = dbsession.get(RaceSession, session_id)
    if not race_session:
        raise HTTPException(status_code=404, detail="Session not found")
    race_session.state = 'Finished'
    dbsession.add(race_session)
    # Next session is started manually from /racecontrol (Next Session → start-next),
    # not auto-promoted here.
    dbsession.commit()
    # No NotStarted race may outlive a Finished session — drop the whole queue.
    remove_pending_races(dbsession, race_session.id)
    return {"ok": True}



def build_session_results(race_session, dbsession):
    from collections import defaultdict
    meeting = dbsession.get(Meeting, race_session.meeting_id)
    meeting_name = meeting.name if meeting else ""
    sibling_sessions = dbsession.exec(
        select(RaceSession)
        .where(RaceSession.meeting_id == race_session.meeting_id)
        .order_by(RaceSession.id)
    ).all()
    sessions_list = [{"id": s.id, "session_type": s.session_type, "state": s.state} for s in sibling_sessions]
    empty = {"session_id": race_session.id, "session_type": race_session.session_type,
             "meeting_name": meeting_name, "scoring_method": race_session.scoring_method,
             "races": [], "drivers": [], "sessions": sessions_list}

    races = dbsession.exec(
        select(Race)
        .where(Race.session_id == race_session.id, Race.state == 'Finished')
        .order_by(Race.race_number, Race.id)
    ).all()
    if not races:
        return empty

    race_ids = [r.id for r in races]
    all_driver_races = dbsession.exec(
        select(DriverRace).where(DriverRace.race_id.in_(race_ids))
    ).all()

    races_with_data = {dr.race_id for dr in all_driver_races}
    races = [r for r in races if r.id in races_with_data]
    race_ids = [r.id for r in races]
    if not races:
        return empty

    md_rows = dbsession.exec(
        select(MeetingDriver).where(MeetingDriver.meeting_id == race_session.meeting_id)
    ).all()
    meeting_driver_names = {md.driver_id: md.driver_name for md in md_rows}

    scoring_method = race_session.scoring_method
    races_out = [{"race_id": r.id, "race_number": r.race_number or (i + 1)} for i, r in enumerate(races)]

    if race_session.session_type == 'FastestLap':
        all_dr_ids = [dr.id for dr in all_driver_races]
        all_laps = dbsession.exec(
            select(DriverLap).where(DriverLap.driver_race_id.in_(all_dr_ids),
                                    DriverLap.outcome == 'counted')
        ).all()

        best_lap_per_dr: dict = {}
        for lap in all_laps:
            t = float(lap.lap_time)
            prev = best_lap_per_dr.get(lap.driver_race_id)
            if prev is None or t < prev:
                best_lap_per_dr[lap.driver_race_id] = t

        best_lap_by_race: dict = defaultdict(dict)
        for dr in all_driver_races:
            best = best_lap_per_dr.get(dr.id)
            if best is not None:
                best_lap_by_race[dr.race_id][dr.driver_id] = best

        # The ranking is lapdata's, as stored from the last Finished race_state (#112), tie-break
        # included. The lap times below are for display only; nothing is ranked on them here.
        stored_positions = {
            sd.driver_id: sd.position for sd in dbsession.exec(
                select(SessionDriver).where(SessionDriver.session_id == race_session.id)
            ).all()
        }
        race_positions_by_driver: dict = defaultdict(dict)
        for dr in all_driver_races:
            if dr.position is not None:
                race_positions_by_driver[dr.driver_id][str(dr.race_id)] = dr.position

        driver_rows = []
        for did, name in meeting_driver_names.items():
            laptimes_map = {str(race_id): best_lap_by_race.get(race_id, {}).get(did) for race_id in race_ids}
            valid_times = [t for t in laptimes_map.values() if t is not None]
            best_lap = round(min(valid_times), 3) if valid_times else None
            avg_lap = round(sum(valid_times) / len(valid_times), 3) if valid_times else None
            summary = avg_lap if scoring_method == 'AverageFastestLap' else best_lap
            driver_rows.append({
                "driver_id": did, "driver_name": name,
                "position": stored_positions.get(did),
                "lap_times": laptimes_map,
                # Each race's place on its best laps, as lapdata ranked it: the medals.
                "race_positions": race_positions_by_driver.get(did, {}),
                "best_lap": best_lap,
                "avg_best_lap": avg_lap,
                "total_lap_time": summary,
                "races_entered": len(valid_times),
            })

        driver_rows.sort(key=lambda d: (d["position"] is None, d["position"] or 0, d["driver_name"]))

        return {
            "session_id": race_session.id,
            "session_type": race_session.session_type,
            "meeting_name": meeting_name,
            "scoring_method": scoring_method,
            "races": races_out,
            "drivers": driver_rows,
            "sessions": sessions_list,
        }

    # Points / position scoring path: positions are lapdata's, as stored from the Finished
    # race_state (#81). Lap penalties are already in them, so none are subtracted here.
    driver_rows = session_points_rows(
        race_ids, [dr for dr in all_driver_races if dr.race_id in race_ids],
        meeting_driver_names, scoring_method, race_session.scoring_points,
    )

    return {
        "session_id": race_session.id,
        "session_type": race_session.session_type,
        "meeting_name": meeting_name,
        "scoring_method": scoring_method,
        "races": races_out,
        "drivers": driver_rows,
        "sessions": sessions_list,
    }


@app.get("/meetings/{meeting_id}/results")
def get_meeting_results(meeting_id: int, dbsession: SessionDep):
    """Every driver's place in every session of a meeting (#36)."""
    meeting = dbsession.get(Meeting, meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")
    sessions = dbsession.exec(
        select(RaceSession).where(RaceSession.meeting_id == meeting_id).order_by(RaceSession.id)
    ).all()
    # A Fastest Lap place is lapdata's, already stored: build_session_results would load every
    # lap of the session to work out times this table doesn't show.
    names = {md.driver_id: md.driver_name for md in dbsession.exec(
        select(MeetingDriver).where(MeetingDriver.meeting_id == meeting_id)
    ).all()}
    stored = dbsession.exec(
        select(SessionDriver).where(SessionDriver.session_id.in_(
            [s.id for s in sessions if s.session_type == 'FastestLap']))
    ).all()
    results = [
        {"session_id": s.id, "session_type": s.session_type, "drivers": [
            {"driver_id": sd.driver_id, "driver_name": names[sd.driver_id], "position": sd.position}
            for sd in stored if sd.session_id == s.id and sd.driver_id in names
        ]} if s.session_type == 'FastestLap' else build_session_results(s, dbsession)
        for s in sessions
    ]
    return {
        "sessions": [{"id": s.id, "session_type": s.session_type, "state": s.state} for s in sessions],
        "drivers": meeting_rankings(results),
    }


@app.get("/sessions/{session_id}/results")
def get_session_results(session_id: int, dbsession: SessionDep):
    race_session = dbsession.get(RaceSession, session_id)
    if not race_session:
        raise HTTPException(status_code=404, detail="Session not found")
    return build_session_results(race_session, dbsession)


@app.get("/sessions/{session_id}/races")
def get_session_races(session_id: int, dbsession: SessionDep):
    """Every race of any session, in order, with lineups and Finished results (#159)."""
    race_session = dbsession.get(RaceSession, session_id)
    if not race_session:
        raise HTTPException(status_code=404, detail="Session not found")
    races = dbsession.exec(select(Race).where(Race.session_id == session_id)).all()
    race_ids = [r.id for r in races]
    driver_races = dbsession.exec(select(DriverRace).where(DriverRace.race_id.in_(race_ids))).all()
    # Counted in the database, for Finished races only: phones will call this during a race.
    finished_ids = {r.id for r in races if r.state == 'Finished'}
    lap_stats = {driver_race_id: (count, best) for driver_race_id, count, best in dbsession.exec(
        select(DriverLap.driver_race_id, func.count(), func.min(DriverLap.lap_time))
        .where(DriverLap.driver_race_id.in_([dr.id for dr in driver_races if dr.race_id in finished_ids]),
               DriverLap.outcome == 'counted')
        .group_by(DriverLap.driver_race_id)
    ).all()}
    penalties = dbsession.exec(select(RacePenalty).where(RacePenalty.race_id.in_(race_ids))).all()
    names = {md.driver_id: md.driver_name for md in dbsession.exec(
        select(MeetingDriver).where(MeetingDriver.meeting_id == race_session.meeting_id)).all()}
    lane_colors = {lane.lane_number: lane.color for lane in dbsession.exec(select(Lane)).all()}
    car_ids = {dr.car_id for dr in driver_races if dr.car_id is not None}
    car_pictures = {c.id: c.picture for c in dbsession.exec(select(Car).where(Car.id.in_(car_ids))).all()}
    return session_races.build_session_races(race_session, races, driver_races, names, lane_colors,
                                             car_pictures, lap_stats, penalties)


# === Installation settings ===
# GET is open on purpose: the Welcome page shows the WiFi password to guests. Writes are
# gated by the admin PIN in the React Settings page only, like the rest of the API.

@app.get("/settings")
def get_app_settings(dbsession: SessionDep):
    stored = {row.key: row.value for row in dbsession.exec(select(AppSetting)).all()}
    return {**app_settings.DEFAULTS, **{k: v for k, v in stored.items() if k in app_settings.DEFAULTS},
            "detected_base_url": app_settings.detected_base_url(settings.PUBLIC_URL_FILE)}


@app.put("/settings")
def put_app_settings(update: app_settings.AppSettingsUpdate, dbsession: SessionDep, request: Request):
    try:
        changes = app_settings.validate_update(update)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    address = changes.get("ble_powerbase_address")
    current = dbsession.get(AppSetting, "ble_powerbase_address")
    address_changed = address is not None and address != (current.value if current else "")
    if address_changed and dbsession.exec(select(Race).where(Race.state == 'Running')).first():
        # A different powerbase is a different track. `ble` waits for the race to end
        # anyway (#118), but saying so here beats a choice that silently does nothing yet.
        raise HTTPException(status_code=409, detail="A race is running: change the powerbase after it ends")
    for key, value in changes.items():
        dbsession.merge(AppSetting(key=key, value=value))
    dbsession.commit()
    if address_changed:
        race_state_subscriber.publish_ble_config(request.app.state.mqtt_client, address)
    return get_app_settings(dbsession)


# === Admin Utility Endpoints ===

@app.get("/admin/clock")
def get_clock():
    return {"timestamp": time_module.time()}


class SyncClockRequest(BaseModel):
    timestamp: float


@app.post("/admin/sync-clock")
def sync_clock(body: SyncClockRequest):
    ts = body.timestamp
    if not (1_000_000_000 < ts < 9_999_999_999):
        raise HTTPException(status_code=422, detail="timestamp out of plausible range")
    try:
        subprocess.run(["date", "-s", f"@{ts:.3f}"], check=True, capture_output=True)
    except subprocess.CalledProcessError as e:
        raise HTTPException(status_code=500, detail=f"Failed to set clock: {e.stderr.decode()}")
    return {"ok": True, "timestamp": time_module.time()}


# === Diagnostic Endpoints ===

@app.get("/verify-db")
def verify_db():
    try:
        from sqlalchemy import inspect
        inspector = inspect(engine)
        tables = inspector.get_table_names()
        return {"status": "connected", "tables": tables}
    except Exception as e:
        return {"status": "error", "message": str(e)}


@app.get("/import-check")
def import_check():
    import sys
    modules = [name for name in sys.modules if "model" in name.lower()]
    return {"modules": modules}    


@app.get("/minimal-debug")
def minimal_debug():
    import sys
    import inspect
    
    # Create a debug log file
    with open("debug_output.txt", "w") as f:
        # Write basic environment info
        f.write(f"Python version: {sys.version}\n")
        f.write(f"SQLModel version: {SQLModel.__version__ if hasattr(SQLModel, '__version__') else 'unknown'}\n")
        
        # List all models from model.py
        f.write("\nModels imported:\n")
        for name, obj in inspect.getmembers(sys.modules["model"]):
            if isinstance(obj, type) and issubclass(obj, SQLModel) and obj != SQLModel:
                f.write(f"- {name}: {obj}\n")
                
        # Try to access Meeting attributes
        f.write("\nMeeting inspection:\n")
        try:
            f.write(f"Meeting tablename: {Meeting.__tablename__}\n")
            f.write(f"Meeting fields: {Meeting.__fields__}\n")
        except Exception as e:
            f.write(f"Error inspecting Meeting: {e}\n")
    
    return {"message": "Debug info written to debug_output.txt"}


@app.get("/meetings-schema")
def get_meetings_schema():
    try:
        from sqlalchemy import inspect
        inspector = inspect(engine)
        
        # Get table schema
        columns = inspector.get_columns("meetings") if "meetings" in inspector.get_table_names() else []
        schema = {col["name"]: str(col["type"]) for col in columns}
        
        # Get model definition
        model_attrs = {
            attr: str(type(getattr(Meeting, attr)))
            for attr in dir(Meeting)
            if not attr.startswith("_") and attr != "metadata"
        }
        
        return {
            "table_exists": "meetings" in inspector.get_table_names(),
            "table_schema": schema,
            "model_definition": model_attrs
        }
    except Exception as e:
        return {"error": str(e), "traceback": traceback.format_exc()}

