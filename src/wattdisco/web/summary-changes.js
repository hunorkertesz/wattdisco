// The summary against another ride: the change on each tile, the Compare view, and the charts with their read-outs.
import { drawSummaryChart, drawTargetDiffChart } from "/charts.js";
import { effortColor, el, fmtClock, neonSelect } from "/components.js";
import { $, num, rideRows, signed } from "/summary-base.js";
import { drawInsights } from "/summary-insights.js";
import { COMPARED, METRIC, averageMetrics, comparisonChoices, delta, drawCurves, drawOverlay, drawSparkline, fmtMetric, metricsOfRow, metricsOfSummary, trendOf } from "/summary-compare.js";
import { speed, speedUnit } from "/units.js";

// The power curve's difference at each duration, this ride minus the other, as bars either side of zero.
function renderCurveDiff(mine, other) {
  const box = $("cmp-curve-diff");
  const rows = CURVE_S.map((sec) => ({ sec, a: mine?.[String(sec)], b: other?.[String(sec)] }))
    .filter((r) => r.a != null && r.b != null).map((r) => ({ ...r, pct: ((r.a - r.b) / r.b) * 100 }));
  if (!rows.length) { box.replaceChildren(el("p", { class: "mono cmp-dash__none", text: "Pick a ride to compare with to see the difference." })); return; }
  const most = Math.max(2, ...rows.map((r) => Math.abs(r.pct)));
  box.replaceChildren(el("span", { class: "mono curve-diff__title", text: `This ride against ${cmp.curveOtherName}, at each duration` }),
    ...rows.map((r) => el("div", { class: `curve-diff__row ${r.pct >= 0 ? "is-up" : "is-down"}` },
      el("span", { class: "mono", text: curveName(r.sec) }),
      el("span", { class: "curve-diff__track" },
        el("span", { class: "curve-diff__bar", style: `width:${(Math.abs(r.pct) / most) * 50}%` })),
      el("b", { text: `${pm(r.a - r.b, 0)} W` }),
      el("span", { class: "mono", text: `${pm(r.pct, 1)} %` }))));
}

// History's ⇄ opens summary.html?ride=…&with=…: read once, before the view switch rewrites the address
const WITH_ID = new URLSearchParams(location.search).get("with");

// ---------- comparing with earlier rides ----------
const cmp = { rows: [], choices: [], choice: null, other: null, otherSummary: null, mine: null };

function compareLabel() {
  const c = cmp.choice;
  return !c ? "" : c.value === "avg28" ? "28-day avg" : new Date(c.row.started).toLocaleDateString("en-GB", { day: "numeric", month: "short" });
}

// every headline tile: the change against the comparison, and in nerd mode the trend over recent rides
function decorateTiles(s) {
  for (const tile of document.querySelectorAll("[data-metric]")) {
    const m = METRIC[tile.dataset.metric];
    let d = tile.querySelector(".stat__delta");
    if (!d) {
      d = el("small", { class: "stat__delta" });
      tile.querySelector(".stat__v").after(d);
    }
    const ch = cmp.other ? delta(m, cmp.mine[m.key], cmp.other[m.key]) : null;
    d.textContent = ch ? ch.text : "";
    d.className = `stat__delta${ch?.tone ? ` is-${ch.tone}` : ""}`;
    d.title = ch && cmp.other ? `${cmp.choice.label}: ${fmtMetric(m, cmp.other[m.key])}` : "";
    if (tile.closest('[data-view="nerd"]')) {
      let c = tile.querySelector(".spark");
      if (!c) {
        c = el("canvas", { class: "spark", "aria-hidden": "true", title: "Your recent rides, this one last" });
        tile.append(c);
      }
      if (!c.closest("[hidden]")) drawSparkline(c, trendOf(m.key, s, cmp.rows), getComputedStyle(tile.querySelector(".stat__v")).color);
    }
  }
}

