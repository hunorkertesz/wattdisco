import math

from wattdisco.core import pedal
from wattdisco.core.recorder import Recorder, load_ride, ride_path
from wattdisco.core.summary import build_summary
from wattdisco.models import PowerSample


def test_torque_is_power_over_crank_speed_and_only_while_pedalling():
    assert pedal.torque(250, 90) == 250 * 60 / (2 * math.pi * 90)  # about 26.5 Nm
    assert pedal.torque(250, 20) is None and pedal.torque(0, 90) is None and pedal.torque(None, 90) is None


def test_angles_average_across_the_top():
    assert pedal.circular_mean([350, 10]) == 0
    assert pedal.circular_mean([340, 350, 360, 10, 20]) == 0
    assert pedal.circular_mean([200, 220]) == 210
    assert pedal.circular_mean([]) is None


def _ride(tmp_path, stroke: bool):
    ride_id = "20261208-120000"
    rec = Recorder(ride_path(tmp_path, ride_id), {"id": ride_id, "started": "2026-12-08T12:00:00+00:00",
                   "workout": {"name": "Steady", "ftp": 240, "phases": []}, "ftp": 240, "weight_kg": 75.0})
    for t in range(1, 301):
        kind, index = ("endurance", 1) if t > 60 else ("warmup", 0)
        extra = {"peak_torque": 100.0, "peak_angle": 95, "phase_start": 350 if t % 2 else 10, "phase_end": 210} if stroke else {}
        rec.record("power", PowerSample(t - 0.5, "pm", 200, 80.0, **extra), t - 0.5)
        rec.write({"type": "tick", "t": t, "elapsed": t, "index": index, "kind": kind, "target": 200,
                   "main_power_id": "pm", "power": 200, "hr": 130, "cadence": 80})
    rec.write({"type": "end", "t": 300})
    rec.close()
    return ride_path(tmp_path, ride_id)


def test_a_meter_without_pedal_data_writes_none_and_the_ride_still_has_torque(tmp_path):
    path = _ride(tmp_path, stroke=False)
    assert "peak_torque" not in path.read_text()  # no empty fields in every power line
    s = build_summary(load_ride(path))
    torque = 200 * 60 / (2 * math.pi * 80)  # 23.9 Nm
    assert s["nerd"]["avg_torque"] == round(torque, 1) == s["pedalling"]["avg_torque"]
    assert s["pedalling"]["smoothness"] is None and s["pedalling"]["phase"] is None
    assert [i["avg_torque"] for i in s["intervals"]] == [round(torque, 1)] * 2


def test_smoothness_and_power_phase_from_a_meter_that_sends_them(tmp_path):
    s = build_summary(load_ride(_ride(tmp_path, stroke=True)))
    p = s["pedalling"]
    assert p["device_id"] == "pm" and p["peak_torque"] == 100.0
    assert p["smoothness"] == round(100 * 200 * 60 / (2 * math.pi * 80) / 100, 1)  # average ÷ peak torque
    assert p["phase"] == {"start": 0, "end": 210, "length": 210, "peak": 95}
    assert [x["index"] for x in p["intervals"]] == [1]  # work intervals only


def test_the_csv_has_the_pedal_stroke_columns(tmp_path):
    from wattdisco.export.csv_export import ride_csv
    ride = load_ride(_ride(tmp_path, stroke=True))
    head = ride_csv(ride, build_summary(ride)).splitlines()[0]
    assert "pm peak torque (Nm)" in head and "pm power phase end (°)" in head
