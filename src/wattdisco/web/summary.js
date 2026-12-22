// The ride summary screen: loads the ride, draws the basic view and puts the other parts together.
import { drawSummaryChart } from "/charts.js";
import { chipGroup, effortColor, el, fmtClock, getZoneTops, neonSelect, renderStrip, savePicture, saveScreen, zoneColor, zoomButton } from "/components.js";
import { $, accent, duration, num, progressData, rideRows, shortDay } from "/summary-base.js";
import { drawCharts, setupCompare } from "/summary-changes.js";
import { askAfterRide, feel, openFeelPop, renderFeel, showFeelAsk, skippedToday } from "/summary-feel.js";
import { renderDid, renderFade, setupBests, setupCadence, setupReserve } from "/summary-insights.js";
import { nerdHelp, renderAet, renderDrift, renderHrr, renderNerd, renderSensorVerdicts } from "/summary-nerd.js";
import { drawTrend, setupTrend } from "/summary-trend.js";
import { distance, distanceUnit, imperial, speed, speedUnit } from "/units.js";

renderStrip($("strip"), { active: "train" });

async function load() {
  const params = new URLSearchParams(location.search);
  let id = params.get("ride");
  if (!id) {
    const rides = await (await fetch("/api/rides?include_sim=true")).json();
    id = rides[0]?.id;
  }
  if (!id) { $("empty").hidden = false; return null; }
  const r = await fetch(`/api/rides/${encodeURIComponent(id)}/summary`);
  if (!r.ok) { $("empty").hidden = false; return null; }
  return r.json();
}

function renderBasic(s) {
  $("duration").textContent = duration(s.duration);
  $("avg-power").textContent = num(s.basic.avg_power);
  $("avg-hr").textContent = num(s.basic.avg_hr);
  $("max-hr").textContent = num(s.basic.max_hr);
  $("avg-cad").textContent = num(s.basic.avg_cadence);
  $("avg-speed").textContent = num(speed(s.basic.avg_speed_kmh), 1);
  $("distance").textContent = num(distance(s.basic.distance_km), 1);
  $("energy").textContent = num(s.basic.work_kj);
  $("speed-unit").textContent = speedUnit();
  $("distance-unit").textContent = distanceUnit();
  accent("avg_power", s.basic.avg_power, s.ftp);
  if (s.climb) renderClimbTiles(s);

  const used = s.zones.filter((z) => z.seconds > 0);
  $("zonebar").replaceChildren(...used.map((z) =>
    el("span", { style: `flex:${z.seconds};--zone:${zoneColor(z.n)}`, title: `Z${z.n} ${z.name} ${duration(z.seconds)}` })));
  $("legend").replaceChildren(...used.map((z) =>
    el("span", { class: "mono", style: `--zone:${zoneColor(z.n)}` }, el("i"), `Z${z.n} ${z.name} ${duration(z.seconds)}`)));
  const tops = getZoneTops();
  const total = s.zones.reduce((a, z) => a + z.seconds, 0) || 1;
  const watts = (n) => {
    const lo = n === 1 ? 0 : Math.round(tops[n - 2] * s.ftp) + 1;
    return n > tops.length ? `${lo}+ W` : `${lo}–${Math.round(tops[n - 1] * s.ftp)} W`;
  };
  $("zone-detail").replaceChildren(
    el("thead", {}, el("tr", {}, ...["Zone", "Watts", "Time", "Share", ""].map((t) => el("th", { class: "mono", scope: "col", text: t })))),
    el("tbody", {}, ...s.zones.map((z) => el("tr", { style: `--zone:${zoneColor(z.n)}` },
      el("td", {}, el("i", { class: "zone-dot" }), `Z${z.n} ${z.name}`),
      el("td", { text: watts(z.n) }),
      el("td", { text: z.seconds ? duration(z.seconds) : "--" }),
      el("td", { text: `${Math.round((z.seconds / total) * 100)} %` }),
      el("td", { class: "bar-cell" }, el("span", { class: "share-bar", style: `width:${(z.seconds / total) * 100}%` }))))));
}

