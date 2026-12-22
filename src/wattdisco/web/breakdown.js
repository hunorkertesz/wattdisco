// Sensor breakdown of a finished ride: /api/rides/<id>/sensors (core/sensor_report.py) for the numbers and
// /api/rides/<id>/compare for each source's seconds (the ride charts). Power and Heart rate tabs, one screen each.
import { PHASE_LABEL, chipGroup, el, fmtClock, renderStrip, storePicture, toast, zoomButton } from "/components.js";

const $ = (id) => document.getElementById(id);
renderStrip($("strip"), { active: "compare" });

const params = new URLSearchParams(location.search);
const rideId = params.get("ride");
const refs = { power: params.get("power"), hr: params.get("hr") };
let tab = params.get("tab") === "hr" ? "hr" : "power";
let report = null;
let bench = null;
const draws = { power: [], hr: [] }; // canvases to draw again when the window or a zoom changes

const COLORS = { power: ["#FFC93C", "#3DD9FF", "#36E3C4"], hr: ["#FF3D81", "#C77DFF", "#FF9F68"] };
const UNIT = { power: "W", hr: "bpm" };
const NAME = { power: "power source", hr: "heart rate sensor" };

const f = (v, d = 0) => (v == null ? "--" : Number(v).toFixed(d));
const signed = (v, d = 1, unit = "") => {
  if (v == null) return "--";
  const r = Number(v.toFixed(d));
  return `${r > 0 ? "+" : r < 0 ? "−" : "±"}${Math.abs(r).toFixed(d)}${unit}`;
};
const pctOf = (b, a) => (a == null || b == null || !a ? null : (100 * (b - a)) / a);
const short = (name) => (name.length > 18 ? `${name.slice(0, 17)}…` : name);
const minutes = (s) => (s < 60 ? `${Math.round(s)} s` : `${Math.round(s / 60)} min`);
const phaseName = (iv) => `${iv.index == null ? "" : `${iv.index + 1} · `}${PHASE_LABEL[iv.kind] ?? (iv.kind ?? "").toUpperCase()}`;

const refQuery = () => {
  const q = new URLSearchParams(Object.entries(refs).filter(([, v]) => v));
  return q.size ? `?${q}` : "";
};

// ---------- canvas helpers ----------

function fitCanvas(canvas) {
  if (canvas._fixed) { // drawn off screen at a set size (the share picture)
    const { w, h } = canvas._fixed;
    canvas.width = w; canvas.height = h;
    const ctx = canvas.getContext("2d");
    ctx.clearRect(0, 0, w, h);
    return { ctx, w, h };
  }
  const dpr = window.devicePixelRatio || 1;
  const r = canvas.getBoundingClientRect();
  canvas.width = Math.max(1, Math.round(r.width * dpr));
  canvas.height = Math.max(1, Math.round(r.height * dpr));
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, r.width, r.height);
  return { ctx, w: r.width, h: r.height };
}
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
function text(ctx, s, x, y, align = "left", color = css("--muted"), size = 11) {
  ctx.font = `${size}px ${css("--font-mono") || "monospace"}`;
  ctx.fillStyle = color;
  ctx.textAlign = align;
  ctx.fillText(s, x, y);
}
function line(ctx, pts, color, width) {
  ctx.save();
  ctx.strokeStyle = color;
  ctx.lineWidth = width;
  ctx.lineJoin = "round";
  ctx.shadowColor = color;
  ctx.shadowBlur = 6;
  ctx.beginPath();
  let open = false;
  for (const p of pts) {
    if (!p) { open = false; continue; }
    if (open) ctx.lineTo(p[0], p[1]); else ctx.moveTo(p[0], p[1]);
    open = true;
  }
  ctx.stroke();
  ctx.restore();
}
function trailing(values, n) {
  if (n <= 1) return values;
  const out = new Array(values.length);
  let sum = 0;
  let count = 0;
  for (let i = 0; i < values.length; i++) {
    if (values[i] != null) { sum += values[i]; count++; }
    const gone = values[i - n];
    if (i >= n && gone != null) { sum -= gone; count--; }
    out[i] = values[i] == null || !count ? null : sum / count;
  }
  return out;
}

/** The sources over the whole ride (a trailing average), with B − A in a strip under them and shaded stretches. */
function drawRide(canvas, { t, values, colors, avg, shade = [], unit }) {
  const { ctx, w, h } = fitCanvas(canvas);
  const sm = values.map((v) => trailing(v, avg));
  const all = sm.flat().filter((v) => v != null);
  if (!all.length || t.length < 2) return;
  let lo = Math.min(...all);
  let hi = Math.max(...all);
  const pad = Math.max(3, (hi - lo) * 0.08);
  lo = lo >= 0 ? Math.max(0, Math.floor((lo - pad) / 5) * 5) : Math.floor((lo - pad) / 5) * 5; // never under 0 W
  hi = Math.ceil((hi + pad) / 5) * 5;
  const padL = 38;
  const padR = 8;
  const mainB = h * 0.72;
  const stripT = mainB + 12;
  const stripB = h - 16;
  const N = t.length;
  const x = (i) => padL + (i / (N - 1)) * (w - padL - padR);
  const y = (v) => 6 + (1 - (v - lo) / (hi - lo)) * (mainB - 6);
  // shaded stretches (cadence lock)
  ctx.fillStyle = "rgba(255, 61, 129, .16)";
  for (const [a, b] of shade) {
    const i0 = Math.max(0, a - t[0]);
    const i1 = Math.min(N - 1, b - t[0]);
    if (i1 > i0) ctx.fillRect(x(i0), 0, x(i1) - x(i0), stripB);
  }
  ctx.strokeStyle = css("--line");
  ctx.lineWidth = 1;
  for (const v of [lo, (lo + hi) / 2, hi]) {
    const yy = Math.round(y(v)) + 0.5;
    ctx.beginPath(); ctx.moveTo(padL, yy); ctx.lineTo(w - padR, yy); ctx.stroke();
    text(ctx, String(Math.round(v)), padL - 6, v === lo ? yy - 3 : yy + 4, "right");
  }
  for (let s = sm.length - 1; s >= 0; s--) {
    line(ctx, sm[s].map((v, i) => (v == null ? null : [x(i), y(v)])), colors[s], N > 1500 ? 1.4 : 2);
  }
  // B − A (C − A) strip around a dashed zero line
  const diffs = sm.slice(1).map((vals) => vals.map((b, i) => (b == null || sm[0][i] == null ? null : b - sm[0][i])));
  const span = Math.max(4, ...diffs.flat().filter((d) => d != null).map(Math.abs)) * 1.1;
  const mid = (stripT + stripB) / 2;
  const yd = (d) => mid - (d / span) * ((stripB - stripT) / 2);
  ctx.save();
  ctx.setLineDash([4, 4]);
  ctx.strokeStyle = "#6B5A8C";
  ctx.beginPath(); ctx.moveTo(padL, Math.round(mid) + 0.5); ctx.lineTo(w - padR, Math.round(mid) + 0.5); ctx.stroke();
  ctx.restore();
  diffs.forEach((d, k) => line(ctx, d.map((v, i) => (v == null ? null : [x(i), yd(v)])), colors[k + 1], 1.2));
  text(ctx, diffs.length > 1 ? "−A" : "B−A", padL - 4, mid + 4, "right", css("--muted"), 10);
  text(ctx, fmtClock(t[0]), padL, h - 3, "left");
  text(ctx, fmtClock(t[Math.floor(N / 2)]), x(Math.floor(N / 2)), h - 3, "center");
  text(ctx, fmtClock(t[N - 1]), w - padR, h - 3, "right");
  canvas._geo = { x0: padL, x1: w - padR, N, t, sm, colors, unit };
}

