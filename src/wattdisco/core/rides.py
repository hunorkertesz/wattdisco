"""Recorded rides on disk: list, summary (cached), .fit export, delete.

Real rides live in rides/ and make up the history. A simulated ride (--sim, sim sensors or a sped-up
clock) is not kept: it goes to sim-ride/ next to it, which holds only the latest one, so its summary,
.fit, CSV and comparison still open right after the ride, but it never shows up in the history or
the progress numbers. The folder is emptied when the next simulated ride starts and at app start.
"""

import contextlib
import json
import logging
import os
import time
from pathlib import Path

from wattdisco.core import effort, fit_import
from wattdisco.core.compare import CompareBench
from wattdisco.core.files import write_atomic
from wattdisco.core.recorder import RIDE_ID, load_ride, ride_path
from wattdisco.core.sensor_report import REPORT_VERSION, report_csv, sensor_report
from wattdisco.core.summary import SUMMARY_VERSION, build_summary
from wattdisco.export.csv_export import ride_csv
from wattdisco.export.fit import build_fit

log = logging.getLogger(__name__)


def _cached(path: Path, version: int) -> dict | None:
    """A kept result, or None when it is missing, damaged or from another version: then it is worked out again."""
    try:
        cached = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return cached if isinstance(cached, dict) and cached.get("version") == version else None


def _keep(path: Path, result: dict) -> None:
    """Keep a result for next time. A full disk only means it is worked out again."""
    try:
        write_atomic(path, json.dumps(result))
    except OSError as e:
        log.warning("could not save %s: %s", path.name, e)


def _source_row(sources: dict | None) -> dict | None:
    """The main power source against the second one, without the series (for trends across rides)."""
    if not sources:
        return None
    keys = ("a_id", "a_name", "b_id", "b_name", "mean_diff", "mean_diff_pct", "lag_s", "correlation", "seconds")
    return {k: sources.get(k) for k in keys}


SUFFIXES = (".jsonl", ".import.jsonl", ".summary.json", ".sensors.json", ".fit", ".ride.fit", ".strava.json", ".notes.json")
TRASH_DAYS = 7  # a deleted ride can be brought back for a week
NOTE_CHARS = 2000


