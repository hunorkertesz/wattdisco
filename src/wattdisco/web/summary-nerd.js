// The summary's nerd view: zones, deviation from target, pedalling, heart rate drift and recovery, aerobic threshold.
import { el, fmtClock, getZoneTops, gradeColor, helpCard, infoButton, zoneColor, zoneOf } from "/components.js";
import { $, LABEL, accent, duration, num, signed } from "/summary-base.js";
import { speed, speedUnit } from "/units.js";

// Power by gradient on a climb (core/summary.py _by_grade): one row per gradient band you rode, its swatch
// in the profile's colour, the time share as a bar under the label.
function renderByGrade(s) {
  const bands = s.climb?.by_grade ?? [];
  const show = !!s.climb;
  $("by-grade").hidden = !show;
  document.querySelector(".dash__intervals").hidden = show;
  if (!show) return;
  const total = bands.reduce((sum, b) => sum + b.seconds, 0) || 1;
  $("grades-speed").textContent = `Speed ${speedUnit()}`;
  const mid = (b) => (b.lo == null ? -2 : b.hi == null ? 13 : (b.lo + b.hi) / 2);
  $("grades").replaceChildren(...(bands.length ? bands.map((b) => el("tr", {},
    el("td", { class: "grades__band", style: `--band:${gradeColor(mid(b))}` },
      el("i"), b.label, el("span", { class: "grades__share", style: `--share:${(100 * b.seconds) / total}%` })),
    el("td", { text: `${duration(b.seconds)}` }),
    el("td", { style: b.avg_power == null ? "" : `color:${zoneColor(zoneOf(b.avg_power, s.ftp))}`, text: b.avg_power == null ? "--" : `${b.avg_power} W` }),
    el("td", { text: b.w_per_kg == null ? "--" : b.w_per_kg.toFixed(2) }),
    el("td", { text: b.avg_cadence == null ? "--" : `${b.avg_cadence}` }),
    el("td", { class: "grades__hr", text: b.avg_hr == null ? "--" : `${b.avg_hr}` }),
    el("td", { text: b.avg_speed == null ? "--" : num(speed(b.avg_speed * 3.6), 1) }),
  )) : [el("tr", {}, el("td", { colspan: "7", class: "mono", text: "No gradients recorded on this ride." }))]));
}

// The hard efforts of a ride without a workout, in the order they came.
function renderFound(s) {
  const list = s.found ?? [];
  $("found").replaceChildren(...(list.length ? list.map((e, k) => el("tr", {},
    el("td", { text: String(k + 1) }), el("td", { text: e.start_elapsed == null ? "--" : fmtClock(Math.round(e.start_elapsed)) }),
    el("td", { text: duration(e.seconds) }),
    el("td", { style: `color:${zoneColor(zoneOf(e.avg_power, s.ftp))}`, text: `${num(e.avg_power)} W` }),
    el("td", { text: s.ftp ? `${Math.round((100 * e.avg_power) / s.ftp)} %` : "--" }),
    el("td", { text: num(e.avg_hr) }), el("td", { text: num(e.avg_cadence) }),
    el("td", { class: "zoom-col", text: `${num(e.max_power)} W` }), el("td", { class: "zoom-col", text: num(e.max_hr) }),
    el("td", { class: "zoom-col", text: num(e.avg_torque) }), el("td", { class: "zoom-col", text: e.hrr == null ? "--" : `−${num(e.hrr)}` }),
  )) : [el("tr", {}, el("td", { colspan: "7", class: "mono", text: "No effort of 30 s or more at 85 % of your FTP." }))]));
}

