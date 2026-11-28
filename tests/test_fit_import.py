import json
import random

import pytest

from wattdisco.core import fit_import
from wattdisco.core.recorder import Recorder, RideData, load_ride, ride_path
from wattdisco.core.rides import RideStore
from wattdisco.core.sensor_report import sensor_report
from wattdisco.core.summary import build_summary
from wattdisco.export.fit import build_fit

SECONDS = 900
RNG = random.Random(5)
BASE = [150 + (110 if (i // 60) % 2 else 0) + RNG.gauss(0, 8) for i in range(SECONDS)]


def ride(started="2026-11-28T10:00:00+00:00", scale=1.0, ride_id="20261128-100000"):
    ticks = [{"t": i + 1, "elapsed": i + 1, "index": i // 60, "kind": "work" if (i // 60) % 2 else "recovery",
              "target": 260 if (i // 60) % 2 else 150, "power": round(w * scale), "hr": round(100 + w / 4), "cadence": 90,
              "main_power_id": "kickr", "main_hr_id": "strap"} for i, w in enumerate(BASE)]
    data = RideData(meta={"id": ride_id, "started": started, "ftp": 250, "weight_kg": 75, "workout": {"name": "Test"}}, ticks=ticks)
    data.power["kickr"] = [(t["t"] - 0.5, t["power"]) for t in ticks]
    data.hr["strap"] = [(t["t"] - 0.5, t["hr"]) for t in ticks]
    data.devices = {"kickr": {"name": "KICKR"}, "strap": {"name": "Strap"}}
    return data


def fit_of(data):
    return build_fit(data, build_summary(data))


def test_a_bike_computer_file_is_lined_up_and_joins_the_comparison(tmp_path):
    mine = ride()
    # the bike computer's clock is 7 s ahead, and its power meter reads 3 % high
    other = fit_of(ride(started="2026-11-28T10:00:07+00:00", scale=1.03))
    lines, info = fit_import.import_records(mine, other, "Edge 840 ride.fit")
    assert info["shift_s"] == -7 and info["correlation"] > 0.95 and info["by"] == "power"
    assert info["name"] == "Edge 840 ride (.fit)" and info["power"] and info["hr"]
    assert {x["type"] for x in lines} == {"device", "power", "hr"}  # only power, heart rate and cadence, never positions
    assert {k for x in lines for k in x} <= {"type", "t", "id", "name", "roles", "device_id", "watts", "cadence", "bpm"}

    fit_import.write(tmp_path / "x.import.jsonl", lines)
    rep = sensor_report(fit_import.merge(ride(), tmp_path / "x.import.jsonl"))
    names = [s["name"] for s in rep["power"]["sources"]]
    assert names == ["KICKR", "Edge 840 ride (.fit)"]
    assert rep["power"]["pairs"][0]["mean_diff_pct"] == pytest.approx(3, abs=0.5)
    assert abs(rep["power"]["pairs"][0]["lag_s"] or 0) < 0.6  # lined up to the second


@pytest.mark.parametrize(("data", "why"), [
    (b"", "empty"),
    (b"not a fit file at all", "not a readable .fit"),
])
def test_files_that_cant_be_read(data, why):
    with pytest.raises(fit_import.FitImportError, match=why):
        fit_import.import_records(ride(), data, "x.fit")


def test_another_day_or_another_ride_is_refused():
    with pytest.raises(fit_import.FitImportError, match="does not overlap"):
        fit_import.import_records(ride(), fit_of(ride(started="2026-11-29T10:00:00+00:00")), "x.fit")
    other = ride()
    rng = random.Random(9)
    for t in other.ticks:  # same time, other efforts
        t["power"] = round(rng.uniform(100, 300))
    with pytest.raises(fit_import.FitImportError, match="doesn't match"):
        fit_import.import_records(ride(), fit_of(other), "x.fit")


def test_the_store_keeps_the_import_with_the_ride_and_removes_it(tmp_path):
    rides = tmp_path / "rides"
    store = RideStore(rides)
    data = ride()
    rec = Recorder(ride_path(rides, data.id), data.meta)
    rec.write({"type": "device", "t": 0, "id": "kickr", "name": "KICKR"})
    for t in data.ticks:
        rec.write({"type": "power", "t": t["t"] - 0.5, "device_id": "kickr", "watts": t["power"], "cadence": 90})
        rec.write({"type": "hr", "t": t["t"] - 0.5, "device_id": "strap", "bpm": t["hr"]})
        rec.write({"type": "tick", **t})
    rec.write({"type": "end", "t": SECONDS + 1})
    rec.close()
    assert len(store.sensors(data.id)["power"]["sources"]) == 1
    info = store.import_fit(data.id, fit_of(ride(started="2026-11-28T10:00:03+00:00", scale=0.97)), "watch.fit")
    assert info["shift_s"] == -3
    rep = store.sensors(data.id)
    assert [s["name"] for s in rep["power"]["sources"]] == ["KICKR", "watch (.fit)"]
    assert rep["power"]["pairs"][0]["mean_diff_pct"] == pytest.approx(-3, abs=0.5)
    assert len(store.compare(data.id).snapshot()["power"]["sources"]) == 2
    assert "imported-fit" not in load_ride(ride_path(rides, data.id)).power  # the ride itself stays as recorded
    assert store.summary(data.id)["sources"] is None  # nor does its summary see it
    store.remove_import(data.id)
    assert len(store.sensors(data.id)["power"]["sources"]) == 1
    assert not (rides / f"{data.id}.import.jsonl").exists()
    json.dumps(rep)  # the report goes out as JSON