class RideStore:
    """The recorded rides on disk: `<id>.jsonl` is the recording, and beside it lie the files worked out from it.

    Those others (summary, sensor report, comparison) are caches: each carries a version and is made again when the
    version or the recording changed. The rider's notes are not a cache.
    """

    def __init__(self, rides_dir: Path) -> None:
        self.dir = rides_dir
        self.sim_dir = rides_dir.parent / "sim-ride"
        self._rows: dict[str, tuple[tuple, dict]] = {}  # ride id -> (file times, history line)
        self._compared: dict[tuple, dict] = {}  # the last few comparisons shown (compare_snapshot)

    def exists(self, ride_id: str) -> bool:
        return RIDE_ID.match(ride_id) is not None and self.path(ride_id).exists()

    def path(self, ride_id: str, suffix: str = ".jsonl") -> Path:
        """A ride's file: in rides/, or in sim-ride/ for the latest simulated ride."""
        sim = ride_path(self.sim_dir, ride_id)
        return ride_path(self.sim_dir if sim.exists() else self.dir, ride_id, suffix)

    def new_path(self, ride_id: str, sim: bool) -> Path:
        """Where a new ride is recorded. A simulated one replaces the last simulated one."""
        if not sim:
            return ride_path(self.dir, ride_id)
        self.clear_sim()
        return ride_path(self.sim_dir, ride_id)

    def clear_sim(self) -> None:
        if self.sim_dir.exists():
            for f in self.sim_dir.iterdir():
                if f.is_file():
                    f.unlink(missing_ok=True)

    def list(self, exclude: str | None = None, include_sim: bool = False) -> list[dict]:
        """The history, newest first: real rides only. `include_sim` adds simulated ones (the latest in
        sim-ride/, and any recorded in rides/ before they were kept apart), for "open the last ride"."""
        paths = list(self.dir.glob("*.jsonl")) + (list(self.sim_dir.glob("*.jsonl")) if include_sim and self.sim_dir.exists() else [])
        rides = []
        for path in sorted(paths, key=lambda p: p.stem, reverse=True):
            if not RIDE_ID.match(path.stem) or path.stem == exclude:
                continue
            try:
                row = self._cached_row(path.stem)
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:  # damaged: the others still show
                log.warning("ride %s can't be read: %r", path.stem, e)
                continue
            if include_sim or not row.get("sim"):
                rides.append(row)
        return rides

    def _file_times(self, ride_id: str) -> tuple:
        paths = (self.path(ride_id, s) for s in (".jsonl", ".summary.json", ".strava.json", ".notes.json"))
        return tuple(p.stat().st_mtime_ns if p.exists() else None for p in paths)

    def _cached_row(self, ride_id: str) -> dict:
        """Parsing every full summary takes about 20 ms a ride, so the lines are kept until a file changes."""
        hit = self._rows.get(ride_id)
        if hit and hit[0] == self._file_times(ride_id):
            return hit[1]
        row = self._row(self.summary(ride_id))
        self._rows[ride_id] = (self._file_times(ride_id), row)
        return row

    def _row(self, summary: dict) -> dict:
        """One line of the ride history: the headline numbers, not the series."""
        basic, nerd = summary.get("basic") or {}, summary.get("nerd") or {}
        upload = self.upload_status(summary["id"])
        return {
            **{k: summary.get(k) for k in ("id", "name", "started", "duration", "ftp", "sim")},
            "test": (summary.get("workout") or {}).get("test"),
            "climb": bool((summary.get("workout") or {}).get("climb")),
            # a climb's time and pace, for best times per climb and the change against the last attempt
            "climb_time": {k: (summary.get("climb") or {}).get(k) for k in
                           ("seconds", "top", "vam", "w_per_kg", "avg_power", "difficulty", "climbed")}
            if summary.get("climb") else None,
            **{k: basic.get(k) for k in ("avg_power", "avg_hr", "distance_km", "work_kj", "max_hr", "avg_cadence",
                                         "avg_speed_kmh")},
            **{k: nerd.get(k) for k in ("wp", "load", "intensity", "vi", "on_target_pct", "hr_drift_pct", "hrr",
                                        "avg_torque")},
            "smoothness": (summary.get("pedalling") or {}).get("smoothness"),
            # for comparing rides: the workout, the aerobic threshold and the left share
            "workout_id": summary.get("workout_id"),
            "aet_hr": ((summary.get("dfa") or {}).get("threshold") or {}).get("hr"),
            "balance_left": (summary.get("balance") or {}).get("left"),
            "bests": summary.get("bests") or {},
            "zone_seconds": [z["seconds"] for z in summary.get("zones") or []],
            "tired": summary.get("tired") or {},
            "sources": _source_row(summary.get("sources")),
            "ftp_estimate": summary.get("ftp_estimate"),
            "strava": {"state": upload["state"], "url": upload.get("url"), "message": upload.get("message")}
            if upload["state"] != "none" else None,
            **{k: v for k, v in self.notes(summary["id"]).items() if k in ("rpe", "note")},
        }

    def summary(self, ride_id: str) -> dict:
        """The ride's summary, from its cache when that is still good."""
        cache = self.path(ride_id, ".summary.json")
        source = self.path(ride_id)
        if cache.exists() and cache.stat().st_mtime >= source.stat().st_mtime:
            cached = _cached(cache, SUMMARY_VERSION)
            if cached is not None:
                return cached
        summary = build_summary(load_ride(source))
        _keep(cache, summary)
        return summary

    def fit_path(self, ride_id: str, sport_type: str = "VirtualRide") -> Path:
        """The .fit file, written on first use and rebuilt whenever its summary is newer.

        Virtual Ride is the normal file; a plain Ride (indoor cycling) gets its own copy for upload.
        """
        path = self.path(ride_id, ".fit" if sport_type == "VirtualRide" else ".ride.fit")
        source = self.path(ride_id)
        summary = self.summary(ride_id)
        cache = self.path(ride_id, ".summary.json")
        newest = max(source.stat().st_mtime, cache.stat().st_mtime if cache.exists() else 0)
        if not path.exists() or path.stat().st_mtime < newest:
            ride = load_ride(source)
            if not ride.ticks:
                raise ValueError("ride too short to export")
            write_atomic(path, build_fit(ride, summary, sport_type))
        return path

    def csv(self, ride_id: str) -> str:
        """The whole ride, one row per second, every sensor in its own columns."""
        return ride_csv(load_ride(self.path(ride_id)), self.summary(ride_id))

    def reserve(self, ride_id: str, rows) -> dict:
        """How close the ride came to empty (core/effort.py). Not kept: it follows the rides around it."""
        summary = self.summary(ride_id)
        return effort.reserve(load_ride(self.path(ride_id)).ticks, rows, summary["ftp"], summary["started"])

    def _with_import(self, ride_id: str):
        """The ride with a .fit file imported for the sensor comparison (if any) as one more source."""
        return fit_import.merge(load_ride(self.path(ride_id)), self.path(ride_id, ".import.jsonl"))

    def compare(self, ride_id: str, reference: dict[str, str | None] | None = None) -> CompareBench:
        """The ride's sensor comparison, rebuilt from every sensor's recorded samples."""
        return CompareBench.from_ride(self._with_import(ride_id), reference)

    def compare_snapshot(self, ride_id: str, reference: dict[str, str | None] | None = None) -> dict:
        """The comparison as the screen shows it. Working it out takes about 0.1 s, so the last few are kept in
        memory until the ride or its imported .fit changes (opening a summary, then Compare, asks for it twice)."""
        imported = self.path(ride_id, ".import.jsonl")
        key = (ride_id, tuple(sorted((reference or {}).items())), self.path(ride_id).stat().st_mtime_ns,
               imported.stat().st_mtime_ns if imported.exists() else None)
        hit = self._compared.get(key)
        if hit is None:
            hit = self.compare(ride_id, reference).snapshot()
            self._compared[key] = hit
            while len(self._compared) > 6:  # oldest first; two requests at once may both trim
                with contextlib.suppress(KeyError, StopIteration, RuntimeError):
                    self._compared.pop(next(iter(self._compared)))
        return hit

    def import_fit(self, ride_id: str, data: bytes, filename: str) -> dict:
        """Compare with a .fit from a bike computer: only its power, heart rate and cadence are kept (core/fit_import.py)."""
        lines, info = fit_import.import_records(load_ride(self.path(ride_id)), data, filename)
        fit_import.write(self.path(ride_id, ".import.jsonl"), lines)
        self.path(ride_id, ".sensors.json").unlink(missing_ok=True)
        return info

    def remove_import(self, ride_id: str) -> None:
        for suffix in (".import.jsonl", ".sensors.json"):
            self.path(ride_id, suffix).unlink(missing_ok=True)

    def sensors(self, ride_id: str, reference: dict[str, str | None] | None = None) -> dict:
        """The full sensor comparison (core/sensor_report.py). With the main sensors as A it is cached
        in <id>.sensors.json until the ride file changes; another choice of A is worked out each time."""
        source = self.path(ride_id)
        if reference and any(reference.values()):
            return sensor_report(self._with_import(ride_id), reference)
        cache = self.path(ride_id, ".sensors.json")
        imported = self.path(ride_id, ".import.jsonl")
        newest = max(source.stat().st_mtime, imported.stat().st_mtime if imported.exists() else 0)
        if cache.exists() and cache.stat().st_mtime >= newest:
            cached = _cached(cache, REPORT_VERSION)
            if cached is not None:
                return cached
        report = sensor_report(self._with_import(ride_id))
        _keep(cache, report)
        return report

    def compare_csv(self, ride_id: str, reference: dict[str, str | None] | None = None) -> str:
        """The sensor comparison second by second, then the report's numbers under it (core/sensor_report.py)."""
        text = self.compare(ride_id, reference).to_csv()
        return text + "\n" + report_csv(self.sensors(ride_id, reference))

    def finish(self, ride_id: str) -> None:
        """Called once after a ride stops: build the summary, the sensor comparison and the .fit right away.

        Only a head start: what fails here (a full disk) is worked out again when it is asked for, so it never
        stops the rest of what happens after a ride."""
        for step in (self.summary, self.sensors, self.fit_path):
            try:
                step(ride_id)
            except ValueError as e:  # a ride too short to export
                log.info("ride %s: %s", ride_id, e)
            except Exception:
                log.exception("ride %s: %s failed", ride_id, step.__name__)

    def _side_file(self, ride_id: str, suffix: str) -> dict | None:
        """A small file kept next to the ride; None when there is none or it is damaged."""
        try:
            data = json.loads(self.path(ride_id, suffix).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def upload_status(self, ride_id: str) -> dict:
        """How the Strava upload went: {"state": "none", "done", "duplicate" or "error", ...}."""
        return self._side_file(ride_id, ".strava.json") or {"state": "none"}

    def set_upload_status(self, ride_id: str, status: dict) -> None:
        write_atomic(self.path(ride_id, ".strava.json"), json.dumps(status))

    def notes(self, ride_id: str) -> dict:
        """How the ride felt (RPE 1–10) and the rider's note."""
        return self._side_file(ride_id, ".notes.json") or {}

    def set_notes(self, ride_id: str, rpe: int | None, note: str) -> dict:
        data = {"rpe": rpe, "note": note.strip()[:NOTE_CHARS]}
        if rpe is not None and not 1 <= rpe <= 10:
            raise ValueError("feel must be 1 to 10")
        write_atomic(self.path(ride_id, ".notes.json"), json.dumps(data))
        return data

    @property
    def trash(self) -> Path:
        return self.dir.parent / "deleted"

    def delete(self, ride_id: str) -> None:
        """Move the ride's files to deleted/ (undo with restore); purge_deleted() empties it later."""
        self.trash.mkdir(parents=True, exist_ok=True)
        folder = self.path(ride_id).parent  # rides/ or sim-ride/, decided before the ride file moves
        for suffix in SUFFIXES:
            path = ride_path(folder, ride_id, suffix)
            if path.exists():
                path.replace(self.trash / path.name)
                os.utime(self.trash / path.name)  # the time it was deleted, for purging
        self._rows.pop(ride_id, None)

    def restore(self, ride_id: str) -> bool:
        """Bring a deleted ride back into rides/."""
        moved = False
        self.dir.mkdir(parents=True, exist_ok=True)
        for suffix in SUFFIXES:
            src = ride_path(self.trash, ride_id, suffix)
            if src.exists():
                src.replace(ride_path(self.dir, ride_id, suffix))
                moved = True
        return moved

    def purge_deleted(self, days: int = TRASH_DAYS) -> None:
        """Delete for good what was deleted more than `days` ago."""
        if not self.trash.exists():
            return
        cutoff = time.time() - days * 86400
        for f in self.trash.iterdir():
            if f.is_file() and f.stat().st_mtime < cutoff:
                f.unlink(missing_ok=True)
