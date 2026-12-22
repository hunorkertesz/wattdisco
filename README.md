<p align="center">
  <img src="docs/images/icon.png" width="120" alt="Watt Disco icon: a disco ball with a lightning bolt">
</p>

<h1 align="center">Watt Disco</h1>

<p align="center">
  <b>Indoor cycling training, built with AI, by cyclists for cyclists.</b><br>
  Your smart trainer, power meter and heart rate strap over Bluetooth. Structured workouts in ERG or free ride.<br>
  Every sensor recorded, every ride on your own computer.
</p>

<p align="center">
  <a href="https://github.com/hunorkertesz/wattdisco/releases/latest/download/WattDisco-mac.dmg"><b>Download for Mac</b></a>
  &nbsp;·&nbsp;
  <a href="https://github.com/hunorkertesz/wattdisco/releases/latest/download/WattDisco-windows.exe"><b>Download for Windows</b></a>
  <br>
  <sub>Free for noncommercial use · no account · no ads · <a href="#install">how to install</a></sub>
</p>

<p align="center">
  <img src="docs/images/workout-nerd.jpg" alt="Nerd mode during a VO2 max workout: the current power in big numbers with its recent average, the workout chart with power and heart rate drawn so far, the finished intervals with their averages, the target ring, time on target, heart rate, cadence and the difference between two power sources">
</p>
<p align="center"><sub>Nerd mode, in the middle of a VO2 max workout (all pictures show simulated rides)</sub></p>

<p align="center">
  <a href="#nerd-mode">Nerd mode</a> ·
  <a href="#do-your-sensors-agree">Sensor comparison</a> ·
  <a href="#features">Features</a> ·
  <a href="#install">Install</a> ·
  <a href="#while-riding">Keys</a> ·
  <a href="#strava">Strava</a> ·
  <a href="#your-data">Your data and privacy</a> ·
  <a href="#development">Development</a>
</p>

---

## Nerd mode

The standard view stays calm: power, heart rate, cadence, target. Press **N** and the same screen answers the questions
you have in the middle of an interval.

**While you ride**

| You see | It tells you |
|---|---|
| **Target ring** | A dot moves round as your power goes under or over the target; the ±5 % band is marked, and the difference in watts stands inside. |
| **On target** | The share of this interval within ±5 % of the target, so far. |
| **Finished intervals** | Each one's average power, with a tick when it was on target or an arrow when it was over or under. |
| **Recent averages** | Power and heart rate over the last 30 s, 1, 5 or 10 min, next to the live numbers. |
| **Power source ring** | How far your trainer and your power meter are apart right now, with a ±2 % band. |
| **Cadence target** | A line that moves as you pedal slower or faster than the interval asks for. |
| **This interval ±5 W** | Make only the current interval harder or easier (**↑ ↓**), or skip to the next one (**S**). |

**After the ride**

<p align="center">
  <img src="docs/images/summary-nerd.jpg" alt="The nerd view of a ride summary after a VO2 max workout: ten number tiles with their change and trend, the ride chart with a power minus target strip, time in power and heart rate zones, every interval against its target, the deviation from target, and a Sensors panel with the power source difference, one verdict line each for power and heart rate, and left/right balance">
</p>
<p align="center"><sub>The nerd view of a ride summary: one screen, no scrolling</sub></p>

- **Ten tiles with their trend:** weighted power, intensity, training load, variability, time on target, heart rate
  drift, heart rate recovery, torque, watts per heartbeat and an aerobic threshold estimate, each with its change
  against a ride you choose.
- **Heart rate recovery:** how far your heart rate falls in the minute after a hard effort, for the ride and for each
  interval.
- **Your pedal stroke:** average torque on every ride; pedal smoothness and the power phase on a crank dial when your
  power meter sends them over Bluetooth.
- **Power minus target** under the ride chart, so you see where you drifted off.
- **Every interval:** target, average, difference, time on target and left/right balance; enlarged also torque,
  smoothness and heart rate recovery.
- **Deviation from target:** share under, within and over ±5 %, mean, spread, and the longest stretch off target.
- **Sensors:** the difference between your power sources, a one-line verdict for power and heart rate, and the way to
  the full sensor breakdown.
