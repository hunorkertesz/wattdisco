"""The ride engine: sensors, workout player, recorder and what the app remembers, behind the server's routes."""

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
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import WebSocket

from wattdisco import __version__
from wattdisco.awake import KeepAwake, NoKeepAwake
from wattdisco.config import (
    DATA_DIR,
    FTP_RANGE,
    PICTURES_DIR,
    KnownDevices,
    Settings,
    hr_zone_of,
    load_settings,
    save_settings,
    zone_of,
)
from wattdisco.core import backup, diagnostics, pedal, plans
from wattdisco.core.bus import Bus
from wattdisco.core.climb import DIFFICULTIES, ClimbPlayer, Profile
from wattdisco.core.clock import Clock
from wattdisco.core.compare import CompareBench
from wattdisco.core.files import write_atomic
from wattdisco.core.ftp_history import FtpHistory, rebuild
from wattdisco.core.metrics import metric_value
from wattdisco.core.recorder import (
    RECORDED_TOPICS,
    Recorder,
    end_ride_file,
    ended,
    load_ride,
    new_ride_id,
)
from wattdisco.core.rides import RideStore
from wattdisco.core.session import Session
from wattdisco.core.sources import SensorSource
from wattdisco.core.speed import FlatRoad
from wattdisco.core.workout import MODES, OpenRidePlayer, Position, WorkoutPlayer
from wattdisco.core.workouts import (
    DEFAULT_WORKOUT_ID,
    TESTS,
    WorkoutStore,
    rescale,
    to_workout,
)
from wattdisco.export.strava import Strava, StravaError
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
    """What a device is, in the words of the connect screen."""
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
    """e.g. 5:07 or 1:02:30."""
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


