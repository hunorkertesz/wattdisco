"""Energy reserve, interval fade, power when tired, efforts found, cadence (core/effort.py)."""

import pytest

from wattdisco.core import effort, progress


def ticks(power, start=1, **more):
    return [{"t": start + i, "elapsed": start + i, "power": p, "kind": "free", "index": 0, **more} for i, p in enumerate(power)]


def test_w_balance_empties_above_cp_and_comes_back_below():
    left = effort.w_balance(ticks([350] * 100 + [150] * 600), 250, 20000)
    assert left[99] == pytest.approx(10000)  # 100 W over CP for 100 s
    assert left[99] < left[300] < left[-1] < 20000
    # all-out for exactly as long as the model says: empty
    assert effort.w_balance(ticks([350] * 200), 250, 20000)[-1] == pytest.approx(0)
    assert effort.w_balance(ticks([200] * 50), 250, 20000)[-1] == 20000  # full stays full


def test_w_balance_recovers_through_a_pause():
    paused = ticks([350] * 100) + ticks([250], start=401)
    assert effort.w_balance(paused, 250, 20000)[-1] == pytest.approx(
        effort.w_balance(ticks([350] * 100 + [0] * 300 + [250]), 250, 20000)[-1])


def row(day, cp=250, wp=20000, **more):
    return {"id": f"r{day}", "started": f"2026-12-{day:02d}T10:00:00+00:00", "duration": 3600, "sim": False, "name": "Ride",
            "bests": {str(s): cp + wp / s for s in (180, 300, 600, 1200)}, **more}


def test_reserve_uses_the_critical_power_of_that_time():
    hard = [{**t, "index": 1, "kind": "vo2"} for t in ticks([350] * 100)]
    ride = hard + [{**t, "index": 2, "kind": "recovery"} for t in ticks([100] * 100, start=101)]
    later = row(20, cp=300)
    r = effort.reserve(ride, [later, row(5)], 245, "2026-12-10T10:00:00+00:00")
    assert (r["status"], r["cp"], r["w_prime_kj"], r["low_pct"], r["low_index"]) == ("ok", 250, 20.0, 50, 99)
    assert r["intervals"] == [{"index": 1, "low_pct": 50}] and len(r["series"]) == 200
    assert effort.reserve(ride, [later], 245, "2026-12-10T10:00:00+00:00")["status"] == "few"
    below = effort.reserve(ride, [row(5)], 300, "2026-12-10T10:00:00+00:00")  # bests that were not all-out
    assert below["status"] == "below_ftp" and "series" not in below and below["message"]


def iv(watts, hr=150, rpm=90, seconds=240, target=250, kind="threshold", work=True):
    return {"work": work, "kind": kind, "seconds": seconds, "target": target, "avg_power": watts, "avg_hr": hr, "avg_cadence": rpm}


def test_interval_fade():
    rest = iv(120, target=120, kind="recovery", work=False)
    assert effort.interval_fade([iv(250), rest, iv(251), rest, iv(249, 154, 88)]) == {
        "count": 3, "power_pct": -0.4, "hr": 4, "cadence": -2, "verdict": "held"}
    assert effort.interval_fade([iv(250), iv(240)])["verdict"] == "faded"
    assert effort.interval_fade([iv(250), iv(250, 159)])["verdict"] == "harder"
    assert effort.interval_fade([iv(250), iv(250, rpm=82)])["verdict"] == "harder"
    assert effort.interval_fade([iv(250)]) is None and effort.interval_fade([]) is None
    # the main set counts: two openers and three long ones; short efforts have no heart rate to compare
    mixed = [iv(300, seconds=60, target=300), iv(290, seconds=60, target=300), iv(250), iv(250), iv(250)]
    assert effort.interval_fade(mixed)["count"] == 3
    assert effort.interval_fade([iv(300, 130, seconds=30), iv(300, 160, seconds=30)])["hr"] is None


def test_tired_bests():
    # 75 kg: 10 kJ/kg is 750 kJ, reached after 3000 s at 250 W
    power = [250] * 3000 + [200] * 300 + [230] * 60
    assert effort.tired_bests(power, 75) == {"10": {"60": 230.0, "300": pytest.approx(206.0)}}
    assert effort.tired_bests([250] * 2000, 75) == {}
    assert effort.tired_bests([None] * 100, 75) == {}


def test_found_efforts():
    ftp = 200
    power = [100] * 120 + [220] * 60 + [100] * 60 + [200] * 40 + [140] * 5 + [200] * 40 + [100] * 30 + [300] * 15 + [100] * 60
    found = effort.found_efforts(ticks(power), ftp)
    assert found == [(120, 180), (240, 325)]  # the short dip stays inside, the 15 s sprint is too short
    split = ticks([220] * 40) + ticks([220] * 40, start=200)  # a pause ends an effort
    assert effort.found_efforts(split, ftp) == [(0, 40), (40, 80)]
    assert effort.found_efforts([], ftp) == [] and effort.found_efforts(ticks([220] * 35), ftp) == [(0, 35)]


def test_cadence_split():
    t = ticks([100] * 100, cadence=85) + ticks([190] * 100, cadence=92) + ticks([190] * 50, cadence=0)
    assert effort.cadence_split(t, 200) == {"easy": {"seconds": 100, "cadence": 85}, "hard": {"seconds": 100, "cadence": 92}}
    assert effort.cadence_split(ticks([100] * 100), 200) is None


def test_zone_weeks_and_tired_curve():
    from datetime import date
    rows = [row(1, zone_seconds=[600, 0, 0, 0, 0, 60], tired={"10": {"60": 280.0}}),
            row(3, zone_seconds=[0, 100, 0, 0, 0, 0], tired={"10": {"60": 300.0}, "20": {"60": 250.0}}),
            {**row(16, zone_seconds=[5, 0, 0, 0, 0, 0]), "sim": True}]
    weeks = progress.zone_weeks(rows, date(2026, 12, 15))
    assert weeks == [{"week": "2026-11-30", "seconds": [600, 100, 0, 0, 0, 60], "rides": 2},
                     {"week": "2026-12-07", "seconds": [0] * 6, "rides": 0}, {"week": "2026-12-14", "seconds": [0] * 6, "rides": 0}]
    assert progress.zone_weeks([], date(2026, 12, 15)) == []
    rows[0]["bests"]["60"] = 400.0
    line, = progress.tired_curve(rows)
    assert line["seconds"] == 60 and line["fresh"]["watts"] == 400.0
    assert (line["after"]["10"]["pct"], line["after"]["10"]["ride"], line["after"]["20"]["pct"]) == (75, "r3", 62)
    assert progress.tired_curve([row(1)]) == []


def test_a_just_ride_summary_lists_its_efforts():
    from wattdisco.core.recorder import RideData
    from wattdisco.core.summary import build_summary
    meta = {"id": "20261210-100000", "ftp": 200, "started": "2026-12-10T10:00:00+00:00", "weight_kg": 75,
            "workout": {"name": "Just ride", "open": True, "phases": [{"kind": "free", "seconds": 400, "watts": 0}]}}
    ride = RideData(meta, ticks([100] * 200 + [220] * 90 + [100] * 110, cadence=90, hr=130))
    s = build_summary(ride)
    e, = s["found"]
    assert (e["start_elapsed"], e["seconds"], e["avg_power"], e["index"], e["work"]) == (201, 90, 220, 0, True)
    assert s["fade"] is None and s["tired"] == {} and s["cadence_split"]["easy"]["cadence"] == 90
    assert len(s["series"]["cadence"]) == 400