- **Aerobic threshold (DFA α1):** estimated from the beat-to-beat intervals of your strap, when the ride allows it, with a
  plot that explains it. A training estimate, not a medical reading.

Not sure what a number means? **?** explains them all.

## Do your sensors agree?

Two power sources rarely read the same, and an optical heart rate sensor doesn't always follow your heart. Watt Disco
records every sensor you connect, compares them while you ride, and tells you in plain words what it found after the ride.

<p align="center">
  <img src="docs/images/sensors-power.jpg" alt="The sensor breakdown, Power tab, after a VO2 max workout: the verdict that the power meter reads 3.9 % higher than the trainer and that the gap grows with power; both sources over the ride; each second of one against the other with the line B = 1.029 × A + 1.8 W; what the difference does to average, weighted power, best efforts and FTP; the difference in each power zone; the difference per 10 minutes with no drift; and each source's readings, missing seconds, dropouts, spikes, noise, cadence and left/right balance">
</p>
<p align="center"><sub>The power breakdown after a ride: the power meter reads 3.9 % high, and it's the scale, not the zero</sub></p>

**While you ride** (press **C**)
- Every power source and heart rate sensor side by side (up to three of each), with a verdict per card: teal agrees
  within 2 %, yellow is noticeable, pink is worth a check.
- Each sensor's health: readings per second and seconds missing in the last minute.
- The last minute next to the whole ride, cadence from every source, left/right balance, and **Line up lag** to lay
  the lines on top of each other.
- A small warning on the ride screen when power sources drift more than 5 % apart, a sensor misses readings, or an
  optical heart rate sensor starts counting your pedal strokes instead of your heartbeats.

**After the ride: the breakdown**

| Power | Heart rate |
|---|---|
| **Offset or scale:** every second plotted, with the line that fits them. A gap that grows with power is the meter's scale; the same watts at any power is a zero offset, which a zero offset before the ride fixes. | **Following your efforts:** how many seconds each sensor takes to show the rise at the start of a hard interval. Optical sensors are often a few seconds late. |
| **Where they differ:** per power zone and per steady interval, with a ±2 % band. | **Interval by interval:** average and max from each sensor. |
| **Through the ride:** the difference every 10 minutes, so a meter that drifts as it warms up shows. | **Cadence lock:** the minutes a sensor followed your cadence, marked on the chart and left out of the numbers. |
| **What it changes for you:** best efforts and the FTP each source would give. | **What it changes for you:** average, max, drift, watts per beat and time in zones per sensor. |
| **Health:** readings per second, missing seconds, dropouts, spikes, stuck values and noise per source. | **RR intervals:** which sensor sends beat-to-beat intervals, which the aerobic threshold (DFA α1) needs. |

<p align="center">
  <img src="docs/images/sensors-hr.jpg" alt="The sensor breakdown, Heart rate tab: the verdict that the arm band reads 3 s later than the chest strap and followed the cadence for 6 minutes; both sensors over the ride with the cadence-lock minutes shaded; seconds each sensor takes to show half of the rise at each hard start; what the difference does to average, max, drift and watts per beat; interval by interval; cadence lock and RR; and each sensor's health, difference, lag and correlation">
</p>
<p align="center"><sub>The heart rate breakdown: the arm band runs 3 s behind the strap, and for 6 minutes it counted pedal strokes</sub></p>

- **Add .fit:** compare with a bike computer or watch that recorded the same ride. Only its power, heart rate and
  cadence are read, never positions, and it is lined up to the second on its own.
- **Share picture** of either tab, for a forum or a maker's support, and a CSV with every second and the numbers.
- **Every panel enlarges** (⤢) with more detail and what each number means.

## A closer look

**While you ride**

| | |
|---|---|
| <img src="docs/images/workout.jpg" alt="The standard ride view in a VO2 max interval: a large power number, the time left over a bar that empties, the next three intervals as coloured blocks, the workout chart with the ridden part faded, and target, heart rate and cadence below"><br>**Standard:** calm, with the time left and what comes next | <img src="docs/images/workout-big.jpg" alt="Big numbers: power fills the left side, heart rate and cadence stand on the right, target bars under power and cadence, and the workout as a strip at the bottom"><br>**Big numbers:** readable from across the room |
| <img src="docs/images/climb.jpg" alt="Riding Alpe d'Huez: the power number with the road just ahead under it, bending into the next hairpin, the climb's profile coloured by gradient with the rider on it, and the gradient, heart rate and cadence"><br>**Climbs:** the road just ahead, the whole climb below | <img src="docs/images/compare-live.jpg" alt="The live sensor comparison: a trainer and a power meter with their current and mean power, both lines over the last two minutes, and the difference now, in the last minute and over the ride"><br>**Sensor comparison:** both power sources, live |