/** Pointer readout on a ride chart: the time, each source and its difference to A. */
function rideReadout(canvas, names) {
  const panel = canvas.closest(".panel");
  if (canvas._readout) { canvas._readout.names = names; return; }
  const cursor = el("div", { class: "cursor", hidden: true });
  const box = el("div", { class: "readout", hidden: true });
  panel.append(cursor, box);
  canvas._readout = { names };
  const hide = () => { cursor.hidden = box.hidden = true; };
  canvas.addEventListener("pointermove", (e) => {
    const g = canvas._geo;
    if (!g) return hide();
    const r = canvas.getBoundingClientRect();
    const px = e.clientX - r.left;
    const i = Math.round(((px - g.x0) / (g.x1 - g.x0)) * (g.N - 1));
    if (i < 0 || i >= g.N) return hide();
    const vals = g.sm.map((v) => v[i]);
    const rows = [el("b", { text: fmtClock(g.t[i]) })];
    vals.forEach((v, k) => rows.push(el("span", { style: `--c: ${g.colors[k]}`, text: `${"ABC"[k]} · ${short(canvas._readout.names[k] ?? "")}  ${v == null ? "--" : Math.round(v)} ${g.unit}` })));
    vals.slice(1).forEach((v, k) => rows.push(el("span", { text: `${"BC"[k]} − A  ${v == null || vals[0] == null ? "--" : signed(v - vals[0], 0, ` ${g.unit}`)}` })));
    box.replaceChildren(...rows);
    const pr = panel.getBoundingClientRect();
    const x = e.clientX - pr.left;
    Object.assign(cursor.style, { left: `${x}px`, top: `${r.top - pr.top}px`, height: `${r.height}px` });
    cursor.hidden = box.hidden = false;
    box.style.left = `${Math.min(Math.max(6, x + 12), pr.width - box.offsetWidth - 6)}px`;
    box.style.top = `${r.top - pr.top + 6}px`;
  });
  canvas.addEventListener("pointerleave", hide);
}

/** B against A, second by second, with the line where both read the same and each pair's fitted line. */
function drawScatter(canvas, pairs, colors) {
  const { ctx, w, h } = fitCanvas(canvas);
  const pts = pairs.flatMap((p) => p.scatter);
  if (!pts.length) return;
  let lo = Math.min(...pts.flat());
  let hi = Math.max(...pts.flat());
  lo = Math.max(0, Math.floor(lo / 50) * 50);
  hi = Math.ceil(hi / 50) * 50;
  const padL = 38;
  const padB = 18;
  const size = Math.min(w - padL - 8, h - padB - 6);
  const x0 = padL + (w - padL - 8 - size) / 2;
  const y0 = 6;
  const X = (v) => x0 + ((v - lo) / (hi - lo)) * size;
  const Y = (v) => y0 + size - ((v - lo) / (hi - lo)) * size;
  ctx.strokeStyle = css("--line");
  ctx.lineWidth = 1;
  ctx.strokeRect(x0 + 0.5, y0 + 0.5, size, size);
  const ticks = size < 160 ? [lo, hi] : [lo, (lo + hi) / 2, hi];
  for (const v of ticks) {
    text(ctx, String(Math.round(v)), x0 - 5, Y(v) + 4, "right", css("--muted"), 10);
    text(ctx, String(Math.round(v)), X(v), y0 + size + 13, "center", css("--muted"), 10);
  }
  ctx.save();
  ctx.setLineDash([5, 5]);
  ctx.strokeStyle = "rgba(255, 246, 229, .45)";
  ctx.beginPath(); ctx.moveTo(X(lo), Y(lo)); ctx.lineTo(X(hi), Y(hi)); ctx.stroke();
  ctx.restore();
  pairs.forEach((p, k) => {
    const c = colors[k + 1];
    ctx.fillStyle = c;
    ctx.globalAlpha = 0.28;
    for (const [a, b] of p.scatter) {
      if (b < lo || b > hi) continue;
      ctx.fillRect(X(a) - 1.2, Y(b) - 1.2, 2.4, 2.4);
    }
    ctx.globalAlpha = 1;
    if (p.fit) {
      const ya = (a) => p.fit.slope * a + p.fit.offset;
      const a0 = Math.max(lo, Math.min(...p.scatter.map((q) => q[0])));
      const a1 = Math.min(hi, Math.max(...p.scatter.map((q) => q[0])));
      line(ctx, [[X(a0), Y(ya(a0))], [X(a1), Y(ya(a1))]], c, 2.5);
    }
  });
  text(ctx, "A →", x0 + size, y0 + size + 13, "right", css("--white"), 10);
  text(ctx, "B ↑", x0 + 4, y0 + 12, "left", css("--white"), 10);
}

// ---------- panels ----------