// A climb: time to the top, W/kg, VAM and metres climbed take the places of duration, max HR, cadence and distance.
function renderClimbTiles(s) {
  const c = s.climb;
  const show = (metric, on) => { document.querySelector(`[data-metric="${metric}"]`).style.display = on ? "" : "none"; };
  for (const m of ["climb_time", "climb_wkg", "vam", "climbed"]) show(m, true);
  for (const m of ["duration", "max_hr", "avg_cadence", "distance"]) show(m, false);
  const km = (m) => `${distance(m / 1000).toFixed(1)}`;
  $("climb-time-label").textContent = c.top ? "To the top" : "Not at the top";
  $("climb-time-label").title = c.top ? "Moving time from the start to the top"
    : `${km(c.distance)} of ${km(c.length)} ${distanceUnit()} ridden; the time is the whole ride`;
  $("climb-time").textContent = c.top ? duration(c.seconds) : duration(s.duration);
  $("climb-wkg").textContent = num(c.w_per_kg, 2);
  $("climb-vam").textContent = num(c.vam);
  $("climb-up").textContent = imperial() ? num(c.climbed * 3.28084) : num(c.climbed);
  $("climb-up-unit").textContent = imperial() ? "ft" : "m";
  // speed on the climb's road, not a flat-road estimate
  $("speed-label").textContent = "Avg speed";
  $("speed-tile").title = "On the climb's road, from your power, your weight and the real gradient";
  $("avg-speed").textContent = num(speed(c.avg_speed * 3.6), 1);
  accent("climb_wkg", c.avg_power, s.ftp);
}

// Best times up this climb: real rides that reached the top, fastest first; this ride marked.
async function renderClimbTimes(s) {
  const c = s.climb;
  $("climb-times").hidden = !c;
  document.querySelector(".efforts").hidden = !!c; // a climb shows its times instead of the power bests
  if (!c) return;
  let times = [];
  try { times = await (await fetch(`/api/climbs/${encodeURIComponent(s.workout_id)}/times`)).json(); } catch { /* none shown */ }
  const rank = times.findIndex((t) => t.id === s.id);
  const head = $("climb-times-head");
  head.classList.toggle("is-best", rank === 0 && times.length > 0);
  if (!c.top) head.replaceChildren(`Top not reached this time · ${num(c.climbed)} of ${num(c.ascent)} m climbed`);
  else if (s.sim) head.replaceChildren(el("b", { text: duration(c.seconds) }), " · simulated, so not in your best times");
  else if (rank === 0) head.replaceChildren(el("b", { text: `${duration(c.seconds)} ★` }), times.length > 1 ? " · your best time up this climb" : " · your first time up this climb");
  else if (rank > 0) head.replaceChildren(el("b", { text: duration(c.seconds) }),
    ` · ${rank + 1}${["st", "nd", "rd"][rank] ?? "th"} of ${times.length} · ${duration(c.seconds - times[0].seconds)} behind your best`);
  else head.replaceChildren(el("b", { text: duration(c.seconds) }));
  const thisYear = new Date().getFullYear();
  const when = (t) => {
    const d = new Date(t.started);
    return d.toLocaleDateString("en-GB", { day: "numeric", month: "short", ...(d.getFullYear() !== thisYear ? { year: "2-digit" } : {}) });
  };
  const shown = times.slice(0, 5);
  if (rank >= 5) shown.push(times[rank]); // this ride, even when it is not among the five fastest
  $("climb-times-list").replaceChildren(...(shown.length ? shown.map((t) => el("li", { class: t.id === s.id ? "is-this" : "" },
    el("span", { text: String(times.indexOf(t) + 1) }),
    el("a", { href: `/summary.html?ride=${t.id}`, text: t.id === s.id ? "This ride" : when(t) }),
    el("b", { text: duration(t.seconds) }),
    el("span", { text: t.w_per_kg == null ? "--" : `${t.w_per_kg.toFixed(2)} W/kg` }),
    el("span", { text: t.difficulty < 1 ? `${Math.round(t.difficulty * 100)} %` : t.vam == null ? "" : `${t.vam} m/h`,
      title: t.difficulty < 1 ? "Difficulty: the share of the gradient the trainer simulated" : "VAM: metres climbed per hour" })))
    : [el("li", {}, el("span"), el("span", { text: "No times yet: reach the top on a real ride to set one." }))]));
}

