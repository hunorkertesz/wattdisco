import asyncio
import json
import time

import pytest
from fastapi.testclient import TestClient
from fitread import read_fit

from wattdisco.ble import ftms
from wattdisco.core.climb import (
    BUILTIN_CLIMBS,
    GRADE_STEP,
    ClimbPlayer,
    Profile,
    estimate_seconds,
    seconds_to_top,
    trainer_grade,
)
from wattdisco.core.clock import Clock
from wattdisco.core.recorder import load_ride
from wattdisco.core.speed import DRIVETRAIN, Road, resistance, steady_speed
from wattdisco.core.summary import build_summary
from wattdisco.core.workouts import BUILTIN, climb_spec, default_workout, to_workout
from wattdisco.export.fit import build_fit
from wattdisco.models import TrainerCommand
from wattdisco.ride import Ride
from wattdisco.server import create_app
from wattdisco.sim.simulator import SimSource


def climb_workout(climb_id="climb-alpe-dhuez", ftp=240):
    return to_workout(BUILTIN[climb_id], ftp)


ROLLING = climb_spec("Rolling hills", [[500, g] for g in [3, 5, 2, -3, -4, 1, 4, 6, 4, -2, -5, 0, 3, 5, 6, 2]])


def test_profile_heights_and_gentle_changes():
    p = Profile.from_segments([[1000, 5], [1000, 10]])
    assert p.length == 2000
    assert p.total_ascent == pytest.approx(150, abs=1)  # 50 m + 100 m: blending moves height, never adds it
    assert p.grade_at(200) == pytest.approx(5) and p.grade_at(1800) == pytest.approx(10)
    steps = [abs(b - a) for a, b in zip(p.grades, p.grades[1:])]
    assert max(steps) < 1.5  # 5 % to 10 % spread over 60 m, not one jump
    assert p.grade_at(2500) == 0  # flat after the top
    down = Profile.from_segments([[500, 4], [500, -6]])
    assert down.ascent[-1] == pytest.approx(20, abs=1.5)  # a descent never counts as climbing
    with pytest.raises(ValueError):
        Profile.from_segments([])


# The famous climbs (tools/make_climbs.py, from OpenStreetMap and Copernicus DEM) match their published numbers.
FAMOUS = {  # id: (km, average %, hairpins at least)
    "climb-sa-calobra": (9.4, 7.0, 4),
    "climb-alpe-dhuez": (13.8, 8.1, 21),
    "climb-col-du-galibier": (18.1, 6.9, 0),
    "climb-mont-ventoux": (21.5, 7.5, 0),
}


