# Watt Disco – Architecture

How the code is organised, which way the data flows, and what the server and the files look like. `CLAUDE.md` says what each screen does and the rules the app follows; [`CONTRIBUTING.md`](CONTRIBUTING.md) says how to change something.

## 1. Big picture

```
 Sensors (BLE)            Python backend (one process)                Browser
┌────────────┐   ┌───────────────────────────────────────────┐   ┌──────────────┐
│ KICKR      │   │ ble/ ──► core/bus ──► core/session ──┐    │   │ web pages    │
│ Power mtr  │──►│ (bleak)   (events)    (state, smoothing)│    │   │ live.js      │
│ HR strap   │   │                                       ▼    │   │              │
└────────────┘   │ core/workout (targets, ERG) ──► ble/ftms   │◄─►│ WebSocket    │
                 │ core/recorder ──► export/fit ──► export/strava │ │ + REST       │
                 │ server.py (FastAPI)                          │   └──────────────┘
                 └───────────────────────────────────────────┘
```

Rules that keep it simple:
1. **One direction of data.** Sensors produce samples, samples go on an event bus, everything else listens. Nothing in `core/` imports `bleak`.
2. **Hardware is replaceable.** Real sensors and the simulator both implement the same `SensorSource` interface. Tests and UI work run on the simulator.
3. **The browser is a view.** It only displays state and sends commands. All logic lives in Python.
4. **Raw data is sacred.** Smoothing happens only for display. The recorder stores raw samples from every connected sensor.

## 2. Folder layout

Every module starts with a docstring that says what it is for; this is the map.

```
wattdisco/
├── CLAUDE.md                 product rules, screens, design
├── ARCHITECTURE.md           this file
├── CONTRIBUTING.md           how to run, change and test the app
├── PRIVACY.md                what leaves the rider's computer (kept in step with the code)
├── .github/workflows/        tests.yml: the tests on every push · release.yml: Mac .dmg and Windows .exe per version tag
├── packaging/                PyInstaller spec, launcher, icon, make_dmg.sh, licenses.py (licence texts copied into the app)
├── relay/                    Strava relay (Cloudflare Worker): holds the shared app's client secret, never ride data
├── tools/make_climbs.py      developer tool: builds core/climbs from OpenStreetMap and Copernicus heights
├── src/wattdisco/
│   ├── __main__.py           command line: `wattdisco` (the app window), `serve` (browser), `scan` (terminal), `--sim`
│   ├── app.py                the window: server in a thread, pywebview, size remembered, Save dialogs (`Files`)
│   ├── server.py             create_app: start-up, page redirects, ride routes, the WebSocket
│   ├── ride.py               the ride engine (`Ride`): sensors, player, recorder, plan, uploads, the state the screens get
│   ├── config.py             settings, power and heart rate zones, remembered devices, DATA_DIR
│   ├── models.py             plain data types: samples, Device, Phase, Workout, TrainerCommand
│   ├── awake.py              keeps the screen on while a ride runs
│   ├── console.py            terminal output of `scan`
│   ├── api/                  the other routes, one module per area: devices, data, compare, workouts, training, rides,
│   │                         strava, notes, settings · models.py (what the pages send) · files.py (serves web/, refuses
│   │                         other websites) · common.py
│   ├── ble/                  the only code that knows Bluetooth
│   │   ├── scanner.py        discover devices, roles from the services they advertise, connection order
│   │   ├── heart_rate.py  power.py  ftms.py   read and write each profile's packets
│   │   └── sources.py        BleManager (scan, connect, zero offset, calibration) and LiveSensor (one device, reconnects)
│   ├── sim/simulator.py      SimRider and SimSource: a rider and five sensors that behave like the real ones
│   ├── core/                 the logic; imports neither Bluetooth nor the server
│   │   ├── live ride         bus, clock, sources (SensorSource), session, smoothing, metrics, workout (player, ERG),
│   │   │                     climb, speed, recorder
│   │   ├── after a ride      rides (files and caches), summary, stats, effort, pedal, hrv, sensor_report, compare,
│   │   │                     fit_import, progress, ftp_history
│   │   ├── workouts, plans   workouts (library, % FTP), workout_text, workout_import, workout_notes, climb_import, plans,
│   │   │                     plan_library, plans_before.json (the weeks up to 1.6.3), climbs/ (famous climbs, ODbL)
│   │   └── housekeeping      files (written whole or not at all), net, updates, backup, diagnostics
│   ├── export/               fit.py, csv_export.py, strava.py
│   └── web/                  the pages, shipped inside the package: see section 8
└── tests/                    one test file per area; test_web.py checks the page scripts
```

