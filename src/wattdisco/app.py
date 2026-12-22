"""Watt Disco in its own window.

The server runs on a free local port in a background thread; pywebview shows it in
a native window (WebKit on macOS). Closing the window stops the server, which saves
a running ride and disconnects the sensors. All Bluetooth stays in Python.
"""

import base64
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

from wattdisco.awake import KeepAwake
from wattdisco.config import DATA_DIR, ENV_FILE, LEGACY_DATA_DIR, PICTURES_DIR, KnownDevices, adopt_legacy_data, load_settings
from wattdisco.core.clock import Clock
from wattdisco.core.workouts import default_workout
from wattdisco.export.strava import Strava, load_keys
from wattdisco.server import Ride, create_app

WINDOW_FILE = "window.json"
DEFAULT_SIZE = (1280, 848)
MIN_SIZE = (520, 520)  # small enough to share the screen side by side with another window
START_TIMEOUT = 15.0
# The window's page keeps its own preferences (help seen, nerd mode, zoom, text size) in browser storage,
# which belongs to one address. So the app asks for the same port every time, and takes any free one only
# when that is busy (then those preferences start fresh for this run).
APP_PORT = 38517


def build_ride(sim: bool, speed: float = 1.0, scan_seconds: float = 10.0, smoothing: str = "3s") -> Ride:
    """Everything the server needs: sensors (real or simulated), settings, Strava, last devices."""
    if adopt_legacy_data():
        print(f"Watt Disco now keeps rides and settings in {DATA_DIR}")
        print(f"(copied from {LEGACY_DATA_DIR}, which is left as it was and no longer used)")
    settings = load_settings()
    workout = default_workout(settings.ftp)
    known = KnownDevices(DATA_DIR)
    reconnect = known.ids if known.auto_connect else []  # last used devices, connected at launch
    real_source = None  # how demo mode gets back to Bluetooth; none when the app started with --sim
    if sim:
        from wattdisco.sim.simulator import SimSource

        source = SimSource(workout, connect=reconnect)
        clock = Clock(speed=speed)
    else:
        from wattdisco.ble.sources import BleManager

        source = BleManager(wanted=reconnect, scan_seconds=scan_seconds)
        clock = Clock()

        def real_source():
            return BleManager(wanted=known.ids if known.auto_connect else [], scan_seconds=scan_seconds)
    strava = Strava(load_keys(ENV_FILE), DATA_DIR)
    if not strava.configured:
        print("Strava upload off: no shared Strava app in this version; add your own keys to .env (see README)")
    return Ride(
        source, workout, clock, smoothing=smoothing, settings=settings,
        workout_factory=default_workout, strava=strava, known=known, autostart=False, awake=KeepAwake(),
        real_source=real_source,
    )


def free_port(preferred: int = 0) -> int:
    """`preferred` when it is free, else any free port."""
    for port in ((preferred, 0) if preferred else (0,)):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # as the server does: a just-closed run is no reason to move
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                continue
            return s.getsockname()[1]
    raise OSError("no free port")


def load_geometry(path=DATA_DIR / WINDOW_FILE) -> dict:
    """Last window size and position, or the default size."""
    try:
        g = json.loads(path.read_text())
        width, height = max(MIN_SIZE[0], int(g["width"])), max(MIN_SIZE[1], int(g["height"]))
        x = None if g.get("x") is None else int(g["x"])
        y = None if g.get("y") is None else int(g["y"])
        return {"width": width, "height": height, "x": x, "y": y}
    except (OSError, ValueError, KeyError, TypeError):
        return {"width": DEFAULT_SIZE[0], "height": DEFAULT_SIZE[1], "x": None, "y": None}