function renderCompare(s) {
  const c = cmp.choice;
  cmp.ftp = s.ftp;
  $("cmp-title").textContent = c ? `This ride vs ${c.label}` : "Pick something to compare with";
  $("cmp-grid").replaceChildren(
    el("span", { class: "mono cmp__h" }), el("span", { class: "mono cmp__h", text: "This ride" }),
    el("span", { class: "mono cmp__h", text: c ? compareLabel() : "--" }), el("span", { class: "mono cmp__h", text: "Change" }),
    ...COMPARED.flatMap((m) => {
      const mine = cmp.mine[m.key], other = cmp.other?.[m.key];
      if (mine == null && other == null) return [];
      const ch = delta(m, mine, other);
      return [el("span", { class: "cmp__l", text: m.label, title: m.title ?? "" }),
        el("b", { text: fmtMetric(m, mine) }), el("span", { class: "cmp__o", text: fmtMetric(m, other) }),
        el("span", { class: `cmp__d${ch?.tone ? ` is-${ch.tone}` : ""}`, text: ch?.text ?? "" })];
    }));
  renderCompareDash(c);
  $("cmp-curve-other").textContent = c ? (c.value === "avg28" ? "best of 28 days" : compareLabel()) : "other";
  if (!$("cmp-curve").closest("[hidden]")) {
    let otherBests = c?.row?.bests ?? null;
    if (c?.value === "avg28") {
      otherBests = {};
      for (const r of c.rows) for (const [k, v] of Object.entries(r.bests ?? {})) otherBests[k] = Math.max(otherBests[k] ?? 0, v);
    }
    drawCurves($("cmp-curve"), s.bests, otherBests);
    cmp.curveMine = s.bests; cmp.curveOther = otherBests; cmp.weight = s.weight_kg;
    cmp.curveOtherName = c?.value === "avg28" ? "Best of 28 days" : c ? compareLabel() : "Other";
    chartReadout($("cmp-curve"), curveRows);
    chartReadout($("cmp-overlay"), overlayRows);
    renderCurveDiff(s.bests, otherBests);
    $("cmp-overlay-none").hidden = !!cmp.otherSummary;
    $("cmp-overlay").hidden = !cmp.otherSummary;
    if (cmp.otherSummary) drawOverlay($("cmp-overlay"), s, cmp.otherSummary);
  }
  // interval by interval: the same workout ridden before, matched in order
  const mineIv = s.intervals.filter((i) => i.work);
  const otherIv = (cmp.otherSummary?.intervals ?? []).filter((i) => i.work);
  const same = cmp.otherSummary && c?.same && otherIv.length === mineIv.length && mineIv.length > 0;
  $("cmp-iv-none").hidden = !!same;
  $("cmp-iv").closest(".table-scroll").hidden = !same;
  if (same) {
    $("cmp-iv").replaceChildren(...mineIv.map((iv, k) => {
      const o = otherIv[k];
      const dhr = iv.avg_hr != null && o.avg_hr != null ? iv.avg_hr - o.avg_hr : null;
      return el("tr", {},
        el("td", { text: String(k + 1) }),
        el("td", { text: `${num(iv.avg_power)} W` }), el("td", { class: "cmp__o", text: `${num(o.avg_power)} W` }),
        el("td", { text: iv.avg_hr == null ? "--" : `${num(iv.avg_hr)}` }), el("td", { class: "cmp__o", text: o.avg_hr == null ? "--" : num(o.avg_hr) }),
        el("td", { class: dhr == null ? "" : dhr < -0.5 ? "is-good" : dhr > 0.5 ? "is-bad" : "", text: dhr == null ? "--" : `${signed(dhr, 0)} bpm` }));
    }));
  }
}

