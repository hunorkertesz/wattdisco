import math
import random

import pytest

from wattdisco.core.recorder import RideData
from wattdisco.core.sensor_report import sensor_report

FTP = 250
# (kind, seconds, watts): 10 min warm-up, 3 × (4 min at 300 W, 2 min easy), 5 min cool-down = 33 min
PLAN = [("warmup", 600, 150)] + [("work", 240, 300), ("recovery", 120, 125)] * 3 + [("cooldown", 300, 120)]


def build(pedals=lambda w, t: w * 1.03, pedals_lag=1, arm_lag=3, arm_offset=-2, lock=None, gap=None, spike=None,
          stuck=None, pause=None, second_power=True, second_hr=True, rr=False, seed=1):
    """A ride where the trainer measures the true power and the pedals read `pedals(watts, t)`, `pedals_lag` s late.

    The strap reads the true heart rate; the arm band `arm_offset` bpm off and `arm_lag` s late, and reads the cadence
    during `lock` (ride seconds). `gap` leaves out pedal readings, `spike` adds one, `stuck` repeats one, `pause` stops
    the ride clock (no ticks, no samples) for those ride seconds.
    """
    rng = random.Random(seed)
    phases = []
    for i, (kind, secs, watts) in enumerate(PLAN):
        phases += [(i, kind, watts)] * secs
    true_w, hr, out_hr = [], 95.0, []
    ticks, power, hrs, cadence, rrs = [], {"kickr": [], "pedals": []}, {"strap": [], "arm": []}, {"kickr": []}, {"strap": []}
    t = 0  # ride second
    for n, (index, kind, watts) in enumerate(phases):
        if pause and t == pause[0]:
            t = pause[1]
        w = max(0.0, watts + rng.gauss(0, 6))
        true_w.append(w)
        hr += (60 + 0.4 * w - hr) * (1 - math.exp(-1 / 20))
        out_hr.append(hr)
        cad = 90.0
        ticks.append({"t": t + 1, "elapsed": n + 1, "index": index, "kind": kind, "target": watts, "power": round(w),
                      "hr": round(hr), "cadence": cad, "main_power_id": "kickr", "main_hr_id": "strap"})
        power["kickr"].append((t + 0.2, round(w)))
        cadence["kickr"].append((t + 0.2, cad))
        if second_power and not (gap and gap[0] <= t < gap[1]):
            src = true_w[max(0, n - pedals_lag)]
            value = round(pedals(src, t))
            if spike == t:
                value = 1400
            if stuck and stuck[0] <= t < stuck[1]:
                value = 333
            power["pedals"].append((t + 0.5, value))
        hrs["strap"].append((t + 0.1, round(hr)))
        if rr:
            rrs["strap"].append((t + 0.1, [60 / hr]))
        if second_hr:
            arm = out_hr[max(0, n - arm_lag)] + arm_offset
            if lock and lock[0] <= t < lock[1]:
                arm = cad + rng.choice((-1, 0, 1))
            hrs["arm"].append((t + 0.3, round(arm)))
        t += 1
    if not second_power:
        del power["pedals"]
    if not second_hr:
        del hrs["arm"]
    names = {"kickr": "KICKR", "pedals": "Pedals", "strap": "Strap", "arm": "Arm band"}
    return RideData(meta={"id": "20260101-080000", "ftp": FTP, "workout": {"name": "Test"}}, ticks=ticks, power=power,
                    hr=hrs, cadence=cadence, rr=rrs if rr else {}, devices={k: {"name": v} for k, v in names.items()})


