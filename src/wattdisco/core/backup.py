"""Back up and restore the rider's own data as one .zip file.

A backup holds the rides (every file in rides/), the rider's workouts, climbs and own plans, the settings, the FTP history and
the training plan, plus a small manifest. It leaves out what belongs to this computer or is private: the Strava
sign-in (sign in again after a restore), the Bluetooth devices (their ids differ per computer), logs, the latest
simulated ride and the deleted-rides bin.

Restoring reads only those same files back (names are checked, nothing outside the data folder is written) and
first saves the data as it is into backups/before-restore-<time>.zip, so a restore can be undone by hand. Existing
rides with the same name are replaced by the backup's copy; others stay.
"""

import io
import json
import re
import zipfile
import zlib
from datetime import datetime
from pathlib import Path

MANIFEST = "watt-disco-backup.json"
FORMAT = 1
FILES = ("settings.json", "ftp_history.json", "plan.json")
FOLDERS = ("rides", "workouts", "plans")
NAME = re.compile(r"^(settings\.json|ftp_history\.json|plan\.json|(rides|workouts|plans)/[A-Za-z0-9][A-Za-z0-9._-]{0,119})$")
MAX_TOTAL = 4_000_000_000  # bytes once unpacked: far above years of rides, well below a zip bomb
MAX_FILES = 200_000


class BackupError(ValueError):
    """The file can't be restored; the message says why, in plain words."""


def _members(data_dir: Path) -> list[tuple[str, Path]]:
    """Every file a backup holds: its name in the .zip and where it is."""
    out = [(name, data_dir / name) for name in FILES if (data_dir / name).is_file()]
    for folder in FOLDERS:
        base = data_dir / folder
        if base.is_dir():
            out += [(f"{folder}/{p.name}", p) for p in sorted(base.iterdir()) if p.is_file() and NAME.match(f"{folder}/{p.name}")]
    return out


def make_backup(data_dir: Path, app_version: str = "") -> bytes:
    """The rider's data as a .zip (in memory: a few MB for years of rides)."""
    members = _members(data_dir)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(MANIFEST, json.dumps({
            "format": FORMAT, "app": "Watt Disco", "version": app_version,
            "created": datetime.now().astimezone().isoformat(timespec="seconds"),
            "rides": sum(1 for n, _ in members if n.startswith("rides/") and n.endswith(".jsonl")),
            "workouts": sum(1 for n, _ in members if n.startswith("workouts/")),
        }, indent=1))
        for name, path in members:
            z.write(path, name)
    return buf.getvalue()


def restore_backup(data_dir: Path, data: bytes, app_version: str = "") -> dict:
    """Put a backup's files into the data folder; the data as it was is saved first. Returns what was restored."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise BackupError("that file isn't a Watt Disco backup (not a .zip)") from e
    with z:
        names = z.namelist()
        if MANIFEST not in names:
            raise BackupError("that file isn't a Watt Disco backup (no backup manifest inside)")
        try:
            manifest = json.loads(z.read(MANIFEST))
            if not isinstance(manifest, dict):
                raise ValueError("not a manifest")
        except (ValueError, KeyError, RuntimeError, zipfile.BadZipFile, zlib.error) as e:
            raise BackupError("the backup's manifest can't be read") from e
        if manifest.get("format") != FORMAT:
            raise BackupError("this backup was made by a newer Watt Disco; update the app first")
        infos = [i for i in z.infolist() if i.filename != MANIFEST and not i.is_dir()]
        bad = [i.filename for i in infos if not NAME.match(i.filename)]
        if bad:
            raise BackupError(f"the backup has a file Watt Disco doesn't use: {bad[0]}")
        if len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_TOTAL:
            raise BackupError("the backup is too big to be a Watt Disco backup")

        try:
            damaged = z.testzip()  # read every file once, so a damaged backup changes nothing
        except (RuntimeError, zipfile.BadZipFile, zlib.error) as e:
            raise BackupError("the backup is damaged and can't be restored") from e
        if damaged:
            raise BackupError(f"the backup is damaged and can't be restored ({damaged})")

        # the data as it is now, so this can be undone
        keep = data_dir / "backups"
        keep.mkdir(parents=True, exist_ok=True)
        before = keep / f"before-restore-{datetime.now().strftime('%Y%m%d-%H%M%S')}.zip"
        before.write_bytes(make_backup(data_dir, app_version))

        for info in infos:
            target = data_dir / info.filename
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(target.name + ".restoring")
            tmp.write_bytes(z.read(info))
            tmp.replace(target)
    rides = sum(1 for i in infos if i.filename.startswith("rides/") and i.filename.endswith(".jsonl"))
    workouts = sum(1 for i in infos if i.filename.startswith("workouts/"))
    return {"rides": rides, "workouts": workouts, "files": len(infos), "before": before.name,
            "created": manifest.get("created")}