function panelHead(section, title, { tip = "", legend = null, zoom = true } = {}) {
  const head = el("div", { class: "panel__head" }, el("span", { class: "mono panel__title", text: title, title: tip }));
  if (legend) head.append(legend);
  if (zoom) {
    if (!section._zoomBtn) section._zoomBtn = zoomButton(section, { label: title.toLowerCase(), onChange: () => redraw() });
    head.append(section._zoomBtn);
  }
  return head;
}
function setPanel(section, title, opts, ...body) {
  section.replaceChildren(panelHead(section, title, opts), ...body.filter(Boolean));
}
function legendOf(sources, kind, extra = []) {
  return el("div", { class: "legend" }, ...sources.map((s, i) =>
    el("span", { style: `--c: ${COLORS[kind][i]}` }, el("i"), `${s.label} · ${short(s.name)}`)), ...extra);
}
const emptyNote = (txt) => el("p", { class: "empty-note", text: txt });
const note = (html, cls = "") => {
  const p = el("p", { class: `note ${cls}`.trim() });
  p.innerHTML = html;
  return p;
};
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

function table(head, rows, cls = "") {
  return el("table", { class: `sb-table ${cls}`.trim() },
    el("thead", {}, el("tr", {}, ...head.map((h) => (h instanceof Node ? el("th", {}, h) : el("th", { text: h }))))),
    el("tbody", {}, ...rows));
}
function td(content, cls = "", attrs = {}) {
  const cell = el("td", { class: cls, ...attrs });
  if (content instanceof Node) cell.append(content); else cell.textContent = content;
  return cell;
}
const srcHead = (s, kind, i, long = false) => el("span", { class: "src", style: `--c: ${COLORS[kind][i]}`, title: s.name, text: long ? `${s.label} · ${short(s.name)}` : s.label });
const diffClass = (pct, ok = 2, warn = 5) => (pct == null ? "" : Math.abs(pct) <= ok ? "ok" : Math.abs(pct) <= warn ? "pos" : "bad");

function zstack(zones) {
  const total = zones.reduce((a, z) => a + z.seconds, 0) || 1;
  return el("div", { class: "zstack", title: zones.map((z) => `Z${z.n} ${minutes(z.seconds)}`).join(" · ") },
    ...zones.filter((z) => z.seconds).map((z) => el("i", { style: `--zone: var(--zone-${z.n}); flex: ${z.seconds / total}` })));
}

// ---------- the ride chart (both tabs) ----------

function chartPanel(section, kind, data) {
  const avg = kind === "power" ? 10 : 5;
  const title = `${kind === "power" ? "Power" : "Heart rate"} over the ride · ${avg} s average`;
  const sources = data.sources;
  const series = bench?.[kind]?.series;
  if (!series || sources.length < 1) {
    setPanel(section, title, { zoom: false }, emptyNote("The ride's seconds could not be read."));
    return;
  }
  const order = sources.map((s) => bench[kind].sources.findIndex((b) => b.id === s.id));
  const values = order.map((j) => (j < 0 ? [] : series.values[j]));
  const shade = kind === "hr" ? sources.flatMap((s) => s.cadence_lock?.stretches.map((st) => st.ride_t) ?? []) : [];
  const extra = shade.length ? [el("span", { class: "lock-key" }, el("i"), "cadence lock")] : [];
  const canvas = el("canvas", { role: "img", "aria-label": `${title}, each source and the difference to A` });
  setPanel(section, title, { tip: "Point at the chart for each second's numbers", legend: legendOf(sources, kind, extra) }, canvas,
    note(`The strip underneath is ${sources.length > 2 ? "each source" : "B"} minus A. Point at the chart to read any moment.`, "zoom-only"));
  canvas._args = { t: series.t, values, colors: COLORS[kind], avg, shade, unit: UNIT[kind] };
  const draw = () => drawRide(canvas, canvas._args);
  draws[kind].push(draw);
  rideReadout(canvas, sources.map((s) => s.name));
}

// ---------- power ----------

