"""Climbs: ride up a road whose gradient sets the trainer's resistance.

A climb is a list of segments (metres, gradient %). Every ride second the rider's
power moves them along the road (`core/speed.Road`, with the real gradient and
the rider's real weight), and the trainer is told the gradient just ahead, in
its simulation mode (FTMS "indoor bike simulation"). The rider chooses power,
cadence and gears, as on a real road; nothing holds watts like ERG.

Pure logic: time comes in as `now`, distance from the road, so tests never wait.
"""

import json
import math
from bisect import bisect_left, bisect_right
from collections import deque
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from wattdisco.core.speed import BIKE_KG, Road, steady_speed
from wattdisco.core.workout import Position, WorkoutPlayer
from wattdisco.models import TrainerCommand, Workout

STEP_M = 10.0  # profile resolution
BLEND_M = 60.0  # a change of gradient between segments is spread over this distance, like a real road
GRADE_STEP = 0.2  # %; a smaller change is not sent to the trainer
MIN_INTERVAL = 1.0  # s between gradient updates
LOOKAHEAD_S = 1.0  # trainers take a moment to change resistance: send the gradient just ahead
MAX_TRAINER_GRADE = 20.0  # %; steeper than most trainers can simulate at climbing speed
DOWNHILL_SHARE = 0.5  # a trainer can't push the pedals: descents are sent at half their gradient
MIN_TRAINER_GRADE = -5.0
DIFFICULTIES = (0.25, 0.5, 0.75, 1.0)  # share of the uphill gradient the trainer simulates
PACE = 0.75  # share of FTP behind the estimated time on the Ready screen
ESTIMATE_KG = 75.0
VAM_WINDOW_S = 60  # live VAM: metres climbed over the last minute of riding
POWER_WINDOW_S = 30  # live W/kg and the time to the top use the last 30 s of power
MIN_LIVE_S = 10  # seconds of riding before the live numbers show
MIN_PROJECT_W = 30  # below this the rider is coasting: no time to the top


