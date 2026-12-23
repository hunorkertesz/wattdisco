"""Ride recording: every sample from every sensor, plus one "tick" per second.

One JSON object per line in data/rides/<id>.jsonl:
  {"type": "meta", ...}                       first line: start time, workout, FTP, weight
  {"type": "device" | "power" | "hr" | "metric" | "trainer", "t": ..., ...}   raw, all sensors
  {"type": "tick", "t": ..., "elapsed": ..., "target": ..., "power": ..., ...}  1 Hz, main values
  {"type": "end", "t": ...}

`t` is seconds since the ride started. Writing happens in a thread fed by a queue,
so the bus and WebSocket loops never wait for the disk. Recorded values stay raw.
"""

import json
import queue
import re
import threading
from collections import Counter
from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import datetime
from pathlib import Path

RIDE_ID = re.compile(r"^\d{8}-\d{6}$")
RECORDED_TOPICS = ("device", "power", "hr", "metric", "trainer")
PEDAL_KEYS = ("peak_torque", "peak_angle", "phase_start", "phase_end")  # written only when the meter sends them


def new_ride_id(started: datetime) -> str:
    """A ride's id is its start in local time, so the files sort by date."""
    return started.strftime("%Y%m%d-%H%M%S")


def ride_path(rides_dir: Path, ride_id: str, suffix: str = ".jsonl") -> Path:
    """One of a ride's files. ValueError for an id that is none, so a made-up one never leaves the folder."""
    if not RIDE_ID.match(ride_id):
        raise ValueError(f"bad ride id {ride_id!r}")
    return rides_dir / f"{ride_id}{suffix}"


class Recorder:
    """Appends JSON lines from any thread without blocking it."""

    def __init__(self, path: Path, meta: dict | None) -> None:
        """`meta` starts a new ride file; None appends to one that is already there (a ride continued)."""
        self.path = path
        self._queue: queue.SimpleQueue = queue.SimpleQueue()
        self._closed = False
        self.error: str | None = None  # why the last write failed (a full disk), until one succeeds again
        path.parent.mkdir(parents=True, exist_ok=True)
        self._thread = threading.Thread(target=self._write_loop, name=f"recorder-{path.stem}", daemon=True)
        self._thread.start()
        if meta is not None:
            self.write({"type": "meta", **meta})

    def write(self, record: dict) -> None:
        if not self._closed:
            self._queue.put(record)

    def record(self, topic: str, payload, t: float) -> None:
        """A bus message with its time on the ride clock."""
        data = asdict(payload) if is_dataclass(payload) else dict(payload)
        data.pop("t", None)
        for key in PEDAL_KEYS:
            if key in data and data[key] is None:
                del data[key]
        for key, value in data.items():
            if isinstance(value, (set, frozenset)):
                data[key] = sorted(value)
        self.write({"type": topic, "t": round(t, 3), **data})

    def close(self) -> None:
        """Flush everything and stop the writer. Blocks; call it from a thread."""
        if self._closed:
            return
        self._closed = True
        self._queue.put(None)
        self._thread.join()

    def _write_loop(self) -> None:
        """The writing thread: takes lines from the queue, so a slow disk never holds up the ride."""
        try:
            cut = _ends_mid_line(self.path)
            f = self.path.open("a", encoding="utf-8")
        except OSError as e:
            self.error = e.strerror or str(e)
            while self._queue.get() is not None:  # nothing can be written: keep the queue from growing
                pass
            return
        with f:
            if cut:  # a ride continued after a crash: end its half-written line, so the next one stays whole
                f.write("\n")
            while True:
                record = self._queue.get()
                if record is None:
                    break
                # A failed write (a full disk) is said on the ride screen (`error`) and the ride goes on; the
                # recording carries on by itself once there is room again.
                try:
                    f.write(json.dumps(record, separators=(",", ":")) + "\n")
                    if self._queue.empty():
                        f.flush()
                    self.error = None
                except OSError as e:
                    self.error = e.strerror or str(e)