**Before and after**

| | |
|---|---|
| <img src="docs/images/ready.jpg" alt="The ready screen: this week, form and last ride, Workouts, Climbs and Just ride, filters and search, the chosen workout with its chart, a live check of each sensor, and the ride options"><br>**Ready to ride:** find a workout, check your sensors, start | <img src="docs/images/plan.jpg" alt="A seven-week FTP Builder training plan, three weeks done, with the next session lined up and what it trains"><br>**Training plans** that fit your days and hours |
| <img src="docs/images/summary.jpg" alt="The basic ride summary: one sentence about the ride and what it did to your fitness, eight number tiles with their change, the ride chart, time in zones, best efforts and how it felt"><br>**Ride summary:** what the ride did, in plain words | <img src="docs/images/summary-trend.jpg" alt="The trend of one workout ridden six times: average power up, heart rate down, watts per heartbeat up, and a table of every time"><br>**Trend:** the same workout over the months |
| <img src="docs/images/compare.jpg" alt="A ride against the last time the same workout was ridden: every number and its change, both power curves, interval by interval, and both rides laid over each other"><br>**Compare** a ride with the last time, interval by interval | <img src="docs/images/progress.jpg" alt="Progress over three months: fitness, fatigue and form, the power curve, FTP history and the difference between two power sources across rides"><br>**Progress:** fitness, power curve, FTP and power sources |

## Features

**Ride**
- **ERG and free ride.** The trainer holds the target (FTMS), or you ride a flat road and follow it. Interval changes as a
  step or eased in over 3 s; ERG lets go when cadence drops below 50 rpm, so the cranks never lock.
- **A clean riding view.** Power is the main number, coloured by the zone you are in; heart rate pulses with your beats;
  cadence draws one wave per pedal stroke. The time left is big, over a bar that empties; what you have ridden fades
  back and the current block glows. The menu and the controls only show while you reach for them.
- **Four views, one key apart.** Standard, nerd mode, big numbers to read from across the room, and a live sensor
  comparison. All of them know workouts, climbs and Just ride. On a phone, everything fits one screen.
- **Made for the bike.** 3 · 2 · 1 and beeps before each interval, "Interval 3 done · 284 W · 96 % on target" after it,
  auto-pause when you stop
  pedalling (or start the workout on your first pedal strokes), the screen stays awake, and larger numbers if the
  screen is further away. The next intervals show as coloured blocks, a warning makes its number pulse, and End ride is
  held for a second so a brush against the screen never ends it. A ride cut short by a crash or a power cut can be
  continued where it stopped.
- **Every sensor, recorded.** Trainer and power meter, two heart rate straps, left/right balance, RR intervals and
  battery levels, even the ones that aren't the main source.
