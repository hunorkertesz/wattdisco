// What the ride's numbers say, beyond the numbers: the "what this ride did" sentences, this ride against your best,
// the energy reserve, whether the intervals held, and cadence against power. Fixed rules on the summary's own data.
import { chipGroup, effortColor, el, fmtClock, infoButton } from "/components.js";
import { $, num, progressData, rideRows, signed } from "/summary-base.js";
import { drawCurves } from "/summary-compare.js";

const DAY = 86400e3;
const C = { cyan: "#3DD9FF", pink: "#FF3D81", hr: "#FF6B7A", white: "#FFF6E5", muted: "#A99BC9", line: "#2A1A44", yellow: "#FFC93C", teal: "#36E3C4" };
const minutes = (s) => { const m = Math.round(s / 60); return m >= 90 ? `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, "0")} min` : `${m} min`; };
const KEY = { 5: "5 s", 60: "1 min", 300: "5 min", 1200: "20 min" };

function fit(canvas) {
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth, h = canvas.clientHeight;
  canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.font = '11px "Martian Mono", ui-monospace, monospace';
  return { ctx, w, h };
}
const visible = (canvas) => canvas.clientWidth > 0 && canvas.clientHeight > 0;

// ---------- this ride against your best ----------

// The best of the 90 days up to and with this ride, and of every ride up to it: {best90: {"300": 281.4, …}, ever: {…}}.
export function bestsUntil(s, rows) {
  const until = new Date(s.started).getTime();
  const best90 = {}, ever = {};
  for (const r of rows) {
    const t = new Date(r.started).getTime();
    if (r.sim || t > until) continue;
    for (const [sec, w] of Object.entries(r.bests ?? {})) {
      ever[sec] = Math.max(ever[sec] ?? 0, w);
      if (until - t <= 90 * DAY) best90[sec] = Math.max(best90[sec] ?? 0, w);
    }
  }
  return { best90, ever };
}

let curves = null; // {best90, ever} once the history is read
export async function setupBests(s) {
  if (s.sim) return null; // a simulated ride is not compared with real ones
  curves = bestsUntil(s, await rideRows());
  drawInsights(s);
  return curves;
}

// ---------- what this ride did ----------

function kindOfRide(s, rows) {
  const z = s.zones.map((x) => x.seconds);
  const total = z.reduce((a, b) => a + b, 0);
  if (!total) return null;
  const easy = z[0] + z[1], medium = z[2] + z[3], hard = z[4] + (z[5] ?? 0);
  let text;
  if (s.climb) text = `A climb with ${minutes(medium + hard)} at tempo or harder`;
  else if (s.workout?.test) text = "An FTP test, all out at the end";
  else if (hard >= 480 || hard / total >= 0.12) text = `A hard ride: ${minutes(hard)} at threshold or above`;
  else if (medium / total >= 0.2) text = `A medium-hard ride: ${minutes(medium)} in tempo and sweet spot`;
  else text = `An easy ride: ${Math.round((easy / total) * 100)} % of the time in zones 1 and 2`;
  const until = new Date(s.started).getTime();
  const month = rows.filter((r) => !r.sim && r.id !== s.id && r.load && until - new Date(r.started) > 0 && until - new Date(r.started) <= 28 * DAY)
    .map((r) => r.load).sort((a, b) => a - b);
  const load = s.nerd.load;
  if (load && !s.sim && month.length >= 3) {
    const usual = month[Math.floor(month.length / 2)];
    const word = load > usual * 1.25 ? "more than your usual" : load < usual * 0.8 ? "less than your usual" : "close to your usual";
    text += `, training load ${Math.round(load)} (${word} ${Math.round(usual)})`;
  } else if (load) text += `, training load ${Math.round(load)}`;
  return `${text}.`;
}

// what form means the day after, in the words of core/progress.py
const formWord = (f) => (f < -30 ? "very tired" : f < -10 ? "building" : f < 5 ? "steady" : f < 25 ? "fresh" : "rested");