function renderPower(grid, p) {
  const panels = Object.fromEntries([...grid.querySelectorAll("[data-panel]")].map((s) => [s.dataset.panel, s]));
  const { sources, pairs } = p;
  const two = pairs.length > 0;
  chartPanel(panels.chart, "power", p);

  // offset or scale
  if (two) {
    const canvas = el("canvas", { role: "img", "aria-label": "Each second: B's power against A's, with the fitted line" });
    const formula = (q) => (q.fit ? `${esc(q.label)} = ${q.fit.slope.toFixed(3)} × A ${q.fit.offset >= 0 ? "+" : "−"} ${Math.abs(q.fit.offset).toFixed(1)} W` : `${esc(q.label)}: no line`);
    const lines = [pairs.map((q, k) => `<span style="color:${COLORS.power[k + 1]}">●</span> <b>${formula(q)}</b>`).join(" &nbsp; ")];
    const more = pairs.map((q) => `${esc(q.label)}: r ${q.fit ? q.fit.r.toFixed(3) : "--"}${q.outliers ? ` · ${q.outliers} reading${q.outliers === 1 ? "" : "s"} left out (spikes)` : ""}`);
    setPanel(panels.scatter, "Offset or scale", { tip: "Is the gap a fixed number of watts, or a share of your power?" }, canvas,
      note(lines.join("<br>")),
      note(more.join("<br>"), "zoom-only"),
      note("Every dot is one second. On the dashed line both read the same. A line that climbs away from it as power rises is a "
        + "<b>scale</b> error: the meter reads a share too high or low, and only its maker's calibration fixes it. A line beside it, "
        + "the same distance at every power, is a <b>zero offset</b>: a zero offset (on the Devices screen) before the ride fixes it. "
        + "Readings far off the usual difference (spikes) are left out of the line.", "zoom-only explain"));
    canvas._args = [pairs, COLORS.power];
    draws.power.push(() => drawScatter(canvas, ...canvas._args));
  } else {
    setPanel(panels.scatter, "Offset or scale", { zoom: false }, emptyNote(`Needs a second ${NAME.power} in the ride.`));
  }

  // what it changes for you
  const a = sources[0];
  const rows = [
    ["Average", (s) => s.avg, " W"], ["Weighted", (s) => s.wp, " W"], ["Training load", (s) => s.load, "", true],
    ["Best 5 s", (s) => s.bests["5"], " W", true], ["Best 1 min", (s) => s.bests["60"], " W"], ["Best 5 min", (s) => s.bests["300"], " W", true],
    ["Best 20 min", (s) => s.bests["1200"], " W"], ["FTP from it", (s) => s.ftp, " W"],
    ["Max", (s) => s.max, " W", true], ["Work", (s) => s.work_kj, " kJ", true], ["Intensity", (s) => s.intensity, "", true, 2],
  ].map(([label, get, unit, zoomOnly, digits = 0]) => el("tr", { class: zoomOnly ? "zoom-only" : "" },
    td(label),
    ...sources.map((s) => td(get(s) == null ? "--" : `${f(get(s), digits)}${unit}`)),
    ...sources.slice(1).map((s) => { const d = pctOf(get(s), get(a)); return td(d == null ? "--" : `${signed(d)} %`, diffClass(d)); })));
  rows.push(el("tr", { class: "zoom-only" }, td("Time in zones"), ...sources.map((s) => td(zstack(s.zones))), ...sources.slice(1).map(() => td(""))));
  setPanel(panels.changes, "What it changes for you", { tip: "Your numbers from this ride, worked out with each source" },
    el("div", { class: "scroll" }, table(["", ...sources.map((s, i) => srcHead(s, "power", i)), ...sources.slice(1).map((s) => `${s.label} vs A`)], rows)),
    note("FTP from it: 95 % of the best 20 minutes (75 % of the best minute in a ramp test). A source that reads 3 % high gives "
      + "an FTP 3 % high, and every target from it is 3 % harder on the other source.", "zoom-only explain"));

  // where they differ: per zone, and per steady interval
  if (two) {
    const zones = [...new Set(pairs.flatMap((q) => q.bands.map((b) => b.zone)))].sort((x, y) => x - y);
    const scale = Math.max(5, ...pairs.flatMap((q) => q.bands.map((b) => Math.abs(b.pct)))) * 1.1;
    const bars = el("div", { class: "zbars" }, ...zones.map((z) => el("div", { class: "zbar", style: `--zone: var(--zone-${z})` },
      el("span", { class: "zbar__n", text: `Z${z}` }),
      el("div", { class: "rbar__set" }, ...pairs.map((q, k) => {
        const b = q.bands.find((x) => x.zone === z);
        const track = el("div", { class: "zbar__track", title: b ? `${b.seconds} s · A ${b.a} W, ${q.label} ${b.b} W` : "" },
          el("span", { class: "zbar__band", style: `left: ${50 - (2 / scale) * 50}%; width: ${(4 / scale) * 50}%` }));
        if (b) {
          const wdt = (Math.abs(b.pct) / scale) * 50;
          track.append(el("span", { class: "zbar__fill", style: `--c: ${COLORS.power[k + 1]}; ${b.pct >= 0 ? `left: 50%` : `left: ${50 - wdt}%`}; width: ${wdt}%` }));
        }
        return track;
      })),
      el("div", { class: "zbar__v" }, ...pairs.map((q, k) => { const b = q.bands.find((x) => x.zone === z); return el("span", { style: `color: ${pairs.length > 1 ? COLORS.power[k + 1] : "inherit"}`, text: b ? `${signed(b.pct)} %` : "--" }); })))));
    const steady = pairs[0].intervals.filter((iv) => iv.steady);
    const mean = steady.length ? steady.reduce((s, iv) => s + iv.pct, 0) / steady.length : null;
    const ivRows = pairs[0].intervals.map((iv) => el("tr", { style: iv.steady ? "" : "opacity: .5", title: iv.steady ? "" : "Not steady: left out of the average" },
      td(phaseName(iv)), td(iv.target ? `${iv.target} W` : "--"), td(`${f(iv.a)} W`), td(`${f(iv.b)} W`),
      td(signed(iv.diff, 1, " W")), td(`${signed(iv.pct)} %`, diffClass(iv.pct))));
    setPanel(panels.zones, `Where they differ · ${pairs.length > 1 ? "each" : "B"} − A`, { tip: "The difference in each power zone (by A's power), and in each steady interval" },
      bars,
      note(steady.length ? `Steady intervals: <b>${signed(mean)} %</b> on average over ${steady.length}. The teal band is ±2 %.` : "No steady intervals to compare. The teal band is ±2 %."),
      el("div", { class: "scroll zoom-only" }, table(["Interval", "Target", "A", pairs[0].label, "Δ", "Δ %"], ivRows)),
      note("Steady means the target held still; the first 15 s and the last 5 s of each interval are left out, where a source that reports later is still catching up.", "zoom-only explain"));
  } else {
    setPanel(panels.zones, "Where they differ", { zoom: false }, emptyNote(`Needs a second ${NAME.power} in the ride.`));
  }

  // through the ride (drift)
  if (two) {
    const q = pairs[0];
    const most = Math.max(2, ...q.chunks.map((c) => Math.abs(c.pct))) * 1.6; // room for the value over each column
    const cols = el("div", { class: "cols" }, ...q.chunks.map((c) => {
      const hgt = (Math.abs(c.pct) / most) * 50;
      return el("div", { class: "col", title: `${fmtClock(c.from_s)}: ${signed(c.pct)} % (off its own line ${signed(c.off_line_pct)} %)` },
        el("i", { style: `--c: ${COLORS.power[1]}; ${c.pct >= 0 ? `bottom: calc((100% - 16px) / 2 + 16px); height: calc((100% - 16px) * ${hgt / 100})` : `top: calc((100% - 16px) / 2); height: calc((100% - 16px) * ${hgt / 100})`}` }),
        el("b", { style: c.pct >= 0 ? `bottom: calc((100% - 16px) / 2 + 18px + (100% - 16px) * ${hgt / 100})` : `top: calc((100% - 16px) / 2 + 2px + (100% - 16px) * ${hgt / 100})`, text: `${signed(c.pct)}` }),
        el("span", { text: `${Math.round(c.from_s / 60)}′` }));
    }));
    const d = q.drift;
    const flag = !d ? el("div", { class: "drift-flag", text: "Drift needs a ride of 30 minutes or more." })
      : d.flag ? el("div", { class: "drift-flag is-warn", text: `${q.name} moved ${signed(d.change_pct)} % from the first 10 minutes to the last, more than the mix of power explains. `
          + "A zero offset after a 10 minute warm-up, before the hard part, should fix it." })
        : el("div", { class: "drift-flag is-ok", text: `No drift: ${q.name} stays within ${Math.abs(d.change_pct).toFixed(1)} % of its own line from start to end.` });
    setPanel(panels.drift, "Through the ride · B − A per 10 min", { tip: "Does the gap change as the ride goes on (a meter warming up)?" },
      cols, flag,
      note("Each column is 10 minutes. Drift is judged against the ride's own line, so a zero offset that weighs more in an easy part does not count as drift.", "zoom-only explain"));
  } else {
    setPanel(panels.drift, "Through the ride", { zoom: false }, emptyNote(`Needs a second ${NAME.power} in the ride.`));
  }

  // sensor health, cadence and balance
  const cad = p.cadence;
  const bal = p.balance;
  const healthRows = sources.map((s, i) => {
    const h = s.health;
    const cadIdx = cad?.sources.findIndex((c) => c.id === s.id) ?? -1;
    const cadDiff = cadIdx > 0 ? cad.diffs[cadIdx - 1]?.mean_diff : null;
    return el("tr", {},
      td(srcHead(s, "power", i, true)),
      td(f(h.rate_hz, 1)), td(minutes(h.missing_s ?? 0), h.missing_s > 10 ? "pos" : ""),
      td(`${h.dropouts}${h.dropouts ? ` · longest ${h.longest_dropout_s} s` : ""}`, h.dropouts ? "pos" : ""),
      td(String(h.spikes), h.spikes ? "bad" : ""), td(h.stuck_s ? `${h.stuck_s} s` : "0", h.stuck_s ? "bad" : ""),
      td(h.noise == null ? "--" : `±${f(h.noise, 1)} W`),
      td(s.cadence?.avg == null ? "--" : `${f(s.cadence.avg)} rpm${cadDiff != null ? ` (${signed(cadDiff)})` : ""}`),
      td(bal && bal.device_id === s.id ? `${f(bal.left)} / ${f(bal.right)}` : "--"));
  });
  const balRows = bal ? [
    el("tr", {}, td("Ride"), td(`${f(bal.left, 1)} / ${f(bal.right, 1)}`)),
    el("tr", {}, td("1st half → 2nd half"), td(`${f(bal.first_half_left, 1)} → ${f(bal.second_half_left, 1)} (${signed(bal.drift)})`)),
    ...bal.by_zone.map((z) => el("tr", { style: `--zone: var(--zone-${z.zone})` }, td(`Z${z.zone}`, "zone-cell"), td(`${f(z.left, 1)} / ${f(z.right, 1)}`))),
    ...bal.intervals.map((iv) => el("tr", {}, td(phaseName(iv)), td(`${f(iv.left, 1)} / ${f(iv.right, 1)}`))),
  ] : [];
  setPanel(panels.health, "Sensor health · cadence · left/right", { tip: "How well each source sent its readings" },
    el("div", { class: "scroll" }, table(["Source", "Readings / s", "Missing", "Dropouts", "Spikes", "Stuck", "Noise", "Cadence", "L / R %"], healthRows)),
    note("<b>Missing</b>: seconds without a reading while you rode (pauses don't count). <b>Dropouts</b>: 3 s or more in a row. "
      + "<b>Spikes</b>: a reading far above the seconds either side. <b>Stuck</b>: the same reading for 15 s while the other source moved. "
      + "<b>Noise</b>: how much the reading jumps from one second to the next while the target holds; pedals measure each stroke "
      + "and are often noisier than a trainer in ERG, which reports close to its target.", "zoom-only explain"),
    bal ? el("div", { class: "scroll zoom-only" }, table([`Left / right · ${bal.device}`, "L / R %"], balRows)) : null);
}