// Enlarged compare: what changed most, in words, and a card per number with both rides side by side as bars.
const CMP_GROUPS = [
  ["Power", ["avg_power", "wp", "intensity", "load", "vi", "on_target", "ef"]],
  ["Heart rate", ["avg_hr", "max_hr", "hr_drift", "hrr", "aet"]],
  ["Ride", ["duration", "distance", "work", "avg_cadence", "avg_torque", "smoothness", "balance", "climb_time", "climb_wkg", "vam", "climbed"]],
];
const SAY = { // how a change reads in words, by metric (falls back to the label)
  avg_power: (d, a) => `${a} W ${d > 0 ? "more" : "less"} average power`,
  wp: (d, a) => `weighted power ${a} W ${d > 0 ? "higher" : "lower"}`,
  avg_hr: (d, a) => `heart rate ${a} bpm ${d > 0 ? "higher" : "lower"} on average`,
  max_hr: (d, a) => `max heart rate ${a} bpm ${d > 0 ? "higher" : "lower"}`,
  ef: (d) => `${d > 0 ? "more" : "fewer"} watts per heartbeat${d > 0 ? ": more power for the same effort" : ""}`,
  on_target: (d, a) => `${a} % ${d > 0 ? "more" : "less"} time on target`,
  hr_drift: (d) => `heart rate drifted ${d > 0 ? "more" : "less"} over the ride`,
  hrr: (d, a) => `heart rate fell ${a} bpm ${d > 0 ? "more" : "less"} after the last effort`,
  load: (d, a) => `training load ${a} ${d > 0 ? "higher" : "lower"}`,
};
// the colour of a number, as on the summary tiles: power in the zone of its watts, heart rate pink, cadence cyan,
// load yellow, variability purple, estimates teal
function metricColor(key, v, ftp) {
  if (["avg_power", "wp"].includes(key)) return v && ftp ? effortColor(v, ftp) : "var(--cyan)";
  if (key === "intensity") return v && ftp ? effortColor(v * ftp, ftp) : "var(--cyan)";
  if (["avg_hr", "max_hr", "hr_drift", "hrr", "aet"].includes(key)) return "#FF6B7A";
  if (["avg_cadence", "balance", "avg_torque", "smoothness"].includes(key)) return "var(--cyan)";
  if (key === "load") return "var(--yellow)";
  if (key === "vi") return "#B44DFF";
  if (key === "on_target") return "var(--teal)";
  if (key === "ef") return "var(--teal)";
  return "var(--teal)";
}
function renderCompareDash(c) {
  const box = $("cmp-dash");
  if (!c || !cmp.other) { box.replaceChildren(el("p", { class: "mono cmp-dash__none", text: "Pick a ride to compare with (Compare with, at the top)." })); return; }
  const rows = COMPARED.map((m) => {
    const mine = cmp.mine[m.key], other = cmp.other[m.key];
    if (mine == null || other == null) return null;
    const ch = delta(m, mine, other);
    const pct = other ? ((mine - other) / Math.abs(other)) * 100 : null;
    return { m, mine, other, ch, pct };
  }).filter(Boolean);
  const byKey = Object.fromEntries(rows.map((r) => [r.m.key, r]));
  // the biggest changes that matter: power and heart rate first, then the rest, by size
  const ranked = rows.filter((r) => r.ch && r.ch.text !== "same" && r.pct != null && Math.abs(r.pct) >= 1)
    .sort((a, b) => (b.ch.tone ? 1 : 0) - (a.ch.tone ? 1 : 0) || Math.abs(b.pct) - Math.abs(a.pct)).slice(0, 4);
  const sentence = (r) => {
    const a = Math.abs(r.mine - r.other);
    const amount = r.m.fmt ? r.m.fmt(a) : a.toFixed(r.m.digits ?? 0);
    const text = SAY[r.m.key] ? SAY[r.m.key](r.mine - r.other, amount) : `${r.m.label.toLowerCase()} ${r.ch.text}`;
    return el("li", { class: `cmp-dash__point${r.ch.tone ? ` is-${r.ch.tone}` : ""}` },
      el("b", { text: `${r.pct > 0 ? "▲" : "▼"} ${Math.abs(r.pct).toFixed(Math.abs(r.pct) < 10 ? 1 : 0)} %` }),
      el("span", { text: text.charAt(0).toUpperCase() + text.slice(1) }));
  };
  const ftp = cmp.ftp;
  const card = (r) => {
    // the bars start a little below the smaller value, so a few per cent of difference is still visible
    const hi = Math.max(Math.abs(r.mine), Math.abs(r.other)) || 1;
    const lo = Math.min(Math.abs(r.mine), Math.abs(r.other)) * 0.8;
    const share = (v) => 10 + ((Math.abs(v) - lo) / Math.max(1e-9, hi - lo)) * 90;
    return el("div", { class: `cmp-card${r.ch?.tone ? ` is-${r.ch.tone}` : ""}`, title: r.m.title ?? "",
      style: `--acc:${metricColor(r.m.key, r.mine, ftp)}` },
      el("span", { class: "mono cmp-card__l", text: r.m.label }),
      el("div", { class: "cmp-card__v" }, el("b", { text: fmtMetric(r.m, r.mine) }),
        el("span", { class: "cmp-card__d", text: r.ch?.text ?? "" })),
      el("div", { class: "cmp-card__bars" },
        el("span", { class: "cmp-card__bar is-mine", style: `width:${share(r.mine)}%` }),
        el("span", { class: "cmp-card__bar is-other", style: `width:${share(r.other)}%` })),
      el("span", { class: "mono cmp-card__o", text: `${compareLabel()}: ${fmtMetric(r.m, r.other)}` }));
  };
  box.replaceChildren(
    el("div", { class: "cmp-dash__head" },
      el("span", { class: "mono", text: `What changed against ${compareLabel()}` }),
      el("span", { class: "cmp__legend" }, el("i", { class: "is-mine" }), "this ride ", el("i", { class: "is-other" }), compareLabel())),
    ranked.length ? el("ol", { class: "cmp-dash__points" }, ...ranked.map(sentence))
      : el("p", { class: "mono cmp-dash__none", text: "Hardly any difference: the two rides are within 1 % on every number." }),
    // one screen (for a screenshot): every number's change on the left, the cards by group on the right
    el("div", { class: "cmp-dash__body" },
      changeChart(rows, ftp),
      el("div", { class: "cmp-dash__groups" }, ...CMP_GROUPS.map(([name, keys]) => {
        const cards = keys.map((k) => byKey[k]).filter(Boolean).map(card);
        return cards.length ? el("div", { class: "cmp-dash__group" }, el("span", { class: "mono cmp-dash__gname", text: name }),
          el("div", { class: "cmp-dash__cards" }, ...cards)) : null;
      }).filter(Boolean))));
}