def test_scale_error_is_found_and_explained():
    rep = sensor_report(build())
    p = rep["power"]
    assert [s["name"] for s in p["sources"]] == ["KICKR", "Pedals"]  # the main sensor is A
    pair = p["pairs"][0]
    assert pair["mean_diff_pct"] == pytest.approx(3.0, abs=0.3)
    assert pair["fit"]["slope"] == pytest.approx(1.03, abs=0.01)
    assert abs(pair["fit"]["offset"]) < 3
    assert pair["lag_s"] == pytest.approx(1, abs=0.3)
    v = p["verdict"]
    assert (v["level"], v["pattern"]) == ("noticeable", "scale")
    assert v["text"].startswith("Pedals reads 3.0 % higher than KICKR") and "scale" in v["text"]


def test_zero_offset_and_agreement():
    v = sensor_report(build(pedals=lambda w, t: w + 12))["power"]["verdict"]
    assert v["pattern"] == "offset" and "12 W" in v["text"]
    v = sensor_report(build(pedals=lambda w, t: w * 1.005))["power"]["verdict"]
    assert v["level"] == "agree" and "fine for training" in v["text"]
    v = sensor_report(build(pedals=lambda w, t: w * 0.92))["power"]["verdict"]
    assert v["level"] == "check" and "lower" in v["text"]


def test_bands_intervals_and_what_each_source_makes_of_the_ride():
    p = sensor_report(build(pedals=lambda w, t: w * 1.04))["power"]
    pair = p["pairs"][0]
    assert {b["zone"] for b in pair["bands"]} >= {2, 6}  # 150 W endurance, 300 W VO2 max at FTP 250
    assert all(b["pct"] == pytest.approx(4, abs=0.6) for b in pair["bands"])
    work = [iv for iv in pair["intervals"] if iv["kind"] == "work"]
    assert len(work) == 3 and all(iv["steady"] and iv["pct"] == pytest.approx(4, abs=0.6) for iv in work)
    kickr, pedals = p["sources"]
    assert pedals["bests"]["60"] == pytest.approx(kickr["bests"]["60"] * 1.04, rel=0.02)
    assert pedals["ftp"] > kickr["ftp"] and pedals["load"] > kickr["load"]
    assert sum(z["seconds"] for z in kickr["zones"]) == len(build().ticks)
    assert kickr["cadence"]["avg"] == 90 and p["cadence"]["sources"][0]["name"] == "KICKR"


def test_drift_through_the_ride():
    pair = sensor_report(build(pedals=lambda w, t: w * (1 + 0.03 * t / 2000)))["power"]["pairs"][0]
    assert pair["drift"]["flag"] and pair["drift"]["change_pct"] > 1.5
    assert sensor_report(build())["power"]["pairs"][0]["drift"]["flag"] is False
    # a zero offset weighs more in the easy cool-down than in the intervals: that is not drift
    assert sensor_report(build(pedals=lambda w, t: w + 12))["power"]["pairs"][0]["drift"]["flag"] is False


def test_health_dropouts_spikes_stuck_and_pauses():
    p = sensor_report(build(gap=(700, 710), spike=500, stuck=(1000, 1020)))["power"]
    h = p["sources"][1]["health"]
    assert (h["dropouts"], h["longest_dropout_s"], h["missing_s"]) == (1, 10, 10)
    assert h["spikes"] == 1 and h["stuck_s"] == 20
    assert h["rate_hz"] == pytest.approx(1, abs=0.02)
    assert p["sources"][0]["health"]["spikes"] == 0 and p["sources"][0]["health"]["stuck_s"] == 0
    assert p["sources"][0]["health"]["noise"] > 0
    ride = build()  # a trainer whose readings drift across the whole seconds: some stay empty, none is missing
    main = sensor_report(ride)["power"]["sources"][0]["id"]
    ride.power[main] = [(math.floor(t) + (0.95 if int(t) % 2 else 0.1 + (int(t) > 0)), w) for t, w in ride.power[main]]
    ride.power[main].sort()
    late = sensor_report(ride)["power"]["sources"][0]["health"]
    assert late["missing_s"] == 0 and late["dropouts"] == 0
    paused = sensor_report(build(pause=(900, 960)))["power"]["sources"][1]["health"]
    assert paused["missing_s"] == 0 and paused["dropouts"] == 0  # a pause is not a dropout


