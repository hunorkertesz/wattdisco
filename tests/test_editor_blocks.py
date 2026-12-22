"""The editor's blocks (web/workout-blocks.js), run in Node, or on a Mac without it in the system's own JavaScript."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import wattdisco
from wattdisco.core.workouts import BUILTIN, describe

SOURCE = Path(wattdisco.__file__).parent / "web" / "workout-blocks.js"
RUN = ["node", "-"] if shutil.which("node") else ["osascript", "-l", "JavaScript", "-"] if shutil.which("osascript") else None
pytestmark = pytest.mark.skipif(RUN is None, reason="no JavaScript on this computer")
WORKOUTS = {k: s for k, s in BUILTIN.items() if not s.get("climb") and not s.get("open")}


def js(expression: str, data=None):
    code = re.sub(r"^export ", "", SOURCE.read_text(encoding="utf-8"), flags=re.M)
    show = "console.log(out)" if RUN[0] == "node" else "out"
    code = f"(() => {{ {code}\nconst data = {json.dumps(data)};\nconst out = JSON.stringify({expression});\nreturn out; }})()"
    code = f"const out = {code};\n{show};" if RUN[0] == "node" else code
    done = subprocess.run(RUN, input=code, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def phase(kind, seconds, pct, pct_end=None, cadence=None):
    return {"kind": kind, "seconds": seconds, "pct": pct, "pct_end": pct_end, "cadence": cadence}


def test_blocks_give_back_every_built_in_workout_as_it_was():
    phases = {k: s["phases"] for k, s in WORKOUTS.items()}
    assert js("Object.fromEntries(Object.entries(data).map(([k, p]) => [k, flatten(toBlocks(p))]))", phases) == phases


def test_repeats_become_one_block():
    hard, easy = phase("vo2", 240, 1.1), phase("recovery", 180, 0.5)
    ends = phase("warmup", 600, 0.4, 0.7), phase("cooldown", 600, 0.6, 0.4)
    full, last_easy_missing, differs = js("data.map(toBlocks)", [
        [ends[0], *[hard, easy] * 5, ends[1]], [ends[0], *[hard, easy] * 4, hard, ends[1]],
        [hard, easy, {**hard, "cadence": 60}, easy]])
    assert [(len(b["parts"]), b["reps"], b["open"]) for b in full] == [(1, 1, False), (2, 5, False), (1, 1, False)]
    assert [(len(b["parts"]), b["reps"], b["open"]) for b in last_easy_missing] == [(1, 1, False), (2, 5, True), (1, 1, False)]
    assert len(differs) == 4  # another cadence is another interval


def test_a_set_splits_into_its_phases():
    unit = [phase("vo2", 240, 1.1), phase("recovery", 180, 0.5)]
    assert js("split(data).map((b) => b.parts[0])", {"parts": unit, "reps": 3, "open": True}) == [*unit, *unit, unit[0]]


def test_load_is_the_same_as_the_apps():
    for ftp in (240, 187):
        loads = js(f"data.map((p) => trainingLoad(p, {ftp}))", [s["phases"] for s in WORKOUTS.values()])
        assert loads == pytest.approx([describe(s, ftp)["load"] for s in WORKOUTS.values()], rel=1e-3)


def test_no_built_in_workout_is_called_impossible():
    out = js("Object.entries(data).map(([k, s]) => [k, assess(toBlocks(s.phases), 240, { test: s.test }).warnings])", WORKOUTS)
    assert [k for k, warnings in out if warnings] == []


def test_warnings():
    def warnings(*phases):
        return [w["text"] for w in js("assess(toBlocks(data), 240).warnings", list(phases))]
    warm = phase("warmup", 600, 0.4, 0.7)
    assert "longer than most riders can hold" in warnings(warm, phase("sweetspot", 5400, 1.04))[0]
    assert "recoveries are too short" in warnings(warm, *[phase("vo2", 180, 1.2), phase("recovery", 30, 0.5)] * 6)[0]
    assert "Too much hard riding" in warnings(warm, *[phase("threshold", 2700, 1.02), phase("recovery", 240, 0.5)] * 4)[0]
    assert warnings(phase("threshold", 480, 1.0)) == ["No warm-up before the hard part"]
    assert warnings(phase("endurance", 3600, 0.65)) == []


def test_every_guided_workout_is_as_long_as_asked_and_rideable():
    out = js("GOALS.flatMap((g) => MINUTES.map((m) => { const w = plan(g.id, m); const p = flatten(w.blocks);"
             " return [g.id, m, p, assess(w.blocks, 240), toBlocks(p).length === w.blocks.length]; }))")
    assert len(out) == 25
    for goal, minutes, phases, result, folds in out:
        assert sum(p["seconds"] for p in phases) == minutes * 60, (goal, minutes)
        assert all(10 <= p["seconds"] for p in phases) and phases[0]["seconds"] >= 300 and phases[-1]["seconds"] >= 240, (goal, minutes)
        assert result["warnings"] == [] and folds, (goal, minutes)
        assert (result["level"]["id"] == "easy") == (goal == "endurance"), (goal, minutes, result["level"])


def test_minus_and_plus_step_to_round_values():
    assert js("[[55,1],[60,1],[60,-1],[90,-1],[95,1],[10,-1],[1200,1],[1200,-1],[14400,1]].map(([s, d]) => stepSeconds(s, d))") == [
        60, 90, 55, 60, 120, 10, 1260, 1170, 14400]
    assert js("[[252,1],[252,-1],[250,1],[250,-1],[600,1],[48,-1]].map(([w, d]) => stepWatts(w, d, 240))") == [255, 250, 255, 245, 600, 48]


def test_times_powers_and_cadences_as_riders_type_them():
    times = {"4:15": 255, "1:30:00": 5400, "4 min": 240, "4min": 240, "4m15s": 255, "4m 15": 255, "90s": 90, "90 sec": 90, "1h": 3600,
             "1h30": 5400, "1 h 30 min": 5400, "4.5": 270, "4,5": 270, "4.5 min": 270, "90": 5400, "45'": 2700, "30\"": 30,
             "": None, "abc": None, "4:75": None, "4 minus": None, "-4": None}
    assert js("data.map(parseDuration)", list(times)) == list(times.values())
    powers = {"250": 1.0417, "250w": 1.0417, "250 W": 1.0417, "105%": 1.05, "105 % FTP": 1.05, "": None, "hard": None}
    assert js("data.map((x) => parsePower(x, 240))", list(powers)) == list(powers.values())
    assert js('["105", "250w", "102.5"].map((x) => parsePower(x, 240, "pct"))') == [1.05, 1.0417, 1.025]
    assert js('["90", "90 rpm", "", "85-95"].map(parseCadence)') == [90, 90, None, None]


def test_the_type_follows_the_power():
    from wattdisco.core.workout_import import _zone_kind
    levels = [0.5, 0.551, 0.7, 0.8, 0.9, 1.0, 1.05, 1.06, 1.2, 1.5, 1.51, 2.0]
    assert js("data.map((p) => zoneKind(p))", levels) == [_zone_kind(p) for p in levels]
    def after(kind, pct, u=0):
        parts = [phase("vo2", 60, 1.2), phase("recovery", 60, 0.5)]
        parts[u] = phase(kind, 60, pct)
        return js(f"kindAfter(data, {u})", {"parts": parts, "reps": 3, "open": False})
    assert after("sweetspot", 1.2) == "vo2"
    assert after("warmup", 0.9) == "warmup"
    assert (after("recovery", 0.7, 1), after("recovery", 0.9, 1)) == ("recovery", "sweetspot")
    assert (after("tempo", 0.5), after("tempo", 0.5, 1)) == ("endurance", "recovery")


def test_names_follow_the_workout():
    assert js("GOALS.flatMap((g) => MINUTES.map((m) => plan(g.id, m))).filter((w) => { const a = autoName(w.blocks);"
              " return a.name !== w.name || a.category !== w.category; }).map((w) => [w.name, autoName(w.blocks)])") == []
    warm = phase("warmup", 600, 0.4, 0.7)
    vo2 = [phase("vo2", 255, 1.2), phase("recovery", 180, 0.5)]
    assert js("autoName(toBlocks(data))", [warm, *vo2 * 6]) == {"name": "VO2 max 6 × 4:15", "category": "vo2"}
    assert js("autoName(toBlocks(data))", [warm]) == {"name": "Easy spin 10 min", "category": "endurance"}
    counted = js("data.filter(countsIntervals)", [s["name"] for s in WORKOUTS.values()])
    assert "Threshold 4 × 8" in counted and "FTP ramp test" not in counted
    print(counted)