export function renderNerd(s) {
  const n = s.nerd;
  $("wp").textContent = num(n.wp);
  $("intensity").textContent = num(n.intensity, 2);
  $("load").textContent = num(n.load);
  $("vi").textContent = num(n.vi, 2);
  $("on-target").textContent = num(n.on_target_pct);
  $("drift").textContent = signed(n.hr_drift_pct);
  $("ef").textContent = n.wp && s.basic.avg_hr ? (n.wp / s.basic.avg_hr).toFixed(2) : "--";
  accent("wp", n.wp, s.ftp);
  accent("intensity", n.intensity == null ? null : n.intensity * s.ftp, s.ftp);

  renderByGrade(s);
  const work = s.intervals.filter((i) => i.work);
  const kinds = [...new Set(work.map((i) => LABEL[i.kind] ?? i.kind))];
  const found = !work.length; // no workout intervals: the hard efforts found in the power
  $("intervals-title").textContent = found ? "Efforts found" : `${kinds.length === 1 ? `${kinds[0]} intervals` : "Intervals"} · power vs target`;
  $("intervals-title").title = found ? "Where the ride held 85 % of your FTP or more for 30 s or longer" : "±5 % counts as on target";
  $("iv-speed").textContent = speedUnit();
  $("intervals-table").hidden = found;
  $("found-table").hidden = !found;
  if (found) renderFound(s);
  const bal = s.balance;
  const lrByIndex = Object.fromEntries((bal?.intervals ?? []).map((x) => [x.index, x]));
  const lr = (x) => (x ? `${x.left.toFixed(0)}/${x.right.toFixed(0)}` : "--");
  document.querySelectorAll(".col-lr").forEach((c) => { c.hidden = !bal; });
  const ped = s.pedalling;
  const smoothBy = ped?.smoothness != null ? Object.fromEntries(ped.intervals.map((x) => [x.index, x])) : null;
  const pct = (v) => num(v);
  document.querySelectorAll(".col-smooth").forEach((c) => { c.hidden = !smoothBy; });
  const row = (label, i, cls = "") => el("tr", { class: cls },
    el("td", { text: label }),
    el("td", { text: i.target == null ? "--" : `${i.target} W` }),
    el("td", { text: i.avg_power == null ? "--" : `${num(i.avg_power)} W` }),
    el("td", { text: i.diff == null ? "--" : `${signed(i.diff)} W` }),
    el("td", { text: i.diff_pct == null ? "--" : `${signed(i.diff_pct)} %` }),
    el("td", { text: i.on_target_pct == null ? "--" : `${num(i.on_target_pct)} %`,
      class: i.on_target_pct == null ? "" : i.on_target_pct >= 85 ? "is-good" : i.on_target_pct < 60 ? "is-bad" : "" }),
    bal ? el("td", { class: "col-lr", text: cls === "all" ? lr(bal) : lr(lrByIndex[i.index]) }) : null,
    // enlarged only: time, peak power, heart rate, cadence and estimated speed of the interval
    el("td", { class: "zoom-col", text: i.seconds == null ? "--" : duration(i.seconds) }),
    el("td", { class: "zoom-col", text: i.max_power == null ? "--" : `${num(i.max_power)} W` }),
    el("td", { class: "zoom-col", text: i.avg_hr == null ? "--" : num(i.avg_hr) }),
    el("td", { class: "zoom-col", text: i.max_hr == null ? "--" : num(i.max_hr) }),
    el("td", { class: "zoom-col", text: i.avg_cadence == null ? "--" : `${num(i.avg_cadence)} rpm` }),
    el("td", { class: "zoom-col", text: num(i.avg_torque) }),
    smoothBy ? el("td", { class: "zoom-col col-smooth", text: cls === "all" ? pct(ped.smoothness) : pct(smoothBy[i.index]?.smoothness) }) : null,
    el("td", { class: "zoom-col", text: i.hrr == null ? "--" : `−${num(i.hrr)}` }),
    el("td", { class: "zoom-col col-reserve", hidden: true, ...(cls === "all" ? {} : { "data-index": i.index }) }),
    el("td", { class: "zoom-col", text: i.avg_speed == null ? "--" : speed(i.avg_speed * 3.6).toFixed(1) }),
  );
  const rows = work.map((i, k) => row(String(k + 1), i));
  if (s.work_all && work.length > 1) rows.push(row("ALL", s.work_all, "all"));
  $("intervals").replaceChildren(...rows);

  renderZoneTimes($("tiz-power"), s.zones, s.duration);
  const hz = s.hr_zones;
  const tops = getZoneTops();
  const pw = (z) => (z.n === 1 ? `< ${Math.round(tops[0] * s.ftp) + 1} W` : z.n > tops.length ? `> ${Math.round(tops[z.n - 2] * s.ftp)} W`
    : `${Math.round(tops[z.n - 2] * s.ftp) + 1}–${Math.round(tops[z.n - 1] * s.ftp)} W`);
  const bpm = (z) => (z.to_bpm == null ? `> ${z.from_bpm - 1} bpm` : z.from_bpm === 0 ? `< ${z.to_bpm + 1} bpm` : `${z.from_bpm}–${z.to_bpm} bpm`);
  $("tiz-donuts").replaceChildren(zoneDonut("Power zones", s.zones, pw), hz ? zoneDonut(`Heart rate zones · ${hz.method === "lthr" ? "threshold" : "max"} ${hz.reference}`, hz.zones, bpm) : null);
  if (hz) {
    $("tiz-hr-head").textContent = `HR · ${hz.method === "lthr" ? "threshold" : "max"} ${hz.reference}`;
    renderZoneTimes($("tiz-hr"), hz.zones, s.duration, (z) => z.to_bpm == null ? `> ${z.from_bpm - 1} bpm` : z.from_bpm === 0 ? `< ${z.to_bpm + 1} bpm` : `${z.from_bpm}–${z.to_bpm} bpm`);
  }
  renderDeviation(s.deviation);

  const src = s.sources;
  $("sources").hidden = !src && !bal;
  renderPedal(ped);
  for (const id of ["sources-names", "sources-more"]) $(id).hidden = !src;
  $("sources-diff").closest(".sources__v").hidden = !src;
  $("lr").hidden = !bal;
  if (bal) {
    $("lr-title").textContent = "L / R balance";
    $("lr-title").title = bal.device;
    $("lr-left").style.width = `${bal.left}%`;
    $("lr-v").textContent = `${bal.left.toFixed(1)} / ${bal.right.toFixed(1)}`;
    $("lr-halves").textContent = bal.drift == null ? "" : ` ${bal.first_half_left.toFixed(1)} → ${bal.second_half_left.toFixed(1)}`;
    $("lr").title = bal.drift == null ? "" : `Left pedal share, first and second half of the ride: ${bal.first_half_left.toFixed(1)} → ${bal.second_half_left.toFixed(1)} %`;
  }
  if (src) {
    $("sources-names").textContent = `${src.a_name} − ${src.b_name}`;
    $("sources-diff").textContent = signed(src.mean_diff);
    $("sources-pct").textContent = src.mean_diff_pct == null ? "" : `· ${signed(src.mean_diff_pct)} %`;
    $("sources-lag").textContent = src.lag_s == null ? "--" : `${Math.abs(src.lag_s).toFixed(1)} s`;
    $("sources-lag").title = src.lag_s == null ? "" : `${src.lag_s >= 0 ? src.b_name : src.a_name} reports later`;
    $("sources-corr").textContent = num(src.correlation, 3);
  }
}