@dataclass(frozen=True)
class Profile:
    """A climb sampled every STEP_M: gradient and height at each point."""

    length: float
    grades: tuple[float, ...]  # % at i * STEP_M
    altitudes: tuple[float, ...]  # m above the start
    ascent: tuple[float, ...]  # metres climbed up to each point (descents don't count)

    @classmethod
    def from_segments(cls, segments: list) -> "Profile":
        """A profile is the same every time for the same road, so each is built once (the workout list asks for
        every climb's on each visit)."""
        return _profile(tuple((float(m), float(g)) for m, g in segments))

    @classmethod
    def _build(cls, parts: tuple) -> "Profile":
        """Work out the road from its (metres, gradient %) parts, with every change of gradient spread over BLEND_M."""
        if not parts or any(m <= 0 for m, _ in parts):
            raise ValueError("a climb needs segments of positive length")
        length = sum(m for m, _ in parts)
        ends, grades_in, start = [], [], 0.0
        for m, g in parts:
            start += m
            ends.append(start)
            grades_in.append(g)
        last = len(ends) - 1

        def raw(d: float) -> float:  # the segment's gradient at d (a binary search: climbs have hundreds)
            return grades_in[min(last, bisect_right(ends, d))]

        def blended(d: float) -> float:  # average over BLEND_M: gentle changes, the same height in the end
            n = 6
            return sum(raw(min(length, max(0.0, d - BLEND_M / 2 + BLEND_M * (k + 0.5) / n))) for k in range(n)) / n

        count = int(math.ceil(length / STEP_M)) + 1
        grades = [blended(min(length, i * STEP_M)) for i in range(count)]
        altitudes, ascent = [0.0], [0.0]
        for i in range(1, count):
            d = min(length, i * STEP_M) - min(length, (i - 1) * STEP_M)
            rise = d * (grades[i - 1] + grades[i]) / 200
            altitudes.append(altitudes[-1] + rise)
            ascent.append(ascent[-1] + max(0.0, rise))
        return cls(length, tuple(grades), tuple(altitudes), tuple(ascent))

    def _at(self, values: tuple[float, ...], d: float) -> float:
        """A value every STEP_M metres, read between two of its points."""
        if d <= 0:
            return values[0]
        if d >= self.length:
            return values[-1]
        i = int(d // STEP_M)
        f = d / STEP_M - i
        return values[i] + (values[min(i + 1, len(values) - 1)] - values[i]) * f

    def grade_at(self, d: float) -> float:
        """Gradient in % at `d` metres; flat after the top."""
        return 0.0 if d >= self.length else self._at(self.grades, d)

    def altitude_at(self, d: float) -> float:
        return self._at(self.altitudes, d)

    def ascent_at(self, d: float) -> float:
        return self._at(self.ascent, d)

    @property
    def total_ascent(self) -> float:
        return self.ascent[-1]

    @property
    def avg_grade(self) -> float:
        return 100 * self.altitudes[-1] / self.length

    def points(self, every: float = 50.0) -> list[list[float]]:
        """[distance, altitude, grade] every `every` m, for the climb chart."""
        n = int(math.ceil(self.length / every))
        return [[round(min(self.length, i * every), 1), round(self.altitude_at(min(self.length, i * every)), 1),
                 round(self._at(self.grades, min(self.length, i * every)), 1)] for i in range(n + 1)]



@lru_cache(maxsize=64)
def _profile(parts: tuple) -> Profile:
    return Profile._build(parts)


def trainer_grade(grade: float, difficulty: float = 1.0) -> float:
    """What the trainer is asked to simulate for a road gradient (uphill scaled, downhill halved and capped)."""
    if grade >= 0:
        g = min(MAX_TRAINER_GRADE, grade * difficulty)
    else:
        g = max(MIN_TRAINER_GRADE, grade * DOWNHILL_SHARE)
    return round(g, 1)


def estimate_seconds(profile: Profile, watts: float, rider_kg: float = ESTIMATE_KG) -> int:
    """Time to the top at steady watts (for the Ready screen; the ride itself uses the real power)."""
    total = 0.0
    for i in range(1, len(profile.grades)):
        d = min(profile.length, i * STEP_M) - min(profile.length, (i - 1) * STEP_M)
        grade = (profile.grades[i - 1] + profile.grades[i]) / 2
        total += d / max(0.5, steady_speed(watts, rider_kg, BIKE_KG, grade))
    return max(60, round(total))


@lru_cache(maxsize=4096)
def _speed(watts: int, rider_kg: float, grade: float) -> float:
    return max(0.5, steady_speed(watts, rider_kg, BIKE_KG, grade))


def seconds_to_top(profile: Profile, distance: float, watts: float, rider_kg: float = ESTIMATE_KG) -> int:
    """Time from `distance` to the top at steady watts, on the real gradients ahead."""
    w = int(round(watts))
    total, d = 0.0, max(0.0, distance)
    while d < profile.length - 1e-6:
        end = min(profile.length, (math.floor(d / STEP_M) + 1) * STEP_M)
        grade = round(profile.grade_at((d + end) / 2), 1)  # 0.1 % steps: the speeds are cached
        total += (end - d) / _speed(w, rider_kg, grade)
        d = end
    return round(total)


def describe(climb: dict) -> str:
    """e.g. '13.9 KM · 8.0 % AVERAGE · 1112 M UP', a famous climb with where it starts and its hairpins first."""
    profile = Profile.from_segments(climb["segments"])
    text = f"{profile.length / 1000:.1f} KM · {profile.avg_grade:.1f} % AVERAGE · {round(profile.total_ascent)} M UP"
    if climb.get("from"):
        text = f"FROM {climb['from'].upper()} · {climb['region'].upper()} · {text}"
    pins = sum(1 for m in (climb.get("road") or {}).get("marks", ()) if m.get("kind") == "hairpin")
    return f"{text} · {pins} HAIRPINS" if pins else text


class ClimbPlayer(WorkoutPlayer):
    """A ride up a climb: position by distance, the trainer told the gradient.

    It keeps the WorkoutPlayer's clock (pause, resume, elapsed time). The ride is
    done at the top; the trainer then goes back to a flat road.
    """

    def __init__(self, workout: Workout, start: float = 0.0, rider_kg: float = ESTIMATE_KG,
                 difficulty: float = 1.0, distance: float = 0.0) -> None:
        if not workout.climb:
            raise ValueError("this workout is not a climb")
        if difficulty not in DIFFICULTIES:
            raise ValueError(f"difficulty must be one of {list(DIFFICULTIES)}")
        self.profile = Profile.from_segments(workout.climb["segments"])
        self.difficulty = difficulty
        self.road = Road(rider_kg, grade_at=self.profile.grade_at)
        self.road.distance = max(0.0, distance)
        self.rider_kg = rider_kg
        self._climbed = deque(maxlen=VAM_WINDOW_S + 1)  # metres climbed at each riding second
        self._power = deque(maxlen=POWER_WINDOW_S)
        self._top_in: tuple[tuple[int, int], int] | None = None  # (watts, 10 m step) -> seconds, cached
        self._ridden = 0  # riding seconds so far (the clock the ghost rides on)
        self.ghost: dict | None = None  # your best earlier attempt: set_ghost()
        super().__init__(workout, mode="climb", start=start)

    def set_mode(self, mode: str) -> None:
        if mode != "climb":
            raise ValueError("a climb is ridden in climb mode")
        self.mode = mode

    @property
    def distance(self) -> float:
        return min(self.road.distance, self.profile.length)

    @property
    def done(self) -> bool:
        return self.road.distance >= self.profile.length

    def position(self, now: float) -> Position:
        """Where the ride is, in the same form as a workout's position, so the rest of the app needs no special case."""
        elapsed = self.elapsed(now)
        if self.done:
            return Position(elapsed, self.workout.seconds, True, None, None, None, None, 0.0, None, None, self.paused)
        left = self.profile.length - self.road.distance
        speed = self.road.speed
        return Position(
            elapsed=elapsed,
            total=self.workout.seconds,
            done=False,
            index=0,
            kind="climb",
            target=None,  # no target: the rider rides by feel, the road sets the resistance
            cadence=None,
            seconds_left=left / speed if speed > 0.5 else 3600.0,
            next=None,
            interval=None,
            paused=self.paused,
        )

    def adjust_phase(self, now: float, steps: int) -> int:
        return 0  # a climb has no target to adjust

    def adjust_workout(self, now: float, steps: int) -> int:
        return 100

    def skip_phase(self, now: float) -> None:
        return None  # nothing to skip on a road

    @property
    def erg_state(self) -> str:
        return "off"

    def command(self, now: float, cadence: float | None = None, power: float | None = None) -> TrainerCommand | None:
        """The gradient to send now, or None if the trainer is already right (flat while paused or at the top)."""
        if self.paused or self.done:
            want = TrainerCommand("free")
        else:
            ahead = self.road.distance + self.road.speed * LOOKAHEAD_S
            grade = trainer_grade(self.profile.grade_at(ahead), self.difficulty)
            sent = self._sent
            if sent is not None and sent.mode == "sim" and (
                    abs(grade - (sent.grade or 0.0)) < GRADE_STEP or now - self._sent_at < MIN_INTERVAL):
                return None
            want = TrainerCommand("sim", grade=grade)
        if want == self._sent:
            return None
        return self._send(want, now)

    def set_ghost(self, ride_id: str, started: str, seconds: int, distances: list[float]) -> None:
        """Your best earlier attempt, as its distance after each riding second, to ride against."""
        clean, last = [], 0.0
        for d in distances:
            last = max(last, float(d or 0.0))  # never backwards, whatever the file says
            clean.append(last)
        if clean:
            self.ghost = {"ride_id": ride_id, "started": started, "seconds": seconds, "distances": clean}

    def ghost_state(self) -> dict | None:
        """Where the ghost is now, and how many seconds you are behind (+) or ahead (−) of it here."""
        g = self.ghost
        if g is None:
            return None
        dist = g["distances"]
        n = self._ridden
        here = dist[min(n, len(dist)) - 1] if n else 0.0
        mine = self.distance
        i = bisect_left(dist, mine)  # the ghost's second when it was where you are now
        if mine <= 0 or i >= len(dist):
            reached = None if mine > 0 else 0.0
        else:
            prev = dist[i - 1] if i else 0.0
            span = dist[i] - prev
            reached = i + ((mine - prev) / span if span > 0 else 0.0)  # seconds 1.. at index 0..: index i is second i+1
        gap = None if reached is None else round(n - reached)
        return {"distance": round(min(here, self.profile.length), 1), "gap": gap, "started": g["started"],
                "seconds": g["seconds"], "top": n >= len(dist)}

    def note(self, power: float | None) -> None:
        """One riding second (after the road moved): feeds the live VAM, W/kg and time to the top."""
        self._ridden += 1
        self._climbed.append(self.profile.ascent_at(self.distance))
        self._power.append(max(0.0, power or 0.0))

    def live(self) -> dict:
        """VAM over the last minute, W/kg and time to the top at the last 30 s of power (None until known)."""
        out = {"vam": None, "w_kg": None, "power": None, "top_in": None}
        if len(self._power) < MIN_LIVE_S or self.done:
            return out
        watts = sum(self._power) / len(self._power)
        out["power"] = round(watts)
        out["w_kg"] = round(watts / self.rider_kg, 2)
        span = len(self._climbed) - 1
        out["vam"] = round((self._climbed[-1] - self._climbed[0]) / span * 3600) if span else None
        if watts >= MIN_PROJECT_W:
            key = (int(round(watts / 5) * 5), int(self.distance // STEP_M))
            if self._top_in is None or self._top_in[0] != key:
                self._top_in = (key, seconds_to_top(self.profile, self.distance, key[0], self.rider_kg))
            out["top_in"] = self._top_in[1]
        return out

    def climb_state(self) -> dict:
        """The numbers only a climb has: distance, gradient, height left, VAM, time to the top."""
        d = self.distance
        sent = self._sent
        return {
            "distance": round(d, 1),
            "length": round(self.profile.length, 1),
            "left": round(self.profile.length - d, 1),
            "grade": round(self.profile.grade_at(d), 1),
            "trainer_grade": sent.grade if sent is not None and sent.mode == "sim" else 0.0,
            "difficulty": self.difficulty,
            "speed": round(self.road.speed, 2),  # m/s
            "altitude": round(self.profile.altitude_at(d), 1),
            "climbed": round(self.profile.ascent_at(d), 1),
            "ascent": round(self.profile.total_ascent, 1),
            "top": self.done,
            **self.live(),
            "ghost": self.ghost_state(),
        }


# ---------- built-in climbs: famous roads from open data (tools/make_climbs.py) ----------
# Each file holds the road's 100 m segments, its bends every 10 m and the hairpins and places along it, by
# distance only (no coordinates), with the credits for OpenStreetMap (ODbL) and Copernicus DEM. Shortest first.
CLIMBS_DIR = Path(__file__).parent / "climbs"


def _load_builtin() -> dict[str, dict]:
    """The climbs that come with the app (core/climbs/*.json), shortest first."""
    climbs = []
    for path in sorted(CLIMBS_DIR.glob("climb-*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        length = sum(m for m, _ in data["segments"])
        climbs.append((length, data["id"], data))
    return {cid: data for _, cid, data in sorted(climbs)}


BUILTIN_CLIMBS = _load_builtin()
