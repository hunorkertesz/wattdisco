"""FastAPI app: serves the pages in wattdisco/web, pushes live state over a WebSocket, takes commands back.

The browser is only a view. All ride logic lives here and in core/.
"""

import asyncio
import contextlib
import json
import logging
import math
import re
import time
from collections import deque
from collections.abc import Callable
from dataclasses import asdict, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.datastructures import Headers

from wattdisco import __version__
from wattdisco.awake import KeepAwake, NoKeepAwake
from wattdisco.config import (
    DATA_DIR,
    FTP_RANGE,
    HR_METHODS,
    KnownDevices,
    PICTURES_DIR,
    Settings,
    load_settings,
    hr_zone_of,
    hr_zones,
    WEB_DIR,
    save_settings,
    zone_of,
    zones,
)
from wattdisco.core.bus import Bus
from wattdisco.core.clock import Clock
from wattdisco.core import backup, diagnostics, fit_import, pedal, workout_text
from wattdisco.core.compare import CompareBench
from wattdisco.core.climb import DIFFICULTIES, ClimbPlayer, Profile
from wattdisco.core.climb_import import ClimbFileError, import_climb
from wattdisco.core.metrics import metric_value
from wattdisco.core import plans, progress
from wattdisco.core.files import write_atomic
from wattdisco.core.ftp_history import FtpHistory, rebuild
from wattdisco.core.recorder import RECORDED_TOPICS, RIDE_ID, Recorder, ended, load_ride, new_ride_id
from wattdisco.core.rides import RideStore
from wattdisco.core.session import Session
from wattdisco.core.speed import FlatRoad
from wattdisco.core.updates import Updates
from wattdisco.core.sources import SensorSource
from wattdisco.core.workout import MODES, OpenRidePlayer, Position, WorkoutPlayer
from wattdisco.core.workout_import import WorkoutFileError, import_workout
from wattdisco.core.workouts import (
    CATEGORIES,
    DEFAULT_WORKOUT_ID,
    KINDS,
    PHASE_DEFAULTS,
    TESTS,
    WorkoutStore,
    describe,
    rescale,
    to_workout,
)
from wattdisco.export.strava import SPORT_TYPES, Strava, StravaError
from wattdisco.models import Device, Phase, TrainerCommand, TrainerStatus, Workout

log = logging.getLogger(__name__)

PICTURE_NAME = re.compile(r"^wattdisco-[A-Za-z0-9-]{1,80}\.png$")  # what the pages name their pictures
MAX_PICTURE = 20_000_000  # bytes
PUSH_INTERVAL = 0.25  # 4 Hz, in real seconds
PLAY_INTERVAL = 0.25  # workout player tick, in ride seconds
SEND_TIMEOUT = 1.0
ON_TARGET_BAND = 0.05
AUTO_PAUSE_SECONDS = 5  # ride seconds without pedalling before the ride pauses on its own
AUTO_RESUME_SECONDS = 2  # ride seconds of pedalling before it goes on again
PEDAL_WATTS = 20
PEDAL_RPM = 20
KM_PER_MI = 1.609344
AVG_WINDOWS = (30, 60, 300, 600)  # seconds: the nerd-mode averages the rider can pick from


def recent_average(values: deque, seconds: int) -> float | None:
    """Average of the last `seconds` values that are not None (a dropout leaves a gap, not a zero)."""
    tail = [v for v in list(values)[-seconds:] if v is not None]
    return sum(tail) / len(tail) if tail else None


def device_kind(capabilities) -> str:
    caps = set(capabilities)
    if "control" in caps:
        return "Smart trainer"
    if "power" in caps:
        return "Power meter"
    if "heart_rate" in caps:
        return "Heart rate"
    if "temperature" in caps:
        return "Core body temperature"
    return "Sensor"


def default_title(summary: dict) -> str:
    """The activity's title on Strava: the app, then the ride (e.g. "Watt Disco: Sweet spot 3 × 4")."""
    return f"Watt Disco: {summary['name']}"


def _clock(seconds: float) -> str:
    s = round(seconds)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def default_description(summary: dict, units: str = "metric") -> str:
    """The activity's description: the ride's numbers in a few short lines (the rider can still edit it)."""
    imperial = units == "imperial"
    km = lambda v: f"{v / KM_PER_MI:.1f} mi" if imperial else f"{v:.1f} km"  # noqa: E731
    up = lambda m: f"{round(m * 3.28084)} ft" if imperial else f"{round(m)} m"  # noqa: E731
    basic, nerd, climb = summary.get("basic") or {}, summary.get("nerd") or {}, summary.get("climb")
    lines = []
    if summary.get("duration"):
        distance = basic.get("distance_km")
        kind = "virtual" if climb else "estimated"
        lines.append(f"{_clock(summary['duration'])}" + (f" · {km(distance)} ({kind})" if distance else ""))
    if climb:
        part = (f"Climb: {km(climb['length'] / 1000)}, {up(climb['ascent'])} up · to the top in {_clock(climb['seconds'])}"
                if climb["top"] else f"Climb: {km(climb['distance'] / 1000)} of {km(climb['length'] / 1000)}, "
                f"{up(climb['climbed'])} of {up(climb['ascent'])} up")
        if climb.get("vam"):
            part += f" · VAM {climb['vam']} m/h"
        if climb.get("w_per_kg"):
            part += f" · {climb['w_per_kg']:.2f} W/kg"
        if climb.get("difficulty", 1) < 1:
            part += f" · trainer at {round(climb['difficulty'] * 100)} % of the gradient"
        lines.append(part)
    power = [f"avg {round(basic['avg_power'])} W"] if basic.get("avg_power") else []
    if nerd.get("wp"):
        power.append(f"weighted {round(nerd['wp'])} W")
    if nerd.get("intensity"):
        power.append(f"intensity {nerd['intensity']:.2f}")
    if nerd.get("load"):
        power.append(f"training load {round(nerd['load'])}")
    if power:
        lines.append("Power: " + " · ".join(power))
    body = []
    if basic.get("avg_hr"):
        body.append(f"heart rate avg {round(basic['avg_hr'])}" + (f", max {round(basic['max_hr'])}" if basic.get("max_hr") else "") + " bpm")
    if basic.get("avg_cadence"):
        body.append(f"cadence {round(basic['avg_cadence'])} rpm")
    if body:
        lines.append(body[0][0].upper() + " · ".join(body)[1:])
    bests = summary.get("bests") or {}
    best = [f"{label} {round(bests[key])} W" for key, label in (("5", "5 s"), ("60", "1 min"), ("300", "5 min"), ("1200", "20 min"))
            if bests.get(key)]
    if best:
        lines.append("Best: " + " · ".join(best))
    if not climb and nerd.get("on_target_pct") is not None:
        lines.append(f"On target: {round(nerd['on_target_pct'])} % of the time within ±5 %")
    test = (summary.get("workout") or {}).get("test")
    estimate = summary.get("ftp_estimate")
    if test and estimate:
        lines.append(f"FTP test: {estimate['ftp']} W ({'ramp test' if test == 'ramp' else '20 min test'})")
    lines.append("Indoor ride with Watt Disco")
    return "\n".join(lines)


def workout_dict(workout: Workout) -> dict:
    """The workout as the screens get it; a climb also brings its profile for the chart."""
    d = {**asdict(workout), "seconds": workout.seconds}
    if workout.climb:
        profile = Profile.from_segments(workout.climb["segments"])
        d["profile"] = profile.points()
        d["length"] = round(profile.length, 1)
        d["ascent"] = round(profile.total_ascent, 1)
    return d


def workout_payload(pos: Position, power: int | None, ftp: int, mode: str, erg: str = "off",
                    adjustments: dict[int, int] | None = None, ease: bool = False,
                    intensities: dict[int, int] | None = None) -> dict:
    """Player position plus what the screen needs: target zone, distance to the target,
    and the rider's changes to phases (W by phase index) so the chart can draw them."""
    diff = None if power is None or pos.target is None else power - pos.target
    return {
        **pos.to_dict(),
        "mode": mode,
        "erg": erg,
        "ease": ease,  # ERG eases big target changes in (chosen on the ready screen)
        "target_zone": None if pos.target is None else zone_of(pos.target, ftp),
        "diff": diff,
        "on_target": None if diff is None else abs(diff) <= ON_TARGET_BAND * pos.target,
        "adjustments": {str(i): w for i, w in (adjustments or {}).items()},
        "intensities": {str(i): pct for i, pct in (intensities or {}).items()},  # % of the plan, where not 100
    }


@contextlib.contextmanager
def _carry_on(what: str):
    """One step of a loop that drives the ride (workout, recording, screen): an unexpected error is logged and the
    loop goes on, so one bad value never stops a ride. Cancelling still ends the loop."""
    try:
        yield
    except Exception:  # noqa: BLE001
        now = time.monotonic()
        if now - _last_logged.get(what, -60) >= 60:  # at most once a minute each, not 10 lines a second
            _last_logged[what] = now
            log.exception("%s failed; the ride goes on", what)


_last_logged: dict[str, float] = {}