// every number's change in %, as bars either side of zero, in the number's own colour (good teal, bad red edge)
function changeChart(rows, ftp) {
  const list = rows.filter((r) => r.pct != null && r.m.key !== "duration");
  if (!list.length) return null;
  const most = Math.max(2, ...list.map((r) => Math.min(40, Math.abs(r.pct))));
  return el("div", { class: "change-chart" },
    el("span", { class: "mono cmp-dash__gname", text: "Change of every number, in %" }),
    ...list.map((r) => el("div", { class: `change-chart__row${r.ch?.tone ? ` is-${r.ch.tone}` : ""}`, style: `--acc:${metricColor(r.m.key, r.mine, ftp)}` },
      el("span", { class: "mono", text: r.m.label }),
      el("span", { class: "change-chart__track" },
        el("span", { class: `change-chart__bar ${r.pct >= 0 ? "is-up" : "is-down"}`, style: `width:${(Math.min(40, Math.abs(r.pct)) / most) * 50}%` })),
      el("b", { text: `${pm(r.pct, 1)} %` }))));
}

async function chooseComparison(value, s) {
  cmp.choice = cmp.choices.find((c) => c.value === value) ?? null;
  cmp.other = !cmp.choice ? null : cmp.choice.row ? metricsOfRow(cmp.choice.row) : averageMetrics(cmp.choice.rows);
  cmp.otherSummary = null;
  try { localStorage.setItem("wd.summary.compare", cmp.choice?.value === "avg28" ? "avg28" : value === "none" ? "none" : "auto"); } catch { /* private window */ }
  decorateTiles(s);
  renderCompare(s);
  if (cmp.choice?.row) {
    const r = await fetch(`/api/rides/${encodeURIComponent(cmp.choice.row.id)}/summary`).catch(() => null);
    if (r?.ok && cmp.choice?.value === value) {
      cmp.otherSummary = await r.json();
      renderCompare(s);
    }
  }
}