def fit_geometry(geometry: dict, screens: list) -> dict:
    """The saved place kept only where a connected screen shows the window's title bar, and the size kept within that
    screen. A window last closed on a display that is no longer connected opens centred on the main screen instead
    (macOS can't open a window where no screen is: pywebview fails on it)."""
    g = dict(geometry)
    screens = [s for s in screens if getattr(s, "width", 0) > 0 and getattr(s, "height", 0) > 0]
    if not screens:
        return g
    home = screens[0]
    if g["x"] is not None and g["y"] is not None:
        bar_x, bar_y = g["x"] + min(100, g["width"] // 2), g["y"] + 20  # a point on the title bar
        home = next((s for s in screens if s.x <= bar_x < s.x + s.width and s.y <= bar_y < s.y + s.height), None)
        if home is None:
            home = screens[0]
            g["x"] = g["y"] = None
    g["width"] = max(MIN_SIZE[0], min(g["width"], home.width))
    g["height"] = max(MIN_SIZE[1], min(g["height"], home.height))
    return g


def _screens() -> list:
    try:
        import webview

        return list(webview.screens)
    except Exception:  # noqa: BLE001 - no screen list: keep the saved place
        return []


def save_geometry(window, path=DATA_DIR / WINDOW_FILE) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"width": window.width, "height": window.height, "x": window.x, "y": window.y}))
    except (OSError, AttributeError, TypeError):
        pass  # not worth failing the close over


class Files:
    """Saves the app's own downloads (.fit, comparison CSV, the share picture) through a native Save dialog.

    In the window a download link would open the file in place, with no way back, so
    the page hands the link to Python instead: Python fetches it from the local server
    and writes it where the rider chose. Exposed to the page as window.pywebview.api.
    """

    def __init__(self, base_url: str, ask_path, fetch=None, data_dir: Path = DATA_DIR, opener=None,
                 pictures_dir: Path = PICTURES_DIR) -> None:
        # Private names: pywebview exposes every public attribute to the page.
        self._data_dir = data_dir
        self._pictures_dir = pictures_dir
        self._open = opener or _show_folder
        self._base_url = base_url
        self._ask_path = ask_path  # (suggested filename) -> chosen path or None
        self._get = fetch or self._fetch
        self._snap = None  # () -> PNG bytes of the window's page, set once the window exists (mac_snapshot)

    def _fetch(self, url: str) -> tuple[bytes, str]:
        with urllib.request.urlopen(url, timeout=30) as r:
            return r.read(), r.headers.get("Content-Disposition", "")

    def save_file(self, path: str) -> dict:
        if not path.startswith("/api/"):  # only the app's own downloads
            return {"ok": False, "error": "not a Watt Disco download"}
        try:
            data, disposition = self._get(self._base_url + path)
        except OSError as e:
            return {"ok": False, "error": str(e)}
        found = re.search(r'filename="?([^";]+)"?', disposition)
        name = found.group(1) if found else Path(path.split("?")[0]).name
        target = self._ask_path(name)
        if not target:
            return {"ok": False, "cancelled": True}
        try:
            Path(target).write_bytes(data)
        except OSError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "path": str(target)}

    def save_image(self, name: str, data_b64: str) -> dict:
        """A picture the page drew itself (the sensor comparison's share picture): a .png, saved where the rider chose."""
        if not SHARE_NAME.match(name or ""):
            return {"ok": False, "error": "not a Watt Disco picture"}
        if len(data_b64 or "") > MAX_IMAGE_B64:
            return {"ok": False, "error": "picture too large"}
        try:
            data = base64.b64decode(data_b64, validate=True)
        except (ValueError, TypeError):
            return {"ok": False, "error": "not a picture"}
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            return {"ok": False, "error": "not a picture"}
        target = self._ask_path(name)
        if not target:
            return {"ok": False, "cancelled": True}
        try:
            Path(target).write_bytes(data)
        except OSError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "path": str(target)}


    def snapshot(self) -> dict:
        """The window's page as a PNG, taken by the system as a screenshot would be (what is on screen, at the
        display's pixel density). Only the app window can do this; a browser draws the picture in the page instead."""
        try:
            data = (self._snap or (lambda: None))()
        except Exception as e:  # noqa: BLE001 - a failed picture must never break the ride
            return {"ok": False, "error": str(e)}
        if not data:
            return {"ok": False, "error": "no snapshot here"}
        return {"ok": True, "data": base64.b64encode(data).decode()}

    def open_data_folder(self) -> dict:
        """Show the data folder (rides, workouts, settings) in Finder or Explorer. Only that folder, nothing else."""
        try:
            self._data_dir.mkdir(parents=True, exist_ok=True)
            self._open(self._data_dir)
        except OSError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "path": str(self._data_dir)}


    def open_pictures_folder(self) -> dict:
        """Show the folder the pictures are saved in (they are saved there without asking)."""
        try:
            self._pictures_dir.mkdir(parents=True, exist_ok=True)
            self._open(self._pictures_dir)
        except OSError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "path": str(self._pictures_dir)}