// ---------- heart rate ----------

function renderHr(grid, hr) {
  const panels = Object.fromEntries([...grid.querySelectorAll("[data-panel]")].map((s) => [s.dataset.panel, s]));
  const { sources, pairs } = hr;
  const two = pairs.length > 0;
  chartPanel(panels.chart, "hr", hr);

  // following the efforts
  if (two && hr.response.length) {
    const most = Math.max(10, ...hr.response.flatMap((r) => r.seconds.filter((x) => x != null)));
    const bars = el("div", { class: "rbars" }, ...hr.response.map((r) => el("div", { class: "rbar" },
      el("span", { class: "rbar__label", text: `${r.index == null ? "" : `#${r.index + 1} `}${r.from_w}→${r.to_w} W` }),
      el("div", { class: "rbar__set" }, ...r.seconds.map((sec, k) => el("div", { class: "rbar__row", style: `--c: ${COLORS.hr[k]}` },
        el("i", { style: `width: ${sec == null ? 0 : (sec / most) * 80}%` }), el("span", { text: sec == null ? "--" : `${sec} s` })))))));
    const avg = hr.response_avg.map((v, k) => `<span style="color:${COLORS.hr[k]}">${"ABC"[k]}</span> ${v == null ? "--" : `${f(v)} s`}`).join(" · ");
    setPanel(panels.response, "Following your efforts", { tip: "Seconds each sensor takes to show half of the rise at the start of a hard interval" },
      note(`Seconds to half of the rise, on average: ${avg}`), bars,
      note("At the start of each hard interval heart rate climbs for a minute or more. A sensor that takes longer to show it, often an optical one, "
        + "makes short intervals look easier than they were. The main sensor should be the one that follows sooner.", "zoom-only explain"));
  } else {
    setPanel(panels.response, "Following your efforts", { zoom: false },
      emptyNote(two ? "No hard starts in this ride (the target rising by 15 % of your FTP or more)." : `Needs a second ${NAME.hr} in the ride.`));
  }

  // what it changes
  const a = sources[0];
  const rows = [
    ["Average", (s) => s.avg, " bpm"], ["Max", (s) => s.max, " bpm"], ["HR drift", (s) => s.drift_pct, " %", 1],
    ["Watts per beat", (s) => s.watts_per_beat, "", 2],
  ].map(([label, get, unit, digits = 0]) => el("tr", {}, td(label),
    ...sources.map((s) => td(get(s) == null ? "--" : `${f(get(s), digits)}${unit}`)),
    ...sources.slice(1).map((s) => { const d = get(s) == null || get(a) == null ? null : get(s) - get(a); return td(d == null ? "--" : signed(d, digits)); })));
  rows.push(el("tr", {}, td("Time in zones"), ...sources.map((s) => td(zstack(s.zones))), ...sources.slice(1).map(() => td(""))));
  const zoneRows = (a.zones ?? []).map((z, n) => el("tr", { class: "zoom-only", style: `--zone: var(--zone-${z.n})` }, td(`Z${z.n} ${z.name}`, "zone-cell"),
    ...sources.map((s) => td(minutes(s.zones[n]?.seconds ?? 0))), ...sources.slice(1).map((s) => td(signed(((s.zones[n]?.seconds ?? 0) - z.seconds) / 60, 0, " min")))));
  setPanel(panels.changes, "What it changes for you", { tip: "Your heart rate numbers from this ride, with each sensor" },
    el("div", { class: "scroll" }, table(["", ...sources.map((s, i) => srcHead(s, "hr", i)), ...sources.slice(1).map((s) => `${s.label} − A`)], [...rows, ...zoneRows])),
    note("HR drift: how much heart rate rose against power from the first half to the second. Watts per beat: weighted power ÷ average heart rate.", "zoom-only explain"));

  // interval by interval
  if (two) {
    const q = pairs[0];
    const ivRows = q.intervals.map((iv) => el("tr", {}, td(phaseName(iv)), td(f(iv.a_avg)), td(f(iv.b_avg)),
      td(signed(iv.diff, 0), Math.abs(iv.diff ?? 0) > 5 ? "bad" : Math.abs(iv.diff ?? 0) > 2 ? "pos" : "ok"), td(f(iv.a_max)), td(f(iv.b_max))));
    setPanel(panels.intervals, `Interval by interval · A and ${q.label}`, { tip: "Average and max heart rate in each work interval" },
      q.intervals.length
        ? el("div", { class: "scroll" }, table(["Interval", "A avg", `${q.label} avg`, "Δ", "A max", `${q.label} max`], ivRows))
        : emptyNote("No work intervals of 30 s or more in this ride."),
      note("Minutes a sensor followed your cadence are left out here and in the lag.", "zoom-only explain"));
  } else {
    setPanel(panels.intervals, "Interval by interval", { zoom: false }, emptyNote(`Needs a second ${NAME.hr} in the ride.`));
  }

  // cadence lock and RR
  const facts = sources.map((s, i) => {
    const lock = s.cadence_lock;
    if (lock.seconds) {
      const list = lock.stretches.map((st) => `${fmtClock(st.ride_t[0])}–${fmtClock(st.ride_t[1])}`);
      return el("div", { class: "fact is-warn" }, el("b", { text: `${s.label} · ${s.name}: on your cadence for ${minutes(lock.seconds)}` }),
        el("span", { text: `${list.slice(0, 3).join(" · ")}${list.length > 3 ? ` · +${list.length - 3}` : ""}` }),
        el("span", { class: "zoom-only", text: "An optical sensor can count pedal strokes instead of heartbeats. Wear it tighter, higher on the arm, or away from the wrist bone." }));
    }
    return el("div", { class: "fact is-ok", style: `--c: ${COLORS.hr[i]}` }, el("b", { text: `${s.label} · ${s.name}: no cadence lock` }),
      el("span", { text: s.rr ? `Sends beat-to-beat (RR) intervals · ${s.rr.beats} beats · ${f(s.rr.artefact_pct, 1)} % artefacts` : "No beat-to-beat (RR) intervals" }));
  });
  facts.push(el("div", { class: "fact" }, el("b", { text: hr.rr_source ? `RR intervals from ${hr.rr_source}` : "No RR intervals" }),
    el("span", { text: hr.rr_source ? "The aerobic threshold (DFA α1) on the summary is worked out from them." : "The aerobic threshold (DFA α1) needs a chest strap that sends them." })));
  setPanel(panels.lock, "Cadence lock and RR", { tip: "A heart rate on your cadence, and which sensor sends beat-to-beat intervals" },
    el("div", { class: "facts" }, ...facts));

  // health
  const healthRows = sources.map((s, i) => {
    const h = s.health;
    const pair = i ? pairs[i - 1] : null;
    return el("tr", {},
      td(srcHead(s, "hr", i, true)), td(f(h.rate_hz, 1)), td(minutes(h.missing_s ?? 0), h.missing_s > 10 ? "pos" : ""),
      td(`${h.dropouts}${h.dropouts ? ` · longest ${h.longest_dropout_s} s` : ""}`, h.dropouts ? "pos" : ""),
      td(String(h.spikes), h.spikes ? "bad" : ""), td(h.stuck_s ? `${h.stuck_s} s` : "0", h.stuck_s ? "bad" : ""),
      td(pair ? signed(pair.mean_diff, 1, " bpm") : "A"),
      td(pair ? (pair.lag_s == null ? "--" : `${Math.abs(pair.lag_s).toFixed(1)} s ${pair.lag_s >= 0 ? "later" : "earlier"}`) : ""),
      td(pair ? f(pair.correlation, 2) : ""));
  });
  setPanel(panels.health, "Sensor health · difference · lag", { tip: "How well each sensor sent its readings, and how it compares with A" },
    el("div", { class: "scroll" }, table(["Sensor", "Readings / s", "Missing", "Dropouts", "Spikes", "Stuck", "vs A", "Lag", "Corr."], healthRows)),
    note("<b>Lag</b>: how much later the sensor shows the same change as A. <b>Corr.</b>: 1 means both rise and fall together. "
      + "<b>Spikes</b>: a jump of 25 bpm or more for a single second.", "zoom-only explain"));
}

// ---------- share picture ----------

/** Lines of `text` that fit `width` in the context's current font. */
function wrap(ctx, text, width) {
  const lines = [];
  let line = "";
  for (const word of text.split(" ")) {
    const next = line ? `${line} ${word}` : word;
    if (ctx.measureText(next).width > width && line) { lines.push(line); line = word; } else line = next;
  }
  if (line) lines.push(line);
  return lines;
}
function frame(ctx, x, y, w, h, color = "#2A1A44") {
  ctx.save();
  ctx.strokeStyle = color;
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.roundRect(x, y, w, h, 14);
  ctx.stroke();
  ctx.restore();
}

/** A picture of the open tab, drawn at 1600 × 900 and placed for Strava,: the verdict, the ride chart, the line (power) and the main numbers. */
async function sharePicture() {
  await document.fonts.ready;
  const kind = tab;
  const data = report[kind];
  if (!data) return;
  const W = 1600;
  const H = 900;
  const c = document.createElement("canvas");
  c.width = W; c.height = H;
  const ctx = c.getContext("2d");
  const mono = (size) => `${size}px "Martian Mono", monospace`;
  const head = (size, weight = 700) => `${weight} ${size}px "Chakra Petch", sans-serif`;
  ctx.fillStyle = "#070B0A";
  ctx.fillRect(0, 0, W, H);

  ctx.save();
  ctx.font = head(46);
  ctx.fillStyle = "#FFD6E6";
  ctx.shadowColor = "#FF3D81";
  ctx.shadowBlur = 18;
  ctx.fillText(`SENSOR COMPARISON · ${kind === "power" ? "POWER" : "HEART RATE"}`, 48, 82);
  ctx.restore();
  ctx.font = mono(17);
  ctx.fillStyle = "#B6A9D4";
  ctx.fillText($("sub").textContent.toUpperCase(), 48, 116);

  // the verdict
  const level = $("verdict").dataset.level;
  const vc = { agree: "#36E3C4", noticeable: "#FFC93C", check: "#FF3D81" }[level] ?? "#3A2660";
  ctx.font = head(25, 500);
  const vlines = wrap(ctx, $("verdict-text").textContent, W - 140).slice(0, 3);
  const vh = 30 + vlines.length * 34;
  frame(ctx, 40, 140, W - 80, vh, vc);
  ctx.fillStyle = vc;
  ctx.beginPath(); ctx.arc(66, 140 + 34, 8, 0, 2 * Math.PI); ctx.fill();
  ctx.fillStyle = "#FFF6E5";
  vlines.forEach((l, i) => ctx.fillText(l, 88, 140 + 43 + i * 34));

  // the ride chart, and the line of B against A (power)
  const top = 140 + vh + 24;
  const grid = $(`grid-${kind}`);
  const chart = grid.querySelector('[data-panel="chart"] canvas');
  const right = kind === "power" ? grid.querySelector('[data-panel="scatter"] canvas') : null;
  const chartW = right ? 1000 : W - 80;
  const chartH = 380;
  frame(ctx, 40, top, chartW, chartH + 50);
  ctx.font = mono(15);
  ctx.fillStyle = "#B6A9D4";
  ctx.fillText(`${kind === "power" ? "POWER" : "HEART RATE"} OVER THE RIDE`, 60, top + 32);
  let lx = 40 + chartW - 20;
  for (let i = data.sources.length - 1; i >= 0; i--) { // the legend, from the right
    const label = `${data.sources[i].label} · ${short(data.sources[i].name)}`;
    lx -= ctx.measureText(label).width;
    ctx.fillStyle = COLORS[kind][i];
    ctx.fillText(label, lx, top + 32);
    ctx.fillRect(lx - 26, top + 24, 18, 4);
    lx -= 50;
  }
  const fresh = (w, h) => Object.assign(document.createElement("canvas"), { _fixed: { w, h } });
  if (chart?._args) {
    const off = fresh(chartW - 32, chartH - 6);
    drawRide(off, chart._args);
    ctx.drawImage(off, 56, top + 44);
  }
  if (right?._args) {
    const x = 40 + chartW + 20;
    const w = W - 40 - x;
    frame(ctx, x, top, w, chartH + 50);
    ctx.fillStyle = "#B6A9D4";
    ctx.fillText("B AGAINST A, EACH SECOND", x + 20, top + 32);
    const off = fresh(w - 40, chartH - 6);
    drawScatter(off, ...right._args);
    ctx.drawImage(off, x + 20, top + 44);
  }

  // the main numbers
  const ny = top + chartH + 80;
  const rows = kind === "power"
    ? [["Average", (s) => `${f(s.avg)} W`], ["Weighted", (s) => `${f(s.wp)} W`], ["Best 20 min", (s) => s.bests["1200"] == null ? "--" : `${f(s.bests["1200"])} W`],
      ["FTP from it", (s) => `${f(s.ftp)} W`], ["Dropouts · spikes", (s) => `${s.health.dropouts} · ${s.health.spikes}`]]
    : [["Average", (s) => `${f(s.avg)} bpm`], ["Max", (s) => `${f(s.max)} bpm`], ["Watts per beat", (s) => f(s.watts_per_beat, 2)],
      ["Cadence lock", (s) => minutes(s.cadence_lock.seconds)], ["Dropouts · spikes", (s) => `${s.health.dropouts} · ${s.health.spikes}`]];
  const colW = (W - 80) / (rows.length + 1);
  ctx.font = mono(14);
  rows.forEach(([label], k) => { ctx.fillStyle = "#B6A9D4"; ctx.fillText(label.toUpperCase(), 40 + colW * (k + 1), ny); });
  data.sources.forEach((s, i) => {
    const y = ny + 40 + i * 38;
    ctx.font = mono(15);
    ctx.fillStyle = COLORS[kind][i];
    ctx.fillText(`${s.label} · ${short(s.name)}`, 40, y);
    ctx.font = head(26, 600);
    ctx.fillStyle = "#FFF6E5";
    rows.forEach(([, get], k) => ctx.fillText(get(s), 40 + colW * (k + 1), y));
  });
  const pair = data.pairs[0];
  if (pair) {
    const facts = kind === "power"
      ? [`${pair.label} − A ${signed(pair.mean_diff_pct)} %`, pair.fit ? `${pair.label} = ${pair.fit.slope.toFixed(3)} × A ${pair.fit.offset >= 0 ? "+" : "−"} ${Math.abs(pair.fit.offset).toFixed(1)} W` : null,
        pair.lag_s == null ? null : `lag ${Math.abs(pair.lag_s).toFixed(1)} s`, `r ${f(pair.correlation, 3)}`]
      : [`${pair.label} − A ${signed(pair.mean_diff, 1, " bpm")}`, pair.lag_s == null ? null : `lag ${Math.abs(pair.lag_s).toFixed(1)} s`,
        data.response_avg?.every((v) => v != null) ? `half the rise in ${data.response_avg.map((v) => `${f(v)} s`).join(" / ")}` : null, `r ${f(pair.correlation, 3)}`];
    ctx.font = mono(16);
    ctx.fillStyle = "#FFF6E5";
    ctx.fillText(facts.filter(Boolean).join("   ·   "), 40, H - 70);
  }
  ctx.font = mono(14);
  ctx.fillStyle = "#B6A9D4";
  ctx.fillText("WATT DISCO · INDOOR CYCLING · FREE, SOURCE AVAILABLE", 40, H - 30);

  const blob = await new Promise((done) => c.toBlob(done, "image/png"));
  await storePicture(blob, `wattdisco-sensors-${rideId}-${kind}.png`); // into the pictures folder, no dialog
}
$("share").addEventListener("click", () => sharePicture());

// ---------- compare with a .fit from a bike computer (core/fit_import.py) ----------

const IMPORTED = "imported-fit";
const hasImport = () => ["power", "hr"].some((k) => report?.[k]?.sources.some((s) => s.id === IMPORTED));
function showImportButton() {
  const on = hasImport();
  $("add-fit").textContent = on ? "Remove .fit" : "Add .fit";
  $("add-fit").title = on ? "Take the imported file out of the comparison" : $("add-fit").dataset.title;
}
$("add-fit").dataset.title = $("add-fit").title;
$("add-fit").addEventListener("click", async () => {
  if (!hasImport()) { $("fit-file").click(); return; }
  await fetch(`/api/rides/${rideId}/import-fit`, { method: "DELETE" });
  for (const k of ["power", "hr"]) if (refs[k] === IMPORTED) refs[k] = null;
  toast("Imported file removed");
  load();
});
$("fit-file").addEventListener("change", async () => {
  const file = $("fit-file").files[0];
  $("fit-file").value = "";
  if (!file) return;
  toast(`Lining up ${file.name}…`, { ms: 20000 });
  const r = await fetch(`/api/rides/${rideId}/import-fit`, {
    method: "POST", body: await file.arrayBuffer(),
    headers: { "Content-Type": "application/octet-stream", "X-Filename": file.name.replace(/[^\w .()-]/g, "") },
  });
  const info = await r.json().catch(() => ({}));
  if (!r.ok) { toast(info.detail ?? "That file could not be added", { warn: true, ms: 6000 }); return; }
  const off = info.shift_s ? `${Math.abs(info.shift_s)} s ${info.shift_s > 0 ? "behind" : "ahead"}` : "on time";
  toast(`${info.name} added · its clock was ${off} · lined up by ${info.by === "power" ? "power" : "heart rate"} (r ${info.correlation.toFixed(2)})`, { ms: 6000 });
  load();
});

// ---------- page ----------

function renderVerdict() {
  const data = report[tab];
  const box = $("verdict");
  const pairs = data?.pairs ?? [];
  const order = ["agree", "noticeable", "check"];
  box.dataset.level = pairs.map((q) => q.verdict?.level).filter(Boolean)
    .reduce((acc, l) => (order.indexOf(l) > order.indexOf(acc) ? l : acc), pairs.length ? "agree" : "");
  $("verdict").classList.toggle("is-long", pairs.length > 1);
  $("verdict-text").textContent = !data ? `No ${NAME[tab]} in this ride.`
    : pairs.length ? pairs.map((q) => q.verdict.text).join("  ") : `Only one ${NAME[tab]} in this ride: nothing to compare it with. Its health is below.`;
  $("chips").replaceChildren(...(data?.sources ?? []).map((s, i) => {
    const b = el("button", { class: `src-chip${i === 0 ? " is-ref" : ""}`, type: "button", style: `--c: ${COLORS[tab][i]}`,
      title: i === 0 ? "A: the others are compared with this one" : `Compare the others with ${s.name}` }, el("i"), `${s.label} · ${s.name}`);
    b.setAttribute("aria-pressed", String(i === 0));
    if (i) b.addEventListener("click", () => { refs[tab] = s.id; load(); });
    return b;
  }));
}

function render() {
  draws.power = [];
  draws.hr = [];
  // only one kind has two sources or more: show that one, without the Power / Heart rate switch
  const can = (kind) => (report[kind]?.sources?.length ?? 0) >= 2;
  const only = can("power") !== can("hr") ? (can("power") ? "power" : "hr") : null;
  tabs.hidden = !!only;
  if (only && tab !== only) { tab = only; tabs.set(tab); }
  const label = report.started ? new Date(report.started).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : rideId;
  $("sub").textContent = `${report.name} · ${label}${report.sim ? " · simulated" : ""}`;
  $("csv").href = `/api/rides/${rideId}/compare.csv${refQuery()}`;
  showImportButton();
  for (const kind of ["power", "hr"]) {
    const grid = $(`grid-${kind}`);
    if (report[kind]) (kind === "power" ? renderPower : renderHr)(grid, report[kind]);
    else for (const s of grid.querySelectorAll("[data-panel]")) setPanel(s, s.dataset.panel, { zoom: false }, emptyNote(`No ${NAME[kind]} in this ride.`));
  }
  showTab();
}

function showTab() {
  $("grid-power").hidden = tab !== "power";
  $("grid-hr").hidden = tab !== "hr";
  renderVerdict();
  const q = new URLSearchParams({ ride: rideId, ...Object.fromEntries(Object.entries(refs).filter(([, v]) => v)), ...(tab === "hr" ? { tab } : {}) });
  history.replaceState(null, "", `/breakdown.html?${q}`);
  requestAnimationFrame(redraw);
}

function redraw() {
  for (const draw of draws[tab]) draw();
}

async function load() {
  const q = refQuery();
  const [r1, r2] = await Promise.all([fetch(`/api/rides/${rideId}/sensors${q}`), fetch(`/api/rides/${rideId}/compare${q}`)]);
  if (!r1.ok) {
    $("empty").hidden = false;
    $("verdict").hidden = $("grid-power").hidden = $("grid-hr").hidden = true;
    return;
  }
  report = await r1.json();
  bench = r2.ok ? await r2.json() : null;
  render();
}

const tabs = chipGroup([{ value: "power", label: "Power" }, { value: "hr", label: "Heart rate" }],
  { value: tab, label: "Power or heart rate", onChange: (v) => { tab = v; showTab(); } });
tabs.classList.add("segmented");
$("tabs").replaceWith(tabs);
addEventListener("keydown", (e) => {
  if (e.target.closest?.("input, textarea") || e.metaKey || e.ctrlKey || e.altKey) return;
  if ((e.key === "1" || e.key === "2") && !tabs.hidden) { tab = e.key === "1" ? "power" : "hr"; tabs.set(tab); showTab(); }
});
let resizeTimer = 0;
addEventListener("resize", () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(redraw, 80); });

if (!rideId) {
  $("empty").hidden = false;
  $("verdict").hidden = $("grid-power").hidden = $("grid-hr").hidden = true;
} else {
  Object.assign($("back"), { href: `/summary.html?ride=${rideId}` });
  $("csv").href = `/api/rides/${rideId}/compare.csv${refQuery()}`;
  load();
}