## 3. Core data types (`models.py`)

- `PowerSample`, `HrSample`, `MetricSample`: one reading of one sensor (`t`, `device_id`, the values). Never changed after they are made.
- `Device`: a sensor or trainer that was found: its name, state, signal, battery, what it can do (`capabilities`) and what it is used for (`roles`).
- `Phase`, `Workout`: a workout to ride, in watts. The library stores workouts as plain dicts in % FTP (`core/workouts.py`); `to_workout` turns one into a `Workout` for the rider's FTP.
- `TrainerCommand` (`erg` + watts, `free`, `sim` + gradient) and `TrainerStatus` (how the trainer took it).

`t` is seconds since the ride started, taken from one monotonic clock on arrival.

## 4. Event bus and session state

- `bus.publish("power", PowerSample)` from the BLE parsers (or the simulator).
- `session.py` subscribes and keeps the latest value per device, applies the chosen main power source and main HR source, and computes smoothed values.
- `recorder.py` subscribes to everything and appends one JSON line per sample.
- `server.py` subscribes to the session and pushes a state snapshot to the browser at 4 Hz. It does not push every raw sample.
- `compare.py` subscribes to all devices. It starts and stops with the ride and skips pauses; `CompareBench.from_ride` rebuilds a finished ride's comparison from the recorded samples (`RideStore.compare`).

## 4b. Recording and ride files

- `core/recorder.py` writes `rides/<YYYYMMDD-HHMMSS>.jsonl` in the data folder from a writer thread: a `meta` line, every raw sample of every sensor (`power`, `hr`, `metric`, `device`, `trainer`), one `tick` per second (workout position, target, mode, main sensor ids, main power/HR/cadence) and an `end` line. `t` is seconds since the ride started.
- `core/summary.py` builds the summary from the file with `core/stats.py`; `core/rides.py` caches it as `<id>.summary.json` and writes `<id>.fit` with `export/fit.py`. Files are written whole or not at all (`core/files.py`), and a damaged summary or sensor report is made again from the recording.
- Sensors keep running between rides. A ride starts from the Ready screen; starting one remembers the connected devices for the next launch.
- A ride the app never stopped (crash, power cut) has no `end` line. At start the newest real ride from the last 24 hours without one is offered on the Ready screen: continue it (the same file is appended to, `ride_start` set so `t` goes on, the player at the last `elapsed`, paused until the rider pedals) or save it as it is (an `end` line at its last second). Starting another ride saves it as it is.
- `<id>.notes.json`: how the ride felt (`rpe` 1–10) and a note. Deleting a ride moves all its files to `deleted/` next to `rides/` (`POST /api/rides/{id}/restore` brings them back); files there go for good after 7 days, at start.

## 5. Server API