// The pedal stroke (core/pedal.py): the Torque tile on every ride; in its popover smoothness, power phase and a crank
// dial when the power meter sent them.
function renderPedal(p) {
  if (!$("pedal-info").dataset.wired) {
    $("pedal-info").dataset.wired = "1";
    $("pedal-info-btn").replaceWith(infoButton($("pedal-info"), "Your pedal stroke: torque, smoothness and power phase"));
  }
  $("pedal-torque").textContent = num(p?.avg_torque);
  $("pedal-torque-2").textContent = num(p?.avg_torque);
  $("pedal-peak-box").hidden = p?.peak_torque == null;
  $("pedal-peak").textContent = num(p?.peak_torque);
  $("pedal-smooth-box").hidden = p?.smoothness == null;
  $("pedal-smooth").textContent = num(p?.smoothness);
  const ph = p?.phase;
  $("pedal-phase-box").hidden = !ph;
  $("pedal-phase").textContent = ph ? `${ph.start}° → ${ph.end}°` : "--";
  $("pedal-meta").textContent = !p ? "No pedalling with power and cadence in this ride."
    : p.device && (p.smoothness != null || ph) ? `Pedal stroke from ${p.device}`
    : "This ride's power meter sent no pedal stroke data: torque only.";
  const dial = $("pedal-dial");
  dial.classList.toggle("is-hidden", !ph);
  if (!ph) return;
  // the crank seen from the drive side: 0° up, angles forwards (clockwise); the arc is the power phase
  const at = (deg, r) => [r * Math.sin((deg * Math.PI) / 180), -r * Math.cos((deg * Math.PI) / 180)];
  const R = 22;
  const [x1, y1] = at(ph.start, R), [x2, y2] = at(ph.end, R);
  const ns = "http://www.w3.org/2000/svg";
  const make = (tag, attrs) => { const n = document.createElementNS(ns, tag); for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v); return n; };
  const parts = [
    make("circle", { cx: 0, cy: 0, r: R, class: "pedal__track" }),
    make("path", { d: `M ${x1.toFixed(2)} ${y1.toFixed(2)} A ${R} ${R} 0 ${ph.length > 180 ? 1 : 0} 1 ${x2.toFixed(2)} ${y2.toFixed(2)}`, class: "pedal__arc" }),
    make("line", { x1: 0, y1: -R - 5, x2: 0, y2: -R + 3, class: "pedal__top" }),
  ];
  if (ph.peak != null) {
    const [px, py] = at(ph.peak, R);
    parts.push(make("line", { x1: 0, y1: 0, x2: px.toFixed(2), y2: py.toFixed(2), class: "pedal__crank" }),
      make("circle", { cx: px.toFixed(2), cy: py.toFixed(2), r: 3.2, class: "pedal__peak" }));
  }
  const title = make("title", {});
  title.textContent = `Power phase ${ph.start}° to ${ph.end}° (${ph.length}°)${ph.peak != null ? ` · peak torque at ${ph.peak}°` : ""}`;
  dial.replaceChildren(title, ...parts);
}