class Ride:
    """The live app: sensors, session, connected browsers, and the ride being recorded.

    Sensors and session run all the time. A ride (player, chart history, recorder)
    starts with start_ride() and ends with stop_ride(), which writes the summary and .fit.
    """

    def __init__(
        self,
        source: SensorSource,
        workout: Workout,
        clock: Clock,
        smoothing: str = "3s",
        settings: Settings | None = None,
        workout_factory: Callable[[int], Workout] | None = None,
        data_dir: Path = DATA_DIR,
        mode: str = "erg",
        autostart: bool = True,
        strava: Strava | None = None,
        known: KnownDevices | None = None,
        awake: KeepAwake | None = None,
        real_source: Callable[[], SensorSource] | None = None,
        pictures_dir: Path | None = None,
    ) -> None:
        self.source = source
        # where pictures are saved without asking: the Pictures folder, or inside a data folder of its own (tests)
        self.pictures_dir = pictures_dir or (PICTURES_DIR if data_dir == DATA_DIR else data_dir / "pictures")
        # Demo mode: simulated sensors from the Connect screen, for trying the app (and App Review) without a trainer.
        # `real_source` makes the Bluetooth source again when demo mode ends; None when the app started with --sim.
        self._real_source = real_source
        self._source_task: asyncio.Task | None = None
        self.awake = awake or NoKeepAwake()  # the screen stays on while a ride runs
        self.auto_paused: str | None = None  # "stopped" (no pedalling) or "waiting" (start when you pedal)
        self._still = 0
        self._pedalling = 0
        self.workout = workout
        self.clock = clock
        self.settings = settings or Settings(ftp=workout.ftp)
        self._settings_lock = asyncio.Lock()  # one change at a time: each starts from the one before
        self.workout_factory = workout_factory  # rebuilds the workout for a new FTP
        self.data_dir = data_dir
        self.bus = Bus()
        self.session = Session(self.bus, clock, smoothing=smoothing)
        self.player = WorkoutPlayer(workout, mode=mode)
        self.history: list[tuple[int, int | None, int | None]] = []  # (workout t, main power raw, main hr)
        self.clients: set[WebSocket] = set()
        self.store = RideStore(data_dir / "rides")
        self.store.clear_sim()  # a simulated ride is only kept until the next one or the next start
        self.store.purge_deleted()  # rides deleted more than a week ago go for good
        self.autostart = autostart
        self.active = False
        self.ride_id: str | None = None
        self.last_ride_id: str | None = None
        self.finishing = False  # a ride just ended and its file, summary and .fit are being made
        # The finished ride whose summary TRAIN shows until the rider discards it, uploads it or starts
        # the next ride (kept on disk, so a restart does not lose it).
        self._review_path = data_dir / "review.json"
        self.review_id: str | None = self._load_review()
        # A ride the app never stopped (a crash, the power went): offered to continue or save as it is.
        self.interrupted: dict | None = self._find_interrupted()
        self.ride_start = 0.0  # clock time when the ride started
        self.recorder: Recorder | None = None
        self.paused = False
        self.road: FlatRoad | None = None  # estimated flat-road speed for this ride
        self._recent_power: deque[int | None] = deque(maxlen=AVG_WINDOWS[-1])  # main power, last 10 ride minutes
        self._recent_hr: deque[int | None] = deque(maxlen=AVG_WINDOWS[-1])
        self._interval = {"index": None, "seconds": 0, "on_target": 0}  # current phase so far
        self.strava = strava or Strava(None, data_dir)
        self.uploads: dict[str, asyncio.Task] = {}
        self.uploading: dict[str, dict] = {}  # status of uploads in progress (kept in memory)
        self.known = known or KnownDevices(data_dir)
        self.workouts = WorkoutStore(data_dir / "workouts")
        self.workout_id = DEFAULT_WORKOUT_ID  # the library workout behind self.workout
        self.ftp_history = FtpHistory(data_dir)
        self.plans = plans.PlanStore(data_dir)
        self.plan = self.plans.load()  # the rider's training plan, None without one
        self.select_plan_workout()
        self.bench = CompareBench(self.bus, clock, name_of=self._device_name)
        self.compare_clients: set[WebSocket] = set()  # browsers with the sensor comparison open
        self.bus.subscribe("device", self._on_device)
        self.bus.subscribe("device", self._log_device)
        self.bus.subscribe("trainer_status", self._log_trainer)
        self.bus.subscribe_all(self._record)
        self._device_states: dict[str, str] = {}
        self._calibration: dict | None = None  # the trainer's spin-down calibration, while it runs and after
        self._calibration_task: asyncio.Task | None = None
        self._ghost_task: asyncio.Task | None = None
        self._trainer_ok: bool | None = None

    def _load_review(self) -> str | None:
        try:
            ride_id = json.loads(self._review_path.read_text()).get("ride")
        except (OSError, ValueError, AttributeError):
            return None
        return ride_id if ride_id and self.store.exists(ride_id) else None

    def set_review(self, ride_id: str | None) -> None:
        """The ride TRAIN goes back to (None: TRAIN goes to the ready screen)."""
        self.review_id = ride_id
        try:
            if ride_id is None:
                self._review_path.unlink(missing_ok=True)
            else:
                write_atomic(self._review_path, json.dumps({"ride": ride_id}))
        except OSError:
            log.warning("could not save the ride to review")

    def _save_soon(self, save: Callable[[], None]) -> None:
        """Run a small file write in a thread, so the event loop never waits for the disk."""
        try:
            asyncio.get_running_loop().run_in_executor(None, save)
        except RuntimeError:  # no loop (plain function call in a test): just write
            save()

    def _record(self, topic: str, payload) -> None:
        if self.recorder is not None and topic in RECORDED_TOPICS and (not self.paused or topic == "device"):
            self.recorder.record(topic, payload, self.clock.now() - self.ride_start)

    def use_workout(self, workout_id: str, spec: dict | None = None) -> None:
        """Ride this library workout next, in watts for the current FTP (rescaled if FTP changes)."""
        spec = spec or self.workouts.get(workout_id)
        self.workout_id = workout_id
        self.workout_factory = lambda ftp: to_workout(spec, ftp)
        self.workout = self.workout_factory(self.settings.ftp)
        set_workout = getattr(self.source, "set_workout", None)
        if set_workout:
            set_workout(self.workout)

    def select_plan_workout(self) -> None:
        """Line up the plan's next session (never mid-ride); the rider can still pick another workout."""
        workout_id = plans.next_workout(self.plan)
        if workout_id and not self.active:
            self.use_workout(workout_id)

    def save_plan(self, state: dict | None) -> None:
        """Keep the plan in memory and on disk, and line up its next session."""
        self.plan = state
        if state is None:
            self.plans.clear()
        else:
            self.plans.save(state)
        self.select_plan_workout()

    def _check_finished(self) -> None:
        """The last ride's end still changes the ride's state until its file and results are saved (a few seconds)."""
        if self.finishing:
            raise ValueError("The last ride is still being saved. Try again in a moment.")

    def start_ride(self, mode: str | None = None, smoothing: str | None = None, power_source: str | None = None,
                   ease: bool = False, wait_for_pedal: bool = False, difficulty: float | None = None) -> str:
        if self.active:
            raise ValueError("a ride is already running")
        self._check_finished()
        if self.review_id is not None:
            self.set_review(None)  # a new ride: the last one's summary is done with
        if self.interrupted is not None:
            self.save_interrupted()  # not continued: keep it as it is, in the history
        climb = bool(self.workout.climb)
        if mode is not None and mode not in (*MODES, "climb"):
            raise ValueError(f"mode must be one of {[*MODES, 'climb']}")
        if mode == "climb" and not climb:
            raise ValueError("climb mode needs a climb")
        if climb and difficulty is not None and difficulty not in DIFFICULTIES:
            raise ValueError(f"difficulty must be one of {list(DIFFICULTIES)}")
        if smoothing is not None:
            self.session.set_smoothing(smoothing)
        if power_source is not None:
            self.session.set_main_power(power_source)
        connected = [d for d in self.session.devices.values() if d.state == "connected"]
        if connected and not self.demo_from_app:  # demo devices never replace the rider's own
            self.known.remember(connected, save=False)  # reconnect these at the next launch
            self._save_soon(self.known.save)
        started = datetime.now(timezone.utc).replace(microsecond=0)
        ride_id = new_ride_id(started.astimezone())
        while self.store.exists(ride_id):  # two rides in the same second
            started += timedelta(seconds=1)
            ride_id = new_ride_id(started.astimezone())
        now = self.clock.now()
        self.ride_start = now
        if climb:  # the road's gradient sets the trainer's resistance; the climb's road gives speed and distance
            self.player = ClimbPlayer(self.workout, start=now, rider_kg=self.settings.weight_kg,
                                      difficulty=1.0 if difficulty is None else difficulty)
            self.road = self.player.road
            self._ghost_task = asyncio.get_running_loop().create_task(self._load_ghost(self.player, self.workout_id))
        elif self.workout.open:  # just riding: no target, a flat road for the trainer, the clock counts up
            self.player = OpenRidePlayer(self.workout, start=now)
            self.road = FlatRoad(self.settings.weight_kg)
        else:
            self.player = WorkoutPlayer(self.workout, mode=mode or ("erg" if self.player.mode == "climb" else self.player.mode),
                                        start=now, ease=ease)
            self.road = FlatRoad(self.settings.weight_kg)
        self.history = []
        self._recent_power = deque(maxlen=AVG_WINDOWS[-1])
        self._recent_hr = deque(maxlen=AVG_WINDOWS[-1])
        self._interval = {"index": None, "seconds": 0, "on_target": 0}
        sim = self.clock.speed != 1 or any(d.id.startswith("sim-") for d in self.session.devices.values())
        self.recorder = Recorder(
            self.store.new_path(ride_id, sim),  # a simulated ride is kept apart, never in the history
            {
                "id": ride_id,
                "started": started.isoformat(),
                "workout": {**asdict(self.workout), "seconds": self.workout.seconds},
                "workout_id": self.workout_id,  # the library workout, so a training plan can tick it off
                "ftp": self.settings.ftp,
                "weight_kg": self.settings.weight_kg,
                "hr_zones": {"method": self.settings.hr_method, "reference": self.settings.hr_reference},
                "speed": self.clock.speed,
                "erg_ease": ease,
                **({"climb_difficulty": self.player.difficulty} if climb else {}),
                "sim": sim,
            },
        )
        for device in self.session.devices.values():  # names and roles of what is already connected
            self.recorder.record("device", device, 0.0)
        self.ride_id = ride_id
        self.active = True
        self.paused = False
        self.awake.hold()
        # the sensor comparison runs with the ride, the main sensors as reference
        self.bench.start(now, ride_id, {"power": self.session.main_power_id, "hr": self.session.main_hr_id})
        self.auto_paused, self._still, self._pedalling = None, 0, 0
        if wait_for_pedal:
            self.pause(auto="waiting")  # the clock starts with the first pedal strokes
        log.info("ride %s started: %s, mode %s%s", ride_id, self.workout.name, self.player.mode, " (simulated)" if sim else "")
        self._tick()
        return ride_id

    def best_climb_rides(self, workout_id: str | None, exclude: str | None = None) -> list[dict]:
        """Every real ride up this climb that reached the top, fastest first (simulated rides never count)."""
        rows = self.store.list(exclude=exclude)
        times = [
            {"id": r["id"], "started": r["started"], **r["climb_time"]}
            for r in rows
            if r.get("workout_id") == workout_id and (r.get("climb_time") or {}).get("top") and r["climb_time"].get("seconds")
        ]
        return sorted(times, key=lambda t: t["seconds"])

    async def _load_ghost(self, player: ClimbPlayer, workout_id: str | None) -> None:
        """Your best earlier attempt on this climb rides along as the ghost (read off the main loop)."""
        def read() -> tuple[dict, list[float]] | None:
            best = self.best_climb_rides(workout_id, exclude=self.ride_id)  # never the ride now running
            if not best:
                return None
            data = load_ride(self.store.path(best[0]["id"], ".jsonl"))
            return best[0], [t.get("distance") or 0.0 for t in data.ticks if "distance" in t]

        try:
            found = await asyncio.to_thread(read)
        except Exception:  # noqa: BLE001  no ghost is fine; a broken old file must not stop the ride
            log.exception("could not load the ghost for %s", workout_id)
            return
        if found and found[1]:
            best, distances = found
            player.set_ghost(best["id"], best["started"], best["seconds"], distances)

    def _find_interrupted(self) -> dict | None:
        """The newest real ride, if it has no end line and started in the last 24 hours."""
        paths = sorted(self.store.dir.glob("*.jsonl"), key=lambda p: p.stem, reverse=True) if self.store.dir.exists() else []
        if not paths:
            return None
        try:
            if ended(paths[0]):
                return None
            data = load_ride(paths[0])
            started = datetime.fromisoformat(data.meta["started"])
            if data.meta.get("sim") or not data.ticks or datetime.now(timezone.utc) - started > timedelta(hours=24):
                return None
            last = data.ticks[-1]
            return {"id": data.id, "name": data.meta["workout"]["name"], "workout_id": data.meta.get("workout_id"),
                    "t": last["t"], "elapsed": last.get("elapsed", last["t"]),
                    "seconds": data.meta["workout"].get("seconds"), "started": data.meta["started"]}
        except (OSError, ValueError, KeyError, TypeError):
            return None  # not a ride we can pick up; it stays in the history as it is

    def save_interrupted(self) -> str | None:
        """Close the interrupted ride as it is (end line, summary, .fit) and show its summary."""
        info, self.interrupted = self.interrupted, None
        if info is None:
            return None
        path = self.store.path(info["id"])
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"type": "end", "t": info["t"]}, separators=(",", ":")) + "\n")
        self.store.finish(info["id"])
        self.last_ride_id = info["id"]
        self.set_review(info["id"])
        return info["id"]

    def continue_ride(self) -> str:
        """Pick the interrupted ride up where it stopped: same file, same workout, the clock where it was.

        It starts paused until the rider pedals; the time in between counts as a pause."""
        if self.active:
            raise ValueError("a ride is already running")
        self._check_finished()
        info = self.interrupted
        if info is None:
            raise ValueError("no interrupted ride")
        data = load_ride(self.store.path(info["id"]))
        spec = data.meta["workout"]
        self.workout = Workout(spec["name"], spec["ftp"], [Phase(**{k: p[k] for k in ("kind", "seconds", "watts", "watts_end", "cadence") if k in p}) for p in spec["phases"]],
                               spec.get("test"), spec.get("climb"), bool(spec.get("open")))
        self.workout_id = data.meta.get("workout_id")
        recorded = self.workout  # a new FTP rescales this workout, not the one picked before
        self.workout_factory = lambda ftp: rescale(recorded, ftp)
        set_workout = getattr(self.source, "set_workout", None)
        if set_workout:
            set_workout(self.workout)
        if self.review_id is not None:
            self.set_review(None)
        self.interrupted = None
        now = self.clock.now()
        self.ride_start = now - info["t"]  # the recording's clock goes on from its last second
        weight = data.meta.get("weight_kg", self.settings.weight_kg)
        if self.workout.climb:  # back on the road where the rider was
            distance = next((t["distance"] for t in reversed(data.ticks) if t.get("distance") is not None), 0.0)
            self.player = ClimbPlayer(self.workout, start=now - info["elapsed"], rider_kg=weight,
                                      difficulty=data.meta.get("climb_difficulty", 1.0), distance=distance)
            self.road = self.player.road
        elif self.workout.open:
            self.player = OpenRidePlayer(self.workout, start=now - info["elapsed"])
            self.road = FlatRoad(weight)
        else:
            mode = next((t["mode"] for t in reversed(data.ticks) if t.get("mode") in MODES), "erg")
            self.player = WorkoutPlayer(self.workout, mode=mode, start=now - info["elapsed"], ease=bool(data.meta.get("erg_ease")))
            at = self.player.position(now)
            if data.ticks and not at.done and not self.workout.test:  # as hard or easy as the rider had made it
                self.player.set_intensity(at.index, data.ticks[-1].get("intensity", 100))
            self.road = FlatRoad(weight)
        self.history = [(round(t.get("elapsed", t["t"])), t.get("power"), t.get("hr")) for t in data.ticks]
        self._recent_power = deque((t.get("power") for t in data.ticks), maxlen=AVG_WINDOWS[-1])
        self._recent_hr = deque((t.get("hr") for t in data.ticks), maxlen=AVG_WINDOWS[-1])
        self._interval = {"index": None, "seconds": 0, "on_target": 0}
        self.recorder = Recorder(self.store.path(info["id"]), None)
        for device in self.session.devices.values():
            self.recorder.record("device", device, info["t"])
        self.ride_id = info["id"]
        self.active = True
        self.paused = False
        self.awake.hold()
        self.bench.start(now, info["id"], {"power": self.session.main_power_id, "hr": self.session.main_hr_id})
        self.auto_paused, self._still, self._pedalling = None, 0, 0
        self.pause(auto="waiting")
        self._tick()
        return info["id"]

    def pause(self, auto: str | None = None) -> None:
        """Stop everything: workout time, recording, the trainer's grip. Sensors stay connected.

        `auto` is set when the app paused on its own ("stopped": no pedalling, "waiting": start when you pedal);
        then pedalling resumes it. A pause the rider chose waits for the rider."""
        if not self.active:
            raise ValueError("no ride is running")
        if self.paused:
            if auto is None:
                self.auto_paused = None  # pressing Pause during an auto-pause: now the rider decides
            return
        now = self.clock.now()
        self.player.pause(now)
        self.paused = self.bench.paused = True
        self.auto_paused, self._pedalling = auto, 0
        if self.recorder is not None:
            self.recorder.write({"type": "pause", "t": round(now - self.ride_start, 3), **({"auto": auto} if auto else {})})
        self._tick()

    def resume(self) -> None:
        if not self.active:
            raise ValueError("no ride is running")
        if not self.paused:
            return
        now = self.clock.now()
        self.player.resume(now)
        self.paused = self.bench.paused = False
        self.auto_paused, self._still = None, 0
        if self.recorder is not None:
            self.recorder.write({"type": "resume", "t": round(now - self.ride_start, 3)})
        self._tick()

    async def stop_ride(self) -> str:
        """End the ride, flush the file, and build its summary and .fit."""
        if not self.active or self.recorder is None:
            raise ValueError("no ride is running")
        self.active = False
        self.finishing = True  # the screens say the results are being worked out, not "ready when you are"
        try:
            return await self._finish_ride()
        finally:
            self.finishing = False

    async def _finish_ride(self) -> str:
        self.paused = False
        self.awake.release()
        self.bench.stop()
        recorder, ride_id = self.recorder, self.ride_id
        log.info("ride %s ended after %d s", ride_id, round(self.clock.now() - self.ride_start))
        recorder.write({"type": "end", "t": round(self.clock.now() - self.ride_start, 3)})
        self.recorder = None
        self.bus.publish("trainer", TrainerCommand("free"))  # let the rider spin down freely
        await asyncio.to_thread(recorder.close)
        await asyncio.to_thread(self.store.finish, ride_id)
        self.last_ride_id = ride_id
        self.ride_id = None
        await asyncio.to_thread(self.set_review, ride_id)  # TRAIN shows its summary until it is dealt with
        for step in (self._apply_test, self._count_for_plan, self._auto_upload):
            try:
                await step(ride_id)
            except Exception:  # e.g. a full disk: the ride is recorded, and the other steps still run
                log.exception("ride %s: %s failed", ride_id, step.__name__)
        return ride_id

    async def _apply_test(self, ride_id: str) -> None:
        """An FTP test sets the FTP when it ends (the summary offers undo). Never from a simulated ride."""
        summary = await asyncio.to_thread(self.store.summary, ride_id)
        est = summary.get("ftp_estimate")
        if summary.get("sim") or not est or est["source"] not in TESTS:
            return
        ftp = min(max(est["ftp"], FTP_RANGE[0]), FTP_RANGE[1])
        if ftp != self.settings.ftp:
            log.info("FTP test %s: FTP %d -> %d W", ride_id, self.settings.ftp, ftp)
            await self.change_settings({"ftp": ftp}, source=est["source"], ride_id=ride_id)

    async def _count_for_plan(self, ride_id: str) -> None:
        """Tick off the plan's next session when this ride was it (not simulated, ridden to the end)."""
        if self.plan is None:
            return
        summary = await asyncio.to_thread(self.store.summary, ride_id)
        state = json.loads(json.dumps(self.plan))
        if plans.record_ride(state, summary):
            await asyncio.to_thread(self.save_plan, state)

    async def _auto_upload(self, ride_id: str) -> None:
        """Upload right after the ride when the rider asked for it. Never for simulated rides."""
        if not (self.settings.strava_auto_upload and self.strava.connected):
            return
        summary = await asyncio.to_thread(self.store.summary, ride_id)
        if summary.get("sim") or not summary["duration"]:
            return
        self.start_upload(ride_id, {
            "name": default_title(summary), "description": default_description(summary, self.settings.units),
            "sport_type": self.settings.strava_sport_type, "private": self.settings.strava_private,
        })

    def start_upload(self, ride_id: str, options: dict) -> None:
        """Upload in the background; the page polls the status."""
        running = self.uploads.get(ride_id)
        if running and not running.done():
            raise ValueError("this ride is already uploading")
        self.uploading[ride_id] = {"state": "uploading", "message": "Uploading to Strava…"}
        self.uploads[ride_id] = asyncio.create_task(self._upload(ride_id, options))

    async def _upload(self, ride_id: str, options: dict) -> None:
        try:
            fit = await asyncio.to_thread(self.store.fit_path, ride_id, options.get("sport_type", "VirtualRide"))
            status = await asyncio.to_thread(self.strava.upload, fit, ride_id, **options)
        except StravaError as e:
            status = {"state": "error", "message": str(e)}
        except Exception as e:  # network down, Strava unavailable, …
            log.exception("Strava upload failed")
            status = {"state": "error", "message": f"Upload failed: {e.__class__.__name__}"}
        status["at"] = datetime.now(timezone.utc).isoformat()
        try:
            await asyncio.to_thread(self.store.set_upload_status, ride_id, status)
        except OSError:
            log.exception("could not save the upload's result")
        finally:
            self.uploading.pop(ride_id, None)
        if status.get("state") in ("done", "duplicate") and self.review_id == ride_id:
            await asyncio.to_thread(self.set_review, None)  # uploaded: TRAIN is free for the next ride

    # ---------- the diagnostics log (core/diagnostics.py): changes only, never sensor values ----------

    def _log_device(self, device: Device) -> None:
        if self._device_states.get(device.id) == device.state:
            return
        self._device_states[device.id] = device.state
        roles = ",".join(sorted(device.roles)) or "-"
        level = logging.WARNING if device.state == "lost" else logging.INFO
        log.log(level, "device %s: %s (roles %s, battery %s)", device.name, device.state, roles, device.battery)

    def _log_trainer(self, status: TrainerStatus) -> None:
        before, self._trainer_ok = self._trainer_ok, status.ok
        if status.ok and before is not False:
            return  # only a problem, or the end of one, is worth a line
        if status.ok:
            log.info("trainer answers again (%s)", status.mode)
        else:
            log.warning("trainer problem (%s): %s", status.mode, status.message)

    def diagnostics(self) -> str:
        snap = self.session.snapshot()
        devices = [{**asdict(d), "transport": "ANT+" if d.id.startswith("ant") else "BLE"} for d in snap.devices]
        trainer = asdict(snap.trainer) if snap.trainer else None
        return diagnostics.report(
            self.data_dir, sim=type(self.source).__name__.startswith("Sim"), devices=devices, trainer=trainer,
            ride={"active": self.active, "paused": self.paused}, settings=asdict(self.settings),
            strava_connected=self.strava.connected, rides=len(self.store.list()))

    def _on_device(self, device: Device) -> None:
        if device.state != "connected":
            return
        # Roles the rider chose last time for this device.
        roles = self.known.roles(device.id)
        if roles is not None and roles <= device.capabilities and roles != device.roles:
            self.session.set_roles(device.id, roles)
        # A trainer that (re)connects gets the current command, even if it has not changed.
        if "control" in device.roles and self.player.last_command and self.active:
            self.bus.publish("trainer", self.player.last_command)

    # ---------- sensor comparison ----------

    def _device_name(self, device_id: str) -> str:
        device = self.session.devices.get(device_id)
        return device.name if device else device_id

    def bench_candidates(self) -> dict:
        """Connected devices that measure power / heart rate, main sensor first."""
        connected = [d for d in self.session.devices.values() if d.state == "connected"]

        def ordered(capability: str, main: str | None) -> list[dict]:
            devices = [d for d in connected if capability in d.capabilities]
            devices.sort(key=lambda d: d.id != main)
            return [{"id": d.id, "name": d.name} for d in devices]

        return {"power": ordered("power", self.session.main_power_id),
                "hr": ordered("heart_rate", self.session.main_hr_id)}

    def bench_snapshot(self) -> dict:
        return {**self.bench.snapshot(), "candidates": self.bench_candidates()}

    # ---------- devices ----------

    # ---------- demo mode ----------

    @property
    def demo(self) -> bool:
        """Simulated sensors instead of Bluetooth (demo mode, or the app started with --sim)."""
        return type(self.source).__name__.startswith("Sim")

    @property
    def demo_from_app(self) -> bool:
        """Demo mode switched on from the Connect screen (not the app started with --sim, which keeps its devices)."""
        return self.demo and self._real_source is not None

    def _start_source(self) -> None:
        self._source_task = asyncio.create_task(self.source.run(self.bus, self.clock))

    async def set_demo(self, on: bool) -> None:
        """Switch between simulated sensors and the rider's own. Not during a ride."""
        if on == self.demo:
            return
        if not on and self._real_source is None:
            raise ValueError("This app was started with simulated sensors")
        if self.active:
            raise ValueError("End the ride first")
        if self._source_task is not None:
            self._source_task.cancel()
            await asyncio.gather(self._source_task, return_exceptions=True)
        if on:
            from wattdisco.sim.simulator import SimSource

            self.source = SimSource(self.workout)
        else:
            self.source = self._real_source()
        self.session.forget_devices()
        log.info("demo mode %s", "on" if on else "off")
        if self._source_task is not None:  # running: start the new source now (otherwise run() does)
            self._start_source()

    def device_list(self) -> dict:
        """Everything the connect screen needs about devices."""
        snap = self.session.snapshot()
        known = {} if self.demo_from_app else self.known.devices  # in demo mode the rider's own devices are not looked for
        found = {d.id for d in snap.devices}
        return {
            "scanning": bool(getattr(self.source, "scanning", False)),
            "auto_connect": self.known.auto_connect,
            "devices": [
                {**asdict(d), "kind": device_kind(d.capabilities), "remembered": d.id in known,
                 "zeroed_at": known.get(d.id, {}).get("zeroed_at"), "zero_offset": known.get(d.id, {}).get("zero_offset"),
                 "calibrated_at": known.get(d.id, {}).get("calibrated_at")}
                for d in snap.devices
            ],
            "remembered": [
                {"id": i, "name": k.get("name", i), "kind": device_kind(k.get("capabilities", [])),
                 "capabilities": k.get("capabilities", []),
                 "found": i in found,
                 "connected": any(d.id == i and d.state == "connected" for d in snap.devices)}
                for i, k in known.items()
            ],
            "main_power_id": snap.main_power_id,
            "main_hr_id": snap.main_hr_id,
            "demo": {"on": self.demo, "can_leave": self._real_source is not None},
        }

    def set_roles(self, device_id: str, roles: set[str]) -> None:
        self.session.set_roles(device_id, roles)
        self.known.update(device_id, roles=sorted(roles), save=False)
        self._save_soon(self.known.save)

    # ---------- spin-down calibration of the trainer ----------

    def calibration(self) -> dict | None:
        return self._calibration

    def start_calibration(self, device_id: str) -> dict:
        """Start a spin-down (runs in the background; the screen polls `calibration()`)."""
        if self.active:
            raise ValueError("end the ride before calibrating the trainer")
        if self._calibration and self._calibration["stage"] in ("starting", "speed_up", "stop"):
            raise ValueError("a calibration is already running")
        device = self.session.devices.get(device_id)
        if device is None or "control" not in device.capabilities or device.state != "connected":
            raise ValueError("connect the trainer first")
        self._calibration = {"device_id": device_id, "name": device.name, "stage": "starting", "low": None,
                             "high": None, "speed": None, "message": ""}
        self.bus.publish("trainer", TrainerCommand("free"))  # no ERG grip while the wheel spins down

        def progress(update: dict) -> None:
            self._calibration.update(update)

        async def run() -> None:
            log.info("spin-down calibration of %s started", device.name)
            try:
                await self.source.calibrate(device_id, progress)
                self._calibration["stage"] = "success"
                if device_id not in self.known.devices:  # calibrated before its first ride: remember it now
                    self.known.devices[device_id] = {"id": device_id, "name": device.name, "roles": sorted(device.roles),
                                                     "capabilities": sorted(device.capabilities)}
                self.known.update(device_id, calibrated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"), save=False)
                self._save_soon(self.known.save)
                log.info("spin-down calibration of %s done", device.name)
            except ValueError as e:
                self._calibration.update(stage="error", message=str(e))
                log.warning("spin-down calibration of %s failed: %s", device.name, e)
            except Exception as e:  # noqa: BLE001  never leave the screen waiting
                self._calibration.update(stage="error", message="the calibration stopped unexpectedly")
                log.exception("spin-down calibration of %s crashed: %s", device.name, e)

        self._calibration_task = asyncio.create_task(run())
        return self._calibration

    def serviced(self) -> dict[str, str]:
        """When each known device was last zeroed or calibrated, whichever is later."""
        dates = {i: [d[k] for k in ("zeroed_at", "calibrated_at") if d.get(k)] for i, d in dict(self.known.devices).items()}
        return {i: max(ds) for i, ds in dates.items() if ds}

    async def zero_offset(self, device_id: str) -> dict:
        offset = await self.source.zero_offset(device_id)
        at = datetime.now(timezone.utc).isoformat()
        device = self.session.devices.get(device_id)
        if device and device_id not in self.known.devices:  # zeroed before its first ride: remember it now
            self.known.devices[device_id] = {"id": device_id, "name": device.name, "roles": sorted(device.roles),
                                             "capabilities": sorted(device.capabilities)}
        self.known.update(device_id, zeroed_at=at, zero_offset=offset, save=False)
        await asyncio.to_thread(self.known.save)
        return {"offset": offset, "at": at}

    def _count_nerd(self, pos: Position, power: int | None) -> None:
        """Running numbers for nerd mode: recent averages, on-target share of this phase."""
        self._recent_power.append(power)
        if pos.index != self._interval["index"]:
            self._interval = {"index": pos.index, "seconds": 0, "on_target": 0}
        if pos.target and power is not None:
            self._interval["seconds"] += 1
            self._interval["on_target"] += abs(power - pos.target) <= ON_TARGET_BAND * pos.target

    def nerd(self, workout: dict) -> dict:
        interval = self._interval
        same = interval["index"] == workout.get("index") and interval["seconds"] > 0
        target = workout.get("target")
        diff = workout.get("diff")
        return {
            "diff_pct": None if diff is None or not target else 100 * diff / target,
            "on_target_interval_pct": 100 * interval["on_target"] / interval["seconds"] if same else None,
            "avg": {str(n): recent_average(self._recent_power, n) for n in AVG_WINDOWS},
            "hr_avg": {str(n): recent_average(self._recent_hr, n) for n in AVG_WINDOWS},
            "source_diff": self.session.power_difference(),
        }

    def state(self) -> dict:
        snap = self.session.snapshot()
        ftp = self.settings.ftp
        w_per_kg = None if snap.power is None else round(snap.power / self.settings.weight_kg, 2)
        snap.metrics.append(metric_value("w_per_kg", w_per_kg))
        # the pedal stroke: torque from power and cadence; smoothness when the power meter sends its peak torque
        torque = pedal.torque(snap.power_raw, snap.cadence)
        snap.metrics.append(metric_value("torque", None if torque is None else round(torque, 1)))
        sample = self.session.latest_power(snap.main_power_id)
        if sample is not None and sample.peak_torque is not None:
            stroke = pedal.torque(sample.watts, sample.cadence)
            smooth = None if stroke is None or sample.peak_torque < stroke else round(100 * stroke / sample.peak_torque)
            snap.metrics.append(metric_value("smoothness", smooth, sample.device_id))
        if self.road is not None:
            snap.metrics.append(metric_value("speed", round(self.road.speed * 3.6, 1)))
            snap.metrics.append(metric_value("distance", round(self.road.distance / 1000, 2)))
        return {
            "type": "state",
            **asdict(snap),
            "power_zone": None if snap.power is None else zone_of(snap.power, ftp),
            "hr_zone": None if snap.hr is None else hr_zone_of(snap.hr, self.settings.hr_tops),
            "workout": (workout := workout_payload(self.player.position(snap.t), snap.power, ftp, self.player.mode,
                                                 self.player.erg_state, self.player.adjustments, self.player.ease,
                                                 self.player.intensities)),
            "climb": self.player.climb_state() if isinstance(self.player, ClimbPlayer) else None,
            "nerd": self.nerd(workout) if self.active else None,
            "point": self.history[-1] if self.history else None,
            "ride": {"active": self.active, "paused": self.paused, "auto_paused": self.auto_paused, "id": self.ride_id,
                     "interrupted": self.interrupted, "last_id": self.last_ride_id, "finishing": self.finishing,
                     "review_id": self.review_id},
            # sensors far apart, a heart rate sensor on the cadence, a source missing readings (core/compare.py)
            "sensor_alerts": self.alerts() if self.active else [],
        }

    def alerts(self) -> list[dict]:
        """Warnings in words for the ride screens: the recording can't be written (first), then the sensors'."""
        out = []
        if self.recorder is not None and self.recorder.error:
            out.append({"kind": "recording", "text": f"Ride not being saved · {self.recorder.error} · free some disk space"})
        return out + self.bench.alerts()

    def hello(self) -> dict:
        return {
            "type": "hello",
            "workout": workout_dict(self.workout),
            "history": self.history,
            "speed": self.clock.speed,
            "settings": self.settings.to_dict(),
            "state": self.state(),
        }

    def ftp_entries(self, current: int | None = None) -> list[dict]:
        """The FTP history; the first time, rebuilt from the rides recorded before it existed."""
        if not self.ftp_history.exists():
            rows = self.store.list(exclude=self.ride_id)
            self.ftp_history.save(rebuild(rows, self.settings.ftp if current is None else current))
        return self.ftp_history.load()

    def _log_ftp(self, before: int, ftp: int, source: str, ride_id: str | None) -> None:
        self.ftp_entries(current=before)
        self.ftp_history.add(ftp, before, source, ride_id)

    async def change_settings(self, change: dict, source: str = "manual", ride_id: str | None = None) -> Settings:
        """Change and save these settings only, rescale the workout to a new FTP, refresh every browser.

        An FTP change goes into the FTP history with its source (a test, a ride's best 20 min, or by hand).
        ValueError when a value is out of range; nothing changes then.
        """
        async with self._settings_lock:  # two changes close together must not undo each other
            settings = replace(self.settings, **change)
            await asyncio.to_thread(save_settings, settings, self.data_dir)
            ftp_changed = settings.ftp != self.settings.ftp
            if ftp_changed:
                await asyncio.to_thread(self._log_ftp, self.settings.ftp, settings.ftp, source, ride_id)
            self.settings = settings
        if ftp_changed and self.workout_factory is not None:
            self.workout = self.workout_factory(settings.ftp)
            self.player.set_workout(self.workout)
            set_workout = getattr(self.source, "set_workout", None)
            if set_workout:
                set_workout(self.workout)
        await self.say_hello()
        return settings

    async def say_hello(self) -> None:
        """Every open page starts afresh from the settings and the workout as they are now."""
        text = json.dumps(self.hello())
        await asyncio.gather(*(self._send(ws, text) for ws in list(self.clients)))

    async def restore(self, data: bytes) -> dict:
        """Put a backup's files back and use them at once: settings, plan, and the lined-up workout in the new watts."""
        async with self._settings_lock:
            result = await asyncio.to_thread(backup.restore_backup, self.data_dir, data, __version__)
            self.settings = await asyncio.to_thread(load_settings, self.data_dir)
            self.plan = await asyncio.to_thread(self.plans.load)
        try:
            self.use_workout(self.workout_id or DEFAULT_WORKOUT_ID)
        except (KeyError, ValueError):  # not in the library any more
            self.use_workout(DEFAULT_WORKOUT_ID)
        self.select_plan_workout()
        await self.say_hello()
        return result

    def command(self, msg: dict) -> None:
        cmd = msg.get("cmd")
        if cmd == "set_smoothing":
            self.session.set_smoothing(msg["value"])
        elif cmd == "set_main_power":
            self.session.set_main_power(msg["device_id"])
        elif cmd == "set_main_hr":
            self.session.set_main_hr(msg["device_id"])
        elif cmd == "set_main_cadence":
            self.session.set_main_cadence(msg.get("device_id"))
        elif cmd == "set_mode":
            self.player.set_mode(msg["value"])
            self._tick()
        elif cmd == "pause":
            self.pause()
        elif cmd == "resume":
            self.resume()
        elif cmd == "skip_phase":
            self.player.skip_phase(self.clock.now())
            self._tick()
        elif cmd == "adjust_phase":
            self.player.adjust_phase(self.clock.now(), int(msg["steps"]))
            self._tick()
        elif cmd == "adjust_workout":
            self.player.adjust_workout(self.clock.now(), int(msg["steps"]))
            self._tick()
        else:
            raise ValueError(f"unknown command {cmd!r}")

    def _tick(self) -> None:
        """Tell the sim where the rider is, and the trainer what to do if that changed."""
        if not self.active:
            return
        now = self.clock.now()
        snap = self.session.snapshot()
        cmd = self.player.command(now, cadence=snap.cadence, power=snap.power_raw)
        # who paused: "rider", or the app ("stopped", "waiting"), which pedalling ends; None while riding
        self.bus.publish("pause", (self.auto_paused or "rider") if self.paused else None)
        self.bus.publish("workout", self.player.position(now))
        if cmd is not None:
            self.bus.publish("trainer", cmd)

    async def _play(self) -> None:
        while True:
            with _carry_on("workout step"):
                self._tick()
            await self.clock.sleep(PLAY_INTERVAL)

    async def _record_ticks(self) -> None:
        """Once per ride second: chart history point and a tick line in the recording."""
        last = (None, 0)  # ride start and second of the last tick
        while True:
            if not self.active:
                await self.clock.sleep(PLAY_INTERVAL)
                continue
            start = self.ride_start
            n = math.floor(self.clock.now() - start) + 1
            if last[0] == start:
                n = max(n, last[1] + 1)  # a sleep can wake early (Windows timers): never the same second twice
            last = (start, n)
            await self.clock.sleep(start + n + 0.05 - self.clock.now())
            with _carry_on("ride second"):
                if self.active and self.ride_start == start:
                    self._auto_pause_step()
                if self.active and self.ride_start == start and not self.paused:
                    self._write_tick(n)

    def _auto_pause_step(self) -> None:
        """Once per ride second: pause when the rider stops pedalling, go on when they pedal again."""
        snap = self.session.snapshot()
        pedalling = (snap.power_raw or 0) >= PEDAL_WATTS or (snap.cadence or 0) >= PEDAL_RPM
        if self.paused:
            if self.auto_paused is None:
                return
            self._pedalling = self._pedalling + 1 if pedalling else 0
            if self._pedalling >= AUTO_RESUME_SECONDS:
                self.resume()
            return
        done = self.player.position(self.clock.now()).done
        if not self.settings.auto_pause or self.workout.test or done:  # a test ends on its own; after the end, spin down
            self._still = 0
            return
        self._still = 0 if pedalling else self._still + 1
        if self._still >= AUTO_PAUSE_SECONDS:
            self.pause(auto="stopped")

    def _write_tick(self, n: int) -> None:
        snap = self.session.snapshot()
        if self.road is not None:
            self.road.step(snap.power_raw)
        if isinstance(self.player, ClimbPlayer):
            self.player.note(snap.power_raw)
        pos = self.player.position(self.clock.now())
        self._count_nerd(pos, snap.power_raw)
        self._recent_hr.append(snap.hr)
        elapsed = round(pos.elapsed)  # on the workout timeline, so skips leave a gap
        if not self.history or elapsed > self.history[-1][0]:
            self.history.append((elapsed, snap.power_raw, snap.hr))
        if self.recorder is not None:
            self.recorder.write({
                "type": "tick",
                "t": n,
                "elapsed": round(pos.elapsed, 2),
                "index": pos.index,
                "kind": pos.kind,
                "target": pos.target,
                "mode": self.player.mode,
                **({"intensity": pos.intensity} if pos.intensity != 100 else {}),  # the rider's own, for a continued ride
                "main_power_id": snap.main_power_id,
                "main_hr_id": snap.main_hr_id,
                "main_cadence_id": snap.main_cadence_id,
                "power": snap.power_raw,
                "hr": snap.hr,
                "cadence": None if snap.cadence is None else round(snap.cadence),
                **(self._climb_tick() if isinstance(self.player, ClimbPlayer) else {}),
            })

    def _climb_tick(self) -> dict:
        """Where the rider is on the climb this second (virtual: from power, weight and the road)."""
        c = self.player.climb_state()
        return {"distance": c["distance"], "altitude": c["altitude"], "grade": c["grade"],
                "trainer_grade": c["trainer_grade"], "speed": c["speed"]}

    async def _send(self, ws: WebSocket, text: str) -> None:
        try:
            await asyncio.wait_for(ws.send_text(text), SEND_TIMEOUT)
        except Exception:
            self.clients.discard(ws)

    async def _push(self) -> None:
        while True:
            await asyncio.sleep(PUSH_INTERVAL)
            with _carry_on("screen update"):
                if self.clients:
                    text = json.dumps(self.state())
                    await asyncio.gather(*(self._send(ws, text) for ws in list(self.clients)))
                watching = self.compare_clients & self.clients
                if watching:  # comparison data only while that page is open
                    text = json.dumps(self.bench_snapshot())
                    await asyncio.gather(*(self._send(ws, text) for ws in watching))

    async def run(self) -> None:
        self._start_source()  # kept apart from the others: demo mode swaps it
        tasks = [
            asyncio.create_task(self._play()),
            asyncio.create_task(self._record_ticks()),
            asyncio.create_task(self._push()),
        ]
        if self.autostart:
            self.start_ride()
        try:
            await asyncio.gather(*tasks)
        finally:
            for task in [*tasks, self._source_task]:
                task.cancel()
            await asyncio.gather(*tasks, self._source_task, return_exceptions=True)
            if self.active:  # app closing mid-ride: keep what was ridden
                with contextlib.suppress(Exception):
                    await self.stop_ride()


FONT_CACHE_S = 7 * 24 * 3600


class WebFiles(StaticFiles):
    """Static files from wattdisco/web. Design references are never served, even if one lands there."""

    async def get_response(self, path: str, scope):
        if path.replace("\\", "/").split("/")[0] == "design":
            raise HTTPException(status_code=404)
        response = await super().get_response(path, scope)
        # Pages and scripts are checked again on every load, so an update shows at once. The bundled fonts
        # only change with an update and every page needs them before it draws text: kept for a week.
        fonts = path.replace("\\", "/").startswith("fonts/") and response.status_code == 200
        response.headers["Cache-Control"] = f"max-age={FONT_CACHE_S}" if fonts else "no-cache"
        return response


class MainSensors(BaseModel):
    power: str | None = None
    hr: str | None = None


class Smoothing(BaseModel):
    value: str


class SettingsIn(BaseModel):
    ftp: int | None = None  # left out: unchanged
    weight_kg: float | None = None
    auto_pause: bool | None = None
    sound: bool | None = None
    units: str | None = None
    setup_done: bool | None = None
    favourites: list[str] | None = None
    hr_method: str | None = None
    max_hr: int | None = None
    lthr: int | None = None
    ftp_source: str | None = None  # where a new FTP came from: "ramp", "20min", "best20"; else by hand
    ride_id: str | None = None  # the ride it came from


class NotesIn(BaseModel):
    rpe: int | None = None  # how hard it felt, 1 (very easy) to 10 (all out)
    note: str = ""


class StravaOptions(BaseModel):
    auto_upload: bool | None = None
    sport_type: str | None = None
    private: bool | None = None


class RideStartIn(BaseModel):
    workout_id: str | None = None
    mode: str | None = None
    smoothing: str | None = None
    power_source: str | None = None
    ease: bool = False  # ERG eases big target changes in instead of a step
    wait_for_pedal: bool = False  # the workout clock starts with the first pedal strokes
    difficulty: float | None = None  # a climb: share of the uphill gradient the trainer simulates


class RolesIn(BaseModel):
    roles: list[str]


class DemoIn(BaseModel):
    on: bool


class UpdateIn(BaseModel):
    on: bool


class AutoConnectIn(BaseModel):
    enabled: bool


class ReferenceIn(BaseModel):
    kind: str
    id: str


class WorkoutIn(BaseModel):
    name: str
    category: str | None = None
    phases: list[dict]
    test: str | None = None  # FTP test type, kept when a test is copied
    mode: str | None = None  # suggested mode


class WorkoutTextIn(BaseModel):
    text: str = ""  # a workout typed as text (core/workout_text.py)
    phases: list[dict] | None = None  # or phases to write out as text


class WorkoutFileIn(BaseModel):
    filename: str
    text: str  # the file's contents; workout files are small text or XML


class PlanIn(BaseModel):
    plan: str
    days: int | None = None  # days per week; None: as the plan is written
    minutes: int | None = None  # session length; None: as written


class PlanOptionsIn(BaseModel):
    days: int | None = None
    minutes: int | None = None


class UploadIn(BaseModel):
    name: str
    description: str = ""
    sport_type: str = "VirtualRide"
    private: bool = True
    allow_sim: bool = False  # simulated rides need an explicit yes


LOOPBACK = ("127.0.0.1", "localhost", "[::1]")


class SameSiteOnly:
    """Only the app's own pages may talk to the local server, not another website open in the rider's browser.

    A request from another site carries that site's Origin, which must be the address asked for. With `local_only`
    (the server listens on this computer only) that address must be this computer's own name too, so a site can't
    get in by pointing its own name here. A request without an Origin is a plain page visit (or not a browser).
    """

    def __init__(self, app, local_only: bool = False) -> None:
        self.app = app
        self.local_only = local_only

    def allowed(self, headers: Headers) -> bool:
        host = headers.get("host", "").lower()
        name = host if host.endswith("]") else host.rsplit(":", 1)[0]
        if self.local_only and name not in LOOPBACK:
            return False
        origin = headers.get("origin")
        return origin is None or origin.lower() in (f"http://{host}", f"https://{host}")

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] in ("http", "websocket") and not self.allowed(Headers(scope=scope)):
            log.warning("refused a request from another site")
            if scope["type"] == "websocket":
                await receive()  # the connect message; closing before accepting answers 403
                await send({"type": "websocket.close", "code": 1008})
            else:
                await Response("Not from Watt Disco", status_code=403)(scope, receive, send)
            return
        await self.app(scope, receive, send)


