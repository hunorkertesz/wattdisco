import asyncio
import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from wattdisco.core.backup import BackupError, make_backup, restore_backup


def data_folder(root):
    (root / "rides").mkdir(parents=True)
    (root / "workouts").mkdir()
    (root / "rides" / "20261120-180000.jsonl").write_text('{"type": "meta"}\n')
    (root / "rides" / "20261120-180000.summary.json").write_text("{}")
    (root / "workouts" / "my-intervals.json").write_text('{"name": "Mine"}')
    (root / "settings.json").write_text('{"ftp": 250, "weight_kg": 72}')
    (root / "plan.json").write_text("{}")
    (root / "strava_tokens.json").write_text('{"secret": "x"}')  # private: never in a backup
    (root / "devices.json").write_text("{}")  # this computer's Bluetooth ids
    (root / "sim-ride").mkdir()
    (root / "sim-ride" / "x.jsonl").write_text("")
    return root


def names(data):
    return sorted(zipfile.ZipFile(io.BytesIO(data)).namelist())


def test_backup_holds_the_riders_data_and_nothing_private(tmp_path):
    data = make_backup(data_folder(tmp_path / "a"), "1.5.0")
    assert names(data) == ["plan.json", "rides/20261120-180000.jsonl", "rides/20261120-180000.summary.json",
                           "settings.json", "watt-disco-backup.json", "workouts/my-intervals.json"]
    manifest = json.loads(zipfile.ZipFile(io.BytesIO(data)).read("watt-disco-backup.json"))
    assert manifest["rides"] == 1 and manifest["workouts"] == 1 and manifest["version"] == "1.5.0"


def test_restore_onto_another_computer_keeps_a_copy_first(tmp_path):
    data = make_backup(data_folder(tmp_path / "a"))
    other = tmp_path / "b"
    (other / "rides").mkdir(parents=True)
    (other / "rides" / "20250101-090000.jsonl").write_text("old ride")
    (other / "settings.json").write_text('{"ftp": 200, "weight_kg": 72}')
    result = restore_backup(other, data)
    assert result["rides"] == 1 and result["workouts"] == 1
    assert json.loads((other / "settings.json").read_text())["ftp"] == 250  # the backup's settings
    assert (other / "rides" / "20250101-090000.jsonl").read_text() == "old ride"  # its own rides stay
    assert (other / "rides" / "20261120-180000.jsonl").exists() and not (other / "strava_tokens.json").exists()
    before = other / "backups" / result["before"]
    assert "settings.json" in names(before.read_bytes())  # the data as it was, kept


def test_restore_refuses_what_isnt_a_backup(tmp_path):
    with pytest.raises(BackupError, match="not a .zip"):
        restore_backup(tmp_path, b"hello")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("settings.json", "{}")
    with pytest.raises(BackupError, match="no backup manifest"):
        restore_backup(tmp_path, buf.getvalue())
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("watt-disco-backup.json", json.dumps({"format": 1}))
        z.writestr("../outside.txt", "x")
    with pytest.raises(BackupError, match="doesn't use"):
        restore_backup(tmp_path / "d", buf.getvalue())
    assert not (tmp_path / "outside.txt").exists()


def test_backup_and_restore_over_the_api(tmp_path):
    from wattdisco.core import plans
    from wattdisco.core.clock import Clock
    from wattdisco.core.workouts import DEFAULT_WORKOUT_ID, default_workout
    from wattdisco.ride import Ride
    from wattdisco.server import create_app
    from wattdisco.sim.simulator import SimSource

    folder = data_folder(tmp_path / "data")
    workout = default_workout()
    ride = Ride(SimSource(workout), workout, Clock(speed=40), data_dir=folder, autostart=False)
    with TestClient(create_app(ride)) as c:
        r = c.get("/api/backup")
        assert r.status_code == 200 and 'filename="wattdisco-backup-' in r.headers["content-disposition"]
        (folder / "settings.json").write_text('{"ftp": 180, "weight_kg": 72}')
        restored = c.post("/api/restore", content=r.content, headers={"Content-Type": "application/zip"})
        assert restored.status_code == 200 and restored.json()["rides"] == 1
        assert c.get("/api/settings").json()["ftp"] == 250  # applies at once
        assert ride.workout.ftp == 250  # the workout lined up follows the restored FTP
        ride.use_workout(ride.workouts.save({"name": "Gone soon", "phases": [{"kind": "warmup", "seconds": 600, "pct": 0.5}]}))
        ride.workouts.delete(ride.workout_id)
        (folder / "plan.json").write_text(json.dumps(plans.new_state("short-4", 250)))
        planned = c.get("/api/backup").content
        (folder / "plan.json").unlink()
        assert c.post("/api/restore", content=planned).status_code == 200
        assert ride.workout_id == plans.next_workout(ride.plan) is not None  # and the restored plan's next session
        c.portal.call(asyncio.to_thread, ride.save_plan, None)
        ride.workout_id = "gone-000000"
        assert c.post("/api/restore", content=r.content).status_code == 200 and ride.workout_id == DEFAULT_WORKOUT_ID
        assert c.post("/api/restore", content=b"nope").status_code == 400
        assert c.get("/api/data-folder").json()["path"] == str(folder)


def test_a_damaged_backup_changes_nothing(tmp_path):
    data = bytearray(make_backup(data_folder(tmp_path / "a")))
    at = data.index(b"my-intervals.json") + len(b"my-intervals.json")
    data[at + 2] ^= 0xFF  # one byte of that workout's data
    other = tmp_path / "b"
    with pytest.raises(BackupError, match="damaged"):
        restore_backup(other, bytes(data))
    assert not list(other.rglob("*.json*"))  # not even the files before the damaged one


@pytest.mark.parametrize("manifest, name, words", [
    ("[]", "settings.json", "can't be read"), ('{"format": 1}', "rides/..", "doesn't use")])
def test_restore_refuses_odd_manifests_and_names(tmp_path, manifest, name, words):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("watt-disco-backup.json", manifest)
        z.writestr(name, "{}")
    with pytest.raises(BackupError, match=words):
        restore_backup(tmp_path, buf.getvalue())
