# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in the `api/` directory.

## Overview

FastAPI backend for the Scalextric lap counter system. Serves REST endpoints for race management: drivers, cars, meetings, sessions, races, and lane assignments. Connects to PostgreSQL via SQLModel ORM.

## Running

### Via Docker (preferred)
```
docker compose -f ../compose.dev.yaml up --build api
```
This starts the API with auto-reload on port 8000. Requires the `database` service to be running too — usually start the full stack with `docker compose -f ../compose.dev.yaml up --build`.

### Without Docker
```powershell
# Set env vars (required — Pydantic Settings will fail without them)
. ./setenv.ps1

# Activate venv and run
./.venv/Scripts/activate
cd app
fastapi dev main.py
```
Requires a PostgreSQL instance running on localhost:5432 (the Docker `database` container, or a local install).

### Swagger UI
http://localhost:8000/docs — auto-generated from FastAPI route definitions.

## Tests

A root `pytest.ini` (repo root) runs this directory alongside `lapdata/`'s tests in one
invocation — see the top-level CLAUDE.md "Run Python tests". From here directly:
```
python -m pytest api/app
```
Single test:
```
python -m pytest api/app/test_next_race.py::test_lane_preference
```

`test_next_race.py` covers `assign_drivers_to_lanes()` — the pure-logic function with no
DB dependency, using fixtures for `Lane` and `DriverWithLane` objects. `test_points.py`
covers `PositionPoints` scoring.

## File Structure

```
api/
├── app/
│   ├── main.py           # FastAPI app: routes, DB engine, session DI, CORS, exception handler
│   ├── model.py          # SQLModel table definitions (15 models)
│   ├── responsemodel.py  # Response-only models: DriverWithLane, NextRaceSetup
│   ├── next_race.py      # Lane assignment algorithm + SQL query for driver data
│   ├── race_lifecycle.py # Race start/finish + session auto-end; reconciles the DB with race_state (#79)
│   ├── race_state_subscriber.py # MQTT client (started in lifespan) feeding race_lifecycle.reconcile()
│   ├── test_race_lifecycle.py   # pytest tests for plan_reconcile() (no DB)
│   ├── settings.py       # Pydantic Settings (reads env vars)
│   ├── migrate.py        # The only schema builder: applies ../database/migrations/ (the `migrate` service)
│   ├── sampledata.py     # Loads optional demo data onto a migrated database
│   ├── test_next_race.py # pytest tests for assign_drivers_to_lanes()
│   ├── test_migrate.py   # pytest tests for the migration planner (no DB)
│   ├── test_schema_matches_model.py # model.py vs a migrated scratch DB (skipped without SCHEMA_TEST_DATABASE_URL)
│   ├── requirements.txt  # Pinned dependencies (installed in Docker build)
│   └── media/cars/       # Car images served as static files at /media/cars/
├── Dockerfile.dev        # Dev image: `fastapi dev` with hot reload
├── Dockerfile.prod       # Prod image: `fastapi run`
├── setenv.ps1            # PowerShell env vars for running outside Docker
└── README.md
```

## Environment Variables

All required — set by `compose.dev.yaml` in Docker, or `setenv.ps1` locally. Read via Pydantic Settings in `settings.py`:

| Variable | Dev value | Purpose |
|---|---|---|
| `API_URL` | *(unused)* | Was the base URL for car image URLs; those now come from the request. Optional, kept so old `.env` files still load |
| `REACT_URL` | *(unused)* | Was the single CORS origin; CORS now accepts any origin. Optional, as above |
| `MEDIA_FOLDER` | `media` | Static files mount point |
| `CARS_MEDIA_FOLDER` | `media/cars` | Car images subfolder |
| `DB_DATABASE` | `lapcounter_server` | PostgreSQL database name |
| `DB_HOST` | `database` (Docker) / `localhost` | PostgreSQL host |
| `DB_USER` | `lap` | PostgreSQL user |
| `DB_PASSWORD` | `lap` | PostgreSQL password |
| `DB_PORT` | `5432` | PostgreSQL port |
| `MQTT_HOSTNAME` | `mosquitto` (Docker) / `localhost` | Broker for the `race_state` subscriber (optional, defaults to `mosquitto`; `MQTT_PORT` defaults to 1883) |

## Database Models (`model.py`)

All models use SQLModel (SQLAlchemy + Pydantic). No SQLModel relationships are defined — joins use raw SQL where needed.