def _recorded_workout(spec: dict) -> Workout:
    """The workout as a ride file keeps it (in watts), to ride it again."""
    keys = ("kind", "seconds", "watts", "watts_end", "cadence")
    phases = [Phase(**{k: p[k] for k in keys if k in p}) for p in spec["phases"]]
    return Workout(spec["name"], spec["ftp"], phases, spec.get("test"), spec.get("climb"), bool(spec.get("open")))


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
        self.own_plans = plans.OwnPlans(data_dir / "plans")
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
        """The ride TRAIN showed when the app was closed, if it still exists."""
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
        """Every sensor message goes into the recording, except during a pause (devices always do)."""
        if self.recorder is not None and topic in RECORDED_TOPICS and (not self.paused or topic == "device"):
            self.recorder.record(topic, payload, self.clock.now() - self.ride_start)

    def use_workout(self, workout_id: str, spec: dict | None = None) -> None:
        """Ride this library workout next, in watts for the current FTP (rescaled if FTP changes)."""
        spec = spec or self.workouts.get(workout_id)
        self.workout_id = workout_id
        self.workout_factory = lambda ftp: to_workout(spec, ftp)
        self.workout = self.workout_factory(self.settings.ftp)
        self._tell_source()

    def _tell_source(self) -> None:
        """The simulated rider follows the selected workout; real sensors have no use for it."""
        set_workout = getattr(self.source, "set_workout", None)
        if set_workout:
            set_workout(self.workout)

    def select_plan_workout(self) -> None:
        """Line up the plan's next session (never mid-ride); the rider can still pick another workout."""
        workout_id = plans.next_workout(self.plan)
        if workout_id and not self.active:
            try:
                self.use_workout(workout_id)
            except (KeyError, ValueError):  # one of the rider's own workouts, gone since: they pick another
                log.warning("the plan's next workout %s is not in the library", workout_id)

    def save_plan(self, state: dict | None) -> None:
        """Keep the plan in memory and on disk, and line up its next session."""
        self.plan = state
        if state is None:
            self.plans.clear()
        else:
            self.plans.save(state)
        self.select_plan_workout()

    def check_can_start(self) -> None:
        """Before anything about the next ride is set: a refused start never touches the ride that is running."""
        if self.active:
            raise ValueError("a ride is already running")
        if self.finishing:  # the last ride's end still changes the ride's state until its results are saved (seconds)
            raise ValueError("The last ride is still being saved. Try again in a moment.")

    def start_ride(self, mode: str | None = None, smoothing: str | None = None, power_source: str | None = None,
                   ease: bool = False, wait_for_pedal: bool = False, difficulty: float | None = None) -> str:
        """Start riding the selected workout; returns the ride's id. ValueError (nothing has changed then) when it can't."""
        self.check_can_start()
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
        if self.review_id is not None:
            self.set_review(None)  # a new ride: the last one's summary is done with
        unfinished = self._close_interrupted()  # not continued: keep it as it is, in the history
        if unfinished is not None:
            self._save_soon(lambda: self.store.finish(unfinished))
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
        self._go(ride_id, now, wait=wait_for_pedal)
        log.info("ride %s started: %s, mode %s%s", ride_id, self.workout.name, self.player.mode, " (simulated)" if sim else "")
        return ride_id

    def _go(self, ride_id: str, now: float, wait: bool) -> None:
        """A ride begins or goes on: its player, road and recorder are ready. `wait`: paused until the rider pedals."""
        for device in self.session.devices.values():  # names and roles of what is already connected
            self.recorder.record("device", device, now - self.ride_start)
        self._interval = {"index": None, "seconds": 0, "on_target": 0}
        self.ride_id = ride_id
        self.active = True
        self.paused = False
        self.awake.hold()
        # the sensor comparison runs with the ride, the main sensors as reference
        self.bench.start(now, ride_id, {"power": self.session.main_power_id, "hr": self.session.main_hr_id})
        self.auto_paused, self._still, self._pedalling = None, 0, 0
        if wait:
            self.pause(auto="waiting")
        self._tick()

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

    def _close_interrupted(self) -> str | None:
        """Give the interrupted ride its end line; its id, or None without one (or when it was deleted since)."""
        info, self.interrupted = self.interrupted, None
        if info is None or not self.store.exists(info["id"]):
            return None
        end_ride_file(self.store.path(info["id"]), info["t"])
        return info["id"]

    def save_interrupted(self) -> str | None:
        """Close the interrupted ride as it is (end line, summary, .fit) and show its summary."""
        ride_id = self._close_interrupted()
        if ride_id is not None:
            self.store.finish(ride_id)
            self.last_ride_id = ride_id
            self.set_review(ride_id)
        return ride_id

    def continue_ride(self) -> str:
        """Pick the interrupted ride up where it stopped: same file, same workout, the clock where it was.

        It starts paused until the rider pedals; the time in between counts as a pause."""
        self.check_can_start()
        info = self.interrupted
        if info is None:
            raise ValueError("no interrupted ride")
        data = load_ride(self.store.path(info["id"]))
        self.workout = _recorded_workout(data.meta["workout"])
        self.workout_id = data.meta.get("workout_id")
        recorded = self.workout  # a new FTP rescales this workout, not the one picked before
        self.workout_factory = lambda ftp: rescale(recorded, ftp)
        self._tell_source()
        if self.review_id is not None:
            self.set_review(None)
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
        self.recorder = Recorder(self.store.path(info["id"]), None)
        self.interrupted = None  # picked up: not offered again
        self._go(info["id"], now, wait=True)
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
        """Go on after a pause, whoever paused."""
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
        """Close the file, work out the results, then what follows from them (FTP test, plan, upload)."""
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
        """Make the .fit, send it to Strava and keep how it went next to the ride."""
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
        """A device found, connected or lost."""
        if self._device_states.get(device.id) == device.state:
            return
        self._device_states[device.id] = device.state
        roles = ",".join(sorted(device.roles)) or "-"
        level = logging.WARNING if device.state == "lost" else logging.INFO
        log.log(level, "device %s: %s (roles %s, battery %s)", device.name, device.state, roles, device.battery)

    def _log_trainer(self, status: TrainerStatus) -> None:
        """Note in the log when the trainer stops taking commands, and when it takes them again."""
        before, self._trainer_ok = self._trainer_ok, status.ok
        if status.ok and before is not False:
            return  # only a problem, or the end of one, is worth a line
        if status.ok:
            log.info("trainer answers again (%s)", status.mode)
        else:
            log.warning("trainer problem (%s): %s", status.mode, status.message)

    def diagnostics(self) -> str:
        """The report behind "Copy diagnostics"."""
        snap = self.session.snapshot()
        devices = [{**asdict(d), "transport": "ANT+" if d.id.startswith("ant") else "BLE"} for d in snap.devices]
        trainer = asdict(snap.trainer) if snap.trainer else None
        return diagnostics.report(
            self.data_dir, sim=type(self.source).__name__.startswith("Sim"), devices=devices, trainer=trainer,
            ride={"active": self.active, "paused": self.paused}, settings=asdict(self.settings),
            strava_connected=self.strava.connected, rides=len(self.store.list(exclude=self.ride_id)))

    def _on_device(self, device: Device) -> None:
        """A device connected (again): give it the rider's roles and, a trainer, the current target."""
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
        """The live sensor comparison, with the devices that could take part."""
        return {**self.bench.snapshot(), "candidates": self.bench_candidates()}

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

    # ---------- devices ----------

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
        """What a device is used for, from now on and at the next launch."""
        self.session.set_roles(device_id, roles)
        self.known.update(device_id, roles=sorted(roles), save=False)
        self._save_soon(self.known.save)

    # ---------- spin-down calibration of the trainer ----------

    def calibration(self) -> dict | None:
        """The calibration that is running, or how the last one went (None: none yet)."""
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
                self.known.add(device)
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

    # ---------- zero offset of a power meter ----------

    async def zero_offset(self, device_id: str) -> dict:
        """Zero a power meter and remember when; KeyError or ValueError when it can't be."""
        offset = await self.source.zero_offset(device_id)
        at = datetime.now(timezone.utc).isoformat()
        device = self.session.devices.get(device_id)
        if device:
            self.known.add(device)
        self.known.update(device_id, zeroed_at=at, zero_offset=offset, save=False)
        await asyncio.to_thread(self.known.save)
        return {"offset": offset, "at": at}

    # ---------- what the screens get ----------

    def _count_nerd(self, pos: Position, power: int | None) -> None:
        """Running numbers for nerd mode: recent averages, on-target share of this phase."""
        self._recent_power.append(power)
        if pos.index != self._interval["index"]:
            self._interval = {"index": pos.index, "seconds": 0, "on_target": 0}
        if pos.target and power is not None:
            self._interval["seconds"] += 1
            self._interval["on_target"] += abs(power - pos.target) <= ON_TARGET_BAND * pos.target

    def nerd(self, workout: dict) -> dict:
        """Nerd mode's extra numbers; `workout` is this moment's workout_payload."""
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
        """Everything the ride screens show, sent to every open page four times a second."""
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
        """The first message to a page: the workout, the ride so far and the settings, then only state() follows."""
        return {
            "type": "hello",
            "workout": workout_dict(self.workout),
            "history": self.history,
            "speed": self.clock.speed,
            "settings": self.settings.to_dict(),
            "state": self.state(),
        }

    # ---------- settings and FTP ----------

    def ftp_entries(self, current: int | None = None) -> list[dict]:
        """The FTP history; the first time, rebuilt from the rides recorded before it existed."""
        if not self.ftp_history.exists():
            rows = self.store.list(exclude=self.ride_id)
            self.ftp_history.save(rebuild(rows, self.settings.ftp if current is None else current))
        return self.ftp_history.load()

    def _log_ftp(self, before: int, ftp: int, source: str, ride_id: str | None) -> None:
        """Add an FTP change to the history (rebuilding it first, if this is the first change ever)."""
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
            self._tell_source()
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

    # ---------- while riding ----------

    def command(self, msg: dict) -> None:
        """What a page asks for over the WebSocket. ValueError, KeyError or TypeError when it makes no sense."""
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
        """Move the workout along, four times per ride second."""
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
        """Ride second `n`: move the road, add a point to the chart and a line to the recording."""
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
        """Send to one page. One that doesn't take it (a sleeping phone) is let go and its connection closed, so it
        connects again when it wakes up instead of showing old numbers."""
        try:
            await asyncio.wait_for(ws.send_text(text), SEND_TIMEOUT)
        except Exception:  # noqa: BLE001  gone, or too slow: never the ride's problem
            self.clients.discard(ws)
            self.compare_clients.discard(ws)
            with contextlib.suppress(Exception):
                await asyncio.wait_for(ws.close(), SEND_TIMEOUT)

    async def _push(self) -> None:
        """Send the state to every open page, and the sensor comparison to those that show it."""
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
        """Everything that runs as long as the app does; cancelling it ends (and saves) a running ride."""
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