@dataclass
class RideData:
    """A recorded ride read back from its .jsonl file."""

    meta: dict
    ticks: list[dict] = field(default_factory=list)
    power: dict[str, list[tuple[float, int]]] = field(default_factory=dict)  # device -> (t, watts)
    hr: dict[str, list[tuple[float, int]]] = field(default_factory=dict)
    cadence: dict[str, list[tuple[float, float]]] = field(default_factory=dict)  # device -> (t, rpm), from power
    rr: dict[str, list[tuple[float, list[float]]]] = field(default_factory=dict)  # device -> (t, RR intervals in s)
    balance: dict[str, list[tuple[float, float, int]]] = field(default_factory=dict)  # device -> (t, left %, watts)
    # device -> pedal stroke samples: {"t", "watts", "cadence", "peak_torque", "peak_angle", "phase_start", "phase_end"}
    pedal: dict[str, list[dict]] = field(default_factory=dict)
    metrics: dict[str, list[tuple[float, float]]] = field(default_factory=dict)  # metric key -> (t, value)
    devices: dict[str, dict] = field(default_factory=dict)
    pauses: list[tuple[float, float | None]] = field(default_factory=list)  # (paused at, resumed at)
    ended_t: float | None = None

    @property
    def id(self) -> str:
        return self.meta["id"]

    def device_name(self, device_id: str) -> str:
        return self.devices.get(device_id, {}).get("name", device_id)

    def main_device(self, key: str) -> str | None:
        """The sensor that was the main one for most of the ride; `key` is "main_power_id" or "main_hr_id"."""
        used = Counter(t[key] for t in self.ticks if t.get(key))
        return used.most_common(1)[0][0] if used else None

    def main_power_with(self, data: dict[str, list]) -> str:
        """Of the devices in `data` (balance or pedal strokes, by device): the power meter that was the main one
        the longest, else the one that sent the most."""
        used = Counter(t["main_power_id"] for t in self.ticks if t.get("main_power_id"))
        return next((d for d, _ in used.most_common() if d in data), None) or max(data, key=lambda d: len(data[d]))


def _ends_mid_line(path: Path) -> bool:
    """Whether the file stops in the middle of a line (the app was killed while writing)."""
    try:
        with path.open("rb") as f:
            f.seek(0, 2)
            if f.tell() == 0:
                return False
            f.seek(-1, 2)
            return f.read(1) != b"\n"
    except OSError:  # no file yet: a new ride
        return False


def end_ride_file(path: Path, t: float) -> None:
    """Add the end line to a ride file the app never closed (after a crash)."""
    cut = _ends_mid_line(path)
    with path.open("a", encoding="utf-8") as f:
        f.write(("\n" if cut else "") + json.dumps({"type": "end", "t": t}, separators=(",", ":")) + "\n")


def ended(path: Path) -> bool:
    """True when the ride file has its end line (a ride the app stopped); reads only the file's tail."""
    with path.open("rb") as f:
        f.seek(0, 2)
        f.seek(max(0, f.tell() - 4096))
        tail = f.read().decode("utf-8", "replace")
    return '"type":"end"' in tail


def load_ride(path: Path) -> RideData:
    """Read a ride file. A half-written last line (a crash) is skipped; ValueError when it is no ride at all."""
    ride: RideData | None = None
    with path.open(encoding="utf-8") as f:
        for line in f:
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue  # a half-written last line after a crash
            kind = rec.get("type")
            if kind == "meta":
                ride = RideData(meta=rec)
            elif ride is None:
                continue
            elif kind == "tick":
                ride.ticks.append(rec)
            elif kind == "power":
                ride.power.setdefault(rec["device_id"], []).append((rec["t"], rec["watts"]))
                if rec.get("cadence") is not None:
                    ride.cadence.setdefault(rec["device_id"], []).append((rec["t"], rec["cadence"]))
                if rec.get("balance") is not None:
                    ride.balance.setdefault(rec["device_id"], []).append((rec["t"], rec["balance"], rec["watts"]))
                if any(rec.get(k) is not None for k in PEDAL_KEYS):
                    ride.pedal.setdefault(rec["device_id"], []).append(
                        {"t": rec["t"], "watts": rec["watts"], "cadence": rec.get("cadence"),
                         **{k: rec.get(k) for k in PEDAL_KEYS}})
            elif kind == "hr":
                ride.hr.setdefault(rec["device_id"], []).append((rec["t"], rec["bpm"]))
                if rec.get("rr"):
                    ride.rr.setdefault(rec["device_id"], []).append((rec["t"], rec["rr"]))
            elif kind == "metric":
                ride.metrics.setdefault(rec["metric"], []).append((rec["t"], rec["value"]))
            elif kind == "device":
                ride.devices[rec["id"]] = rec
            elif kind == "pause":
                ride.pauses.append((rec["t"], None))
            elif kind == "resume" and ride.pauses and ride.pauses[-1][1] is None:
                ride.pauses[-1] = (ride.pauses[-1][0], rec["t"])
            elif kind == "end":
                ride.ended_t = rec["t"]
    if ride is None:
        raise ValueError(f"{path.name} has no meta line")
    return ride
