

def test_a_failed_write_is_reported_and_the_recording_goes_on(tmp_path, monkeypatch):
    import builtins

    from wattdisco.core.recorder import Recorder

    path = tmp_path / "20260101-080000.jsonl"
    full = {"on": False}
    real_open = builtins.open

    class FullDisk:
        def __init__(self, f):
            self.f = f

        def write(self, text):
            if full["on"]:
                raise OSError(28, "No space left on device")
            return self.f.write(text)

        def flush(self):
            self.f.flush()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.f.close()

    monkeypatch.setattr(type(path), "open", lambda self, *a, **k: FullDisk(real_open(self, *a, **k)))
    rec = Recorder(path, {"name": "test"})
    import time

    for _ in range(200):  # the first line is on disk before the disk fills up
        if path.exists() and path.stat().st_size:
            break
        time.sleep(0.01)
    full["on"] = True
    rec.write({"type": "tick", "t": 1})
    import time

    for _ in range(100):
        if rec.error:
            break
        time.sleep(0.01)
    assert rec.error == "No space left on device"
    full["on"] = False
    rec.write({"type": "tick", "t": 2})
    rec.close()
    assert rec.error is None
    monkeypatch.undo()
    lines = path.read_text().splitlines()
    assert '"t":2' in lines[-1] and len(lines) == 2  # the meta line and the tick after the disk had room