export async function setupCompare(s) {
  cmp.mine = metricsOfSummary(s);
  cmp.rows = await rideRows();
  cmp.choices = comparisonChoices(s, cmp.rows);
  // opened from History's ⇄ (summary.html?ride=…&with=…): that ride, even when it is not among the usual choices
  const withId = WITH_ID;
  const withRow = withId && cmp.rows.find((r) => r.id === withId);
  if (withRow && !cmp.choices.some((c) => c.row?.id === withId)) {
    const when = new Date(withRow.started).toLocaleDateString("en-GB", { day: "numeric", month: "short" });
    cmp.choices.push({ value: `ride:${withId}`, label: `${when} · ${withRow.name}`, row: withRow });
  }
  let pref = "auto";
  try { pref = localStorage.getItem("wd.summary.compare") ?? "auto"; } catch { /* private window */ }
  const start = withRow ? `ride:${withId}`
    : pref === "none" ? "none" : pref === "avg28" && cmp.choices.some((c) => c.value === "avg28") ? "avg28" : cmp.choices[0]?.value ?? "none";
  const picker = neonSelect({ label: "Compare with",
    options: [{ value: "none", label: "Nothing" }, ...cmp.choices.map((c) => ({ value: c.value, label: c.label }))],
    value: start, onChange: (v) => chooseComparison(v, s) });
  picker.id = "compare-pick";
  $("compare-pick").replaceWith(picker);
  await chooseComparison(start, s);
}

// Point at a ride chart: a line at that second and its numbers (power and its 10 s average, target, heart rate,
// estimated speed). The chart spans the canvas width, so the second is the pointer's share of the ride.
// A readout on any chart of this page: a line where the pointer is and a box with `rows(share, canvas)`, where share
// is the pointer's place across the canvas (0 left … 1 right); rows returns null outside the data.
export function chartReadout(canvas, rows) {
  if (canvas.dataset.readout) return;
  canvas.dataset.readout = "1";
  const panel = canvas.closest(".panel");
  const line = el("div", { class: "ride-cursor", hidden: true });
  const box = el("div", { class: "ride-tip", hidden: true });
  panel.append(line, box);
  const hide = () => { line.hidden = box.hidden = true; };
  canvas.addEventListener("pointermove", (e) => {
    const r = canvas.getBoundingClientRect();
    const list = rows((e.clientX - r.left) / r.width, canvas);
    if (!list) return hide();
    box.replaceChildren(...list.map((txt, k) => el(k ? "span" : "b", { text: txt })));
    const pr = panel.getBoundingClientRect();
    const x = e.clientX - pr.left;
    line.style.left = `${x}px`; line.style.top = `${r.top - pr.top}px`; line.style.height = `${r.height}px`;
    line.hidden = box.hidden = false;
    box.style.left = `${Math.min(Math.max(6, x + 12), pr.width - box.offsetWidth - 6)}px`;
    box.style.top = `${Math.max(4, r.top - pr.top + 6)}px`;
  });
  canvas.addEventListener("pointerleave", hide);
}

// a signed number that says ±0 when it rounds to nothing
const pm = (v, digits) => { const r = Number(v.toFixed(digits)); return r === 0 ? `±${(0).toFixed(digits)}` : `${r > 0 ? "+" : "−"}${Math.abs(r).toFixed(digits)}`; };

// the power curve: both rides at the duration under the pointer
const CURVE_S = [1, 5, 15, 30, 60, 120, 180, 300, 600, 1200, 1800, 3600];
const curveName = (sec) => (sec < 60 ? `${sec} s` : `${sec / 60} min`);
function curveRows(f, canvas) {
  const g = canvas._geo;
  if (!g) return null;
  const px = f * g.w;
  if (px < g.left - 6 || px > g.right + 6) return null;
  const sec = Math.exp(((px - g.left) / (g.right - g.left)) * Math.log(3600));
  const at = CURVE_S.reduce((a, b) => (Math.abs(Math.log(b / sec)) < Math.abs(Math.log(a / sec)) ? b : a));
  const mine = cmp.curveMine?.[String(at)], other = cmp.curveOther?.[String(at)];
  const kg = cmp.weight;
  const d = mine != null && other != null ? mine - other : null;
  return [`Best ${curveName(at)}`, mine != null ? `This ride ${Math.round(mine)} W${kg ? ` · ${(mine / kg).toFixed(2)} W/kg` : ""}` : "This ride --",
    other != null ? `${cmp.curveOtherName} ${Math.round(other)} W` : null,
    d != null ? `${pm(d, 0)} W · ${pm((d / other) * 100, 1)} %` : null].filter(Boolean);
}
// power and heart rate on the workout clock: both rides at the time under the pointer
function overlayRows(f, canvas) {
  const g = canvas._geo;
  if (!g) return null;
  const px = f * g.w;
  if (px < g.left || px > g.right) return null;
  const t = ((px - g.left) / (g.right - g.left)) * g.end;
  const near = (r) => { if (!r) return -1; let i = r.t.findIndex((v) => v >= t); return i < 0 ? r.t.length - 1 : i; };
  const ia = near(g.a), ib = near(g.b);
  const w = (r, i) => (i >= 0 && r.power[i] != null ? `${Math.round(r.power[i])} W` : "--");
  const hr = (r, i) => (i >= 0 && r.hr[i] != null ? `${Math.round(r.hr[i])} bpm` : "--");
  return [fmtClock(Math.round(t)), `This ride ${w(g.a, ia)} · ${hr(g.a, ia)}`,
    g.b ? `${compareLabel()} ${w(g.b, ib)} · ${hr(g.b, ib)}` : null, "30 s average"].filter(Boolean);
}

