import csv
import io

import pytest

from wattdisco.core import stats
from wattdisco.core.bus import Bus
from wattdisco.core.clock import ManualClock
from wattdisco.core.compare import CompareBench
from wattdisco.core.recorder import Recorder, load_ride, ride_path
from wattdisco.models import HrSample, PowerSample

NAMES = {"pm": "POWER METER", "kickr": "KICKR", "pedals": "PEDALS", "strap": "STRAP", "arm": "ARM"}


def bench_with_ride(seconds=200, third=False):
    """Power meter reads 2 % high, pedals 3 % low; armband is 2 s behind the strap."""
    bus, clock = Bus(), ManualClock()
    bench = CompareBench(bus, clock, name_of=NAMES.get)
    bench.start(clock.now(), "r1", {"power": "pm", "hr": "strap"})
    hr = [120 + (i // 10) % 7 * 4 for i in range(seconds + 5)]
    for i in range(seconds):
        t = clock.now()
        watts = 200 + (40 if (i // 15) % 2 else 0)
        bus.publish("power", PowerSample(t + 0.2, "kickr", watts, 90.0))
        bus.publish("power", PowerSample(t + 0.4, "pm", round(watts * 1.02), 90.0))
        if third:
            bus.publish("power", PowerSample(t + 0.5, "pedals", round(watts * 0.97), 90.0))
        bus.publish("hr", HrSample(t + 0.1, "strap", hr[i + 2]))
        bus.publish("hr", HrSample(t + 0.3, "arm", hr[i]))
        clock.advance(1)
    return bench, bus, clock


def test_mean_difference_lag_and_correlation():
    bench, _, _ = bench_with_ride()
    s = bench.snapshot()
    p = s["power"]
    assert [x["name"] for x in p["sources"]] == ["POWER METER", "KICKR"]  # reference (main sensor) first
    assert [x["label"] for x in p["sources"]] == ["A", "B"]
    d = p["diffs"][0]
    assert d["label"] == "A − B" and d["mean_diff_pct"] == pytest.approx(2.0, abs=0.1)
    assert abs(d["lag_s"]) < 0.2 and d["correlation"] > 0.99
    assert d["diff_now"] == p["sources"][0]["now"] - p["sources"][1]["now"]
    assert p["sources"][1]["mean"] == pytest.approx(220, abs=1)
    assert p["sources"][0]["mean"] == pytest.approx(p["sources"][1]["mean"] * 1.02, abs=1)
    assert s["hr"]["diffs"][0]["lag_s"] == pytest.approx(2.0, abs=0.3)  # B (armband) reports later
    assert s["running"] and s["elapsed"] == 200 and s["ride_id"] == "r1"


def test_three_power_sources_each_against_a():
    bench, _, _ = bench_with_ride(third=True)
    p = bench.snapshot()["power"]
    assert [x["label"] for x in p["sources"]] == ["A", "B", "C"]
    assert [d["label"] for d in p["diffs"]] == ["A − B", "A − C"]
    assert p["diffs"][1]["mean_diff_pct"] == pytest.approx(100 * (1.02 / 0.97 - 1), abs=0.2)
    assert len(p["series"]["values"]) == 3


def test_reference_can_change():
    bench, _, _ = bench_with_ride()
    bench.set_reference("power", "kickr")
    p = bench.snapshot()["power"]
    assert p["sources"][0]["id"] == "kickr"
    assert p["diffs"][0]["mean_diff_pct"] == pytest.approx(-100 * (1 - 1 / 1.02), abs=0.1)
    with pytest.raises(ValueError):
        bench.set_reference("power", "nope")


def test_at_most_three_sources():
    bus, clock = Bus(), ManualClock()
    bench = CompareBench(bus, clock)
    bench.start(0.0)
    for i in range(5):
        bus.publish("power", PowerSample(0.5, f"pm{i}", 200, 90.0))
    clock.advance(1)
    assert len(bench.snapshot()["power"]["sources"]) == 3


def test_live_chart_shows_last_two_minutes():
    bench, _, _ = bench_with_ride(300)
    series = bench.snapshot()["power"]["series"]
    assert len(series["t"]) == len(series["values"][0]) == 120
    assert series["t"][-1] == 299


def test_pause_skips_samples_and_stop_freezes():
    bench, bus, clock = bench_with_ride(60)
    bench.paused = True
    bus.publish("power", PowerSample(clock.now(), "pm", 999, 90.0))
    bench.paused = False
    assert bench.snapshot()["power"]["sources"][0]["max"] < 999
    bench.stop()
    before = bench.snapshot()
    bus.publish("power", PowerSample(clock.now(), "pm", 999, 90.0))
    clock.advance(30)
    after = bench.snapshot()
    assert not after["running"] and after["elapsed"] == before["elapsed"] == 60
    assert after["power"]["diffs"] == before["power"]["diffs"]
    assert all(s["now"] is None for s in after["power"]["sources"])
    assert len(after["power"]["series"]["t"]) == 60  # a finished comparison shows the whole ride


def test_one_source_is_not_a_comparison_yet():
    bus, clock = Bus(), ManualClock()
    bench = CompareBench(bus, clock)
    bench.start(0.0)
    bus.publish("power", PowerSample(0.5, "pm", 200, 90.0))
    clock.advance(1)
    s = bench.snapshot()
    assert len(s["power"]["sources"]) == 1 and s["power"]["diffs"] == []
    assert s["hr"] is None


def test_not_enough_data_yet():
    bench, _, _ = bench_with_ride(10)
    d = bench.snapshot()["power"]["diffs"][0]
    assert d["mean_diff"] is None and d["lag_s"] is None


def test_csv_export():
    bench, _, _ = bench_with_ride(30, third=True)
    rows = list(csv.reader(io.StringIO(bench.to_csv())))
    assert rows[0][:9] == ["second", "power A POWER METER (W)", "power B KICKR (W)", "power C PEDALS (W)",
                           "power A-B (W)", "power A-C (W)", "hr A STRAP (bpm)", "hr B ARM (bpm)", "hr A-B (bpm)"]
    # then the differences with the lag lined up, and cadence from every power source
    assert rows[0][9].startswith("power A-B lag lined up") and rows[0][11].startswith("hr A-B lag lined up +2 s")  # the arm band is 2 s late
    assert "cadence A POWER METER (rpm)" in rows[0] and "cadence A-B (rpm)" in rows[0]
    assert len(rows) == 31
    assert rows[1][0] == "0" and float(rows[1][1]) == 204 and float(rows[1][4]) == 4


def test_finished_ride_rebuilt_from_its_recording(tmp_path):
    rec = Recorder(ride_path(tmp_path, "20261104-180000"), {"id": "20261104-180000", "started": "2026-11-04T17:00:00+00:00"})
    for t in range(1, 121):
        rec.write({"type": "tick", "t": t, "main_power_id": "kickr", "main_hr_id": "strap", "power": 200})
        rec.write({"type": "power", "t": t + 0.2, "device_id": "pm", "watts": 204, "cadence": 90})
        rec.write({"type": "power", "t": t + 0.3, "device_id": "kickr", "watts": 200, "cadence": 90})
        rec.write({"type": "hr", "t": t + 0.1, "device_id": "strap", "bpm": 130})
    rec.write({"type": "device", "t": 0, "id": "pm", "name": "POWER METER"})
    rec.write({"type": "end", "t": 121})
    rec.close()
    ride = load_ride(ride_path(tmp_path, "20261104-180000"))
    s = CompareBench.from_ride(ride).snapshot()
    assert not s["running"] and s["elapsed"] == 121 and s["ride_id"] == "20261104-180000"
    assert [x["id"] for x in s["power"]["sources"]] == ["kickr", "pm"]  # the ride's main sensor is A
    assert s["power"]["sources"][1]["name"] == "POWER METER"
    assert s["power"]["diffs"][0]["mean_diff"] == pytest.approx(-4)
    assert s["power"]["sources"][0]["mean"] == 200 and s["power"]["sources"][1]["max"] == 204
    assert len(s["hr"]["sources"]) == 1
    swapped = CompareBench.from_ride(ride, {"power": "pm"}).snapshot()
    assert swapped["power"]["sources"][0]["id"] == "pm"


def test_live_health_recent_difference_verdict_and_alerts():
    bus, clock = Bus(), ManualClock()
    bench = CompareBench(bus, clock, name_of=NAMES.get)
    bench.start(clock.now(), "r1", {"power": "kickr", "hr": "strap"})
    for i in range(150):
        t = clock.now()
        watts = 200 + (40 if (i // 15) % 2 else 0)
        bus.publish("power", PowerSample(t + 0.2, "kickr", watts, 90.0))
        if not 120 <= i < 128:  # the pedals miss 8 s
            # 3 % high, 8 % high in the last minute
            bus.publish("power", PowerSample(t + 0.4, "pedals", round(watts * (1.08 if i >= 90 else 1.03)), 91.0,
                                             balance=48.0))
        strap = 130 + (i // 10) % 5 * 3
        bus.publish("hr", HrSample(t + 0.1, "strap", strap))
        # the arm band locks onto the cadence in the last 40 s
        bus.publish("hr", HrSample(t + 0.3, "arm", 90 + i % 2 if i >= 110 else strap - 1))
        clock.advance(1)
    s = bench.snapshot()
    pedals = s["power"]["sources"][1]
    assert pedals["health"]["missing_60s"] == 8 and pedals["health"]["last_dropout_ago_s"] is not None
    assert s["power"]["sources"][0]["health"]["rate_hz"] == pytest.approx(1, abs=0.05)
    d = s["power"]["diffs"][0]
    assert d["mean_diff_pct_60s"] == pytest.approx(-100 * 8 / 108, abs=0.3)  # A − B, as a share of B and d["mean_diff_pct"] > d["mean_diff_pct_60s"]
    assert d["verdict"]["text"].startswith("PEDALS reads") and "higher" in d["verdict"]["text"]
    assert s["hr"]["sources"][1]["cadence_lock"] and not s["hr"]["sources"][0]["cadence_lock"]
    assert s["cadence"]["diffs"][0]["mean_diff"] == pytest.approx(-1)
    assert s["balance"] == {"device": "PEDALS", "now": 48.0, "left_60s": 48.0, "left": 48.0}
    kinds = {a["kind"] for a in s["alerts"]}
    assert kinds == {"power_apart", "cadence_lock", "missing"}
    bench.stop()
    assert bench.snapshot()["alerts"] == []


def test_ride_state_alerts_match_the_comparison_and_are_worked_out_once_a_second():
    bench, bus, clock = bench_with_ride(seconds=90)
    assert bench.alerts() == bench.snapshot()["alerts"] == []
    for _ in range(70):  # the power meter now reads 10 % high
        t = clock.now()
        bus.publish("power", PowerSample(t + 0.2, "kickr", 200, 90.0))
        bus.publish("power", PowerSample(t + 0.4, "pm", 220, 90.0))
        clock.advance(1)
    alerts = bench.alerts()
    assert alerts == [{"kind": "power_apart", "text": "Power sources differ by 10 %"}]
    assert bench.alerts() is alerts  # same second: not worked out again
    assert [a["kind"] for a in bench.snapshot()["alerts"]] == ["power_apart"]


def test_no_power_warning_from_the_first_few_seconds():
    """A meter waking up reads far apart for a few seconds: the ride screen hears only after 30 s of both reading."""
    bus, clock = Bus(), ManualClock()
    bench = CompareBench(bus, clock, name_of=NAMES.get)
    bench.start(clock.now(), "r1", {"power": "kickr"})
    for i in range(40):
        t = clock.now()
        bus.publish("power", PowerSample(t + 0.2, "kickr", 200, 90.0))
        bus.publish("power", PowerSample(t + 0.4, "pedals", 20 if i < 5 else 210, 90.0))  # 90 % apart at first
        clock.advance(1)
        if i == 10:
            assert bench.alerts() == [] and bench.snapshot()["alerts"] == []
    assert [a["kind"] for a in bench.alerts()] == ["power_apart"]  # then a real difference shows
    bench.stop()


def test_readings_a_little_late_are_not_missing():
    """A KICKR CORE sends once a second, up to 0.4 s early or late: some whole seconds stay empty, nothing is lost."""
    bus, clock = Bus(), ManualClock()
    bench = CompareBench(bus, clock, name_of=NAMES.get)
    bench.start(clock.now(), "r1", {"power": "kickr"})
    start, empty, most = clock.now(), 0, 0
    for i in range(300):
        at = start + i + (0.95 if i % 2 else 1.1)  # 1.1, 1.95, 3.1, 3.95: every other second is empty
        clock.advance(at - clock.now())
        bus.publish("hr", HrSample(at, "strap", 130))
        bus.publish("power", PowerSample(at, "kickr", 200, 90.0))
        bus.publish("hr", HrSample(at + 0.5, "strap", 130))
        health = bench.snapshot()["power"]["sources"][0]["health"]
        most = max(most, health["missing_60s"])
        assert not [a for a in bench.alerts() if a["kind"] == "missing"]
    empty = 300 - len(bench.channels["power"][0].counts)
    assert empty > 100 and most == 0
    for _ in range(6):  # now it really stops
        clock.advance(1)
        bus.publish("hr", HrSample(clock.now(), "strap", 130))
    assert bench.snapshot()["power"]["sources"][0]["health"]["missing_60s"] >= 4


def test_a_lost_reading_is_still_missing():
    assert stats.bridged_seconds([0.9, 2.0, 3.1, 5.1, 9.0]) == {1}  # 3.1 to 5.1: one did not come