// The sensor comparison's verdicts (core/sensor_report.py), first sentence each, under the power source difference.
// Loaded after the summary: the report is worked out once and then read from its cache.
export async function renderSensorVerdicts(id) {
  let rep = null;
  try { const r = await fetch(`/api/rides/${id}/sensors`); rep = r.ok ? await r.json() : null; } catch { /* offline page */ }
  const rows = [];
  for (const [kind, label] of [["power", "Power"], ["hr", "Heart rate"]]) {
    for (const q of rep?.[kind]?.pairs ?? []) {
      if (!q.verdict?.text) continue;
      const first = q.verdict.text.split(/(?<=\.) /)[0];
      rows.push(el("li", { "data-level": q.verdict.level ?? "", title: q.verdict.text }, el("b", { text: label }), ` ${first}`));
    }
  }
  $("sources-verdicts").replaceChildren(...rows);
  $("sources-verdicts").hidden = !rows.length;
  Object.assign($("sources-link"), { href: `/breakdown.html?ride=${id}`, hidden: !rows.length });
  $("sources").classList.toggle("has-verdicts", rows.length > 0);
  if (rows.length) $("sources").hidden = false;
}

// One row per zone: name, a bar scaled to the ride, time and share.
// Time in zones as a ring: each zone its share of the circle in its colour; the middle says where most time went.
function zoneDonut(title, zones, range) {
  const all = zones.reduce((a, z) => a + z.seconds, 0) || 1;
  let at = 0;
  const stops = zones.filter((z) => z.seconds > 0).map((z) => {
    const from = (at / all) * 360; at += z.seconds;
    return `${zoneColor(z.n)} ${from}deg ${(at / all) * 360}deg`;
  });
  const most = zones.reduce((a, z) => (z.seconds > a.seconds ? z : a), zones[0]);
  return el("figure", { class: "donut" },
    el("figcaption", { class: "mono", text: title }),
    el("div", { class: "donut__ring", style: `background: conic-gradient(${stops.join(", ") || "var(--line) 0deg 360deg"})` },
      el("div", { class: "donut__hole" },
        el("b", { text: `Z${most.n}`, style: `color:${zoneColor(most.n)}` }),
        el("span", { class: "mono", text: `${Math.round((most.seconds / all) * 100)} % · ${most.name}` }))),
    el("ol", { class: "donut__legend" }, ...zones.map((z) => el("li", { style: `--zone:${zoneColor(z.n)}` },
      el("i"), el("span", { text: `Z${z.n} ${z.name}` }), el("span", { class: "mono", text: range ? range(z) : "" }),
      el("b", { text: z.seconds ? duration(z.seconds) : "--" }), el("span", { class: "mono", text: `${Math.round((z.seconds / all) * 100)} %` })))));
}