def create_app(ride: Ride, warm: bool = False, local_only: bool = False, updates: Updates | None = None) -> FastAPI:
    """`warm`: work out the workout and plan numbers in the background at start, so the first visit to
    Ready, the plans or the editor does not wait for them (the app and `serve` do; tests need not).
    `local_only`: the server listens on this computer only, so refuse any other host name (SameSiteOnly)."""

    def warm_up() -> None:
        try:
            ride.store.list()  # every ride's history line (about 30 ms a ride the first time): History, Progress
            for spec in ride.workouts.list():  # and the TRAIN home band then open at once
                describe(spec, ride.settings.ftp)
            plan_view()
        except Exception:  # only a head start: a page still works it out itself
            log.exception("could not prepare the workout list")

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI):
        task = asyncio.create_task(ride.run())
        warming = asyncio.create_task(asyncio.to_thread(warm_up)) if warm else None
        try:
            yield
        finally:
            task.cancel()
            await asyncio.gather(task, *([warming] if warming else []), return_exceptions=True)

    app = FastAPI(title="Watt Disco", lifespan=lifespan)
    app.state.ride = ride
    app.add_middleware(SameSiteOnly, local_only=local_only)

    @app.get("/", include_in_schema=False)
    async def index():
        # Start-up flow: launch -> connect -> (sensors) -> ready -> workout. Mid-ride, straight back in.
        return RedirectResponse("/workout.html" if ride.active else "/launch.html")

    # pages renamed: Settings is now Zones, the test bench is now Compare
    def moved(new: str):
        return lambda: RedirectResponse(new)

    for old, new in (("/settings.html", "/zones.html"), ("/testbench.html", "/compare.html")):
        app.add_api_route(old, moved(new), include_in_schema=False)

    @app.get("/train", include_in_schema=False)
    async def train():
        # the running ride, else the finished ride not yet discarded or uploaded, else the ready screen
        if ride.active:
            return RedirectResponse("/workout.html")
        if ride.review_id and ride.store.exists(ride.review_id):
            return RedirectResponse(f"/summary.html?ride={ride.review_id}")
        return RedirectResponse("/ready.html")

    @app.post("/api/ride/review/done")
    async def review_done():
        """The rider is done with the last ride's summary: TRAIN goes to the ready screen again."""
        await asyncio.to_thread(ride.set_review, None)
        return {"review_id": None}

    @app.get("/api/state")
    async def get_state():
        return ride.state()

    @app.get("/api/workout")
    async def get_workout():
        return ride.hello()["workout"]

    @app.post("/api/main-sensors")
    async def set_main_sensors(body: MainSensors):
        try:
            if body.power:
                ride.session.set_main_power(body.power)
            if body.hr:
                ride.session.set_main_hr(body.hr)
        except (KeyError, ValueError) as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return {"main_power_id": ride.session.main_power_id, "main_hr_id": ride.session.main_hr_id}

    @app.post("/api/smoothing")
    async def set_smoothing(body: Smoothing):
        try:
            ride.session.set_smoothing(body.value)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return {"smoothing": ride.session.smoothing}

    @app.post("/api/ride/start")
    async def ride_start(body: RideStartIn | None = None):
        body = body or RideStartIn()
        try:
            if body.workout_id:
                ride.use_workout(body.workout_id, await asyncio.to_thread(ride.workouts.get, body.workout_id))
            ride_id = ride.start_ride(mode=body.mode, smoothing=body.smoothing, power_source=body.power_source,
                                      ease=body.ease, wait_for_pedal=body.wait_for_pedal, difficulty=body.difficulty)
        except KeyError as e:
            raise HTTPException(status_code=404, detail=f"unknown workout or device {e}") from e
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        text = json.dumps(ride.hello())
        await asyncio.gather(*(ride._send(ws, text) for ws in list(ride.clients)))
        return {"id": ride_id}

    @app.post("/api/ride/continue")
    async def ride_continue():
        """Continue the ride the app never stopped (after a crash), where it was."""
        try:
            ride_id = ride.continue_ride()
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        text = json.dumps(ride.hello())
        await asyncio.gather(*(ride._send(ws, text) for ws in list(ride.clients)))
        return {"id": ride_id}

    @app.post("/api/ride/interrupted/save")
    async def ride_interrupted_save():
        """Keep the interrupted ride as it is: it gets its end, summary and .fit, and TRAIN shows it."""
        ride_id = await asyncio.to_thread(ride.save_interrupted)
        if ride_id is None:
            raise HTTPException(status_code=404, detail="no interrupted ride")
        return {"id": ride_id}

    @app.post("/api/ride/pause")
    async def ride_pause():
        try:
            ride.pause()
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        return ride.state()["ride"]

    @app.post("/api/ride/resume")
    async def ride_resume():
        try:
            ride.resume()
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        return ride.state()["ride"]

    @app.post("/api/ride/stop")
    async def ride_stop():
        try:
            return {"id": await ride.stop_ride()}
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e

    # ---------- devices ----------

    @app.get("/api/diagnostics")
    async def get_diagnostics():
        """Plain text for a bug report (the Copy diagnostics button); nothing is sent anywhere."""
        return {"text": await asyncio.to_thread(ride.diagnostics)}

    @app.get("/api/devices")
    async def get_devices():
        return ride.device_list()

    @app.post("/api/scan")
    async def scan():
        ride.source.scan()
        return {"scanning": True}

    def device_call(fn, *args):
        try:
            fn(*args)
        except KeyError as e:
            raise HTTPException(status_code=404, detail=f"unknown device {e}") from e
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return ride.device_list()

    @app.post("/api/devices/{device_id}/connect")
    async def connect_device(device_id: str):
        return device_call(ride.source.connect, device_id)

    @app.post("/api/devices/{device_id}/disconnect")
    async def disconnect_device(device_id: str):
        return device_call(ride.source.disconnect, device_id)

    @app.post("/api/devices/{device_id}/role")
    async def device_roles(device_id: str, body: RolesIn):
        return device_call(ride.set_roles, device_id, set(body.roles))

    @app.post("/api/devices/{device_id}/calibrate")
    async def calibrate(device_id: str):
        try:
            return ride.start_calibration(device_id)
        except ValueError as e:
            raise HTTPException(409, str(e)) from e

    @app.get("/api/calibration")
    async def calibration():
        return ride.calibration() or {"stage": None}

    @app.post("/api/devices/{device_id}/zero-offset")
    async def zero_offset(device_id: str):
        try:
            return await ride.zero_offset(device_id)
        except KeyError as e:
            raise HTTPException(status_code=404, detail=f"unknown device {e}") from e
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e

    @app.put("/api/devices/auto-connect")
    async def auto_connect(body: AutoConnectIn):
        ride.known.auto_connect = body.enabled
        await asyncio.to_thread(ride.known.save)
        return ride.device_list()

    @app.get("/api/about")
    async def about():
        """The About screen: which app this is and its version."""
        return {"version": __version__, "app": "desktop"}

    @app.get("/api/update")
    async def get_update():
        """A newer version, if there is one (core/updates.py). Off with simulated sensors and in tests."""
        return {"supported": False, "available": None} if updates is None else await asyncio.to_thread(updates.status)

    @app.put("/api/update")
    async def put_update(body: UpdateIn):
        if updates is None:
            raise HTTPException(status_code=404, detail="this app doesn't look for new versions")
        await asyncio.to_thread(updates.set_on, body.on)
        return await asyncio.to_thread(updates.status)

    # ---------- backup and restore (core/backup.py) ----------

    # ---------- pictures: saved into one folder, never a Save dialog (nothing pops up during a ride) ----------

    @app.post("/api/pictures")
    async def save_picture(request: Request):
        """A PNG the page made (body), named in X-Filename (wattdisco-….png), saved into the pictures folder."""
        name = request.headers.get("x-filename", "")
        if not PICTURE_NAME.match(name):
            raise HTTPException(status_code=400, detail="not a Watt Disco picture name")
        data = await request.body()
        if len(data) > MAX_PICTURE or not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise HTTPException(status_code=400, detail="not a picture")

        def write() -> Path:
            folder = ride.pictures_dir
            folder.mkdir(parents=True, exist_ok=True)
            path, n = folder / name, 2
            while path.exists():  # never over an earlier picture
                path = folder / f"{name[:-4]}-{n}.png"
                n += 1
            tmp = path.with_suffix(".png.part")
            tmp.write_bytes(data)
            tmp.replace(path)
            return path

        try:
            path = await asyncio.to_thread(write)
        except OSError as e:
            raise HTTPException(status_code=500, detail=f"could not save: {e.strerror or e}") from e
        return {"path": str(path), "name": path.name, "folder": str(ride.pictures_dir)}

    @app.get("/api/pictures/folder")
    async def pictures_folder():
        return {"path": str(ride.pictures_dir)}

    @app.get("/api/data-folder")
    async def data_folder():
        """Where the rides, workouts and settings live, for the About screen."""
        return {"path": str(ride.data_dir)}

    @app.get("/api/backup")
    async def get_backup():
        """Rides, workouts, settings, FTP history and plan as one .zip (no Strava sign-in, no device ids)."""
        data = await asyncio.to_thread(backup.make_backup, ride.data_dir, __version__)
        name = f"wattdisco-backup-{date.today().isoformat()}.zip"
        return Response(data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.post("/api/restore")
    async def post_restore(request: Request):
        """A backup .zip as the request body; the data as it was is kept in backups/ first."""
        if ride.active:
            raise HTTPException(status_code=409, detail="End the ride first")
        data = await request.body()
        try:
            return await ride.restore(data)
        except backup.BackupError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except OSError as e:
            raise HTTPException(status_code=500, detail=f"could not restore: {e.strerror or e}") from e

    @app.put("/api/demo")
    async def demo(body: DemoIn):
        """Demo mode: simulated sensors instead of Bluetooth, to try the app without a trainer."""
        try:
            await ride.set_demo(body.on)
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        return ride.device_list()

    # ---------- sensor comparison ----------
    # It runs with the ride on its own; a finished ride's comparison is rebuilt from its file.

    def compare_csv_response(text: str, ride_id: str | None) -> Response:
        stamp = ride_id or datetime.now().strftime("%Y%m%d-%H%M%S")
        return Response(text, media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="wattdisco-compare-{stamp}.csv"'})

    @app.get("/api/compare")
    async def get_compare():
        return ride.bench_snapshot()

    @app.post("/api/compare/reference")
    async def compare_reference(body: ReferenceIn):
        try:
            ride.bench.set_reference(body.kind, body.id)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return ride.bench_snapshot()

    @app.get("/api/compare/export.csv")
    async def compare_csv():
        return compare_csv_response(ride.bench.to_csv(), ride.bench.ride_id)

    # ---------- workouts ----------

    def workout_info(spec: dict) -> dict:
        info = {**spec, **describe(spec, ride.settings.ftp), "ftp": ride.settings.ftp}
        if spec.get("climb"):  # its one phase is as long as the estimate; the profile draws the preview
            profile = Profile.from_segments(spec["climb"]["segments"])
            info["phases"] = [{**spec["phases"][0], "seconds": info["seconds"]}]
            info["profile"] = profile.points()
            info["length"] = round(profile.length, 1)
            info["ascent"] = round(profile.total_ascent, 1)
        return info

    @app.get("/api/workouts")
    async def list_workouts(include: str | None = None):
        specs = await asyncio.to_thread(ride.workouts.list)
        # a plan session fitted to a length is made on the fly: list it when it is picked or asked for
        listed = {s["id"] for s in specs}
        for extra in dict.fromkeys(x for x in (ride.workout_id, include) if x and x not in listed):
            try:
                specs.append(await asyncio.to_thread(ride.workouts.get, extra))
            except (KeyError, ValueError):
                pass
        defaults = {k: dict(zip(("seconds", "pct", "pct_end", "cadence"), PHASE_DEFAULTS[k])) for k in KINDS}
        # a long list of plain values: sent as it is, without FastAPI walking through every phase first
        return JSONResponse({"selected": ride.workout_id, "ftp": ride.settings.ftp, "phase_defaults": defaults,
                             "categories": [{"id": k, "label": v} for k, v in CATEGORIES.items()],
                             "workouts": [workout_info(s) for s in specs]})

    @app.get("/api/workouts/{workout_id}")
    async def get_workout_spec(workout_id: str):
        try:
            return workout_info(await asyncio.to_thread(ride.workouts.get, workout_id))
        except (KeyError, ValueError) as e:
            raise HTTPException(status_code=404, detail="no such workout") from e

    @app.post("/api/workouts")
    async def create_workout(body: WorkoutIn):
        try:
            workout_id = await asyncio.to_thread(ride.workouts.save, body.model_dump())
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return workout_info(await asyncio.to_thread(ride.workouts.get, workout_id))

    @app.post("/api/workouts/from-text")
    async def workout_from_text(body: WorkoutTextIn):
        """The editor's "As text" box: phases in % FTP from what was typed, and notes on what was limited."""
        try:
            phases, notes = workout_text.from_text(body.text[:20_000], ride.settings.ftp)
        except workout_text.WorkoutTextError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return {"phases": phases, "notes": notes}

    @app.post("/api/workouts/to-text")
    async def workout_to_text(body: WorkoutTextIn):
        """The workout in the editor, written as text (repeats folded), to edit in the "As text" box."""
        try:
            return {"text": workout_text.to_text(body.phases or [])}
        except (KeyError, TypeError, ValueError) as e:
            raise HTTPException(status_code=400, detail="those phases can't be written as text") from e

    @app.post("/api/workouts/import")
    async def import_workout_file(body: WorkoutFileIn):
        """A .zwo, .erg or .mrc file, saved as one of the rider's own workouts."""
        def run() -> tuple[dict, list[str]]:
            spec, notes = import_workout(body.filename, body.text, ride.settings.ftp)
            return ride.workouts.get(ride.workouts.save(spec)), notes

        try:
            spec, notes = await asyncio.to_thread(run)
        except WorkoutFileError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return {"workout": workout_info(spec), "notes": notes}

    @app.post("/api/climbs/import")
    async def import_climb_file(body: WorkoutFileIn):
        """A .gpx file, saved as one of the rider's own climbs (distance and gradients only, no positions)."""
        def run() -> tuple[dict, list[str]]:
            spec, notes = import_climb(body.filename, body.text)
            return ride.workouts.get(ride.workouts.save(spec)), notes

        try:
            spec, notes = await asyncio.to_thread(run)
        except ClimbFileError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return {"workout": workout_info(spec), "notes": notes}

    @app.put("/api/workouts/{workout_id}")
    async def save_workout(workout_id: str, body: WorkoutIn):
        try:
            new_id = await asyncio.to_thread(ride.workouts.save, body.model_dump(), workout_id)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        spec = await asyncio.to_thread(ride.workouts.get, new_id)
        if new_id == ride.workout_id and not ride.active:
            ride.use_workout(new_id, spec)
        return workout_info(spec)

    @app.delete("/api/workouts/{workout_id}")
    async def delete_workout(workout_id: str):
        try:
            await asyncio.to_thread(ride.workouts.delete, workout_id)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        if ride.workout_id == workout_id and not ride.active:
            ride.use_workout(DEFAULT_WORKOUT_ID)
        return {"deleted": workout_id}

    @app.post("/api/workouts/{workout_id}/select")
    async def select_workout(workout_id: str):
        if ride.active:
            raise HTTPException(status_code=409, detail="a ride is running")
        try:
            ride.use_workout(workout_id, await asyncio.to_thread(ride.workouts.get, workout_id))
        except (KeyError, ValueError) as e:
            raise HTTPException(status_code=404, detail="no such workout") from e
        text = json.dumps(ride.hello())
        await asyncio.gather(*(ride._send(ws, text) for ws in list(ride.clients)))
        return {"selected": workout_id}

    # ---------- progress across rides ----------

    @app.get("/api/progress")
    async def get_progress():
        """Fitness, fatigue and form, the power curve, records, FTP history and the power sources over weeks."""
        def build() -> dict:
            rows = ride.store.list(exclude=ride.ride_id)
            today = date.today()
            return {
                "fitness": progress.fitness(rows, today),
                "curve": {"all": progress.power_curve(rows),
                          "90": progress.power_curve(rows, today - timedelta(days=90)),
                          "28": progress.power_curve(rows, today - timedelta(days=28))},
                "ftp": ride.ftp_entries(),
                "sensors": (trend := progress.sensor_trend(rows)),
                "drift": progress.sensor_drift(trend, ride.serviced()),
                "cp": progress.critical_power(rows, ride.settings.ftp, today),
                "climbs": progress.best_climbs(rows),
                "records": progress.records(rows),
                "weight_kg": ride.settings.weight_kg,
                "ftp_now": ride.settings.ftp,
                "rides": len(rows),  # real rides: none yet, and the screen explains what will show
            }

        return await asyncio.to_thread(build)

    @app.get("/api/home")
    async def home():
        """The TRAIN home band: this week (or the plan's week), today's form and the last ride."""
        def build() -> dict:
            rows = ride.store.list(exclude=ride.ride_id)
            today = date.today()
            recent = [r for r in rows if datetime.fromisoformat(r["started"]).astimezone().date() > today - timedelta(days=7)]
            plan = None
            if ride.plan:
                v = plans.view(ride.plan, ride.settings.ftp)
                if v["next"]:
                    week = v["weeks"][v["next"]["week"] - 1]["sessions"]
                    plan = {"name": v["name"], "week": v["next"]["week"], "weeks": v["next"]["weeks"],
                            "week_done": sum(x["status"] in ("done", "elsewhere") for x in week), "week_sessions": len(week)}
                else:
                    plan = {"name": v["name"], "finished": True}
            last = rows[0] if rows else None
            return {
                "week": {"rides": len(recent), "seconds": sum(r.get("duration") or 0 for r in recent),
                         "load": round(sum(r.get("load") or 0 for r in recent))},
                "form": progress.fitness(rows, today)["now"],
                "last": last and {k: last.get(k) for k in ("id", "name", "started", "duration", "load", "avg_power")},
                "plan": plan,
                "sensors": progress.sensor_drift(progress.sensor_trend(rows), ride.serviced()),
            }

        return await asyncio.to_thread(build)

    @app.get("/api/critical-power")
    async def get_critical_power():
        """CP and W' from the best 3–20 min of the last 90 days, next to the FTP."""
        def build() -> dict:
            return progress.critical_power(ride.store.list(exclude=ride.ride_id), ride.settings.ftp)

        return await asyncio.to_thread(build)

    @app.get("/api/ftp-history")
    async def get_ftp_history():
        return await asyncio.to_thread(ride.ftp_entries)

    # ---------- training plan ----------

    def plan_view(days: int | None = None, minutes: int | None = None) -> dict:
        # shortest plan first: by weeks, then by riding time; previews tailored to days and length
        infos = sorted((plans.plan_info(p, ride.settings.ftp, days, minutes) for p in plans.PLANS),
                       key=lambda i: (len(i["weeks"]), i["seconds"]))
        return {"plans": infos, "groups": [{"id": k, **v} for k, v in plans.GROUPS.items()],
                "active": plans.view(ride.plan, ride.settings.ftp) if ride.plan else None}

    async def change_plan(change: Callable[[dict], None]) -> dict:
        if ride.plan is None:
            raise HTTPException(status_code=409, detail="no training plan is running")
        state = json.loads(json.dumps(ride.plan))  # a copy: a refused change leaves the plan as it was
        try:
            change(state)
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        await asyncio.to_thread(ride.save_plan, state)
        return plan_view()

    def options_or_400(days: int | None, minutes: int | None) -> None:
        try:
            plans.check_options(days, minutes)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

    @app.get("/api/plans")
    async def get_plans(days: int | None = None, minutes: int | None = None):
        options_or_400(days, minutes)
        return JSONResponse(await asyncio.to_thread(plan_view, days, minutes))  # plain values, sent as they are

    @app.post("/api/plan")
    async def start_plan(body: PlanIn):
        options_or_400(body.days, body.minutes)
        try:
            state = plans.new_state(body.plan, ride.settings.ftp, body.days, body.minutes)
        except KeyError as e:
            raise HTTPException(status_code=404, detail="no such plan") from e
        await asyncio.to_thread(ride.save_plan, state)
        return plan_view()

    @app.delete("/api/plan")
    async def end_plan():
        await asyncio.to_thread(ride.save_plan, None)
        return plan_view()

    @app.put("/api/plan/options")
    async def plan_options(body: PlanOptionsIn):
        """New days per week and session length, from the current week on."""
        options_or_400(body.days, body.minutes)
        return await change_plan(lambda s: plans.set_options(s, body.days, body.minutes))

    @app.post("/api/plan/skip")
    async def plan_skip():
        return await change_plan(plans.skip)

    @app.post("/api/plan/done")
    async def plan_done():
        """The next session was ridden somewhere else."""
        return await change_plan(plans.mark_done)

    @app.post("/api/plan/undo")
    async def plan_undo():
        return await change_plan(plans.undo)

    @app.post("/api/plan/repeat")
    async def plan_repeat():
        return await change_plan(plans.repeat_week)

    @app.get("/api/plan/next")
    async def plan_next():
        """The plan's next session for the ready screen, or null without a plan."""
        return plans.view(ride.plan, ride.settings.ftp)["next"] if ride.plan else None

    @app.get("/api/rides/{ride_id}/plan")
    async def ride_plan(ride_id: str):
        """What this ride did for the plan: the session it ticked off, or why it did not count."""
        if ride.plan is None:
            return None
        summary = await asyncio.to_thread(ride.store.summary, known_ride(ride_id))
        entry = plans.ride_entry(ride.plan, ride_id)
        view = plans.view(ride.plan, ride.settings.ftp)
        # why it did not count only makes sense for the ride that just ended, against the session still next
        reason = plans.counts(ride.plan, summary) if not entry and ride_id == ride.last_ride_id else None
        return {"counted": entry, "reason": reason, "next": view["next"], "finished": view["finished"],
                "name": view["name"]}

    def known_ride(ride_id: str) -> str:
        if not ride.store.exists(ride_id):
            raise HTTPException(status_code=404, detail="no such ride")
        if ride_id == ride.ride_id:
            raise HTTPException(status_code=409, detail="ride is still running")
        return ride_id

    @app.get("/api/rides")
    async def list_rides(include_sim: bool = False):
        # Finished rides only: the one being recorded has no summary yet. The history is real rides;
        # include_sim=true adds the latest simulated ride, for pages that open "the last ride".
        rows = await asyncio.to_thread(ride.store.list, exclude=ride.ride_id, include_sim=include_sim)
        planned = {e["ride"] for e in (ride.plan or {}).get("log", []) if e.get("ride")}
        out = []
        for row in rows:  # copies: the store keeps its rows between calls
            row = {**row, "plan": row["id"] in planned}  # ticked off a session of the running plan
            if row["id"] in ride.uploading:  # an upload in progress is only known in memory
                row["strava"] = {**ride.uploading[row["id"]], "url": None}
            out.append(row)
        return out

    @app.get("/api/climbs/{workout_id}/times")
    async def climb_times(workout_id: str):
        """Every real ride up this climb that reached the top, fastest first (simulated rides never count)."""
        return await asyncio.to_thread(ride.best_climb_rides, workout_id)

    @app.get("/api/rides/{ride_id}/summary")
    async def ride_summary(ride_id: str):
        return await asyncio.to_thread(ride.store.summary, known_ride(ride_id))

    @app.get("/api/rides/{ride_id}/compare")
    async def finished_compare(ride_id: str, power: str | None = None, hr: str | None = None):
        """A finished ride's sensor comparison; `power` / `hr` pick the reference source."""
        return await asyncio.to_thread(ride.store.compare_snapshot, known_ride(ride_id), {"power": power, "hr": hr})

    @app.get("/api/rides/{ride_id}/sensors")
    async def ride_sensors(ride_id: str, power: str | None = None, hr: str | None = None):
        """The full sensor comparison of a finished ride; `power` / `hr` pick source A."""
        return await asyncio.to_thread(ride.store.sensors, known_ride(ride_id), {"power": power, "hr": hr})

    @app.post("/api/rides/{ride_id}/import-fit")
    async def ride_import_fit(ride_id: str, request: Request):
        """A .fit from a bike computer that recorded the same ride, as one more source in the sensor comparison.
        The file comes as the request body (no form library needed), its name in X-Filename."""
        data = await request.body()
        try:
            return await asyncio.to_thread(ride.store.import_fit, known_ride(ride_id), data, request.headers.get("x-filename", ""))
        except fit_import.FitImportError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

    @app.delete("/api/rides/{ride_id}/import-fit")
    async def ride_remove_import(ride_id: str):
        await asyncio.to_thread(ride.store.remove_import, known_ride(ride_id))
        return {"ok": True}

    @app.get("/api/rides/{ride_id}/compare.csv")
    async def finished_compare_csv(ride_id: str, power: str | None = None, hr: str | None = None):
        text = await asyncio.to_thread(ride.store.compare_csv, known_ride(ride_id), {"power": power, "hr": hr})
        return compare_csv_response(text, ride_id)

    @app.get("/api/rides/{ride_id}/export.csv")
    async def ride_csv(ride_id: str):
        text = await asyncio.to_thread(ride.store.csv, known_ride(ride_id))
        return Response(text, media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="wattdisco-{ride_id}.csv"'})

    @app.get("/api/rides/{ride_id}/export.fit")
    async def ride_fit(ride_id: str):
        try:
            path = await asyncio.to_thread(ride.store.fit_path, known_ride(ride_id))
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        return FileResponse(path, media_type="application/vnd.ant.fit", filename=f"wattdisco-{ride_id}.fit")

    # ---------- Strava ----------

    def strava_status() -> dict:
        s = ride.settings
        return {**ride.strava.status(), "auto_upload": s.strava_auto_upload,
                "sport_type": s.strava_sport_type, "private": s.strava_private}

    @app.get("/api/strava/status")
    async def get_strava_status():
        return await asyncio.to_thread(strava_status)

    @app.get("/api/strava/connect")
    async def strava_connect(request: Request, return_to: str = "/upload.html"):
        try:
            url = ride.strava.authorize_url(str(request.url_for("strava_callback")), return_to)
        except StravaError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        return RedirectResponse(url)

    @app.get("/api/strava/callback", name="strava_callback")
    async def strava_callback(state: str = "", code: str = "", scope: str = "", error: str = ""):
        def back(page: str, **params) -> RedirectResponse:
            sep = "&" if "?" in page else "?"
            return RedirectResponse(f"{page}{sep}{urlencode(params)}")

        if error:  # the rider pressed "Cancel" on Strava
            return back(ride.strava._states.pop(state, "/upload.html"), strava="denied")
        try:
            return_to = await asyncio.to_thread(ride.strava.finish_sign_in, code, state, scope)
        except StravaError as e:
            return back("/upload.html", strava="error", message=str(e))
        except Exception:
            log.exception("Strava sign-in failed")
            return back("/upload.html", strava="error", message="Strava sign-in failed, please try again")
        return back(return_to, strava="connected")

    @app.post("/api/strava/disconnect")
    async def strava_disconnect():
        await asyncio.to_thread(ride.strava.disconnect)
        return await asyncio.to_thread(strava_status)

    @app.put("/api/strava/options")
    async def strava_options(body: StravaOptions):
        if body.sport_type is not None and body.sport_type not in SPORT_TYPES:
            raise HTTPException(status_code=400, detail=f"activity type must be one of {list(SPORT_TYPES)}")
        sent = {"strava_auto_upload": body.auto_upload, "strava_sport_type": body.sport_type or None,
                "strava_private": body.private}
        await ride.change_settings({k: v for k, v in sent.items() if v is not None})
        return await asyncio.to_thread(strava_status)

    @app.get("/api/rides/{ride_id}/upload")
    async def ride_upload_status(ride_id: str):
        known_ride(ride_id)
        if ride_id in ride.uploading:
            return ride.uploading[ride_id]
        return await asyncio.to_thread(ride.store.upload_status, ride_id)

    @app.post("/api/rides/{ride_id}/upload")
    async def ride_upload(ride_id: str, body: UploadIn):
        known_ride(ride_id)
        if not ride.strava.connected:
            raise HTTPException(status_code=409, detail="connect Strava first")
        if body.sport_type not in SPORT_TYPES:
            raise HTTPException(status_code=400, detail=f"activity type must be one of {list(SPORT_TYPES)}")
        summary = await asyncio.to_thread(ride.store.summary, ride_id)
        if summary.get("sim") and not body.allow_sim:
            raise HTTPException(status_code=409, detail="this is a simulated ride")
        if not summary["duration"]:
            raise HTTPException(status_code=409, detail="ride too short to upload")
        try:
            ride.start_upload(ride_id, body.model_dump(exclude={"allow_sim"}))
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        # remember the choices for next time and for auto-upload
        await ride.change_settings({"strava_sport_type": body.sport_type, "strava_private": body.private})
        return {"state": "uploading"}

    @app.get("/api/rides/{ride_id}/description")
    async def ride_description(ride_id: str):
        summary = await asyncio.to_thread(ride.store.summary, known_ride(ride_id))
        return {"name": default_title(summary), "description": default_description(summary, ride.settings.units)}

    @app.delete("/api/rides/{ride_id}")
    async def ride_delete(ride_id: str):
        await asyncio.to_thread(ride.store.delete, known_ride(ride_id))
        if ride.plan is not None:
            state = json.loads(json.dumps(ride.plan))
            if plans.forget_ride(state, ride_id):
                await asyncio.to_thread(ride.save_plan, state)
        if ride.last_ride_id == ride_id:
            ride.last_ride_id = None
        if ride.review_id == ride_id:
            await asyncio.to_thread(ride.set_review, None)
        return {"deleted": ride_id}

    @app.post("/api/rides/{ride_id}/restore")
    async def ride_restore(ride_id: str):
        """Undo a delete: the ride comes back from deleted/ (kept there for a week)."""
        if not RIDE_ID.match(ride_id) or not await asyncio.to_thread(ride.store.restore, ride_id):
            raise HTTPException(status_code=404, detail="nothing to restore")
        return {"restored": ride_id}

    @app.get("/api/rides/{ride_id}/notes")
    async def ride_notes(ride_id: str):
        return await asyncio.to_thread(ride.store.notes, known_ride(ride_id))

    @app.put("/api/rides/{ride_id}/notes")
    async def ride_set_notes(ride_id: str, body: NotesIn):
        try:
            return await asyncio.to_thread(ride.store.set_notes, known_ride(ride_id), body.rpe, body.note)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

    @app.get("/api/settings")
    async def get_settings():
        return ride.settings.to_dict()

    @app.get("/api/zones")
    async def get_zones(ftp: int):
        """Zones for any FTP, so the settings page can preview before saving."""
        if not FTP_RANGE[0] <= ftp <= FTP_RANGE[1]:
            raise HTTPException(status_code=400, detail=f"FTP must be between {FTP_RANGE[0]} and {FTP_RANGE[1]} W")
        return zones(ftp)

    @app.get("/api/hr-zones")
    async def get_hr_zones(method: str, reference: int):
        """HR zones for a method and reference heart rate, so the zones page can preview."""
        if method not in HR_METHODS:
            raise HTTPException(status_code=400, detail=f"method must be one of {list(HR_METHODS)}")
        lo, hi = HR_METHODS[method]["range"]
        if not lo <= reference <= hi:
            raise HTTPException(status_code=400, detail=f"{HR_METHODS[method]['label']} must be between {lo} and {hi} bpm")
        return hr_zones(method, reference)

    @app.put("/api/settings")
    async def put_settings(body: SettingsIn):
        fields = ("ftp", "weight_kg", "hr_method", "max_hr", "lthr", "auto_pause", "sound", "units", "setup_done", "favourites")
        change = {k: getattr(body, k) for k in fields if getattr(body, k) is not None}
        source = body.ftp_source if body.ftp_source in ("ramp", "20min", "best20") else "manual"
        ride_id = body.ride_id if source != "manual" and body.ride_id and ride.store.exists(body.ride_id) else None
        try:  # keep the Strava preferences, change only what was sent
            settings = await ride.change_settings(change, source=source, ride_id=ride_id)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return settings.to_dict()

    @app.websocket("/ws")
    async def ws(websocket: WebSocket):
        await websocket.accept()
        await websocket.send_text(json.dumps(ride.hello()))
        ride.clients.add(websocket)
        try:
            while True:
                try:
                    msg = await websocket.receive_json()
                except ValueError:  # not JSON: ignored, the screen stays connected
                    continue
                if not isinstance(msg, dict):
                    continue
                if msg.get("cmd") == "watch_compare":  # per-browser, so handled here
                    (ride.compare_clients.add if msg.get("value") else ride.compare_clients.discard)(websocket)
                    continue
                try:
                    ride.command(msg)
                except (KeyError, ValueError, TypeError) as e:  # a command with missing or wrong values
                    await websocket.send_text(json.dumps({"type": "error", "message": str(e)}))
        except WebSocketDisconnect:
            pass
        finally:
            ride.clients.discard(websocket)
            ride.compare_clients.discard(websocket)

    app.mount("/", WebFiles(directory=WEB_DIR, html=True), name="web")
    return app