function whatItChanged(s, prog) {
  const days = prog?.fitness?.days ?? [];
  const d = new Date(s.started);
  const date = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  const i = days.findIndex((x) => x.date === date);
  if (i < 0) return null;
  const before = days[i - 1] ?? { fitness: 0 };
  const form = days[i].fitness - days[i].fatigue;
  const up = days[i].fitness - before.fitness;
  const move = Math.abs(up) < 0.05 ? `Fitness stays at ${days[i].fitness.toFixed(1)}`
    : `Fitness ${up > 0 ? "up" : "down"} ${Math.abs(up).toFixed(1)} to ${days[i].fitness.toFixed(1)}`;
  return `${move}; form the day after: ${signed(form, 0).replace("±", "")} (${formWord(form)}).`;
}

function stoodOut(s, rows, prog) {
  const ever = (prog?.curve?.all ?? []).filter((p) => p.ride === s.id && KEY[p.seconds]).map((p) => p.seconds);
  if (ever.length && rows.length > 1) return `Your best ${ever.map((x) => KEY[x]).join(" and ")} ever.`;
  const until = new Date(s.started).getTime();
  const earlier = rows.filter((r) => !r.sim && r.id !== s.id && new Date(r.started).getTime() < until);
  if (curves && earlier.some((r) => until - new Date(r.started) <= 90 * DAY)) {
    const top = [1200, 300, 60, 5].filter((x) => s.bests?.[x] && s.bests[x] >= curves.best90[x]);
    if (top.length) return `Your best ${top.map((x) => KEY[x]).join(" and ")} of the last 90 days.`;
  }
  const last = earlier.find((r) => r.workout_id && r.workout_id === s.workout_id);
  if (last?.avg_hr && s.basic.avg_hr && last.avg_power && Math.abs(s.basic.avg_power / last.avg_power - 1) <= 0.03) {
    const d = Math.round(s.basic.avg_hr - last.avg_hr);
    if (d <= -4) return `Heart rate ${-d} bpm lower than last time for the same power: a good sign.`;
    if (d >= 6) return `Heart rate ${d} bpm higher than last time for the same power: heat, tiredness or little to drink can do that.`;
  }
  const f = s.fade;
  if (f?.verdict === "faded") return `The last interval was ${Math.abs(f.power_pct)} % down on the first: the end was hard to hold.`;
  if (f?.verdict === "held" && f.count >= 3) return `All ${f.count} intervals held: the last was as strong as the first.`;
  if (s.nerd.on_target_pct >= 95) return `${Math.round(s.nerd.on_target_pct)} % on target: right on plan.`;
  if (s.nerd.hr_drift_pct != null && s.nerd.hr_drift_pct < 5 && s.duration >= 3600) return `Heart rate drift only ${signed(s.nerd.hr_drift_pct)} %: your base carried this well.`;
  return null;
}

export async function renderDid(s) {
  const [rows, prog] = await Promise.all([s.sim ? [] : rideRows(), progressData(s)]);
  const parts = [kindOfRide(s, rows)];
  if (!s.sim) parts.push(whatItChanged(s, prog), stoodOut(s, rows, prog));
  const said = parts.filter(Boolean);
  $("did").replaceChildren(...said.map((t, i) => el("span", { class: i === 2 ? "did__out" : "", text: `${t} ` })));
}

// ---------- did the intervals hold? ----------

export function renderFade(s) {
  const f = s.fade;
  $("fade").hidden = !f;
  if (!f) return;
  const word = { held: "Held", harder: "Held, but it cost more", faded: "Faded" }[f.verdict];
  const parts = [`power ${signed(f.power_pct)} %`, f.hr == null ? null : `HR ${signed(f.hr, 0)} bpm`, f.cadence == null ? null : `cadence ${signed(f.cadence, 0)} rpm`];
  $("fade").className = `fade is-${f.verdict}`;
  $("fade").title = `The last of the ${f.count} alike intervals against the first. Faded: 3 % or more power lost. Cost more: heart rate 8 bpm up or cadence 6 rpm down.`;
  $("fade").replaceChildren(el("b", { text: word }), ` · last vs first: ${parts.filter(Boolean).join(" · ")}`);
}