function renderZoneTimes(list, zones, total, range) {
  const all = zones.reduce((sum, z) => sum + z.seconds, 0) || total || 1;
  const most = Math.max(1, ...zones.map((z) => z.seconds));
  list.replaceChildren(...zones.map((z) =>
    el("li", { class: "tiz__row", style: `--zone: var(--zone-${z.n})`, title: `Z${z.n} ${z.name}${range ? ` · ${range(z)}` : ""}` },
      el("span", { class: "tiz__n", text: `Z${z.n}` }),
      el("span", { class: "tiz__name", text: z.name }),
      el("span", { class: "tiz__track" }, el("span", { class: "tiz__fill", style: `width: ${(100 * z.seconds) / most}%` })),
      el("span", { class: "tiz__t", text: duration(z.seconds) }),
      el("span", { class: "tiz__pct", text: `${Math.round((100 * z.seconds) / all)} %` }),
    )));
}

function renderDeviation(d) {
  $("deviation").classList.toggle("is-empty", !d);
  $("dev-none").hidden = !!d;
  $("diff-title").hidden = $("diff-chart").hidden = !d; // no target, no strip: the ride chart gets the room
  if (!d) return;
  $("dev-band").replaceChildren(
    el("span", { class: "is-below", style: `flex: ${d.below_pct}` }),
    el("span", { class: "is-within", style: `flex: ${d.within_pct}` }),
    el("span", { class: "is-above", style: `flex: ${d.above_pct}` }));
  $("dev-band").setAttribute("aria-label", `Under ${num(d.below_pct)} %, within ${num(d.within_pct)} %, over ${num(d.above_pct)} %`);
  $("dev-below").textContent = num(d.below_pct);
  $("dev-within").textContent = num(d.within_pct);
  $("dev-above").textContent = num(d.above_pct);
  $("dev-mean").textContent = signed(d.mean_w);
  $("dev-mean-pct").textContent = `${signed(d.mean_pct)} %`;
  $("dev-abs").textContent = num(d.mean_abs_w, 1);
  $("dev-sd").textContent = num(d.sd_w, 1);
  $("dev-over").textContent = signed(d.max_over_w, 0);
  $("dev-under").textContent = signed(d.max_under_w, 0);
  $("dev-longest").textContent = duration(d.longest_off_s);
}

