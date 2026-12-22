// The summary's Trend view: every time this workout was ridden, oldest to newest, up to today.
import { effortColor, el, rpeColor } from "/components.js";
import { $, num, rideRows, signed } from "/summary-base.js";

const wpb = (r) => (r.wp && r.avg_hr ? r.wp / r.avg_hr : null);
const day = (r, year = false) => new Date(r.started).toLocaleDateString("en-GB", { day: "numeric", month: "short", ...(year ? { year: "2-digit" } : {}) });
const clock = (s) => (s >= 3600 ? `${Math.floor(s / 3600)}:${String(Math.floor((s % 3600) / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}` : `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`);
const same = (r, s) => (r.workout_id && s.workout_id ? r.workout_id === s.workout_id : r.name === s.name);

let rides = [], charts = [];

export async function setupTrend(s) {
  rides = s.sim ? [] : (await rideRows()).filter((r) => !r.sim && same(r, s)).sort((a, b) => (a.started < b.started ? -1 : 1));
  $("trend-title").textContent = `Every time · ${s.name}`;
  $("trend-panel").hidden = $("trend-charts").hidden = rides.length < 2;
  $("trend-line").textContent = sentence(s);
  if (rides.length < 2) return;
  charts = [
    s.climb ? { label: "Time to the top", unit: "", of: (r) => (r.climb_time?.top ? r.climb_time.seconds : null), fmt: clock, color: "#FF3D81" }
      : { label: "Avg power", unit: "W", of: (r) => r.avg_power, color: effortColor(s.basic.avg_power ?? 0, s.ftp) },
    { label: "Avg heart rate", unit: "bpm", of: (r) => r.avg_hr, color: "#FF6B7A" },
    { label: "Watts per heartbeat", unit: "W/bpm", digits: 2, of: wpb, color: "#36E3C4" },
  ];
  $("trend-charts").replaceChildren(...charts.map((c) => {
    c.canvas = el("canvas", { class: "chart", role: "img", "aria-label": `${c.label} each time` });
    const mine = rides.find((r) => r.id === s.id);
    const v = mine ? c.of(mine) : null;
    return el("section", { class: "panel trend__chart", style: `--accent:${c.color}` },
      el("span", { class: "mono panel__title", text: c.label }),
      el("b", { class: "trend__now", text: v == null ? "--" : text(c, v) }), c.canvas);
  }));
  $("trend-rows").replaceChildren(...rides.slice().reverse().map((r) => el("tr", { class: r.id === s.id ? "is-this" : "" },
    el("td", {}, el("a", { href: `/summary.html?ride=${encodeURIComponent(r.id)}`, text: `${day(r, true)}${r.id === s.id ? " · this ride" : ""}` })),
    el("td", { text: r.avg_power == null ? "--" : `${num(r.avg_power)} W` }), el("td", { text: r.wp == null ? "--" : `${num(r.wp)} W` }),
    el("td", { text: r.avg_hr == null ? "--" : num(r.avg_hr) }), el("td", { text: wpb(r) == null ? "--" : wpb(r).toFixed(2) }),
    el("td", { text: r.on_target_pct == null ? "--" : `${num(r.on_target_pct)} %` }), el("td", { text: num(r.avg_cadence) }),
    el("td", { style: r.rpe ? `color:${rpeColor(r.rpe)}` : "", text: r.rpe ?? "--", title: r.note ?? "" }))));
  drawTrend(s);
}
const text = (c, v) => (c.fmt ? c.fmt(v) : `${Number(v).toFixed(c.digits ?? 0)} ${c.unit}`);

