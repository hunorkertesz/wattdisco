import json

from wattdisco import __main__ as cli
from wattdisco.app import APP_PORT, DEFAULT_SIZE, MIN_SIZE, free_port, load_geometry, save_geometry


def test_no_command_opens_the_window(monkeypatch):
    calls = []
    monkeypatch.setattr(cli, "_cmd_app", lambda args: calls.append(args) or 0)
    assert cli.main([]) == 0
    assert cli.main(["--sim", "--speed", "5"]) == 0
    assert calls[0].sim is False and calls[1].sim is True and calls[1].speed == 5


def test_serve_and_scan_still_parse():
    args = cli.build_parser().parse_args(["serve", "--sim", "--port", "8123"])
    assert args.func is cli._cmd_serve and args.port == 8123
    assert cli.build_parser().parse_args(["scan", "--sim"]).func is cli._cmd_scan


def test_free_port():
    assert 1024 < free_port() < 65536


def test_free_port_prefers_the_same_port_and_falls_back_when_busy():
    import socket

    port = free_port()
    assert free_port(port) == port  # the same address every start, so the page keeps its storage
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as busy:
        busy.bind(("127.0.0.1", port))
        busy.listen()
        other = free_port(port)
    assert other != port and 1024 < other < 65536
    assert 1024 < APP_PORT < 49152  # outside the range the system hands out on its own


def test_window_geometry_round_trip(tmp_path):
    path = tmp_path / "window.json"
    assert load_geometry(path) == {"width": DEFAULT_SIZE[0], "height": DEFAULT_SIZE[1], "x": None, "y": None}

    class Win:
        width, height, x, y = 1400, 900, 40, 60

    save_geometry(Win(), path)
    assert load_geometry(path) == {"width": 1400, "height": 900, "x": 40, "y": 60}
    path.write_text(json.dumps({"width": 100, "height": 100}))
    assert load_geometry(path)["width"] == MIN_SIZE[0]


def test_files_saves_a_download_where_the_rider_chose(tmp_path):
    from wattdisco.app import Files

    asked = []
    target = tmp_path / "picked.csv"
    files = Files("http://x", lambda name: asked.append(name) or target,
                  fetch=lambda url: (b"second,power\n", 'attachment; filename="wattdisco-compare-1.csv"'))
    assert files.save_file("/api/compare/export.csv") == {"ok": True, "path": str(target)}
    assert asked == ["wattdisco-compare-1.csv"] and target.read_bytes() == b"second,power\n"


def test_files_cancel_and_foreign_paths(tmp_path):
    from wattdisco.app import Files

    files = Files("http://x", lambda name: None, fetch=lambda url: (b"x", ""))
    assert files.save_file("/api/rides/1/export.fit") == {"ok": False, "cancelled": True}
    assert files.save_file("https://evil.example/x")["ok"] is False
    assert not [a for a in dir(files) if not a.startswith("_") and a not in ("save_file", "save_image", "snapshot", "open_data_folder", "open_pictures_folder")]  # all the page can call


def test_files_open_only_the_data_folder_and_save_summary_pictures(tmp_path):
    import base64

    from wattdisco.app import Files

    opened = []
    target = tmp_path / "out.png"
    files = Files("http://x", lambda name: str(target), data_dir=tmp_path / "data", opener=opened.append)
    assert files.open_data_folder() == {"ok": True, "path": str(tmp_path / "data")} and opened == [tmp_path / "data"]
    shows = Files("http://x", lambda name: None, opener=opened.append, pictures_dir=tmp_path / "pics")
    assert shows.open_pictures_folder()["ok"] and opened[-1] == tmp_path / "pics"
    png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 10).decode()
    for name in ("wattdisco-20261127-180000-card.png", "wattdisco-20261127-180000-compare-1920x1080.png",
                 "wattdisco-20261127-180000-this-ride-vs-last-time-20.png"):  # the summary's and enlarged panels' names
        assert files.save_image(name, png)["ok"] is True, name


def test_files_saves_a_picture_the_page_drew_and_nothing_else(tmp_path):
    import base64

    from wattdisco.app import Files

    target = tmp_path / "pic.png"
    asked = []
    files = Files("http://x", lambda name: asked.append(name) or target)
    png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"rest").decode()
    assert files.save_image("wattdisco-sensors-20261128-153618.png", png) == {"ok": True, "path": str(target)}
    assert asked == ["wattdisco-sensors-20261128-153618.png"] and target.read_bytes().startswith(b"\x89PNG")
    assert files.save_image("../../etc/x.png", png)["ok"] is False  # only a plain Watt Disco file name
    assert files.save_image("wattdisco-x.png", base64.b64encode(b"#!/bin/sh").decode())["ok"] is False  # only a PNG
    assert files.save_image("wattdisco-x.png", "%%%")["ok"] is False


def test_window_on_a_missing_display_opens_on_the_main_screen():
    from types import SimpleNamespace as S

    from wattdisco.app import fit_geometry

    laptop = S(x=0, y=0, width=1440, height=900)
    left = S(x=-1920, y=0, width=1920, height=1080)
    saved = {"width": 1920, "height": 1050, "x": -1920, "y": 30}
    # the second display is unplugged: centred on the laptop, no bigger than it
    assert fit_geometry(saved, [laptop]) == {"width": 1440, "height": 900, "x": None, "y": None}
    # still plugged in: kept where it was
    assert fit_geometry(saved, [laptop, left]) == saved
    # no screen list: nothing changes
    assert fit_geometry(saved, []) == saved
    # no saved place: only the size is kept within the screen
    assert fit_geometry({"width": 1200, "height": 800, "x": None, "y": None}, [laptop])["width"] == 1200


def test_snapshot_hands_the_page_a_png_or_says_why_not(tmp_path):
    import base64

    from wattdisco.app import Files

    files = Files("http://x", lambda name: None, data_dir=tmp_path, pictures_dir=tmp_path)
    assert files.snapshot() == {"ok": False, "error": "no snapshot here"}  # a browser, or before the window exists
    files._snap = lambda: b"\x89PNG\r\n\x1a\nrest"
    r = files.snapshot()
    assert r["ok"] and base64.b64decode(r["data"]).startswith(b"\x89PNG")
    files._snap = lambda: (_ for _ in ()).throw(RuntimeError("webkit said no"))
    assert files.snapshot() == {"ok": False, "error": "webkit said no"}
