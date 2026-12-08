"""The pedal stroke: torque, smoothness and power phase.

Average torque comes from power and cadence on every ride: torque = power ÷ crank speed, with the crank speed
2π × rpm ÷ 60 (rad/s). Only seconds with pedalling count (cadence of 30 rpm or more and some power).

A few power meters also send, per revolution, the highest torque (or force, turned into torque with a 172.5 mm
crank) and the crank angles where the power turns positive and negative (Bluetooth Cycling Power: extreme
magnitudes, extreme angles, top and bottom dead spot). From those:
  pedal smoothness  average torque ÷ peak torque of the revolution, %: 100 % would be the same push all round
  power phase       from the angle where the power turns positive to where it turns negative, degrees
  peak angle        the crank angle of the highest torque
Angles are measured from the crank straight up (0°), forwards.
"""

import math
from collections import Counter
from collections.abc import Sequence

MIN_CADENCE = 30.0
MIN_STROKES = 30  # pedal stroke samples needed before smoothness or power phase is shown


def torque(watts: float | None, rpm: float | None) -> float | None:
    """Average torque on the crank, Nm, or None when not pedalling."""
    if watts is None or rpm is None or watts <= 0 or rpm < MIN_CADENCE:
        return None
    return watts * 60 / (2 * math.pi * rpm)


def avg_torque(ticks: Sequence[dict]) -> float | None:
    values = [v for v in (torque(t.get("power"), t.get("cadence")) for t in ticks) if v is not None]
    return round(sum(values) / len(values), 1) if values else None


def circular_mean(angles: Sequence[float]) -> int | None:
    """The mean of crank angles, across 0° (350° and 10° average to 0°, not 180°)."""
    if not angles:
        return None
    x = sum(math.cos(math.radians(a)) for a in angles)
    y = sum(math.sin(math.radians(a)) for a in angles)
    if math.hypot(x, y) < 1e-9:
        return None
    return round(math.degrees(math.atan2(y, x))) % 360


def _smoothness(samples: Sequence[dict]) -> float | None:
    values = []
    for s in samples:
        avg = torque(s["watts"], s.get("cadence"))
        peak = s.get("peak_torque")
        if avg is not None and peak and peak >= avg:
            values.append(100 * avg / peak)
    return round(sum(values) / len(values), 1) if len(values) >= MIN_STROKES else None


def _phase(samples: Sequence[dict]) -> dict | None:
    pairs = [(s["phase_start"], s["phase_end"]) for s in samples
             if s.get("phase_start") is not None and s.get("phase_end") is not None and s["watts"] > 0]
    if len(pairs) < MIN_STROKES:
        return None
    start = circular_mean([a for a, _ in pairs])
    end = circular_mean([b for _, b in pairs])
    peak = circular_mean([s["peak_angle"] for s in samples if s.get("peak_angle") is not None and s["watts"] > 0])
    return {"start": start, "end": end, "length": (end - start) % 360, "peak": peak}


def pedalling(ride, ticks: Sequence[dict], intervals: Sequence[dict]) -> dict | None:
    """The ride's pedal stroke: average torque always (from power and cadence), smoothness and power phase when
    the main power meter sent them, the ride's halves and each work interval."""
    avg = avg_torque(ticks)
    if avg is None:
        return None
    out = {"avg_torque": avg, "device": None, "device_id": None,
           "peak_torque": None, "smoothness": None, "phase": None, "intervals": []}
    if not ride.pedal:
        return out
    mains = Counter(t.get("main_power_id") for t in ticks if t.get("main_power_id"))
    device = next((d for d, _ in mains.most_common() if d in ride.pedal), None) \
        or max(ride.pedal, key=lambda d: len(ride.pedal[d]))
    samples = [s for s in ride.pedal[device] if s["watts"] > 0 and (s.get("cadence") or 0) >= MIN_CADENCE]
    peaks = [s["peak_torque"] for s in samples if s.get("peak_torque")]
    out.update({
        "device_id": device, "device": ride.device_name(device),
        "peak_torque": round(sum(peaks) / len(peaks), 1) if len(peaks) >= MIN_STROKES else None,
        "smoothness": _smoothness(samples),
        "phase": _phase(samples),
    })
    for iv in intervals:
        if not iv["work"]:
            continue
        part = [s for s in samples if iv["start_t"] <= s["t"] < iv["end_t"]]
        smooth = _smoothness(part)
        if smooth is not None:
            out["intervals"].append({"index": iv["index"], "smoothness": smooth})
    return out