// ---------- FTP from this ride ----------
const RULE = { ramp: "75 % of your best minute", "20min": "95 % of your 20 min", best20: "95 % of your best 20 min" };
// `source` says where the FTP came from for the FTP history: a test, a ride's best 20 min, or by hand (undo).
async function putFtp(ftp, source = "manual", rideId = null) {
  const current = await (await fetch("/api/settings")).json();
  const r = await fetch("/api/settings", {
    method: "PUT", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ftp, weight_kg: current.weight_kg, ftp_source: source, ride_id: rideId }),
  });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail ?? "Could not save the FTP");
  return (await r.json()).ftp;
}

async function renderFtp(s) {
  const est = s.ftp_estimate;
  if (!est) return;
  const key = `wd.ftp-dismissed.${s.id}`;
  let dismissed = false;
  try { dismissed = localStorage.getItem(key) === "1"; } catch {}
  let ftp = (await (await fetch("/api/settings")).json()).ftp;
  const test = est.source !== "best20";
  const basis = `${RULE[est.source]}, ${Math.round(est.best_w)} W`;

  function show() {
    const set = ftp === est.ftp;
    // a suggestion that was overtaken (FTP already higher) or dismissed stays away
    if (!test && !set && (dismissed || ftp > est.ftp)) { $("ftp-note").hidden = true; return; }
    $("ftp-note").hidden = false;
    $("ftp-kicker").textContent = test ? "FTP test result" : "New FTP?";
    if (set) {
      $("ftp-text").textContent = `Your FTP is now ${est.ftp} W (was ${est.ftp_before} W) · ${basis}`;
      $("ftp-action").textContent = `Undo · back to ${est.ftp_before} W`;
      $("ftp-action").classList.remove("btn--primary");
      $("ftp-action").onclick = () => change(est.ftp_before);
    } else {
      $("ftp-text").textContent = test
        ? `${est.ftp} W · ${basis}`
        : `Your best 20 min was ${Math.round(est.best_w)} W, so your FTP is about ${est.ftp} W (now ${ftp} W)`;
      $("ftp-action").textContent = `Set FTP to ${est.ftp} W`;
      $("ftp-action").classList.add("btn--primary");
      $("ftp-action").onclick = () => change(est.ftp, est.source);
    }
    $("ftp-dismiss").hidden = test || set;
  }
  async function change(to, source = "manual") {
    $("ftp-action").disabled = true;
    try {
      ftp = await putFtp(to, source, s.id);
      $("status").textContent = `FTP ${ftp} W · zones and workouts follow`;
    } catch (e) {
      $("status").textContent = String(e.message ?? e);
    } finally {
      $("ftp-action").disabled = false;
      show();
    }
  }
  $("ftp-dismiss").onclick = () => {
    dismissed = true;
    try { localStorage.setItem(key, "1"); } catch {}
    show();
  };
  show();
}

// The records this ride set over an earlier one (not the very first ride of a duration), by seconds.
function newRecords(s, prog) {
  return Object.fromEntries(Object.values(prog?.records ?? {}).flat()
    .filter((e) => e.ride === s.id && e.previous != null).map((e) => [String(e.seconds), e]));
}