// Each interval as a bar in the zone of its power, its target as a line, its heart rate over it (enlarged only).
function drawIntervals(canvas, s) {
  const list = s.intervals.filter((i) => i.work && i.avg_power != null);
  const rows = list.length ? list : s.found ?? [];
  canvas.classList.toggle("is-empty", !rows.length);
  if (!rows.length || !visible(canvas)) return;
  const { ctx, w, h } = fit(canvas);
  const left = 44, right = w - 44, top = 22, bottom = h - 22;
  const max = Math.ceil((Math.max(...rows.map((r) => Math.max(r.avg_power, r.target ?? 0))) * 1.05) / 40) * 40; // grid lines on round watts
  const hrs = rows.map((r) => r.avg_hr).filter((v) => v != null);
  const hLo = Math.floor((Math.min(...hrs) - 15) / 10) * 10, hHi = hLo + Math.ceil((Math.max(...hrs) + 3 - hLo) / 20) * 20;
  const y = (v) => bottom - (v / max) * (bottom - top);
  const yh = (v) => bottom - ((v - hLo) / (hHi - hLo || 1)) * (bottom - top);
  ctx.textBaseline = "middle";
  for (let i = 0; i <= 4; i++) {
    const v = (max * i) / 4;
    ctx.strokeStyle = C.line; ctx.beginPath(); ctx.moveTo(left, Math.round(y(v)) + 0.5); ctx.lineTo(right, Math.round(y(v)) + 0.5); ctx.stroke();
    ctx.fillStyle = C.muted; ctx.textAlign = "right"; ctx.fillText(String(Math.round(v)), left - 6, y(v));
    if (hrs.length) { ctx.fillStyle = C.hr; ctx.textAlign = "left"; ctx.fillText(String(Math.round(hLo + ((hHi - hLo) * i) / 4)), right + 6, y(v)); }
  }
  const slot = (right - left) / rows.length, bw = Math.min(90, slot * 0.6);
  const mid = (i) => left + (i + 0.5) * slot;
  ctx.textAlign = "center";
  rows.forEach((r, i) => {
    const color = effortColor(r.avg_power, s.ftp);
    ctx.globalAlpha = 0.35; ctx.fillStyle = color; ctx.fillRect(mid(i) - bw / 2, y(r.avg_power), bw, bottom - y(r.avg_power));
    ctx.globalAlpha = 1; ctx.fillRect(mid(i) - bw / 2, y(r.avg_power) - 1, bw, 3);
    if (r.target) {
      ctx.strokeStyle = C.white; ctx.setLineDash([4, 4]); ctx.beginPath(); ctx.moveTo(mid(i) - bw / 2 - 5, y(r.target)); ctx.lineTo(mid(i) + bw / 2 + 5, y(r.target)); ctx.stroke(); ctx.setLineDash([]);
    }
    if (slot > 40 || i % Math.ceil(40 / slot) === 0) {
      ctx.fillStyle = C.white; ctx.fillText(`${Math.round(r.avg_power)}`, mid(i), y(r.avg_power) + 14);
      ctx.fillStyle = C.muted; ctx.fillText(String(i + 1), mid(i), bottom + 12);
    }
  });
  ctx.strokeStyle = C.hr; ctx.lineWidth = 2; ctx.beginPath();
  let pen = false;
  rows.forEach((r, i) => { if (r.avg_hr == null) { pen = false; return; } if (pen) ctx.lineTo(mid(i), yh(r.avg_hr)); else { ctx.moveTo(mid(i), yh(r.avg_hr)); pen = true; } });
  ctx.stroke();
  ctx.fillStyle = C.hr;
  rows.forEach((r, i) => { if (r.avg_hr != null) { ctx.beginPath(); ctx.arc(mid(i), yh(r.avg_hr), 4, 0, 2 * Math.PI); ctx.fill(); } });
  ctx.textAlign = "left"; ctx.fillStyle = C.muted; ctx.fillText(`W${rows.some((r) => r.target) ? " · dashed: target" : ""}`, 0, 8);
  if (hrs.length) { ctx.textAlign = "right"; ctx.fillStyle = C.hr; ctx.fillText("bpm", w, 8); }
}

// ---------- energy reserve ----------