def test_heart_rate_lag_offset_response_and_cadence_lock():
    h = sensor_report(build(lock=(100, 220), rr=True))["hr"]
    assert [s["name"] for s in h["sources"]] == ["Strap", "Arm band"]
    pair = h["pairs"][0]
    assert pair["lag_s"] == pytest.approx(3, abs=0.5)
    assert pair["mean_diff"] < 0
    assert h["sources"][1]["cadence_lock"]["seconds"] >= 90
    assert h["sources"][0]["cadence_lock"]["seconds"] == 0
    assert "followed your cadence" in pair["verdict"]["text"] and "later" in pair["verdict"]["text"]
    assert len(h["response"]) == 3  # every hard start
    strap, arm = h["response_avg"]
    assert arm - strap == pytest.approx(3, abs=1.5)
    assert h["rr_source"] == "A" and h["sources"][0]["rr"]["beats"] > 1000 and h["sources"][1]["rr"] is None
    assert h["sources"][0]["watts_per_beat"] > 0 and len(h["pairs"][0]["intervals"]) == 3


def test_reference_pick_and_single_sources():
    p = sensor_report(build(), {"power": "pedals", "hr": "arm"})
    assert p["power"]["sources"][0]["name"] == "Pedals" and p["power"]["pairs"][0]["mean_diff_pct"] < 0
    assert p["hr"]["sources"][0]["name"] == "Arm band"
    one = sensor_report(build(second_power=False, second_hr=False))
    assert one["power"]["pairs"] == [] and one["power"]["verdict"] is None
    assert one["hr"]["verdict"] is None and one["hr"]["sources"][0]["cadence_lock"]["seconds"] == 0
    empty = sensor_report(RideData(meta={"id": "r", "ftp": FTP, "workout": {"name": "x"}}))
    assert empty["power"] is None and empty["hr"] is None


def test_the_simulator_has_faults_for_the_report_to_find():
    from wattdisco.core.workouts import default_workout
    from wattdisco.models import HrSample, PowerSample
    from wattdisco.sim.simulator import SimRider

    workout = default_workout(FTP)
    rider = SimRider(workout)
    ride = RideData(meta={"id": "20260101-080000", "ftp": FTP, "workout": {"name": workout.name}},
                    devices={"sim-trainer": {"name": "Trainer"}, "sim-pm": {"name": "Pedals"},
                             "sim-hrm": {"name": "Strap"}, "sim-arm": {"name": "Arm band"}})
    for t in range(1900):
        found = workout.phase_at(t)
        tick = {"t": t + 1, "index": found[0] if found else None, "kind": found[1].kind if found else "cooldown",
                "target": workout.target_at(t), "main_power_id": "sim-trainer", "main_hr_id": "sim-hrm"}
        for s in rider.step(float(t)):
            if isinstance(s, PowerSample):
                ride.power.setdefault(s.device_id, []).append((t + 0.5, s.watts))
                if s.device_id == "sim-trainer":
                    tick.update(power=s.watts, cadence=s.cadence)
            elif isinstance(s, HrSample):
                ride.hr.setdefault(s.device_id, []).append((t + 0.5, s.bpm))
                if s.device_id == "sim-hrm":
                    tick["hr"] = s.bpm
        ride.ticks.append(tick)
    rep = sensor_report(ride)
    pm = rep["power"]["sources"][1]
    assert rep["power"]["verdict"]["level"] == "noticeable" and rep["power"]["verdict"]["pattern"] == "both"  # 2 % scale and +2 W, as simulated
    assert pm["health"]["spikes"] == 1 and pm["health"]["dropouts"] == 1
    arm = rep["hr"]["sources"][1]
    assert arm["cadence_lock"]["seconds"] >= 120 and arm["health"]["dropouts"] == 2
    assert rep["hr"]["sources"][0]["health"]["dropouts"] == 0