**Core race management:**
- `Meeting` — a race event (name, date, venue)
- `RaceSession` — a session within a meeting. Two independent end axes: `end_condition` (per-race: `Laps` for Finishing Position, `Time` for Fastest Lap) + `end_condition_info`, and `races_per_driver` (per-session automatic end; nullable, `None` = manual end). `scoring_method` is `PositionPoints` (Finishing Position) or `FastestLap` (personal best)
- `Race` — individual race (state: NotStarted/Running/Finished)
- `DriverRace` — links a driver + car + lane for one race (unique constraint on driver_id + race_id)
- `DriverLap` — individual lap time record

**People & vehicles:**
- `Driver` — racer (first_name, last_name, sit_out_next_race flag)
- `Car` — vehicle with foreign keys to CarModel, CarTyre, ChipHardware, ChipFirmware
- `CarModel`, `CarManufacturer`, `CarCategory` — vehicle classification hierarchy
- `CarTyre`, `ChipHardware`, `ChipFirmware` — lookup tables

**Junction tables:**
- `MeetingDriver` — links driver to meeting, stores `driver_name` (computed display name, usually first_name but includes last initial for disambiguation)
- `MeetingCar` — links car to meeting

**Track:**
- `Lane` — lanes 1-6 (color, enabled flag). Primary key is `lane_number`.

## API Endpoints (`main.py`)

**Meetings:**
- `GET /meetings` — all meetings
- `GET /meetings/upcoming` — meetings with date >= now