// A new record gets a small celebration, once per ride and only for a ride of the last two days (an old ride
// opened from History for the first time shows its ★ and nothing more).
const CELEBRATED = "wd.celebratedRecords";
function celebrate(s, records) {
  const list = Object.values(records);
  if (!list.length || Date.now() - new Date(s.started).getTime() > 2 * 86400e3) return;
  let seen = [];
  try { seen = JSON.parse(localStorage.getItem(CELEBRATED) ?? "[]"); } catch { /* private window */ }
  if (seen.includes(s.id)) return;
  try { localStorage.setItem(CELEBRATED, JSON.stringify([...seen, s.id].slice(-50))); } catch { /* private window */ }
  const LABEL = { 5: "5 s", 60: "1 min", 300: "5 min", 1200: "20 min" };
  const card = el("div", { class: "celebrate", role: "status" },
    el("div", { class: "celebrate__burst", "aria-hidden": "true" }, ...Array.from({ length: 14 }, (_, i) => el("i", { style: `--i:${i}` }))),
    el("span", { class: "celebrate__title", text: list.length === 1 ? "★ New record" : `★ ${list.length} new records` }),
    el("ul", { class: "celebrate__list" }, ...list.sort((a, b) => a.seconds - b.seconds).map((e) =>
      el("li", { style: `--zone:${effortColor(e.watts, s.ftp)}` },
        el("span", { class: "mono", text: LABEL[e.seconds] }),
        el("b", { text: `${Math.round(e.watts)} W` }),
        el("small", { text: `+${Math.round(e.watts - e.previous)} W · was ${Math.round(e.previous)} W, ${shortDay(e.previous_date)}` })))),
    el("a", { class: "celebrate__more mono", href: "/progress.html", text: "All your records ›" }));
  const onKey = (e) => { if (e.key === "Escape") close(); };
  const close = () => {
    document.removeEventListener("keydown", onKey);
    card.classList.add("is-leaving");
    setTimeout(() => card.remove(), 400);
  };
  card.addEventListener("click", (e) => { if (!e.target.closest("a")) close(); });
  document.addEventListener("keydown", onKey);
  setTimeout(close, 9000);
  document.body.append(card);
}

async function renderEfforts(s) {
  const bests = s.bests ?? {};
  const [prog, until] = await Promise.all([progressData(s), setupBests(s)]);
  const share = (best, sec) => (bests[sec] && best?.[sec] ? Math.round((100 * bests[sec]) / best[sec]) : null);
  const curve = prog?.curve?.all ?? [];
  const record = new Set(curve.filter((p) => p.ride === s.id).map((p) => String(p.seconds)));
  const fresh = newRecords(s, prog);
  const recordTitle = (sec) => {
    const e = fresh[String(sec)];
    if (e) return `New record: +${Math.round(e.watts - e.previous)} W over ${Math.round(e.previous)} W (${shortDay(e.previous_date)})`;
    return record.has(String(sec)) ? "Your best ever for this duration" : "";
  };
  celebrate(s, fresh);
  const LABEL = { 5: "5 s", 60: "1 min", 300: "5 min", 1200: "20 min" };
  const dur = (sec) => (sec < 60 ? `${sec} s` : `${sec / 60} min`);
  const kg = s.weight_kg;
  $("efforts-detail").replaceChildren(
    el("thead", {}, el("tr", {}, ...["Duration", "Power", "W/kg", "% FTP", ...(until ? ["90 d best", "", "Best ever", ""] : [])].map((t) => el("th", { class: "mono", scope: "col", text: t })))),
    el("tbody", {}, ...Object.keys(bests).map(Number).sort((a, b) => a - b).map((sec) => {
      const w = bests[String(sec)];
      return el("tr", { style: w && s.ftp ? `--zone:${effortColor(w, s.ftp)}` : "" },
        el("td", { text: `${dur(sec)}${record.has(String(sec)) ? " ★" : ""}`, title: recordTitle(sec) }),
        el("td", { class: "effort-w", text: w ? `${Math.round(w)} W` : "--" }),
        el("td", { text: w && kg ? (w / kg).toFixed(2) : "--" }),
        el("td", { text: w && s.ftp ? `${Math.round((w / s.ftp) * 100)} %` : "--" }),
        ...(until ? [until.best90, until.ever].flatMap((best) => [
          el("td", { class: "muted", text: best[sec] ? `${Math.round(best[sec])} W` : "--" }),
          el("td", { class: share(best, sec) === 100 ? "is-good" : "", text: share(best, sec) == null ? "" : `${share(best, sec)} %` })]) : []));
    })));
  $("efforts-note").hidden = !until;
  $("efforts").replaceChildren(...[5, 60, 300, 1200].map((sec) => {
    const w = bests[String(sec)];
    const best = record.has(String(sec));
    return el("div", { class: `effort${best ? " effort--best" : ""}${fresh[String(sec)] ? " effort--new" : ""}`, title: recordTitle(sec),
      style: w && s.ftp ? `--zone:${effortColor(w, s.ftp)}` : "" },
      el("span", { class: "mono", text: `${LABEL[sec]}${best ? " ★" : ""}` }),
      el("b", { text: w ? String(Math.round(w)) : "--" }, w ? el("span", { text: " W" }) : null),
      share(until?.best90, sec) == null ? null : el("small", { text: `${share(until.best90, sec)} %`,
        title: `Your best ${LABEL[sec]} of the 90 days up to this ride: ${Math.round(until.best90[sec])} W` }));
  }));
}

