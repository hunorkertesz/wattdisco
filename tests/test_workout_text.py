import pytest
from fastapi.testclient import TestClient

from wattdisco.core.workout_text import WorkoutTextError, from_text, to_text
from wattdisco.core.workouts import BUILTIN


def norm(phases):
    return [{k: p.get(k) for k in ("kind", "seconds", "pct", "pct_end", "cadence")} for p in phases]


def test_typed_workout_becomes_phases():
    phases, notes = from_text("10m warmup, 5x(4m @105%, 3m @55%), 15m @88% 95rpm, 10m cooldown", ftp=250)
    assert [p["kind"] for p in phases[:3]] == ["warmup", "threshold", "recovery"]  # the easy part of a repeat: recovery
    assert len(phases) == 1 + 10 + 1 + 1 and notes == []
    assert phases[0] == {"kind": "warmup", "seconds": 600, "pct": 0.4, "pct_end": 0.7, "cadence": 85}  # a warm-up ramps
    assert phases[11] == {"kind": "sweetspot", "seconds": 900, "pct": 0.88, "pct_end": None, "cadence": 95}
    assert phases[-1]["pct"] > phases[-1]["pct_end"]  # a cool-down ramps down


def test_lengths_watts_ramps_and_limits():
    phases, notes = from_text("1m30s @250W, 4:30 @120-200w tempo\n1h, 5s @400%", ftp=250)
    assert [p["seconds"] for p in phases] == [90, 270, 3600, 10]
    assert phases[0]["pct"] == 1.0 and phases[1]["pct"] == 0.48 and phases[1]["pct_end"] == 0.8 and phases[1]["kind"] == "tempo"
    assert phases[3]["pct"] == 2.5 and len(notes) == 2  # 5 s and 400 % were limited, and said so


@pytest.mark.parametrize("text, words", [
    ("@90% 10m", "start each part with its length"),
    ("10m blah", "isn't a phase type"),
    ("", "type the workout first"),
    ("60x(1m @100%)", "repeat 1 to 50"),
])
def test_plain_words_for_what_cant_be_read(text, words):
    with pytest.raises(WorkoutTextError, match=words):
        from_text(text, ftp=250)


def test_every_built_in_workout_reads_back_the_same_from_its_text():
    for wid, spec in BUILTIN.items():
        if spec.get("climb") or spec.get("open"):
            continue
        assert norm(from_text(to_text(spec["phases"]), ftp=250)[0]) == norm(spec["phases"]), wid
    assert to_text(BUILTIN["sweet-spot-3x4"]["phases"]).count("3x(") == 1  # repeats folded


def test_text_routes(tmp_path):
    from wattdisco.core.clock import Clock
    from wattdisco.core.workouts import default_workout
    from wattdisco.ride import Ride
    from wattdisco.server import create_app
    from wattdisco.sim.simulator import SimSource

    workout = default_workout()
    ride = Ride(SimSource(workout), workout, Clock(speed=40), data_dir=tmp_path, autostart=False)
    with TestClient(create_app(ride)) as client:
        _routes(client)


def _routes(client):
    r = client.post("/api/workouts/from-text", json={"text": "3x(8m @90%, 4m @55%)"})
    assert r.status_code == 200 and len(r.json()["phases"]) == 6
    assert client.post("/api/workouts/from-text", json={"text": "nonsense"}).status_code == 400
    text = client.post("/api/workouts/to-text", json={"phases": r.json()["phases"]}).json()["text"]
    assert text == "3x(8m @90%, 4m @55%)"


def test_hours_and_minutes_together():
    phases, _ = from_text("1h30m @65%, 1 h 5 min @70%, 2h @60%", ftp=250)
    assert [p["seconds"] for p in phases] == [5400, 3900, 7200]