- **Do your sensors agree?** A verdict in plain words while you ride and a full breakdown after it, for power and
  heart rate ([more](#do-your-sensors-agree)).
- **Just ride.** No workout and no target: the trainer rides like a flat road, you shift gears, and the ride is
  recorded until you end it.
- **Trainer calibration.** A spin-down over Bluetooth, step by step, for trainers that offer it.

**Train**
- **Workouts.** 50+ built-ins by type (endurance, tempo, sweet spot, threshold, VO2 max, sprints, strength, FTP tests),
  your own in the editor, or imported from `.zwo`, `.erg` and `.mrc` files. Star your favourites, filter by type and
  length, search ("4x8", "vo2"), or browse them all as cards. FTP and weight change right on the ready screen.
- **Training plans.** 17 multi-week plans in five groups: getting started, raising your FTP, top-end power, climbing and
  long days, and events and upkeep. Three questions help you choose. Every plan, week and workout says what it is for and
  how it should feel. Tailored to how many days a week you ride and how long a session can be; pick training days or
  the date of your event if you like. The plan suggests the next session, and an easier, harder or repeated week when your
  rides ask for it. At the end you see what it brought. Copy a plan and change it, or build your own.
- **FTP tests.** Ramp test and 20 min test set your FTP; any ride with a better 20 minutes suggests a new one.

**Workouts and your data**
- **A workout in two questions**: what do you want to train, and how long? Then change it with − and +, or pull the blocks
  on the chart. Intervals are one block (5 × 4:00 hard, 3:00 easy), and the editor says how hard the workout is and warns
  when it asks for more than most riders can hold. Type times and powers your way ("4 min", "90s", "105%"); the name
  follows, unsaved changes wait for you as a draft, and **Save and ride** takes you straight to the start.
- **Write a workout as text**: `10m warmup, 5x(4m @105%, 3m @55%), 10m cooldown` in the editor's As text box, with undo,
  redo and phases you drag along the chart.
- **Back up and restore** your rides, workouts and settings as one file (About › Your data), to keep them or move them
  to another computer.

**Climb**
- **Climbs.** The road's gradient sets the trainer's resistance, as on a real climb (FTMS simulation); your power and
  weight move you up it. Four famous climbs built in (Sa Calobra, Alpe d'Huez, Col du Galibier, Mont Ventoux), or
  your own from a `.gpx` file (only the distance and gradients are kept, never the GPS positions). Difficulty 25–100 %.
- **The road just ahead.** Under the power number, a small picture of the road with its real bends and slope, its
  edges in the gradient's colour, and you as a dot on it. It names what comes
  next: "Hairpin left · 120 m", "▲ 10.4 % · 300 m". The famous climbs come from OpenStreetMap and Copernicus DEM, both
  free open data; the app never goes online for them.
- **Ride against your best.** A ghost of your fastest earlier ride up the same climb, and how many seconds ahead or
  behind you are. Live speed, VAM, W/kg and time to the top in nerd mode.
- **Climb summary.** Time to the top, VAM, W/kg, your best times up each climb, and power by gradient.

**Analyse**
- **Ride summary** in four views: the basics, a nerd dashboard, a side-by-side **compare** with the last time you
  rode the same workout (or any earlier ride, or your 28-day average), and its **trend** over every time you rode it.
  A one-line verdict on top, any panel full window with more detail, and every second's numbers where you point on the
  chart; drag across it to measure a part.
- **What a ride did**, in a few plain sentences from fixed rules: how hard it was, whether your intervals held, and what
  it did to your fitness. Plus your energy reserve above critical power (an estimate), the efforts found in a free ride,
  and cadence against power.
- **Progress.** Fitness, fatigue and form, your power curve and every record you set (5 s, 1 min, 5 min, 20 min, with a
  small celebration after a ride that sets one), your power when tired, time in zones per week, FTP history, critical power and W′, how your two power
  sources drift apart over weeks, and your best time up each climb. Every chart zooms and shows each point.
- **Aerobic threshold from heart rate variability** (DFA α1), from the strap's RR intervals.
- **History** of every ride, by week, with totals for 7 days, 28 days or all time, how each ride felt (1–10) and your
  notes. Search by name, note or month, filter by type, dates, workout or tag (plan, FTP test, notes, not on Strava),
  and sort by load, weighted power, time on target or heart rate recovery; pick a workout to see its best ride. A deleted
  ride can be brought back.
- **Exports:** `.fit` (with an estimated speed and distance, so Strava draws the ride) and a per-second CSV with every sensor
  in its own columns.
- **Pictures.** The summary, a share card, any panel or the ride screen (P) as a picture, the window exactly as you
  see it, like a screenshot. Saved straight into Pictures/Watt Disco.
- **Compare any two rides** from History, and see what each sensor reads before you start.

## Install

Every version is on the [Releases](../../releases) page. This page describes the newest code: parts that are not in the
download yet come with the next version, and you can [run them from source](#run-from-source) today.

| System | File | First start |
|---|---|---|
| macOS 12 or newer, Apple silicon (M1 or later) | [`WattDisco-mac.dmg`](https://github.com/hunorkertesz/wattdisco/releases/latest/download/WattDisco-mac.dmg) | Drag Watt Disco to Applications. The app is not signed yet: System Settings → Privacy & Security → **Open Anyway**, then allow Bluetooth. |
| Windows, 64-bit | [`WattDisco-windows.exe`](https://github.com/hunorkertesz/wattdisco/releases/latest/download/WattDisco-windows.exe) | SmartScreen: **More info** → **Run anyway**. |

Watt Disco opens in its own window, asks for your FTP, weight and max heart rate (or lines up a ramp test), finds
your sensors and reconnects the ones you used last time. Metric or imperial units.
No trainer at hand? **Try with simulated sensors** on the Connect screen rides the whole app with a simulated rider;
those rides stay out of your history.

> **Hardware.** Any smart trainer with Bluetooth FTMS (for ERG), Bluetooth power meters and heart rate straps.
> A KICKR accepts only a few Bluetooth connections at once: connect the power meter and the strap first.

## Run from source

Needs Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run wattdisco          # the app in its own window, real sensors
uv run wattdisco --sim    # simulated trainer, power meter and heart rate straps: no hardware needed
```

<details>
<summary>All commands</summary>

```bash
uv run wattdisco --fullscreen      # full screen, for the bike display
uv run wattdisco serve --sim       # in a browser instead of a window: http://localhost:8000
uv run wattdisco serve --sim --speed 10   # the simulated ride runs 10x faster
uv run wattdisco serve             # browser, real sensors
uv run wattdisco scan              # find sensors, connect, print live power, cadence and heart rate
uv run wattdisco scan --list-only  # only list what is advertising
uv run wattdisco scan --sim        # a fake ride in the terminal
uv run wattdisco --help
```

macOS: the terminal you run this from needs Bluetooth permission (System Settings → Privacy & Security →
Bluetooth). Without it macOS stops the process as soon as scanning starts (exit code 134, no message).
</details>

### While riding

Move the mouse or tap the screen to show the controls; they fade away again on their own.

| Key | Action | Key | Action |
|---|---|---|---|
| Space | pause / resume | + / − | zoom the chart |
| N | nerd mode | F | the whole workout in the chart |
| B | big numbers | ↑ / ↓ | this interval ±5 W (nerd mode) |
| C | sensor comparison | S | skip to the next phase (nerd mode) |
| M | mute / unmute the sound cues (or the speaker, top right) | G | the ghost on a climb, on or off |
| Tab | the menu, hidden while you ride (or the top edge) | P | save the screen as a picture |

## Strava

Press **Upload ride** after a ride, **Connect with Strava** once, and switch on automatic upload if you like. New uploads are
visible to "only you" until you change it. Simulated rides are never uploaded on their own.

The sign-in goes through a small relay (`relay/`, a Cloudflare Worker) that keeps the shared app's secret and never sees
your rides; the rides go straight to Strava. Strava lets a new app connect only a limited number of riders until it
approves more. If the app says the connection is full, save the ride's `.fit` file from its summary and upload it at
`strava.com/upload`: it holds power, heart rate, cadence and the estimated speed and distance.

The app can also use your own Strava API app:

<details>
<summary>Your own Strava API app</summary>

1. Create an API application at <https://www.strava.com/settings/api> and set **Authorization Callback Domain** to
   `localhost`.
2. Copy `.env.example` to `.env` and fill in `STRAVA_CLIENT_ID` and `STRAVA_CLIENT_SECRET`. Running an installed app?
   Put `.env` in the data folder (see [Your data](#your-data)).
3. Restart Watt Disco, finish a ride, press **Upload ride** and **Connect with Strava**. The sign-in is kept in
   `strava_tokens.json` in the data folder (readable only by you) and refreshed automatically.

Your own keys always win over the shared app. `relay/README.md` explains how to set up the relay.
</details>

## Your data

Everything stays on your computer, in your own app folder:

| System | Folder |
|---|---|
| macOS | `~/Library/Application Support/Watt Disco` |
| Windows | `%LOCALAPPDATA%\Watt Disco` |
| Linux | `~/.local/share/Watt Disco` |

Rides (`rides/`, one `.jsonl` per ride with every sample), workouts and climbs, settings, the training plan, your own plans, FTP
history, the Strava sign-in and a log of what the app did (`logs/`). Set `WATTDISCO_DATA` to use another folder.
Something not working? **Copy diagnostics** on the Devices screen shows the app's versions, your devices and the end of
the log, to paste into an [issue](https://github.com/hunorkertesz/wattdisco/issues).

### Privacy

No account, no analytics, no ads, no crash reports: your rides never leave your computer until you
connect Strava. (Once a day the app asks GitHub whether there is a new version; you can turn that off on the About
screen.) Then the app uploads the rides you choose straight to Strava, and only the sign-in goes through
the Watt Disco relay, which stores and logs nothing. Heart rate and the rest of your rides stay local unless you
upload them. Delete the folder above and everything is gone. The details, including the relay and Cloudflare,
are in [`PRIVACY.md`](PRIVACY.md).

## Development

```bash
uv run pytest                      # the tests; everything runs on simulated sensors
```

- [`CLAUDE.md`](CLAUDE.md): what each screen does and the rules the app follows.
- [`ARCHITECTURE.md`](ARCHITECTURE.md): how the code is laid out, the API and the data formats.
- The UI is plain HTML, CSS and JavaScript in `src/wattdisco/web/`, served by FastAPI and shown in a pywebview window.
  All Bluetooth goes through Python (`bleak`).

<details>
<summary>Build the apps</summary>

Every version tag builds both apps on GitHub (`.github/workflows/release.yml`): tests, then `WattDisco-mac.dmg` and
`WattDisco-windows.exe`, attached to a draft release.

```bash
git tag v1.0.0 && git push origin v1.0.0   # the tag must match __version__ in src/wattdisco/__init__.py
```

On your own computer:

```bash
uv sync --group build
uv run pyinstaller packaging/wattdisco.spec --noconfirm   # dist/Watt Disco.app or dist/WattDisco.exe
packaging/make_dmg.sh "dist/Watt Disco.app" WattDisco-mac.dmg   # macOS only
```

Started without a terminal, the app writes its output to `wattdisco.log` in the data folder. Every licence text goes
into the app's `licenses/` folder.
</details>

<details>
<summary>Hardware checklist (before a release)</summary>

- [ ] `wattdisco scan` lists the trainer, power meter and heart rate strap with the right roles
- [ ] Live power, cadence and heart rate once per second, plausible values
- [ ] Stop pedalling: cadence drops to 0 within about 2 s
- [ ] Take off the strap or switch off a sensor: "no data" after 5 s, reconnects when back
- [ ] ERG: "ERG · TRAINER HOLDS … W", and the trainer follows each new target within a few seconds
- [ ] Free ride: resistance drops to a flat-road feel; switching back to ERG takes control again
- [ ] Turn the trainer off and on mid-ride: it reconnects and gets the current ERG target back
- [ ] Devices: rescan finds everything; connect and disconnect per device; roles stick after a restart
- [ ] Power meter zero offset (unclipped, cranks still): the meter answers with an offset
- [ ] Battery levels show for the power meter and the strap; left/right balance shows after a ride
- [ ] Sensor comparison with trainer, power meter and two straps: sensible difference, lag under 2 s, CSV opens
- [ ] Sensor breakdown after that ride: the verdict matches what you know of your meters; Add .fit with a bike computer's file of the same ride lines it up
- [ ] Restart the app: the last devices reconnect on their own, missing ones are named
</details>

## Disclaimer

Watt Disco is not a medical device; ride at your own risk. ERG mode controls your trainer's resistance. Training plans
and estimates (critical power, aerobic threshold) are general guidance, not medical advice.

Not affiliated with or endorsed by Strava, Garmin, Wahoo, TrainingPeaks, Zwift, TrainerRoad or Golden Cheetah. Their
names, and product names such as KICKR, are trademarks of their owners, used here only to name the file formats,
services and hardware that Watt Disco works with. Every other product or company name in this repository, such as
Apple, macOS, Windows, Bluetooth and ANT+, also belongs to its owner.

## Licence

Free for noncommercial use, source available: [PolyForm Noncommercial 1.0.0](LICENSE). You may use, change and share
Watt Disco for yourself, a club, a school or a charity, but not sell it or use it commercially (for example in paid
coaching or a gym) without permission. Whoever gets a copy from you must get the `LICENSE` too.

The bundled fonts and the Python packages keep their own licences, listed in
[`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md); include both files when you share a packaged download.