// The ride in one sentence, before any numbers: how long, how much on target, against last time, and new bests.
async function renderHeadline(s) {
  const parts = [];
  const mins = Math.round((s.duration ?? 0) / 60);
  const est = s.ftp_estimate;
  if (s.workout?.test && est?.ftp) parts.push(`FTP test: ${Math.round(est.ftp)} W`);
  else if (s.climb?.top) parts.push(`To the top in ${fmtClock(s.climb.seconds)}`);
  else parts.push((s.duration ?? 0) < 60 ? `${s.duration ?? 0} s` : `${mins} min`);
  const onTarget = s.nerd?.on_target_pct;
  if (onTarget != null && !s.workout?.open && !s.climb && !s.workout?.test) parts.push(`${Math.round(onTarget)} % on target`);
  const avg = s.basic?.avg_power;
  try {
    const rows = await rideRows();
    const before = rows.filter((r) => r.workout_id === s.workout_id && r.id !== s.id && r.started < s.started && r.avg_power != null)
      .sort((a, b) => (a.started < b.started ? 1 : -1))[0];
    if (before && avg != null) {
      const d = Math.round(avg - before.avg_power);
      parts.push(d === 0 ? "the same average power as last time" : `${Math.abs(d)} W ${d > 0 ? "more" : "less"} on average than last time`);
    }
  } catch { /* no comparison */ }
  if (!s.sim) {
    try {
      const curve = (await progressData(s)).curve.all;
      const LABEL = { 5: "5 s", 60: "1 min", 300: "5 min", 1200: "20 min" };
      const bests = curve.filter((p) => p.ride === s.id && LABEL[p.seconds]).map((p) => LABEL[p.seconds]);
      if (bests.length) parts.push(`new best ${bests.join(", ")} ★`);
    } catch { /* no records */ }
  }
  const text = parts.join(" · ");
  $("headline").textContent = text.charAt(0).toUpperCase() + text.slice(1);
  $("headline").hidden = !text;
}

// Strava, next to the date: on Strava (a link), uploading, failed, or not uploaded.
function renderStravaChip(upload) {
  const chip = $("strava-chip");
  const state = upload?.state ?? "none";
  const done = state === "done" || state === "duplicate";
  chip.textContent = done ? "✓ On Strava" : state === "uploading" ? "Uploading to Strava…" : state === "error" ? "Strava upload failed" : "Not on Strava";
  chip.className = `strava-chip mono strava-chip--${done ? "done" : state === "error" ? "error" : "none"}`;
  if (done && upload.url) Object.assign(chip, { href: upload.url, target: "_blank", rel: "noopener" });
  else chip.href = `/upload.html?ride=${encodeURIComponent(summaryId())}`;
  chip.hidden = false;
}
const summaryId = () => new URLSearchParams(location.search).get("ride") ?? "";
// What this ride did for the training plan: the session it ticked off, or why it did not count.
async function renderPlan(s) {
  const p = await fetch(`/api/rides/${s.id}/plan`).then((r) => (r.ok ? r.json() : null)).catch(() => null);
  if (!p) return;
  const parts = [];
  if (p.counted) parts.push(el("b", { text: `✓ Plan · week ${p.counted.week} of ${p.counted.weeks}, session ${p.counted.session} of ${p.counted.sessions}` }));
  else if (p.reason === "sim") parts.push("Simulated · not counted for your plan");
  else if (p.reason === "short") parts.push("Ended early · not counted for your plan");
  else return;
  if (p.finished) parts.push(" · ", el("a", { href: "/plan.html", text: "plan complete ›" }));
  else if (p.next) parts.push(" · next: ", el("a", { href: `/ready.html?workout=${encodeURIComponent(p.next.workout_id)}`, text: `${p.next.name} ›` }));
  $("plan-line").replaceChildren(...parts);
  $("plan-line").hidden = false;
}