def mac_snapshot(window, timeout: float = 10.0) -> bytes | None:
    """macOS: the window's web view as a PNG, through WebKit's own snapshot (exactly what is on screen, every chart
    and canvas included, at the screen's pixel density). None where it can't be taken."""
    if sys.platform != "darwin":
        return None
    from AppKit import NSBitmapImageFileTypePNG, NSBitmapImageRep
    from PyObjCTools import AppHelper
    from webview.platforms.cocoa import BrowserView

    view = BrowserView.instances.get(window.uid)
    if view is None:
        return None
    done, out = threading.Event(), {}

    def handler(image, error):
        if image is not None and error is None:
            cg = image.CGImageForProposedRect_context_hints_(None, None, None)[0]
            rep = NSBitmapImageRep.alloc().initWithCGImage_(cg)
            out["png"] = bytes(rep.representationUsingType_properties_(NSBitmapImageFileTypePNG, {}))
        done.set()

    AppHelper.callAfter(lambda: view.webview.takeSnapshotWithConfiguration_completionHandler_(None, handler))
    if not done.wait(timeout):
        return None
    return out.get("png")


def _show_folder(path: Path) -> None:
    if sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    elif sys.platform == "win32":
        os.startfile(str(path))  # noqa: S606 (a folder of the app's own)
    else:
        subprocess.Popen(["xdg-open", str(path)])


SHARE_NAME = re.compile(r"^wattdisco-[A-Za-z0-9-]{1,60}\.png$")
MAX_IMAGE_B64 = 20_000_000  # about 15 MB of PNG


def ask_save_path(window, name: str) -> str | None:
    import webview

    chosen = window.create_file_dialog(webview.FileDialog.SAVE, directory=str(Path.home() / "Downloads"), save_filename=name)
    if isinstance(chosen, (list, tuple)):
        chosen = chosen[0] if chosen else None
    return chosen or None


def version_check(sim: bool):
    """The once-a-day look for a newer version; never with simulated sensors (tests, development)."""
    from wattdisco import __version__
    from wattdisco.core.updates import Updates

    return None if sim else Updates(DATA_DIR / "update.json", __version__)


def run_window(sim: bool = False, speed: float = 1.0, scan_seconds: float = 10.0, smoothing: str = "3s",
               fullscreen: bool = False) -> int:
    import uvicorn
    import webview

    ride = build_ride(sim, speed, scan_seconds, smoothing)
    port = free_port(APP_PORT)
    server = uvicorn.Server(uvicorn.Config(create_app(ride, warm=True, local_only=True, updates=version_check(sim)), host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, name="wattdisco-server", daemon=True)
    thread.start()
    deadline = time.monotonic() + START_TIMEOUT
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            print("Watt Disco could not start its local server")
            return 1
        time.sleep(0.05)

    print(f"Watt Disco running at http://127.0.0.1:{port}  ({'simulated sensors' if sim else 'Bluetooth'})")
    geometry = fit_geometry(load_geometry(), _screens())
    window = None
    files = Files(f"http://127.0.0.1:{port}", lambda name: ask_save_path(window, name), pictures_dir=ride.pictures_dir)
    window = webview.create_window(
        "Watt Disco", f"http://127.0.0.1:{port}/", width=geometry["width"], height=geometry["height"],
        x=geometry["x"], y=geometry["y"], min_size=MIN_SIZE, background_color="#070B0A", fullscreen=fullscreen,
        js_api=files,
    )
    files._snap = lambda: mac_snapshot(window)
    window.events.closing += lambda: save_geometry(window)
    # Not private: keep the page's own preferences (zoom, nerd mode, metric tiles) between runs.
    webview.start(private_mode=False, storage_path=str(DATA_DIR / "webview"))

    server.should_exit = True  # window closed: stop the server, which saves a running ride
    thread.join(timeout=START_TIMEOUT)
    return 0