function rideReadout(canvas, s) {
  if (canvas.dataset.readout) return;
  canvas.dataset.readout = "1";
  const panel = canvas.closest(".panel");
  const line = el("div", { class: "ride-cursor", hidden: true });
  const box = el("div", { class: "ride-tip", hidden: true });
  panel.append(line, box);
  const ser = s.series;
  const n = ser.elapsed.length;
  const at = (sec) => { // the nearest sample, by binary search on the ride clock
    let lo = 0, hi = n - 1;
    while (lo < hi) { const mid = (lo + hi) >> 1; if (ser.elapsed[mid] < sec) lo = mid + 1; else hi = mid; }
    return lo > 0 && Math.abs(ser.elapsed[lo - 1] - sec) < Math.abs(ser.elapsed[lo] - sec) ? lo - 1 : lo;
  };
  const avg10 = (i) => { const v = ser.power.slice(Math.max(0, i - 9), i + 1).filter((x) => x != null); return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null; };
  const hide = () => { line.hidden = box.hidden = true; };
  canvas.addEventListener("pointermove", (e) => {
    if (!n || e.buttons) return hide(); // dragging measures a section
    const r = canvas.getBoundingClientRect();
    const f = (e.clientX - r.left) / r.width;
    if (f < 0 || f > 1) return hide();
    const seconds = Math.max(60, ser.elapsed[n - 1]);
    const i = at(f * seconds);
    const p = ser.power[i], t = ser.target?.[i], hr = ser.hr[i], sp = ser.speed?.[i]; // speed in m/s
    const rows = [`${fmtClock(Math.round(ser.elapsed[i]))}`,
      p != null ? `Power ${Math.round(p)} W${avg10(i) != null ? ` · 10 s ${Math.round(avg10(i))} W` : ""}` : "Power --",
      t != null ? `Target ${Math.round(t)} W${p != null ? ` · ${p - t >= 0 ? "+" : "−"}${Math.abs(Math.round(p - t))} W` : ""}` : null,
      hr != null ? `Heart rate ${Math.round(hr)} bpm` : null,
      sp != null ? `Speed ${speed(sp * 3.6).toFixed(1)} ${speedUnit()} (est.)` : null].filter(Boolean);
    box.replaceChildren(...rows.map((txt, k) => el(k ? "span" : "b", { text: txt })));
    const pr = panel.getBoundingClientRect();
    const x = e.clientX - pr.left;
    line.style.left = `${x}px`; line.style.top = `${r.top - pr.top}px`; line.style.height = `${r.height}px`;
    line.hidden = box.hidden = false;
    box.style.left = `${Math.min(Math.max(6, x + 12), pr.width - box.offsetWidth - 6)}px`;
    box.style.top = `${Math.max(4, r.top - pr.top + 6)}px`;
  });
  canvas.addEventListener("pointerleave", hide);
  measure(canvas, s, panel, at);
}