// The share card: the ride's title, its headline line, the basic tiles and the ride chart, drawn off screen and saved
// at its own size.
async function saveShareCard(s, filename) {
  const tiles = [...document.querySelectorAll('.stats[data-view="basic"] > .stat')].filter((t) => t.style.display !== "none")
    .map((t) => t.cloneNode(true));
  const chart = el("canvas", { class: "share-card__chart" });
  const card = el("div", { class: "share-card" },
    el("span", { class: "mono share-card__when", text: $("when").textContent }),
    el("h1", { class: "neon-title share-card__title", text: $("title").textContent }),
    $("headline").hidden ? null : el("p", { class: "share-card__line", text: $("headline").textContent }),
    el("div", { class: "stats share-card__stats" }, ...tiles),
    el("div", { class: "share-card__frame" }, chart));
  document.body.append(card);
  try {
    await new Promise((r) => requestAnimationFrame(r));
    drawSummaryChart(chart, s);
    await savePicture(card, filename);
  } finally { card.remove(); }
}

// right after End ride the results are being worked out; opened from History, the ride is just loading
try {
  if (sessionStorage.getItem("wd.justEnded")) {
    sessionStorage.removeItem("wd.justEnded");
    $("loading-title").hidden = false;
    $("loading-text").textContent = "Working out your results…";
  }
} catch { /* private window: "Loading the ride…" */ }
const summary = await load();
$("loading").hidden = true;
if (summary) {
  // the wanted view alone from the first moment, not all four while the numbers arrive
  const VIEWS = ["basic", "nerd", "compare", "trend"];
  const fromHash = VIEWS.includes(location.hash.slice(1)) ? location.hash.slice(1) : "basic";
  for (const node of document.querySelectorAll("[data-view]")) node.hidden = node.dataset.view !== fromHash;
  for (const v of VIEWS.slice(1)) $("main").classList.toggle(`is-${v}`, v === fromHash);
  $("main").hidden = false;
  const started = new Date(summary.started);
  const day = started.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", year: "numeric" });
  $("when").textContent = `Ride complete · ${day.replace(",", "")}${summary.sim ? " · simulated" : ""}`;
  // opened from History (or Progress): a way back to that list
  try {
    const from = new URL(document.referrer);
    if (from.origin === location.origin && ["/history.html", "/progress.html"].includes(from.pathname)) {
      $("back-history").href = from.pathname;
      $("back-history").textContent = from.pathname === "/history.html" ? "‹ History" : "‹ Progress";
      $("back-history").hidden = false;
    }
  } catch { /* opened directly */ }
  $("title").textContent = summary.name;
  document.title = `Watt Disco – ${summary.name}`;
  $("save-fit").href = `/api/rides/${summary.id}/export.fit`;
  $("save-csv").href = `/api/rides/${summary.id}/export.csv`;
  $("compare").href = `/breakdown.html?ride=${summary.id}`;
  renderSensorVerdicts(summary.id);
  $("upload").href = `/upload.html?ride=${summary.id}`;
  const upload = await (await fetch(`/api/rides/${summary.id}/upload`)).json();
  if (upload.state === "uploading") $("status").textContent = "Uploading to Strava…";
  if (upload.state === "error") {
    $("status").textContent = `Strava upload failed${upload.message ? ` · ${upload.message}` : ""}`;
    $("upload").textContent = "Retry upload";
  }
  if (upload.state === "done" || upload.state === "duplicate") {
    $("upload").textContent = "View on Strava";
    $("upload").className = "strava-link";
    $("upload").href = upload.url;
    $("upload").target = "_blank";
    $("upload").rel = "noopener";
  }

  renderBasic(summary);
  renderNerd(summary);
  renderFtp(summary);
  renderPlan(summary);
  renderEfforts(summary);
  renderClimbTimes(summary);
  feel.ready = renderFeel(summary);
  renderAet(summary);
  renderDrift(summary);
  renderHrr(summary);
  renderHeadline(summary);
  renderDid(summary);
  renderFade(summary);
  setupReserve(summary);
  setupCadence(summary);
  setupTrend(summary);
  renderStravaChip(upload);
  setupCompare(summary);

  const setView = (v) => {
    for (const node of document.querySelectorAll("[data-view]")) node.hidden = node.dataset.view !== v;
    $("main").classList.toggle("is-nerd", v === "nerd");
    $("main").classList.toggle("is-compare", v === "compare");
    $("main").classList.toggle("is-trend", v === "trend");
    if (v === "nerd") nerdHelp.maybeOpen();
    history.replaceState(null, "", `${location.pathname}?ride=${summary.id}${v === "basic" ? "" : `#${v}`}`);
    drawCharts(summary);
    drawTrend(summary);
  };
  const mode = chipGroup([{ value: "basic", label: "Basic" }, { value: "nerd", label: "Nerd" }, { value: "compare", label: "Compare" },
    { value: "trend", label: "Trend" }],
    { value: fromHash, label: "Summary view", onChange: setView });
  $("mode").replaceWith(mode);
  setView(fromHash);
  // a picture to share: this view as on screen (like a screenshot), or the share card
  const pictureMenu = neonSelect({ label: "Save picture", placeholder: "Save picture", compact: true,
    options: [{ value: "screen", label: "This view" }, { value: "card", label: "Share card" }],
    onChange: (v) => {
      const name = `wattdisco-${summary.id}`;
      if (v === "card") return saveShareCard(summary, `${name}-card.png`);
      setTimeout(() => saveScreen(`${name}-${location.hash.slice(1) || "basic"}.png`), 150); // once the menu has closed
    } });
  pictureMenu.classList.add("picture-menu");
  $("save-picture").replaceWith(pictureMenu);
  new ResizeObserver(() => { drawCharts(summary); drawTrend(summary); }).observe($("main"));
  const redraw = new ResizeObserver(() => drawCharts(summary)); // the charts also move when texts above them arrive
  for (const id of ["ride-chart", "nerd-chart", "iv-chart", "cad-chart", "reserve-chart", "efforts-chart"]) redraw.observe($(id));

  // Every panel of the three views can fill the whole window (⤢), and "‹ Back" or Escape puts it back.
  // only the panels that show more when they are big: charts with a readout, and panels with an enlarged detail
  for (const panel of $("main").querySelectorAll("section.panel[data-zoom]")) {
    const title = panel.querySelector(".panel__title");
    const label = () => panel.dataset.label ?? (title ? title.childNodes[0]?.textContent.trim().toLowerCase() : "the ride chart"); // titles change with the ride compared
    panel.classList.add("can-zoom");
    panel.append(zoomButton(panel, { label, onChange: () => drawCharts(summary), picture: `wattdisco-${summary.id}` }));
  }

  // TRAIN comes back here after a ride until it is discarded, uploaded, or the rider moves on.
  fetch("/api/state").then((r) => r.json()).then((st) => {
    $("next-ride").hidden = st.ride?.review_id !== summary.id;
    // straight after the ride (it waits for review) and not rated yet: ask once how it felt
    Promise.resolve(feel.ready).then(() => {
      if (st.ride?.review_id === summary.id && !feel.rated && askAfterRide() && !skippedToday()) setTimeout(openFeelPop, 500);
    });
    showFeelAsk();
  }).catch(() => {});
  $("next-ride").addEventListener("click", async () => {
    await fetch("/api/ride/review/done", { method: "POST" }).catch(() => null);
    location.href = "/ready.html";
  });

  // Discard needs a second tap within 3 s.
  let armed = null;
  $("discard").addEventListener("click", async () => {
    if (!armed) {
      $("discard").textContent = "Tap again to discard";
      armed = setTimeout(() => { armed = null; $("discard").textContent = "Discard"; }, 3000);
      return;
    }
    clearTimeout(armed);
    const r = await fetch(`/api/rides/${summary.id}`, { method: "DELETE" });
    const fromHistory = document.referrer && new URL(document.referrer).pathname === "/history.html";
    if (r.ok) location.href = fromHistory ? "/history.html" : "/workout.html";
    else $("status").textContent = "Could not discard the ride";
  });
}