let reserve = null;
export async function setupReserve(s) {
  $("reserve-info-btn").replaceWith(infoButton($("reserve-info"), "What the energy reserve means"));
  try { const r = await fetch(`/api/rides/${encodeURIComponent(s.id)}/reserve`); reserve = r.ok ? await r.json() : null; } catch { /* offline page */ }
  const ok = reserve?.status === "ok";
  for (const n of document.querySelectorAll(".col-reserve")) n.hidden = !ok;
  $("reserve-chart").hidden = !ok;
  $("reserve-none").hidden = ok;
  if (!ok) {
    $("reserve-none").textContent = reserve?.status === "few"
      ? "Not shown yet: it needs all-out efforts of 3 to 20 minutes in the 90 days before this ride (a 3 min and a 12–20 min one work best)."
      : "Not shown: your best efforts of the 90 days before this ride were not all-out, so your critical power is not known well enough.";
    $("reserve-basis").textContent = "It needs your critical power, from all-out efforts of 3 to 20 minutes.";
    return;
  }
  const by = Object.fromEntries(reserve.intervals.map((i) => [i.index, i.low_pct]));
  for (const td of document.querySelectorAll("#intervals .col-reserve[data-index]")) td.textContent = by[td.dataset.index] == null ? "--" : `${by[td.dataset.index]} %`;
  $("reserve-line").textContent = reserve.low_pct <= 0 ? "reserve used up" : reserve.low_pct < 90 ? `reserve down to ${reserve.low_pct} %` : ""; // hardly used: not worth a line
  $("reserve-line").title = `Energy reserve above critical power, lowest at ${fmtClock(Math.round(reserve.low_elapsed ?? 0))} (estimated); enlarge the panel for the whole ride`;
  $("reserve-basis").textContent = `This ride: critical power ${reserve.cp} W and W′ ${reserve.w_prime_kj} kJ, from your best efforts of the 90 days up to it. `
    + `Lowest: ${reserve.low_pct} % (${reserve.low_kj} kJ left) at ${fmtClock(Math.round(reserve.low_elapsed ?? 0))}.`;
  drawInsights(s);
}

function drawReserve(canvas, s) {
  if (reserve?.status !== "ok" || !visible(canvas)) return;
  const { ctx, w, h } = fit(canvas);
  const el0 = s.series.elapsed, list = reserve.series;
  const end = Math.max(60, el0.at(-1) ?? 0);
  const top = 8, bottom = h - 8;
  const lo = Math.min(0, reserve.low_pct);
  const x = (t) => (t / end) * w; // the same width as the charts above it
  const y = (v) => bottom - ((v - lo) / (100 - lo)) * (bottom - top);
  for (const v of [0, 50, 100]) {
    ctx.strokeStyle = v ? C.line : "rgba(255, 61, 129, .6)";
    ctx.beginPath(); ctx.moveTo(0, Math.round(y(v)) + 0.5); ctx.lineTo(w, Math.round(y(v)) + 0.5); ctx.stroke();
  }
  const g = ctx.createLinearGradient(0, y(100), 0, y(0));
  g.addColorStop(0, C.teal); g.addColorStop(0.55, C.yellow); g.addColorStop(1, C.pink);
  ctx.beginPath();
  list.forEach((v, i) => (i ? ctx.lineTo(x(el0[i]), y(v)) : ctx.moveTo(x(el0[i]), y(v))));
  ctx.strokeStyle = g; ctx.lineWidth = 2; ctx.stroke();
  ctx.lineTo(x(el0.at(-1)), bottom); ctx.lineTo(x(el0[0]), bottom); ctx.closePath();
  ctx.globalAlpha = 0.14; ctx.fillStyle = g; ctx.fill(); ctx.globalAlpha = 1;
  const i = reserve.low_index, px = x(el0[i]);
  ctx.beginPath(); ctx.arc(px, y(list[i]), 4, 0, 2 * Math.PI); ctx.fillStyle = C.white; ctx.fill();
  ctx.textBaseline = "middle"; ctx.textAlign = px > w - 90 ? "right" : "left";
  ctx.fillText(`${reserve.low_pct} %`, px + (px > w - 90 ? -9 : 9), Math.min(bottom - 6, y(list[i])));
  ctx.fillStyle = C.muted; ctx.textAlign = "left";
  ctx.fillText("100 %", 6, y(100) + 9); ctx.fillText("empty", 6, y(0) - 8);
}

// ---------- cadence against power ----------

