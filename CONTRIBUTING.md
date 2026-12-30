# Changing Watt Disco

You need Python 3.12 and [uv](https://docs.astral.sh/uv/). No trainer, no sensors: everything runs on simulated ones.

```bash
uv sync
uv run wattdisco serve --sim --speed 10   # http://localhost:8000, a ride ten times faster than real time
uv run pytest                             # all tests, under a minute
uvx ruff@0.14.0 check                     # unused code, import order, common mistakes
```

Rides and settings go to your own data folder, also with `--sim`. To keep them apart while you work, give the app another
one: `WATTDISCO_DATA=/tmp/wd uv run wattdisco serve --sim`.

A page is read again on every load, so for HTML, CSS and JavaScript just reload the browser. After a change in Python,
start the server again.

## Find your way

[`ARCHITECTURE.md`](ARCHITECTURE.md) has the map of the folders, the routes and the file formats.
[`CLAUDE.md`](CLAUDE.md) says what each screen does and why. In short:

```
ble/ or sim/  ──samples──►  core/bus  ──►  core/session   the latest values, for the screens
                                      ──►  core/recorder  every raw sample, to a file
core/workout  ──targets──►  core/bus  ──►  ble/ftms       the trainer
ride.py holds these together; server.py and api/ let the pages in web/ see and steer them
```

- A sensor reading is a `PowerSample`, `HrSample` or `MetricSample` (`models.py`). `t` is always seconds on the ride's clock.
- A workout is stored in % FTP (a plain dict, `core/workouts.py`) and ridden in watts (`Workout`, made by `to_workout`).
- A ride is one file of raw samples. Its summary, sensor report and .fit are worked out from that file and can always be
  made again.

## Rules that keep it working

- **The live path never waits.** No file or network access in a Bluetooth callback, in `Ride._tick` or in the WebSocket
  loop: use `asyncio.to_thread`.
- **The recording stays raw.** Smoothing and rounding are for the screen.
- **`core/` knows neither Bluetooth nor the server.** Time comes in as `now`, so a test can ride an hour in a moment.
- **Files are written whole or not at all** (`core/files.write_atomic`), and a damaged one never stops the app.
- **Stored values are metric.** Only the pages show miles, feet and pounds (`web/units.js`).
- **Nothing leaves the computer** except what [`PRIVACY.md`](PRIVACY.md) lists. A new request or stored field changes that
  file in the same commit.
- **New packages, fonts and images** must be free and allow this app's licence (no GPL).
- Comments say why, not what. A module starts with what it is for.

## How to

**Add a built-in workout.** Add an entry to `BUILTIN` in `core/workouts.py`, in % FTP, and its text to
`core/workout_notes.py`. Its duration, load and colours follow.

**Add a route.** Put it in the module for its area in `api/` (inside `add_routes`), and what the page sends in
`api/models.py`. Raise `HTTPException` with a `detail` the rider can read: the pages show it as it is. Work that reads
files goes through `asyncio.to_thread`.

**Add a number to the ride summary.** Work it out in `core/stats.py` (plain lists, one value per second, `None` where there
is none), add it in `core/summary.py` and raise `SUMMARY_VERSION`, so the summaries of old rides are made again. Then show it
in `web/summary*.js`.

**Add a live value.** Describe it in `CATALOG` in `core/metrics.py` and publish `MetricSample`s with its key on the bus. It
then shows up under "+ Metric" and is recorded.

**Add a sensor or another way to connect one.** Read its packets in a module of its own (see `ble/heart_rate.py`: bytes in,
a dataclass out, `ValueError` for anything unreadable) and test it with real packets written down as bytes. A whole new
transport is a class that fits `SensorSource` in `core/sources.py`.

**Add a page.** Copy the head of a small one (`web/zones.html`), call `renderStrip`, and use what `theme.css`,
`components.js` and `util.js` offer before writing your own: `api()` for requests, `el()` for elements, `fit()` for canvases,
`recall` and `remember` for the browser's memory. It has to fit 1280 × 800 without scrolling and work down to 520 px wide.

**Add a plan.** Its weeks go in `core/plan_library.py`; the tests check that each session exists.

## Before you send it

1. `uv run pytest` and `uvx ruff@0.14.0 check` are clean. A fixed bug has a test that failed before.
2. You have looked at the changed screen with `--sim`, also in a narrow window.
3. One change per commit, with a message that says what is different for the rider.

GitHub runs the tests on Windows for every push and pull request, and on macOS and Windows before every release.
