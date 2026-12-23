"""Compare with a .fit file: a bike computer or watch that recorded the same ride.

Only each second's power, heart rate and cadence are read from the file, with their times. Positions,
speed, distance and everything else in it are never read or kept. The file's clock and the app's are
lined up in two steps: first by the times written in the file, then by moving the file up to
SEARCH_S seconds either way until its power (or heart rate) matches the ride's best. The result is
kept as `<ride id>.import.jsonl` next to the ride, in the ride file's own format, and joins the
sensor comparison (never the ride's summary, .fit, CSV or Strava upload).
"""

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from wattdisco.core import stats
from wattdisco.core.files import write_atomic
from wattdisco.core.recorder import RideData

MAX_FIT_BYTES = 20_000_000
SEARCH_S = 120  # the two clocks may be this far apart
MIN_OVERLAP_S = 300  # seconds the file and the ride must share
MIN_CORRELATION = 0.5  # below this the file is not the same ride
DEVICE_ID = "imported-fit"
RECORD_COVERS_S = 0.5  # a record stamped at T stands for the second before it, like the app's own ticks


class FitImportError(ValueError):
    """The file can't be used, with a reason in plain words."""


def read_fit(data: bytes) -> dict:
    """Each record's time (s since the Unix epoch) with its power, heart rate and cadence."""
    if not data or len(data) > MAX_FIT_BYTES:
        raise FitImportError("That file is empty or too large for a ride (20 MB at most).")
    # only needed here, so the app starts without reading it
    from fit_tool import FitFile
    from fit_tool.data_message import DataMessage

    try:
        fit = FitFile.from_bytes(data)
    except Exception as e:  # fit-tool raises many kinds on a broken file
        raise FitImportError("That is not a readable .fit file.") from e
    out = {"power": [], "hr": [], "cadence": []}
    for record in fit.records:
        m = record.message
        if not isinstance(m, DataMessage) or m.name != "record":
            continue
        ts = getattr(m, "timestamp", None)
        if ts is None:
            continue
        t = ts / 1000  # fit-tool: milliseconds since the Unix epoch
        for key, field in (("power", "power"), ("hr", "heart_rate"), ("cadence", "cadence")):
            v = getattr(m, field, None)
            if v is not None:
                out[key].append((t, float(v)))
    if not out["power"] and not out["hr"]:
        raise FitImportError("That file has no power or heart rate to compare.")
    return out


def _ride_series(ride: RideData, kind: str, seconds: int) -> list:
    """The ride's main power or heart rate on its own clock (a tick at t covers the second before it)."""
    out = [None] * seconds
    for tick in ride.ticks:
        i = int(tick["t"]) - 1
        if 0 <= i < seconds:
            out[i] = tick.get("power" if kind == "power" else "hr")
    return out


def align(ride: RideData, samples: dict) -> dict:
    """Seconds to add to (file time − ride start) to land on the ride's clock, and how well it fits."""
    start = datetime.fromisoformat(ride.meta["started"]).astimezone(timezone.utc).timestamp()
    seconds = int(ride.ticks[-1]["t"]) + 1 if ride.ticks else 0
    kind = "power" if samples["power"] and any(t.get("power") for t in ride.ticks) else "hr"
    ride_s = _ride_series(ride, kind, seconds)
    # the file's seconds from SEARCH_S before the ride to SEARCH_S after it: every shift is then a slice of it
    around = stats.per_second([(t - start - RECORD_COVERS_S + SEARCH_S, v) for t, v in samples[kind]], seconds + 2 * SEARCH_S)
    best = None
    for shift in range(-SEARCH_S, SEARCH_S + 1):
        file_s = around[SEARCH_S - shift:SEARCH_S - shift + seconds]
        both = sum(a is not None and b is not None for a, b in zip(ride_s, file_s))
        if both < MIN_OVERLAP_S:
            continue
        r = stats.pearson(ride_s, file_s)
        if r is not None and (best is None or r > best[1]):
            best = (shift, r, both)
    if best is None:
        raise FitImportError("That file does not overlap this ride (5 minutes at least, recorded at the same time).")
    if best[1] < MIN_CORRELATION:
        raise FitImportError("That file doesn't match this ride: its " + ("power" if kind == "power" else "heart rate")
                           + " goes up and down at other times.")
    return {"shift_s": best[0], "correlation": round(best[1], 3), "overlap_s": best[2], "by": kind, "start": start}


def clean_name(filename: str) -> str:
    """The file's name as the comparison shows it."""
    stem = Path(filename or "").stem
    stem = re.sub(r"[^\w .()\-]", "", stem).strip()[:32]
    return f"{stem or 'Imported'} (.fit)"


def import_records(ride: RideData, data: bytes, filename: str) -> tuple[list[dict], dict]:
    """The ride-file lines for the imported sources, and how they were lined up."""
    samples = read_fit(data)
    fit = align(ride, samples)
    name = clean_name(filename)
    shift, start = fit["shift_s"], fit["start"]
    end = (ride.ended_t if ride.ended_t is not None else ride.ticks[-1]["t"] if ride.ticks else 0) + 1
    lines = [{"type": "device", "t": 0.0, "id": DEVICE_ID, "name": name, "roles": ["power", "cadence", "heart_rate"]}]
    cadence = {round(t, 3): v for t, v in samples["cadence"]}
    for t, watts in samples["power"]:
        rt = round(t - start - RECORD_COVERS_S + shift, 3)
        if 0 <= rt <= end:
            c = cadence.get(round(t, 3))
            lines.append({"type": "power", "t": rt, "device_id": DEVICE_ID, "watts": int(watts), "cadence": c})
    for t, bpm in samples["hr"]:
        rt = round(t - start - RECORD_COVERS_S + shift, 3)
        if 0 <= rt <= end:
            lines.append({"type": "hr", "t": rt, "device_id": DEVICE_ID, "bpm": int(bpm)})
    info = {"name": name, "shift_s": shift, "correlation": fit["correlation"], "overlap_s": fit["overlap_s"], "by": fit["by"],
            "power": any(x["type"] == "power" for x in lines), "hr": any(x["type"] == "hr" for x in lines)}
    return lines, info


def merge(ride: RideData, path: Path) -> RideData:
    """Add the imported sources (if any) to a loaded ride, for the sensor comparison only."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return ride
    for line in text.splitlines():
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind = rec.get("type")
        if kind == "device":
            ride.devices[rec["id"]] = rec
        elif kind == "power":
            ride.power.setdefault(rec["device_id"], []).append((rec["t"], rec["watts"]))
            if rec.get("cadence") is not None:
                ride.cadence.setdefault(rec["device_id"], []).append((rec["t"], rec["cadence"]))
        elif kind == "hr":
            ride.hr.setdefault(rec["device_id"], []).append((rec["t"], rec["bpm"]))
    return ride


def write(path: Path, lines: list[dict]) -> None:
    """Keep the imported lines next to the ride."""
    write_atomic(path, "".join(json.dumps(x, separators=(",", ":")) + "\n" for x in lines))
