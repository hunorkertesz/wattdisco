# Privacy

Watt Disco is built so that your training data stays with you. This page explains what the app keeps, what
leaves your computer, and when.

**Short version:** no account, no analytics, no ads, no crash reports. Your rides stay in a folder on your computer.
They leave it only when you connect Strava, and then only to Strava (the sign-in goes through the Watt Disco relay
described below). Once a day the app asks GitHub whether there is a new version; that request says nothing about
you or your rides, and you can turn it off.

## Who is responsible

For the Strava relay and this project: **Hunor Kertesz**, [wattdisco@pm.me](mailto:wattdisco@pm.me).
The app itself runs only on your computer; the project never receives your rides or settings.

## What the app keeps on your computer

Everything is in your own app folder (macOS `~/Library/Application Support/Watt Disco`, Windows
`%LOCALAPPDATA%\Watt Disco`, Linux `~/.local/share/Watt Disco`, or the folder set with `WATTDISCO_DATA`):

| What | Why |
|---|---|
| Rides: every sample from your sensors (power, cadence, heart rate and beat-to-beat intervals, left/right balance, the pedal stroke's peak torque and crank angles, temperature where a sensor sends it), the workout, your FTP and weight at the time; on a climb also the virtual distance, height, speed and gradient each second | The ride summary, the sensor comparison, history, progress and the files you export |
| Settings: FTP, weight, heart rate zones, units, favourites, sound on or off. If the file is ever damaged, a copy is kept as `settings.broken.json` | Zones and targets |
| Training plan progress, with the training days and the event date if you pick any, and copies of your own workouts in it; the plans you make yourself (`plans/`) | Suggesting the next session and the day for it |
| FTP history, how each ride felt and your notes | Progress and history, and suggesting an easier or harder week of a plan |
| Workout changes you have not saved yet, and small choices such as watts or % (in the storage of the app's own window, or of your browser if you use Watt Disco there) | Nothing is lost when you leave the workout editor; a draft goes when you save or discard it |
| Climbs you import from a GPX file: their name, distance and gradients only. The GPS positions in the file are not kept | Riding that climb |
| A .fit file you add to a ride's sensor comparison (from a bike computer or watch that recorded the same ride): each second's power, heart rate and cadence with its time, and the file's name, in `<ride>.import.jsonl` next to the ride. Positions, speed, distance and everything else in the file are never read or kept; **Remove .fit** deletes it | Comparing your sensors with that device (it shows in the comparison, its CSV and its share picture). It never goes into the ride's summary, its .fit, its ride CSV or a Strava upload |
| Your devices: their names and Bluetooth or ANT+ ids, roles, last zero offset, when the trainer was last calibrated | Reconnecting them next time |
| The Strava sign-in (`strava_tokens.json`, readable only by your user account; in the iPhone, iPad and Mac App Store app it is in the Keychain instead) | Uploading rides |
| Pictures you take (**Picture** on the ride screen, **Save picture** on the summary, an enlarged panel, the sensor breakdown): PNG files of what was on screen, saved straight into your Pictures folder (`Pictures/Watt Disco`) without asking; on iPhone and iPad in the app's own Pictures folder, which the Files app shows under Watt Disco | Adding to a Strava activity or sharing yourself; the app never sends them anywhere |
| The look for new versions (`update.json`): on or off, the newest version and when it was last asked | Asking at most once a day |
| Backups you make (**Back up…** on the About screen): one .zip, saved where you choose, with your rides, workouts, settings, FTP history, plan and your own plans. The Strava sign-in and your devices are never in it. Before a **Restore…**, the data as it was is saved in `backups/` | Keeping your data, or moving it to another computer |
| Deleted rides, in `deleted/`, for 7 days | So a delete can be undone; after that they are removed for good |
| A log of what the app did (`logs/`, at most about 4 MB): app start, devices found, connected or lost, trainer problems, rides started and ended, failed uploads. No sensor values, sign-ins or anything you type | Finding a problem. **Copy diagnostics** on the Devices screen shows it with the app and system versions and your device names; it is only copied for you to paste into a bug report, never sent by the app |

Heart rate counts as health data. It never leaves your computer unless you upload a ride to Strava.

The app's screen is a local web page served on `127.0.0.1`, which only your own computer can reach. Requests
from other websites open in your browser are refused. Fonts and images are bundled with the app; no
page loads anything from the internet. Bluetooth and ANT+ only talk to your sensors.

**To delete everything:** quit the app and delete the folder above. To delete one ride: the × in History (or
Discard on its summary); it is gone for good after 7 days, or at once if you also empty `deleted/`.

## Strava (only if you connect it)

- **Connecting:** you sign in on Strava's own page and allow Watt Disco to **read your profile and upload
  activities** (scopes `read` and `activity:write`). The app never sees your Strava password.
- **Uploading:** when you press Upload (or switch on automatic upload), the app sends that ride's `.fit` file
  straight to Strava: power, heart rate, cadence and estimated speed and distance, with the workout's name and a short description
  of it. New
  uploads are visible to "only you" until you change that in the app or on Strava.
- **What the app reads back:** your Strava name and id (to show who is connected) and the upload's status with the
  activity's number (for the "View on Strava" link). It never reads your other activities.
- **Disconnecting:** "Disconnect" in the app revokes the access on Strava and deletes the sign-in from your
  computer. The activity number stays next to your own ride file until you delete that ride. Rides
  already uploaded stay on Strava; delete them there if you want. You can also withdraw access at any time on
  Strava (Settings → My Apps).
- Strava records how apps use its interface (for example when an upload is sent). What Strava does with that and with
  your data is covered by [Strava's privacy policy](https://www.strava.com/legal/privacy).

## The Watt Disco relay (Strava sign-in only)

Strava's sign-in needs a secret key that a downloaded app can't keep safe. That key lives in a small relay, a
Cloudflare Worker run by this project. It is used only for the sign-in, for renewing it every few hours, and to
withdraw the access on Strava when you disconnect:

- **What passes through:** the one-time sign-in code from Strava, or the renewal token (to renew it, or to revoke it
  when you press Disconnect). The relay adds the secret
  key, asks Strava, and passes back the access tokens and your Strava id and name.
- **What it keeps:** nothing. It has no database and writes no logs. Your rides never go through it; the app
  uploads them straight to Strava.
- **Cloudflare:** the relay runs on Cloudflare (Cloudflare, Inc., USA; certified under the EU–US Data Privacy
  Framework). Like any web service, Cloudflare processes your IP address and the time of the request to deliver
  it and to protect against abuse. See Cloudflare's privacy policy.
- **Why (GDPR):** to provide the Strava connection you asked for (Art. 6(1)(b) GDPR).
- **Without the relay:** if you use your own Strava API keys (see the README), the app talks to Strava directly and
  the relay is not used at all.

## Looking for a new version (Mac and Windows download only)

- **What happens:** at most once a day, when the Ready or About screen opens, the app asks GitHub for the project's
  latest release and shows a notice if it is newer than yours. Nothing is downloaded or installed.
- **What is sent:** a plain request with the name "WattDisco". No version, no id, nothing about you or your rides.
- **GitHub:** like any web service, GitHub (GitHub, Inc., USA) sees your IP address and the time of the request. See
  [GitHub's privacy statement](https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement).
- **Why (GDPR):** so you hear about fixes to an app that does not update itself (legitimate interest, Art. 6(1)(f) GDPR).
- **Turning it off:** Zones → About → **Turn off**. The app then never asks.
- The iPhone, iPad and Mac App Store app never asks: the App Store updates it.

## Your rights

You can ask what the project holds about you, and to correct or delete it, at [wattdisco@pm.me](mailto:wattdisco@pm.me). Because the app
keeps your data on your own computer and the relay stores nothing, there is usually nothing to look up: your data
is in the folder above, and on Strava if you uploaded it. You can also complain to a data protection authority.

## Changes

If this page changes, the new version is published here, with every change in the project's history.