// This ride against the first time, in one sentence.
function sentence(s) {
  if (s.sim) return "Simulated rides are not kept in your history, so there is no trend for them.";
  const i = rides.findIndex((r) => r.id === s.id);
  if (rides.length < 2 || i < 0) return "Your first time on this workout. Ride it again and this shows how your power and heart rate change.";
  const nth = `Ridden ${rides.length} times`;
  const first = rides[0], me = rides[i];
  if (i === 0) return `${nth}; this was the first.`;
  if (s.workout?.open) return `${nth}. Free rides differ, so read the lines with care.`;
  if (s.climb && me.climb_time?.top && first.climb_time?.top) {
    const d = me.climb_time.seconds - first.climb_time.seconds;
    return `${nth}. ${d === 0 ? "The same time as" : `${clock(Math.abs(d))} ${d < 0 ? "faster" : "slower"} than`} the first time, ${day(first)}.`;
  }
  if (me.avg_power == null || first.avg_power == null) return `${nth}.`;
  const dp = me.avg_power - first.avg_power, dh = me.avg_hr != null && first.avg_hr != null ? me.avg_hr - first.avg_hr : null;
  const said = `${nth}. Against the first time, ${day(first)}: ${Math.round(dp) ? `${signed(dp, 0)} W` : "the same power"}${dh == null ? "" : Math.round(dh) ? `, heart rate ${signed(dh, 0)} bpm` : ", the same heart rate"}`;
  const a = wpb(first), b = wpb(me);
  if (!a || !b) return `${said}.`;
  const pct = (b / a - 1) * 100;
  return `${said}. ${pct >= 2 ? `That is ${pct.toFixed(0)} % more watts per heartbeat: you are getting fitter.` : pct <= -2 ? `That is ${Math.abs(pct).toFixed(0)} % fewer watts per heartbeat: heat, tiredness or a break can do that.` : "Watts per heartbeat are about the same."}`;
}

export function drawTrend(s) {
  for (const c of charts) {
    const canvas = c.canvas;
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (!w || !h) continue;
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.font = '11px "Martian Mono", ui-monospace, monospace';
    const pts = rides.map((r) => ({ r, v: c.of(r) })).filter((p) => p.v != null);
    if (!pts.length) continue;
    const lo0 = Math.min(...pts.map((p) => p.v)), hi0 = Math.max(...pts.map((p) => p.v));
    const pad = Math.max((hi0 - lo0) * 0.15, hi0 * 0.02), lo = lo0 - pad, hi = hi0 + pad;
    const labels = [hi0, lo0].map((v) => (c.fmt ? c.fmt(Math.round(v)) : v.toFixed(c.digits ?? 0)));
    const left = Math.max(...labels.map((t) => ctx.measureText(t).width)) + 8, right = w - 10, top = 8, bottom = h - 20;
    const x = (i) => (pts.length === 1 ? (left + right) / 2 : left + 6 + (i / (pts.length - 1)) * (right - left - 6));
    const y = (v) => bottom - ((v - lo) / (hi - lo || 1)) * (bottom - top);
    ctx.textBaseline = "middle"; ctx.textAlign = "right"; ctx.fillStyle = "#A99BC9"; ctx.strokeStyle = "#2A1A44";
    [hi0, lo0].forEach((v, k) => {
      if (k && y(lo0) - y(hi0) < 14) return;
      ctx.beginPath(); ctx.moveTo(left, Math.round(y(v)) + 0.5); ctx.lineTo(right, Math.round(y(v)) + 0.5); ctx.stroke();
      ctx.fillText(labels[k], left - 5, y(v));
    });
    ctx.save();
    ctx.strokeStyle = c.color; ctx.lineWidth = 2; ctx.lineJoin = "round"; ctx.shadowColor = c.color; ctx.shadowBlur = 6;
    ctx.beginPath(); pts.forEach((p, i) => (i ? ctx.lineTo(x(i), y(p.v)) : ctx.moveTo(x(i), y(p.v)))); ctx.stroke();
    ctx.restore();
    pts.forEach((p, i) => {
      const me = p.r.id === s.id;
      ctx.beginPath(); ctx.arc(x(i), y(p.v), me ? 5.5 : 3, 0, 2 * Math.PI); ctx.fillStyle = me ? "#FFF6E5" : c.color; ctx.fill();
    });
    ctx.textBaseline = "top"; ctx.fillStyle = "#A99BC9";
    ctx.textAlign = "left"; ctx.fillText(day(pts[0].r), left, bottom + 6);
    if (pts.length > 1) { ctx.textAlign = "right"; ctx.fillText(day(pts.at(-1).r), right, bottom + 6); }
  }
}