// HR drift with an info popover: what it is, and this ride's two halves side by side.
export function renderDrift(s) {
  const d = s.hr_drift;
  $("drift-info-btn").replaceWith(infoButton($("drift-info"), "What HR drift means"));
  const box = $("drift-halves");
  box.replaceChildren();
  if (!d) {
    box.append(el("span", { class: "mono drift__none", text: "Not shown for this ride: it needs 20 minutes of steady riding with power and heart rate, without intervals." }));
    return;
  }
  const row = (label, h) => [
    el("span", { class: "mono drift__label", text: label }),
    el("span", { text: `${Math.round(h.power)} W` }),
    el("span", { class: "drift__hr", text: `${Math.round(h.hr)} bpm` }),
    el("b", { text: `${h.ratio.toFixed(2)} W/beat` }),
  ];
  box.append(...row(`1st half · ${fmtClock(d.first.seconds)}`, d.first), ...row(`2nd half · ${fmtClock(d.second.seconds)}`, d.second),
    el("span", { class: "mono drift__label drift__total", text: "Drift" }),
    el("b", { class: "drift__total drift__pct", text: `${signed(d.pct)} %` }));
}

// Heart rate recovery, with an info popover: what it is, and this ride's effort, peak and the fall after 30 and 60 s.
export function renderHrr(s) {
  const h = s.hr_recovery;
  $("hrr").textContent = h ? `−${h.drop}` : "--";
  $("hrr-info-btn").replaceWith(infoButton($("hrr-info"), "What heart rate recovery means"));
  const box = $("hrr-figs");
  box.replaceChildren();
  if (!h) {
    box.append(el("span", { class: "mono drift__none", text: "No hard effort with an easy minute after it in this ride (at least a minute at 85 % of FTP, then under 70 %)." }));
    return;
  }
  const at = h.elapsed == null ? "" : ` · at ${fmtClock(Math.round(h.elapsed))}`;
  const line = (label, power, bpm, drop) => [
    el("span", { class: "mono drift__label", text: label }), el("span", { text: power }),
    el("span", { class: "drift__hr", text: bpm }), el("b", { text: drop })];
  box.append(
    ...line(`Effort end${at}`, `${h.power} W`, `${h.from} bpm`, "peak"),
    ...(h.drop30 == null ? [] : line("After 30 s", "", `${h.from - h.drop30} bpm`, `−${h.drop30} bpm`)),
    ...line("After 60 s", "", `${h.to} bpm`, `−${h.drop} bpm`),
    el("span", { class: "mono drift__label drift__total", text: h.efforts.length > 1 ? `${h.efforts.length} efforts` : "Recovery" }),
    el("b", { class: "drift__total drift__pct", text: h.efforts.length > 1
      ? h.efforts.map((e) => `−${e.drop}`).join(" · ") + " bpm" : `−${h.drop} bpm in a minute` }));
}

// Aerobic threshold from DFA alpha 1 (core/hrv.py), with an info popover that also plots the windows.
export function renderAet(s) {
  const d = s.dfa;
  const th = d?.threshold;
  $("aet").textContent = th ? String(th.hr) : "--";
  $("aet-unit").hidden = !th;
  $("aet-sub").textContent = th ? (th.power ? `${th.power} W · r ${th.correlation.toFixed(2)}` : `r ${th.correlation.toFixed(2)}`)
    : d ? "not on this ride" : "no RR data";
  $("aet-sub").title = th ? "" : d?.reason ?? "This ride has no beat-to-beat (RR) data from a chest strap";
  const panel = $("aet-info");
  $("aet-info-btn").replaceWith(infoButton(panel, "How the aerobic threshold is calculated"));
  $("aet-meta").textContent = !d ? "No RR intervals on this ride."
    : `${d.windows.length} windows · ${d.beats} beats from ${d.device} · ${d.artefacts_pct} % artefacts · mean α1 ${d.mean_alpha1 ?? "--"}`
      + (th ? "" : ` · ${d.reason}`);
  panel.addEventListener("info-toggle", (e) => { if (e.detail.open) drawAet($("aet-chart"), d); });
}