// Drag across a ride chart: that part of the ride in numbers, until a click, Escape or the next drag.
function measure(canvas, s, panel, at) {
  const ser = s.series;
  const n = ser.elapsed.length;
  const band = el("div", { class: "ride-sel", hidden: true });
  const box = el("div", { class: "ride-tip ride-tip--sel", role: "status", hidden: true });
  panel.append(band, box);
  canvas.style.touchAction = "pan-y"; // a finger moves the page up and down, and measures sideways
  canvas.title = "Drag to measure a part of the ride";
  let from = null, shown = null;
  const clear = () => { band.hidden = box.hidden = true; shown = null; };
  const share = (e) => { const r = canvas.getBoundingClientRect(); return Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)); };
  const place = () => {
    const [f0, f1] = shown;
    const r = canvas.getBoundingClientRect(), pr = panel.getBoundingClientRect();
    const left = r.left - pr.left + f0 * r.width, top = r.top - pr.top + panel.scrollTop;
    Object.assign(band.style, { left: `${left}px`, top: `${top}px`, width: `${(f1 - f0) * r.width}px`, height: `${r.height}px` });
    box.style.left = `${Math.min(Math.max(6, left + ((f1 - f0) * r.width - box.offsetWidth) / 2), pr.width - box.offsetWidth - 6)}px`;
    box.style.top = `${top + 6}px`;
  };
  const show = (f0, f1) => {
    const end = Math.max(60, ser.elapsed[n - 1]);
    const i0 = at(f0 * end), i1 = at(f1 * end) + 1;
    if (i1 - i0 < 5) return clear();
    const mean = (list) => { const v = (list ?? []).slice(i0, i1).filter((q) => q != null); return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null; };
    const power = mean(ser.power), hr = mean(ser.hr);
    const pedalled = (ser.cadence ?? []).map((c) => c || null); // standing still is not a cadence
    const rpm = mean(pedalled);
    shown = [f0, f1];
    box.replaceChildren(el("b", { text: `${fmtClock(Math.round(ser.elapsed[i1 - 1] - ser.elapsed[i0]))} · from ${fmtClock(Math.round(ser.elapsed[i0]))}` }),
      ...[power == null ? "Power --" : `Average ${Math.round(power)} W${s.weight_kg ? ` · ${(power / s.weight_kg).toFixed(2)} W/kg` : ""}`,
        i1 - i0 >= 300 ? `Weighted ${Math.round(weighted(ser.power.slice(i0, i1)))} W` : null,
        hr == null ? null : `Heart rate ${Math.round(hr)} bpm${power ? ` · ${(power / hr).toFixed(2)} W/beat` : ""}`,
        rpm == null ? null : `Cadence ${Math.round(rpm)} rpm`,
        power == null ? null : `Work ${Math.round((power * (i1 - i0)) / 1000)} kJ`].filter(Boolean).map((text) => el("span", { text })));
    band.hidden = box.hidden = false;
    place();
  };
  canvas.addEventListener("pointerdown", (e) => {
    if (e.button > 0) return;
    from = share(e);
    clear();
    try { canvas.setPointerCapture(e.pointerId); } catch { /* not every pointer */ }
  });
  canvas.addEventListener("pointermove", (e) => {
    if (from == null || !e.buttons) return;
    const to = share(e);
    if (Math.abs(to - from) * canvas.clientWidth > 4) show(Math.min(from, to), Math.max(from, to));
  });
  for (const type of ["pointerup", "pointercancel"]) canvas.addEventListener(type, () => { from = null; });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && shown) { clear(); e.preventDefault(); } }, true);
  new ResizeObserver(() => { if (shown) place(); }).observe(canvas);
}
// weighted power of a stretch, as core/stats.py: the 4th-power mean of its 30 s averages
function weighted(power) {
  let sum = 0, total = 0, count = 0;
  power.forEach((p, i) => {
    sum += (p ?? 0) - (i >= 30 ? power[i - 30] ?? 0 : 0);
    if (i >= 29) { total += (sum / 30) ** 4; count++; }
  });
  return count ? (total / count) ** 0.25 : 0;
}

export function drawCharts(s) {
  if (!$("ride-chart").closest("[hidden]")) drawSummaryChart($("ride-chart"), s);
  if (!$("nerd-chart").closest("[hidden]")) drawSummaryChart($("nerd-chart"), s);
  if (!$("diff-chart").closest("[hidden]")) drawTargetDiffChart($("diff-chart"), s);
  for (const id of ["ride-chart", "nerd-chart", "diff-chart"]) if (s.series?.elapsed?.length) rideReadout($(id), s);
  if (cmp.mine) { decorateTiles(s); renderCompare(s); }
  drawInsights(s);
}