def test_builtin_climbs_are_the_famous_roads():
    assert list(BUILTIN_CLIMBS) == list(FAMOUS)  # shortest first
    for cid, (km, avg, pins) in FAMOUS.items():
        data = BUILTIN_CLIMBS[cid]
        p = Profile.from_segments(data["segments"])
        assert p.length / 1000 == pytest.approx(km, abs=0.6), cid
        assert p.avg_grade == pytest.approx(avg, abs=0.6), cid
        road = data["road"]
        assert len(road["bends"]) == int(p.length // 10) + 1  # the turn every 10 m
        hairpins = [m for m in road["marks"] if m["kind"] == "hairpin"]
        assert len(hairpins) >= pins and all(0 <= m["at"] <= p.length for m in road["marks"])
        assert any("OpenStreetMap" in c for c in data["credits"]) and any("Copernicus" in c for c in data["credits"])
        text = json.dumps(data)
        assert "lat" not in text and "lon" not in text  # distances only, never where the road is
        spec = BUILTIN[cid]
        assert spec["climb"]["road"] is road and spec["climb"]["from"] and spec["name"] == data["name"]
    assert len([m for m in BUILTIN_CLIMBS["climb-alpe-dhuez"]["road"]["marks"] if m["kind"] == "hairpin"]) == 21


def test_your_own_climbs_keep_no_road_shape():
    from wattdisco.core.workouts import validate

    spec = validate({"name": "Mine", "climb": {"segments": [[500, 6]], "road": {"bends": [90] * 51, "marks": []}}})
    assert set(spec["climb"]) == {"segments"}


def test_trainer_grade_follows_difficulty_and_limits():
    assert trainer_grade(8) == 8.0
    assert trainer_grade(8, 0.5) == 4.0
    assert trainer_grade(30) == 20.0  # most trainers can't simulate more at climbing speed
    assert trainer_grade(-6) == -3.0  # a trainer can't push: descents at half
    assert trainer_grade(-20) == -5.0


def test_slope_physics_matches_hand_numbers():
    v = steady_speed(250, 75, grade=7)
    assert 3.6 < v < 3.9  # about 13.5 km/h
    assert resistance(v, 83, 7) * v == pytest.approx(250 * DRIVETRAIN, rel=0.01)
    assert steady_speed(250, 75) == steady_speed(250, 75, grade=0)  # flat rides are unchanged
    descent = Road(75, grade_at=lambda _d: -6)
    for _ in range(60):
        descent.step(0)  # coasting downhill speeds up
    assert descent.speed > 10
    climb = Road(75, grade_at=lambda _d: 12)
    for _ in range(30):
        climb.step(0)  # no power on a steep road: it stops, it never rolls back
    assert climb.speed == 0


def test_estimate_is_slower_on_steeper_roads():
    flatish = Profile.from_segments([[2000, 2]])
    steep = Profile.from_segments([[2000, 10]])
    assert estimate_seconds(steep, 200) > 2 * estimate_seconds(flatish, 200)
    assert to_workout(BUILTIN["climb-alpe-dhuez"], 300).seconds < to_workout(BUILTIN["climb-alpe-dhuez"], 200).seconds


def test_climb_player_sends_the_gradient_ahead_and_only_real_changes():
    player = ClimbPlayer(climb_workout(), start=0.0)
    first = player.command(0.0)
    assert first.mode == "sim" and first.grade == pytest.approx(player.profile.grade_at(0), abs=0.1)
    assert player.command(0.5) is None  # nothing changed
    pos = player.position(0.5)
    assert pos.target is None and not pos.done and pos.kind == "climb"

    player.road.distance = 2950  # just before the segment border (7 % -> 6.5 %... and on)
    sent = player.last_command
    nxt = None
    for now in (1.0, 1.5, 2.0, 2.5):
        player.road.distance += 30
        nxt = player.command(now) or nxt
    assert nxt is None or abs(nxt.grade - sent.grade) >= GRADE_STEP

    player.pause(3.0)
    assert player.command(3.0) == TrainerCommand("free")  # paused: a flat road
    player.resume(4.0)
    assert player.command(4.0).mode == "sim"
    player.road.distance = player.profile.length + 1
    assert player.position(5.0).done
    assert player.command(5.0) == TrainerCommand("free")  # at the top: flat again
    assert player.climb_state()["top"] is True


def test_climb_player_difficulty_and_rules():
    w = climb_workout("climb-sa-calobra")
    half = ClimbPlayer(w, difficulty=0.5)
    steep = next(d for d in range(500, 9000, 10) if half.profile.grade_at(d) > 4)  # somewhere uphill
    half.road.distance = steep
    full = ClimbPlayer(w, difficulty=1.0)
    full.road.distance = steep
    assert half.command(0.0).grade == pytest.approx(full.command(0.0).grade / 2, abs=0.1)
    with pytest.raises(ValueError):
        ClimbPlayer(w, difficulty=0.3)
    with pytest.raises(ValueError):
        ClimbPlayer(default_workout())  # not a climb
    with pytest.raises(ValueError):
        half.set_mode("erg")  # a climb has no ERG
    assert half.adjust_phase(0.0, 1) == 0 and half.erg_state == "off"


class FeatureTrainer:
    """A connected FTMS trainer that tells whether it can simulate a road."""

    def __init__(self, simulation: bool):
        targets = (1 << 3) | ((1 << ftms.TARGET_SIMULATION_BIT) if simulation else 0)  # power + maybe simulation
        self.features = (0).to_bytes(4, "little") + targets.to_bytes(4, "little")
        self.written: list[bytes] = []
        self.callback = None

    async def read_gatt_char(self, uuid):
        if uuid == ftms.FITNESS_MACHINE_FEATURE:
            return self.features
        return bytes.fromhex("0000" "e803" "0100")

    async def start_notify(self, _uuid, callback):
        self.callback = callback

    async def write_gatt_char(self, _uuid, data, response=True):
        self.written.append(bytes(data))
        asyncio.get_running_loop().call_soon(self.callback, None, bytearray([0x80, data[0], 0x01]))


def test_live_vam_wkg_and_time_to_the_top():
    workout = to_workout(climb_spec("Steady", [[6000, 7]]), 240)  # 6 km at 7 %
    player = ClimbPlayer(workout, rider_kg=75.0)
    assert player.climb_state()["vam"] is None and player.climb_state()["top_in"] is None  # nothing ridden yet
    for _ in range(120):
        player.road.step(250)
        player.note(250)
    live = player.climb_state()
    speed = steady_speed(250, 75.0, grade=7.0)
    assert live["w_kg"] == pytest.approx(250 / 75, abs=0.01) and live["power"] == 250
    assert live["vam"] == pytest.approx(speed * 0.07 * 3600, rel=0.06)  # metres up per hour over the last minute
    left = player.profile.length - player.distance
    assert live["top_in"] == pytest.approx(left / speed, rel=0.03)
    assert seconds_to_top(player.profile, 0, 250) > seconds_to_top(player.profile, 0, 300)  # more watts, sooner
    assert seconds_to_top(player.profile, player.profile.length, 250) == 0
    for _ in range(30):
        player.road.step(0)
        player.note(0)
    assert player.climb_state()["top_in"] is None  # coasting: no time to the top


def test_ftms_sends_the_gradient_or_says_it_cannot():
    async def run(simulation):
        trainer, results = FeatureTrainer(simulation), []
        controller = ftms.FtmsController(trainer, lambda ok, cmd, msg: results.append((ok, msg)))
        await controller.setup()
        ok = await controller.apply(TrainerCommand("sim", grade=7.5))
        return ok, trainer.written, results

    ok, written, _ = asyncio.run(run(True))
    assert ok and written[-1] == ftms.set_simulation(grade_pct=7.5)
    assert written[-1][3:5] == (750).to_bytes(2, "little", signed=True)
    ok, written, results = asyncio.run(run(False))
    assert not ok and results[-1] == (False, ftms.NO_SIMULATION)
    assert all(w[0] != ftms.OP_SET_SIMULATION for w in written)  # nothing sent to a trainer that can't
    assert ftms.supports_simulation(FeatureTrainer(True).features)


def test_climb_ride_end_to_end_with_the_simulator(tmp_path):
    workout = default_workout()
    source = SimSource(workout)
    ride = Ride(source, workout, Clock(speed=40), data_dir=tmp_path, autostart=False)
    with TestClient(create_app(ride)) as c:
        time.sleep(0.3)
        r = c.post("/api/ride/start", json={"workout_id": "climb-sa-calobra", "mode": "climb", "difficulty": 0.5})
        assert r.status_code == 200
        assert c.get("/workout.html").status_code == 200  # the same ride screen as a workout
        time.sleep(2.0)
        state = c.get("/api/state").json()
        assert state["climb"]["distance"] > 50 and state["workout"]["target"] is None
        assert state["climb"]["vam"] > 0 and state["climb"]["w_kg"] > 0 and state["climb"]["top_in"] > 0  # live numbers
        sims = [cmd for cmd in source.trainer_log if cmd.mode == "sim"]
        steepest = max(Profile.from_segments(BUILTIN_CLIMBS["climb-sa-calobra"]["segments"]).grades)
        assert sims and max(cmd.grade for cmd in sims) <= steepest / 2 + 0.1  # at half difficulty
        ride_id = c.post("/api/ride/stop").json()["id"]
        assert source.trainer_log[-1] == TrainerCommand("free")  # the end: a flat road to spin down on
        summary = c.get(f"/api/rides/{ride_id}/summary").json()
        row = next(r for r in c.get("/api/rides?include_sim=true").json() if r["id"] == ride_id)
        assert row["climb"] is True  # tagged CLIMB in the history
        assert c.post("/api/ride/start", json={"workout_id": "sweet-spot-3x4", "mode": "climb"}).status_code == 409

    climb = summary["climb"]
    length = Profile.from_segments(BUILTIN_CLIMBS["climb-sa-calobra"]["segments"]).length
    assert climb["length"] == pytest.approx(length, abs=0.1) and climb["climbed"] > 0 and climb["difficulty"] == 0.5 and not climb["top"]
    assert summary["series"]["altitude"][-1] > 0
    data = load_ride(ride.store.path(ride_id, ".jsonl"))
    assert data.meta["climb_difficulty"] == 0.5 and data.meta["workout"]["climb"]
    ticks = data.ticks
    assert all(t["distance"] >= 0 for t in ticks) and ticks[-1]["distance"] >= ticks[0]["distance"]
    records = read_fit(build_fit(data, build_summary(data)))["record"]
    assert records[-1].altitude == pytest.approx(ticks[-1]["altitude"], abs=0.5)
    assert records[-1].distance == pytest.approx(ticks[-1]["distance"], abs=1)


def record_climb(rides_dir, started, watts, seconds, climb_id="climb-sa-calobra", weight=75.0, spec=None):
    """A real (not simulated) ride up a climb at steady watts, as the app records it."""
    from dataclasses import asdict

    from wattdisco.core.recorder import Recorder, new_ride_id, ride_path

    workout = to_workout(spec, 240) if spec else climb_workout(climb_id)
    player = ClimbPlayer(workout, rider_kg=weight)
    ride_id = new_ride_id(started)
    rec = Recorder(ride_path(rides_dir, ride_id), {
        "id": ride_id, "started": started.isoformat(), "workout": {**asdict(workout), "seconds": workout.seconds},
        "workout_id": climb_id, "ftp": 240, "weight_kg": weight, "speed": 1.0, "sim": False, "climb_difficulty": 1.0,
    })
    for t in range(1, seconds + 1):
        player.road.step(watts)
        c = player.climb_state()
        rec.write({"type": "tick", "t": t, "elapsed": t, "index": 0, "kind": "climb", "target": None, "mode": "climb",
                   "power": watts, "hr": 140, "cadence": 80, "distance": c["distance"], "altitude": c["altitude"],
                   "grade": c["grade"], "trainer_grade": c["grade"], "speed": c["speed"]})
    rec.write({"type": "end", "t": seconds})
    rec.close()
    return ride_id


def test_climb_summary_time_vam_and_best_times(tmp_path):
    from datetime import datetime, timedelta, timezone

    rides = tmp_path / "rides"
    day = datetime(2026, 11, 20, 18, 0, tzinfo=timezone.utc)
    slow = record_climb(rides, day, 220, 3600)  # reaches the top
    fast = record_climb(rides, day + timedelta(days=1), 300, 3000)
    short = record_climb(rides, day + timedelta(days=2), 300, 120)  # stopped early: no time
    other = record_climb(rides, day + timedelta(days=3), 300, 4500, climb_id="climb-alpe-dhuez")
    length = Profile.from_segments(BUILTIN_CLIMBS["climb-sa-calobra"]["segments"]).length

    summary = build_summary(load_ride(rides / f"{fast}.jsonl"))
    c = summary["climb"]
    assert c["top"] and c["distance"] == pytest.approx(length, abs=1)
    assert c["avg_power"] == 300 and c["w_per_kg"] == 4.0
    assert c["vam"] == round(c["climbed"] / c["seconds"] * 3600)
    assert c["avg_speed"] == pytest.approx(length / c["seconds"], abs=0.02)
    assert not build_summary(load_ride(rides / f"{short}.jsonl"))["climb"]["top"]

    workout = default_workout()
    ride = Ride(SimSource(workout), workout, Clock(speed=40), data_dir=tmp_path, autostart=False)
    with TestClient(create_app(ride)) as client:
        times = client.get("/api/climbs/climb-sa-calobra/times").json()
        assert [t["id"] for t in times] == [fast, slow]  # fastest first; no time without the top, other climbs apart
        assert times[0]["seconds"] < times[1]["seconds"] and times[0]["w_per_kg"] == 4.0
        assert [t["id"] for t in client.get("/api/climbs/climb-alpe-dhuez/times").json()] == [other]
        row = next(r for r in client.get("/api/rides").json() if r["id"] == fast)
        assert row["climb_time"]["top"] and row["climb_time"]["seconds"] == c["seconds"]


def test_ghost_gap_ahead_and_behind():
    player = ClimbPlayer(climb_workout("climb-sa-calobra"), rider_kg=75.0)
    assert player.climb_state()["ghost"] is None
    player.set_ghost("best", "2026-11-20T18:00:00+00:00", 400, [5.0 * (i + 1) for i in range(400)])  # 5 m every second
    for _ in range(60):  # you: 4 m/s, slower than the ghost
        player.road.distance += 4.0
        player.note(250)
    g = player.climb_state()["ghost"]
    assert g["distance"] == 300.0  # the ghost after 60 s
    assert g["gap"] == 12  # it was where you are (240 m) at 48 s: 12 s behind
    for _ in range(60):  # you: 7 m/s now
        player.road.distance += 7.0
        player.note(300)
    g = player.climb_state()["ghost"]
    assert g["distance"] == 600.0 and g["gap"] == -12  # 660 m: the ghost got there at 132 s, you at 120 s
    player.set_ghost("bad", "x", 10, [3.0, 2.0, None, 9.0])  # a broken file never runs backwards
    assert player.ghost["distances"] == [3.0, 3.0, 3.0, 9.0]


def test_ghost_rides_along_from_your_best_attempt(tmp_path):
    from datetime import datetime, timedelta, timezone

    rides = tmp_path / "rides"
    day = datetime(2026, 11, 20, 18, 0, tzinfo=timezone.utc)
    record_climb(rides, day, 220, 3600)
    fast = record_climb(rides, day + timedelta(days=1), 300, 3000)
    workout = default_workout()
    ride = Ride(SimSource(workout), workout, Clock(speed=40), data_dir=tmp_path, autostart=False)
    with TestClient(create_app(ride)) as c:
        time.sleep(0.3)
        c.post("/api/devices/sim-trainer/connect")
        assert c.post("/api/ride/start", json={"workout_id": "climb-sa-calobra", "mode": "climb"}).status_code == 200
        for _ in range(100):  # it is loaded in the background: up to 10 s on a slow computer
            time.sleep(0.1)
            ghost = c.get("/api/state").json()["climb"]["ghost"]
            if ghost and ghost["distance"] > 0:
                break
        assert ghost is not None and ghost["seconds"] == next(
            t["seconds"] for t in c.get("/api/climbs/climb-sa-calobra/times").json() if t["id"] == fast)
        assert ghost["distance"] > 0 and ghost["gap"] is not None
        c.post("/api/ride/stop")
        c.post("/api/ride/start", json={"workout_id": "climb-alpe-dhuez", "mode": "climb"})
        time.sleep(0.5)
        assert c.get("/api/state").json()["climb"]["ghost"] is None  # never ridden: no ghost
        c.post("/api/ride/stop")


def test_climb_summary_power_by_gradient(tmp_path):
    from datetime import datetime, timezone

    rides = tmp_path / "rides"
    ride_id = record_climb(rides, datetime(2026, 11, 20, 18, 0, tzinfo=timezone.utc), 250, 1500, spec=ROLLING)
    summary = build_summary(load_ride(rides / f"{ride_id}.jsonl"))
    bands = summary["climb"]["by_grade"]
    labels = [b["label"] for b in bands]
    assert "Downhill" in labels and labels == sorted(labels, key=["Downhill", "0–3 %", "3–6 %", "6–9 %", "9–12 %", "12 % +"].index)
    assert sum(b["seconds"] for b in bands) == summary["climb"]["seconds"]  # every second of the way up, once
    assert all(b["avg_power"] == 250 and b["w_per_kg"] == round(250 / 75, 2) for b in bands)  # steady watts
    down = next(b for b in bands if b["label"] == "Downhill")
    steepest = bands[-1]
    assert down["avg_speed"] > steepest["avg_speed"]  # same watts: faster downhill
    assert sum(b["distance"] for b in bands) == pytest.approx(summary["climb"]["distance"], rel=0.02)


def test_best_times_per_climb_on_progress(tmp_path):
    from datetime import datetime, timedelta, timezone

    from wattdisco.core import progress
    from wattdisco.core.rides import RideStore

    rides = tmp_path / "rides"
    day = datetime(2026, 11, 20, 18, 0, tzinfo=timezone.utc)
    record_climb(rides, day, 220, 3600)  # Sa Calobra, to the top
    fast = record_climb(rides, day + timedelta(days=1), 300, 3000)  # faster
    record_climb(rides, day + timedelta(days=2), 150, 200)  # stopped early: an attempt, no time
    record_climb(rides, day + timedelta(days=3), 250, 3000, climb_id="climb-alpe-dhuez")
    climbs = progress.best_climbs(RideStore(rides).list())
    assert [c["workout_id"] for c in climbs] == ["climb-alpe-dhuez", "climb-sa-calobra"]  # most recent first
    steep = climbs[1]
    assert steep["attempts"] == 3 and steep["tops"] == 2 and steep["best"]["id"] == fast
    assert steep["best"]["seconds"] < 3000 and steep["best"]["w_per_kg"] == 4.0