**Sessions:**
- `GET /sessions?meeting_id=N` — all sessions, optionally filtered by meeting
- `GET /meetings/{id}/results` — every driver's place in every session of the meeting, for the Results page (`meeting_rankings()` in `points.py`, #36)
- `GET /sessions/{id}/results` — one session's results rows, in total-points order. Points sessions also give `avg_points` (per race raced; DNS races don't count), `avg_position` and `avg_position_tied`: higher average first, then more races raced, equal on both shares a position (`points.py`)
- `GET /sessions/{id}/races` — every race of any session in order (Abandoned ones left out), each with its lineup; position, points, net laps, best lap for Finished races only, and DNS in Points sessions only (`session_races.py`, #159)

**Drivers:**
- `GET /drivers/` — paginated list (offset/limit)
- `GET /drivers/{id}` — single driver
- `POST /drivers/` — create driver
- `DELETE /drivers/{id}` — delete driver

**Cars (#147, the Cars page):**
- `GET /api/cars` — what car pickers offer: every car not retired, with its picture URL (the generic one if it has no photo)
- `GET /cars` — every car, retired included, with `url`, `has_photo` and `delete_blockers` (why it can't be deleted; empty = it can)
- `GET /cars/options` — models (with make/category), tyres and chips for the car form
- `POST /cars`, `PATCH /cars/{id}` — create / edit (`retired` too)
- `DELETE /cars/{id}` — only a car nothing refers to (409 otherwise: retire it)
- `PUT /cars/{id}/photo` — multipart `photo` (JPEG/PNG/WebP, ≤10 MB), saved under a new `car-<id>-<hex>` name; the replaced upload is deleted, built-in pictures never are (`cars.py`)

**Next-race lineup (RaceControl, #143):** `DELETE /races/pending/lanes/{n}?driver_id=` (sit out and refill), `POST`/`DELETE /races/pending/withdrawals/{driver_id}` (mark a driver not in the lineup as sat out, or available again), `POST /races/pending/fill` (fill empty enabled lanes from the queue; 409 if nobody can), `PATCH /races/pending/lanes/{n}` (car). `GET /races/pending/` carries `other_drivers[].sat_out_of_race` and `can_fill`.

**Other:**
- `GET /verify-db`, `/import-check`, `/minimal-debug`, `/meetings-schema` — diagnostic endpoints

All DB-accessing endpoints use `SessionDep` (FastAPI dependency injection via `Annotated[Session, Depends(get_session)]`).

## Lane Assignment Algorithm (`next_race.py`)

Two functions:

### `get_drivers_for_next_race_sql(session)`
Raw SQL query that aggregates per-driver stats:
- Joins `drivers` → `meeting_drivers` → `driver_races` → `races` (only Finished races)
- Counts completed races (this session), per-lane counts over the meeting (`lane1_count`..`lane6_count`) and over this session (`session_lane1_count`..`session_lane6_count`), and `last_lane`, the lane of the driver's most recent Finished race in the meeting
- Adds `RANDOM()` column for tie-breaking
- Orders by: sit_out_next_race ASC, completed_races ASC, random ASC
- Returns list of `DriverWithLane` objects

### `assign_drivers_to_lanes(driver_list, lanes)`
Pure logic function (no DB, fully unit-testable):
1. Re-sorts drivers by (sit_out_next_race, completed_races, random_value) — needed for unit tests which don't go through SQL
2. Filters out drivers with `sit_out_next_race=True`
3. Takes top N available drivers where N = min(enabled lanes, available drivers)
4. Tries every assignment of those drivers to the enabled lanes (`best_lane_order()`; lanes shuffled first so ties fall randomly) and keeps the one with the lowest summed `lane_cost()`: not the driver's `last_lane`, then fewest `session_lane{N}_count`, then fewest `lane{N}_count` (#144). `build_session_schedule()` and `count_running_race()` update all of these in memory via `record_race_on_lane()`
5. Re-sorts by lane number
6. Returns `NextRaceSetup(lane_assignments=[6 slots], other_drivers=[remaining])`

Empty lanes get a blank `DriverWithLane` with `id=0`.

## Response Models (`responsemodel.py`)

### `DriverWithLane`
Flat model combining driver stats with lane info. Not a DB table — used only for API responses and internal logic. Key fields: `id`, `driver_name`, `completed_races`, `sit_out_next_race`, `lane1_count`..`lane6_count`, `session_lane1_count`..`session_lane6_count`, `last_lane`, `random_value`, `lane_number`, `lane_color`, `lane_enabled`.

Factory methods:
- `DriverWithLane.create(driver=..., lane=...)` — compose from a driver and/or lane
- `add_driver_to_lane(driver)` — copy driver attrs into an existing lane slot

### `NextRaceSetup`
- `lane_assignments: list[DriverWithLane]` — always 6 entries (one per lane), some may be blank
- `other_drivers: list[DriverWithLane]` — drivers not racing, sorted by completed_races

## Schema (`migrate.py`)

The API builds no tables — not at startup, not anywhere (#84). `migrate.py` is the only schema builder: it applies `database/migrations/NNN-*.sql` in order, records each with its checksum in `schema_migrations`, and refuses an edited applied migration, an out-of-order one, or a database built by the old `schema.sql`/`create_all` builders. The `migrate` compose service runs it on every stack start, and this container waits for it. See the top-level CLAUDE.md "Database". In dev, `database/` is mounted read-only beside `app/`; the prod image copies `database/migrations/` in via the named build context in `build-and-push-api.ps1`.

## Seeding Data (`sampledata.py`)

Run directly to insert sample data into an already-migrated database:
```
python sampledata.py
```
Requires env vars to be set (use `setenv.ps1` or run inside Docker container). The row data itself is **not** duplicated here — it executes `database/sampledata.sql` verbatim as one script (via a raw DBAPI/psycopg2 connection, since that file's FastestLap-session generator is a `DO $$ ... $$` PL/pgSQL block whose embedded semicolons rule out naive statement-splitting). That file also fixes up every table's id sequence itself, at the end. It finds the file beside the migrations folder (`migrations_folder()` in `migrate.py`), which works from a full repo checkout and inside the api container.

It finishes with `add_race_queue()`, the one thing that can't be plain SQL: it generates session 2's upcoming races through the same `build_session_schedule()`/`save_session_schedule()` path as `POST /sessions/{id}/regenerate-races`. Without it a fresh database has an InProgress session with **no** queue, so `/races/pending/` 404s and RaceControl has no next race to offer. `database/sampledata.sql` cannot do this (the schedule is balanced in Python), so the plain `psql < database/sampledata.sql` path still needs the regenerate call.

Keeping the row data in one file (`database/sampledata.sql`) means this path and the plain `psql` path can't drift apart the way they once did — `sampledata.py` used to hand-duplicate a *different*, smaller set of sample data (9 placeholder-named drivers vs. the real 13 in `sampledata.sql`) that nobody had kept in sync.

## Docker

- **Dev** (`Dockerfile.dev`): Python 3.12.8-bookworm, `fastapi dev` with hot reload. The `app/` directory is bind-mounted from compose so edits are reflected immediately.
- **Prod** (`Dockerfile.prod`): Same base, `fastapi run` (production Uvicorn).

## Patterns & Conventions

- CORS accepts **any** origin (`allow_origin_regex`). React derives the API address from whatever host served the page, so the origin varies with the Pi's address and can't be listed in advance. The API is unauthenticated and the race network is private and offline
- Global exception handler catches unhandled exceptions and returns full tracebacks in JSON (dev-friendly, not production-safe)
- `model.py` uses `from model import *` in `main.py` and `next_race.py` — all table classes are in the global namespace
- Table names are pluralized (`drivers`, `meetings`, `cars`, etc.)
- `RaceSession` model maps to table `sessions` (comment notes it should be renamed to `race_sessions`)