function drawAet(canvas, d) {
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth, h = canvas.clientHeight;
  canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  if (!d?.windows.length) return;
  const hrs = d.windows.map((x) => x.hr);
  const lo = Math.floor(Math.min(...hrs) / 10) * 10, hi = Math.ceil(Math.max(...hrs) / 10) * 10;
  const left = 34, right = w - 8, top = 6, bottom = h - 18;
  const x = (v) => left + ((v - lo) / Math.max(1, hi - lo)) * (right - left);
  const y = (a) => bottom - (Math.min(1.75, Math.max(0, a)) / 1.75) * (bottom - top);
  ctx.font = '11px "Martian Mono", monospace';
  ctx.fillStyle = "#A99BC9";
  ctx.textAlign = "right"; ctx.textBaseline = "middle";
  for (const a of [0.5, 0.75, 1, 1.5]) {
    ctx.strokeStyle = a === 0.75 ? "#FFC93C" : "#2A1A44";
    ctx.setLineDash(a === 0.75 ? [4, 3] : []);
    ctx.beginPath(); ctx.moveTo(left, y(a)); ctx.lineTo(right, y(a)); ctx.stroke();
    ctx.fillText(String(a), left - 4, y(a));
  }
  ctx.setLineDash([]);
  ctx.textAlign = "center"; ctx.textBaseline = "top";
  for (let v = lo; v <= hi; v += 10) {
    if (v !== hi && x(v) > right - 64) continue; // keep clear of the last label
    ctx.textAlign = v === hi ? "right" : "center";
    ctx.fillText(v === hi ? `${v} bpm` : `${v}`, v === hi ? right : x(v), bottom + 4);
  }
  ctx.fillStyle = "rgba(255, 107, 122, .75)";
  for (const p of d.windows) { ctx.beginPath(); ctx.arc(x(p.hr), y(p.alpha1), 2.2, 0, 2 * Math.PI); ctx.fill(); }
  if (d.threshold) {
    ctx.strokeStyle = "#FFF6E5"; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(x(d.threshold.hr), top); ctx.lineTo(x(d.threshold.hr), bottom); ctx.stroke();
    ctx.fillStyle = "#FFF6E5"; ctx.textAlign = "left"; ctx.textBaseline = "top";
    ctx.fillText(`${d.threshold.hr} bpm`, Math.min(x(d.threshold.hr) + 4, right - 60), top);
  }
}

// What the nerd numbers mean: shown the first time the nerd view opens, and on the ? button.
export const nerdHelp = helpCard("summary-nerd", {
  title: "The nerd numbers",
  items: [
    ["Weighted", "An average that counts hard efforts more, closer to what the ride cost your body than the plain average."],
    ["Intensity", "Weighted power ÷ FTP. About 0.65–0.75 is an endurance ride, 0.85–0.95 sweet spot, 1.0 an hour all out."],
    ["Load", "Hours × intensity² × 100: one hour at FTP is 100. Adds up into fitness and fatigue on Progress."],
    ["Variability", "Weighted ÷ average power. 1.00 is perfectly steady; above about 1.1 the ride was surgy."],
    ["On target", "The share of the ride within ±5 % of the target power."],
    ["HR drift", "How much your heart rate rose against power from the first half of the steady part to the second. Under 5 % means good aerobic fitness; interval rides show none."],
    ["HRR", "Heart rate recovery: how far your heart rate fell in the minute after the last hard effort. A bigger drop than usual is a good sign; the i button explains more."],
    ["Torque", "How hard you push on the cranks: power ÷ crank speed. The i button shows your pedal stroke (smoothness and power phase) when your power meter sends it."],
    ["W / beat", "Weighted power ÷ average heart rate. More watts for the same heartbeats over the weeks means you are getting fitter."],
    ["Reserve", "How much of the energy above your critical power was left (an estimate). Near 0 % you were empty. It needs all-out efforts in your history."],
    ["Measure", "Drag across the ride chart to get the numbers of any part of the ride."],
    ["AeT · α1", "Your aerobic threshold heart rate from heart rate variability; the i button explains how."],
  ],
  note: "Each tile shows the change against the ride in Compare with, and a line of your recent rides.",
});
$("help").onclick = () => nerdHelp.open();