let devView = "deviation";
export function setupCadence(s) {
  const has = s.series.cadence?.some((c) => c) ?? false;
  if (!s.deviation && has) devView = "cadence"; // a ride without a target opens on the cadence
  const show = (v) => {
    devView = v;
    $("dev-body").hidden = v !== "deviation";
    $("cad-body").hidden = v !== "cadence";
    drawInsights(s);
  };
  $("dev-view").replaceWith(chipGroup([{ value: "deviation", label: "Deviation" }, { value: "cadence", label: "Cadence" }],
    { value: devView, label: "Deviation from target, or cadence against power", onChange: show }));
  const c = s.cadence_split;
  const both = c?.easy && c?.hard;
  const d = both ? c.hard.cadence - c.easy.cadence : null;
  $("cad-line").textContent = !has ? "No cadence in this ride."
    : both ? `Easy ${c.easy.cadence} rpm, hard ${c.hard.cadence} rpm: ${Math.abs(d) < 3 ? "the same cadence when it gets hard." : d > 0 ? "you spin faster when it gets hard." : "you push a bigger gear when it gets hard."}`
    : c?.easy ? `Average ${c.easy.cadence} rpm; no hard riding (85 % of FTP and up) to compare it with.` : c?.hard ? `Average ${c.hard.cadence} rpm when riding hard.` : "";
  show(devView);
}

// 10 s averages while pedalling: power across, cadence up, each dot in the zone of its power.
function drawCadence(canvas, s) {
  if (!visible(canvas)) return;
  const { ctx, w, h } = fit(canvas);
  const pts = [];
  const { power, cadence } = s.series;
  for (let i = 0; i + 10 <= power.length; i += 10) {
    const p = power.slice(i, i + 10), c = (cadence ?? []).slice(i, i + 10);
    if (p.some((v) => v == null) || c.length < 10 || c.some((v) => !v)) continue;
    pts.push([p.reduce((a, b) => a + b, 0) / 10, c.reduce((a, b) => a + b, 0) / 10]);
  }
  if (!pts.length) return;
  const left = 34, right = w - 8, top = 6, bottom = h - 18;
  const sorted = (k) => pts.map((q) => q[k]).sort((a, b) => a - b);
  const ps = sorted(0), cs = sorted(1);
  const pHi = Math.ceil(ps.at(-1) / 50) * 50, cLo = Math.floor(cs[Math.floor(cs.length * 0.01)] / 10) * 10 - 5, cHi = Math.ceil(cs.at(-1) / 10) * 10 + 5;
  const x = (v) => left + (v / pHi) * (right - left);
  const y = (v) => bottom - ((v - cLo) / (cHi - cLo)) * (bottom - top);
  ctx.textBaseline = "middle"; ctx.textAlign = "right";
  const step = (cHi - cLo) / 10 > (bottom - top) / 22 ? 20 : 10;
  for (let v = Math.ceil(cLo / step) * step; v <= cHi; v += step) {
    ctx.strokeStyle = C.line; ctx.beginPath(); ctx.moveTo(left, Math.round(y(v)) + 0.5); ctx.lineTo(right, Math.round(y(v)) + 0.5); ctx.stroke();
    ctx.fillStyle = C.muted; ctx.fillText(String(v), left - 5, y(v));
  }
  ctx.textBaseline = "top";
  const pStep = pHi / 50 > (right - left) / 50 ? 100 : 50;
  for (let v = 0; v <= pHi; v += pStep) {
    const end = v + pStep > pHi;
    ctx.textAlign = end ? "right" : "center"; ctx.fillStyle = C.muted;
    ctx.fillText(end ? `${v} W` : String(v), end ? right : x(v), bottom + 5);
  }
  if (s.ftp < pHi) { ctx.strokeStyle = C.muted; ctx.setLineDash([3, 4]); ctx.beginPath(); ctx.moveTo(x(s.ftp), top); ctx.lineTo(x(s.ftp), bottom); ctx.stroke(); ctx.setLineDash([]); }
  ctx.globalAlpha = 0.65;
  for (const [p, c] of pts) {
    if (c < cLo) continue;
    ctx.fillStyle = effortColor(p, s.ftp);
    ctx.beginPath(); ctx.arc(x(p), y(c), w > 700 ? 4 : 2.6, 0, 2 * Math.PI); ctx.fill();
  }
  ctx.globalAlpha = 1;
}

// Every chart of this file that is on screen now.
export function drawInsights(s) {
  if (curves && visible($("efforts-chart"))) drawCurves($("efforts-chart"), s.bests, curves.best90, curves.ever);
  drawIntervals($("iv-chart"), s);
  drawReserve($("reserve-chart"), s);
  if (devView === "cadence") drawCadence($("cad-chart"), s);
}