REST:
- `GET /api/devices` (found devices with capabilities, active roles, RSSI, remembered, last zero; scanning; auto-connect), `POST /api/scan`, `POST /api/devices/{id}/connect`, `.../disconnect`
- `POST /api/devices/{id}/role` ({roles}: a subset of what the device can do) and `POST /api/main-sensors` (choose main power and HR)
- `POST /api/devices/{id}/zero-offset` (power meters, Cycling Power Control Point 0x2A66), `PUT /api/devices/auto-connect`
- Last used devices, their roles and last zero offset are kept in `devices.json` in the data folder (`config.KnownDevices`) and reconnected at launch
- `GET/PUT /api/settings` (FTP, weight, hr_method, max_hr, lthr, auto_pause, units metric/imperial, setup_done, favourites; a PUT changes only the fields it sends; response includes power and HR zones), `GET /api/zones?ftp=` and `GET /api/hr-zones?method=&reference=` (previews). `/settings.html` and `/testbench.html` redirect to `/zones.html` and `/compare.html`.
- `GET /api/workouts` (library with duration, average, intensity, training load, text, plus phase defaults), `GET /api/workouts/{id}`, `POST /api/workouts`, `PUT /api/workouts/{id}` (a built-in is saved as the rider's copy), `DELETE /api/workouts/{id}`, `POST /api/workouts/{id}/select`
- `/` opens `launch.html` (or the workout mid-ride); `/train` opens the ride or `ready.html`
- `POST /api/ride/start` ({workout_id, mode, smoothing, power_source, ease, wait_for_pedal}, all optional), `POST /api/ride/pause`, `/resume`, `POST /api/ride/stop` (stop writes the summary and the .fit). Auto-pause: 5 ride seconds under 20 W and 20 rpm pause the ride (`auto_paused: "stopped"`), 2 s of pedalling resume it; `wait_for_pedal` starts paused (`"waiting"`). A pause the rider chose is only resumed by the rider; FTP tests never auto-pause. `POST /api/ride/continue`, `POST /api/ride/interrupted/save` (the interrupted ride, see 4b). `GET /api/home` (TRAIN home band: this week or the plan's week, form, last ride)
- `GET /api/rides` (newest first; one history line per ride: headline numbers, sim and FTP-test flags, Strava link; kept in memory until the ride's files change), `GET /api/rides/{id}/summary`, `GET /api/rides/{id}/reserve` (energy reserve with the critical power up to that ride, or why there is none; never cached), `GET /api/rides/{id}/export.fit`, `DELETE /api/rides/{id}` (to `deleted/`), `POST /api/rides/{id}/restore`, `GET/PUT /api/rides/{id}/notes` ({rpe, note})
- Progress: `GET /api/progress` (fitness per day, zone time per week, power curve and power when tired all / 90 / 28 days, FTP history, power sources across rides), `GET /api/ftp-history`, `GET /api/critical-power` (CP and W′ from 3–20 min bests, status ok / few / not_all_out / below_ftp, ramp test suggestion); `PUT /api/settings` takes `ftp_source` and `ride_id` so an FTP change is logged with where it came from. `GET /api/rides/{id}/export.csv`: the whole ride, one row per second, every sensor in its own columns
- Training plan: `GET /api/plans?days=&minutes=` (previews tailored), `POST /api/plan` ({plan, days, minutes, weekdays, event}), `PUT /api/plan/options` ({days, minutes}, from the current week); fitted sessions are workouts with the id `<built-in>--<minutes>m`, made on the fly. `GET /api/plans` (the plans and the active one with each session's status), `POST /api/plan` ({plan}), `DELETE /api/plan`, `POST /api/plan/skip`, `/done` (ridden elsewhere), `/undo`, `/repeat`, `PUT /api/plan/dates` ({weekdays}), `POST /api/plan/adjust` ({how: easier, harder, keep, back}), `GET /api/plan/report`, `GET /api/plans/choose?goal=&days=&experience=`, `POST /api/plans/own`, `PUT` and `DELETE /api/plans/own/{id}`, `GET /api/plan/next`, `GET /api/rides/{id}/plan` (the session a ride ticked off, or why it did not count)
- Sensor comparison of the running ride: `GET /api/compare`, `POST /api/compare/reference` ({kind, id}: which source is A), `GET /api/compare/export.csv` (one row per second). A finished ride: `GET /api/rides/{id}/compare` and `GET /api/rides/{id}/compare.csv` (`?power=&hr=` pick A)
- Strava: `GET /api/strava/status`, `GET /api/strava/connect?return_to=` (redirects to Strava), `GET /api/strava/callback`, `POST /api/strava/disconnect`, `PUT /api/strava/options` (auto-upload, activity type, visibility)
- `POST /api/rides/{id}/upload` (starts a background upload; simulated rides need `allow_sim`), `GET /api/rides/{id}/upload` (status: none, uploading, done, duplicate, error)

WebSocket `/ws`:
- server to browser: `state` (devices, main values, smoothed values, workout position, target, alerts)
- server to browser: `compare` (sensor comparison of the running ride), only to browsers that sent `{cmd: "watch_compare", value: true}`
- browser to server: `{cmd: "set_smoothing" | "set_main_power" | "set_main_hr" | "set_main_cadence" | "set_mode" (erg|free) | "pause" | "resume" | "skip_phase" | "adjust_phase" (steps, ±5 W each, current phase only) | "adjust_workout" (steps, ±2 % each, the rest of the workout)}`

Bus topics: `power`, `hr`, `metric` (MetricSample for extra values, keys in `core/metrics.py`), `device` (sensors); `workout` (player position, 4 Hz); `trainer` (TrainerCommand: erg + watts, or free); `trainer_status` (TrainerStatus from the trainer or the sim).

## 6. Workout player (`workout.py`)

- Pure logic with an injected clock, so it can be tested without waiting.
- Output each second: current phase, seconds left, target watts, next phase.
- In ERG mode it publishes a `trainer` command when the target changes: small ramp steps at most once a second, a new phase's target at once (or, with `ease`, over 3 s).
- Low cadence: below 50 rpm for 2 s, ERG lets go (`free`) so the cranks never lock up; at 60 rpm or more for 2 s it takes hold again, eased in from the rider's current power. No cadence data means it never lets go. `erg_state` (off, holding, easing, released) goes to the screen.
- FTP tests (`Workout.test`): the ramp test goes straight to the cool-down after 4 s under 50 rpm in a step. `stats.ftp_estimate` gives the result (ramp: 75 % of the best minute of the steps; 20 min test: 95 % of the best 20 min; any other ride: 95 % of the best 20 min, only when that beats the FTP). A finished test sets the FTP (never from a simulated ride); the summary shows the result with undo, or the suggestion with a button. `ble/sources.py` passes it to `ftms.FtmsController` (Set Target Power); the simulated trainer obeys it too. The last command is re-sent when a trainer reconnects.
- In free ride mode it sends one `free` command: FTMS indoor bike simulation on a flat road, so the trainer stops holding power. The target is only shown.
- Workout time can run ahead of ride time (skip phase). The chart history uses workout time.
- `WorkoutPlayer.adjustments` holds the rider's per-phase changes (W by phase index). `Position.target` includes them, so ERG, the sim and the recorded target follow; the state's `workout.adjustments` lets the chart draw them.
- Ramps (warm-up, cool-down) interpolate from `watts` to `watts_end`.

## 6b. Another transport (ANT+)

ANT+ is planned, not built: the app is Bluetooth only. A new transport is a package next to `ble/` whose source fits `core/sources.SensorSource` and publishes the same samples on the bus. Nothing in `core/`, the server or the pages has to know where a sample came from.

## 7. Reliability rules for BLE

- Each device runs in its own asyncio task with its own reconnect loop (backoff 1, 2, 5, 10 s).
- If no data arrives for 5 s, mark the device `lost`, publish an alert, keep trying to reconnect.
- Connect the power meter and HR strap before the trainer. The KICKR allows only a few connections.
- Cadence from crank revolutions: use deltas of cumulative revolutions and event time (1/1024 s), handle 16-bit rollover, and treat no change for 2 s as cadence 0.
- Never block the event loop: file writes go through a queue or a thread.

## 8. Frontend structure

- No framework and no build step: plain HTML, CSS and JavaScript modules. One `.html` per screen; a screen with a lot of script has its own `.js`, and its own `.css` when needed.
- Shared by the screens:
  - `theme.css`: colours, sizes, buttons, titles. Every page loads it; sizes and gaps come from its variables.
  - `util.js`: no page elements. `recall` / `remember` (this browser's memory), `api` (a request that throws an error the rider can read), `sendJson`, `saveSettings`, numbers and times as text.
  - `components.js`: page elements: `el`, top strip and tabs, chips, selects, toasts, help cards, zoom, pictures; zone colours.
  - `canvas.js`: what every chart starts from: `fit` (sharp on any screen), `font`, the palette.
  - `charts.js`: the workout chart, previews and live traces. `units.js`: metric or imperial. `live.js`: the WebSocket.
  - `transitions.js`: the fade between screens.
- The ride: `ride-view.js` (phase bar, 3 · 2 · 1, finished intervals), `dock.js` (controls and keys), `road.js` (climbs), `sound.js`.
- The summary: `summary.js` puts it together; `summary-base`, `-changes`, `-compare`, `-feel`, `-insights`, `-nerd` and `-trend` are its parts.
- The editor: `editor.js`, with its logic in `workout-blocks.js` (no page needed, so it is tested). The plans: `plan.js`, `plan-build.js`.
- `live.js` keeps one state object updated by the WebSocket and calls `render(state)` on the page.
- Charts are drawn on canvas in `charts.js`. The workout chart takes the workout plus the recorded power and HR series.
- Neon rules live only in `theme.css` (tokens, glow, buttons, straight titles). The workout data area uses a `.clean` scope with its own palette.
- `sound.js`: cues as Web Audio tones (no sound files): ticks in the last 3 s of a phase, a tone at the next one, three notes at the end, on the workout, big and compare screens; a 3-2-1 count-in on the ready screen. Muted with the speaker in the top strip, M, or on the ready screen (`settings.sound`, so it outlives the window). Silent until the rider clicks, taps or presses a key in that window, when the ride clock is sped up (`--speed` above 1), and as soon as the page closes.
- `units.js`: metric or imperial display (speed, distance, weight); stored values stay metric.
- Keep-awake: `awake.py` holds the display on while a ride runs (macOS `caffeinate`, Windows `SetThreadExecutionState`); in a browser the pages ask for a screen wake lock.

## 8b. Desktop app window and start-up flow

- `wattdisco` (no arguments) starts the FastAPI server on a free local port in a background thread and opens a native window with `pywebview` pointing at it. No browser bar, no tab. Closing the window stops the app cleanly (stop recording, disconnect sensors).
- `wattdisco serve` runs only the server, for development in a normal browser.
- Start-up flow: window opens on `launch.html` (logo, tagline). Meanwhile Python starts the Bluetooth scan and reconnects the last used devices. After about 2 seconds, or when the scan is ready, the page moves on to `connect.html` (on the very first start to `setup.html` first: units, FTP or "start with a ramp test", weight, max heart rate). Then sensors, ready, workout, summary, upload, as in the screens.
- Navigation is page to page inside the one window. State lives in Python, so a page reload never loses the ride.
- Window: fixed minimum size, remembers size and position, optional full screen for the bike display.
- Known caveat: pywebview uses the system web view (WebKit on macOS). Check that Web Bluetooth is NOT needed, since all Bluetooth goes through Python (it does).
- Later, packaging into a double-click app: PyInstaller or briefcase builds `Watt Disco.app` for macOS (and an .exe for Windows). Bluetooth permission text goes into the app's `Info.plist`.

## 9. Testing

- Everything runs without hardware: `uv run pytest`. Parsers get known bytes, the player and the statistics run on a `ManualClock`, the server tests use the simulator and a temporary data folder.
- `test_web.py` reads the page scripts: every import exists and is used, and every id a page's script looks up is on the page. `test_editor_blocks.py` runs the editor's logic in Node or the Mac's own JavaScript.
- The hardware checklist in `README.md` is for a release.

## 10. Decisions

- FIT writing library: `fit-tool` (BSD-3-Clause, reads and writes FIT activity files; tests read every export back). It replaced `garmin-fit-sdk`; Garmin's decoder reads the files without errors.
- Packaging: PyInstaller (`packaging/wattdisco.spec`): a folder .app in a .dmg on macOS (Apple silicon, unsigned, Bluetooth usage text in Info.plist), one .exe on Windows. Built by `.github/workflows/release.yml` for each `v*` tag. Every bundled package's licence, Python's and the runtime's C libraries' go into the app's `licenses/` folder (`packaging/licenses.py`; the build fails on a package without one).
- Storage: files in the data folder are enough for now. Move to SQLite only if listing rides gets slow.
