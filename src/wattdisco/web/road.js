// A climb's road just ahead, small, under the power number: the road as you'd see it from the saddle, built only
// from the climb's own numbers. The slope comes from the profile (height every 50 m), the bends from the climb's
// road (the turn every 10 m, core/climbs/*.json); a climb without them (your own GPX climbs keep no shape of the
// road) gets gentle bends made up from its name, the same every time. The edges are in the gradient's colour, the
// dot is you, the hollow dot your best earlier ride (the ghost). The profile stays the main chart.
//
// Plain canvas, a classic pseudo-3D road: 5 m slices projected towards the horizon and drawn far to near. About
// 60 frames a second, only while a climb is on screen. The server moves you once a second: in between, the
// picture moves at a smoothed speed that drifts towards where you really are, so it glides instead of stepping.

import { gradeColor } from "./components.js";

const STEP = 5; // m between road points: short pieces, so a hairpin draws as a curve
const BEND_STEP = 10; // m between the turns the climb's file gives
const VIEW_M = 700; // how far ahead the road is drawn
const CAM_BACK = 15; // m behind you
const CAM_UP = 4.2; // m above the road: high enough to see round the next bend
const EASE_M = 25; // a turn is drawn spread over about this much road each side: same angle, wider curve
const LOOK_M = 45; // the camera looks towards the road this far ahead
const LIFT = 1.7; // heights drawn steeper than they are: a small flat picture flattens a climb
const PITCH = 0.55; // the camera tilts with this share of the gradient under you
const ROAD_W = 6.5; // m
const NEAR = 1; // m: the camera's near plane; what is nearer is cut off
const VERGE_W = 16; // m of ground each side; under it the hillside runs down to the bottom
const CATCH_UP_S = 1.5; // the drawn position drifts towards the real one over about this long, never backwards
const CAMERA_S = 0.35; // the camera turns and tilts towards the road's heading and slope over about this long

const SKY_TOP = [5, 8, 10];
const SKY_LOW = [14, 26, 28];
const GROUND = [12, 22, 19];
const HILL = [15, 25, 23];
const ASPHALT = [34, 42, 42];

// A famous climb's road and heights come from open data whose licences ask for a credit next to it.
export const CLIMB_CREDIT = "ROAD © OPENSTREETMAP CONTRIBUTORS · HEIGHTS COPERNICUS DEM";

const rgb = (c, a = 1) => `rgba(${c[0]},${c[1]},${c[2]},${a})`;
const mix = (a, b, f) => a.map((v, i) => Math.round(v + (b[i] - v) * f));
const hexRgb = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));

// Gentle made-up bends from the climb's name: a few slow waves, never a hairpin, the same on every ride.
function madeUpBends(length, seed) {
  let h = 2166136261;
  for (const ch of String(seed)) h = Math.imul(h ^ ch.charCodeAt(0), 16777619);
  const rnd = () => ((h = Math.imul(h ^ (h >>> 13), 3266489909)) >>> 0) / 4294967296;
  const waves = [0, 1, 2].map(() => ({ len: 300 + rnd() * 900, amp: 0.6 + rnd() * 1.6, phase: rnd() * Math.PI * 2 }));
  return Array.from({ length: Math.ceil(length / BEND_STEP) + 1 },
    (_, i) => waves.reduce((a, w) => a + w.amp * Math.sin(((i * BEND_STEP) / w.len) * 2 * Math.PI + w.phase), 0));
}

// The turn at every road point, degrees: the file's turns shared out over the shorter pieces and eased, so a 13 m
// hairpin becomes a curve the small picture can show. Every bend keeps its whole angle.
function easedTurns(bends, n) {
  const raw = new Float64Array(n);
  const per = BEND_STEP / STEP;
  for (let i = 0; i < n; i++) raw[i] = (bends[Math.floor(i / per)] ?? 0) / per;
  const reach = Math.round((EASE_M * 2) / STEP);
  const weights = Array.from({ length: 2 * reach + 1 }, (_, k) => Math.exp(-0.5 * (((k - reach) * STEP) / EASE_M) ** 2));
  const total = weights.reduce((a, b) => a + b, 0);
  return raw.map((_, i) => {
    let sum = 0;
    for (let k = -reach; k <= reach; k++) sum += (raw[i + k] ?? 0) * weights[k + reach];
    return sum / total;
  });
}

/**
 * What the road does next, in words: { bend: "HAIRPIN LEFT · 120 M", steep: "10.4 % · 300 M" }, each null when
 * nothing is near. Bends only where the climb's file has the real ones. units(m) writes a distance.
 */
export function roadAhead(workout, d, units) {
  const bends = workout.climb?.road?.bends;
  let bend = null;
  if (bends) {
    for (const c of corners(bends)) {
      if (c.at < d + 10) continue;
      if (c.at > d + 400) break;
      bend = `${Math.abs(c.turn) >= 130 ? "HAIRPIN" : "BEND"} ${c.turn > 0 ? "RIGHT" : "LEFT"} · ${units(c.at - d)}`;
      break;
    }
  }
  let steep = null;
  const p = workout.profile;
  const i0 = Math.max(0, p.findIndex((q) => q[0] >= d));
  const want = Math.max(8, p[i0][2] + 1.5);
  for (let i = i0 + 1; i + 2 < p.length && p[i][0] < d + 1000; i++) {
    const mean = (p[i][2] + p[i + 1][2] + p[i + 2][2]) / 3; // about 100 m of it, not one steep metre
    if (mean < want || p[i][2] < want) continue;
    steep = `${mean.toFixed(1)} % · ${units(p[i][0] - d)}`;
    break;
  }
  return { bend, steep };
}

// The climb's corners: turns one way in a row that add up to 50° or more.
const cornerLists = new WeakMap();
function corners(bends) {
  if (cornerLists.has(bends)) return cornerLists.get(bends);
  const out = [];
  let turn = 0, from = 0;
  for (let i = 0; i <= bends.length; i++) {
    const b = bends[i] ?? 0;
    if (Math.abs(b) >= 3 && (turn === 0 || Math.sign(b) === Math.sign(turn))) {
      if (turn === 0) from = i;
      turn += b;
      continue;
    }
    if (Math.abs(turn) >= 50) out.push({ at: from * BEND_STEP, turn });
    turn = 0;
    if (Math.abs(b) >= 3) { turn = b; from = i; }
  }
  cornerLists.set(bends, out);
  return out;
}

// Cut a polygon (or, with closed = false, a line) in camera space at the near plane z = NEAR.
function clipNear(pts, closed = true) {
  const out = [];
  const n = pts.length;
  for (let k = 0; k < (closed ? n : n - 1); k++) {
    const p = pts[k], q = pts[(k + 1) % n];
    const pin = p[2] >= NEAR, qin = q[2] >= NEAR;
    if (pin) out.push(p);
    if (pin !== qin) {
      const f = (NEAR - p[2]) / (q[2] - p[2]);
      out.push([p[0] + (q[0] - p[0]) * f, p[1] + (q[1] - p[1]) * f, NEAR]);
    }
  }
  if (!closed && pts[n - 1][2] >= NEAR) out.push(pts[n - 1]);
  return out;
}

export class RoadView {
  constructor(canvas) {
    this.canvas = canvas;
    this.on = false;
    this.key = null;
    this.speed = 0;
    this.ghost = null;
    this.shown = 0; // the distance drawn: glides between the once-a-second updates
    this.vel = 0; // its speed, m/s
    this.last = { distance: 0, at: 0 };
    this.prev = 0; // the last frame's time
    this.cam = null; // the camera's heading and tilt, eased
    this.loop = (t) => this.frame(t);
  }

  // The climb, as the server sends the workout: climb.road, profile [[m, height, %], ...], length, name.
  setClimb(workout) {
    const key = `${workout.name}|${workout.length}`;
    if (key === this.key) return;
    this.key = key;
    this.length = workout.length;
    const bends = workout.climb?.road?.bends ?? madeUpBends(this.length, workout.name);
    const n = Math.ceil((this.length + VIEW_M) / STEP) + 2; // a straight flat road after the top
    this.x = new Float64Array(n);
    this.z = new Float64Array(n);
    this.head = new Float64Array(n);
    this.alt = new Float64Array(n);
    this.grade = new Float64Array(n);
    const turns = easedTurns(bends, n);
    this.radius = new Float64Array(n); // m; the ground on the inside of a bend never reaches past its middle
    let head = 0, x = 0, z = 0;
    for (let i = 0; i < n; i++) {
      this.head[i] = head; this.x[i] = x; this.z[i] = z;
      const turn = (turns[i] * Math.PI) / 180;
      this.radius[i] = Math.abs(turn) < 1e-4 ? Infinity : (STEP / Math.abs(turn)) * Math.sign(turn);
      head += turn;
      x += Math.sin(head) * STEP;
      z += Math.cos(head) * STEP;
    }
    const p = workout.profile;
    let j = 0;
    for (let i = 0; i < n; i++) {
      const d = Math.min(this.length, i * STEP);
      while (j < p.length - 2 && p[j + 1][0] < d) j++;
      const [d0, a0, g0] = p[j];
      const [d1, a1, g1] = p[Math.min(j + 1, p.length - 1)];
      const f = d1 > d0 ? Math.min(1, Math.max(0, (d - d0) / (d1 - d0))) : 0;
      this.alt[i] = a0 + (a1 - a0) * f;
      this.grade[i] = i * STEP >= this.length ? 0 : g0 + (g1 - g0) * f;
    }
    this.shown = 0;
    this.vel = 0;
    this.cam = null;
  }

  // The latest tick: distance (m), speed (m/s, 0 while paused) and the ghost's distance or null.
  update({ distance, speed, ghost }, now = performance.now()) {
    if (distance != null && distance !== this.last.distance) {
      if (distance < this.shown - 30 || distance > this.shown + 200) { // a new ride, a resume: jump there
        this.shown = distance;
        this.cam = null;
      }
      this.last = { distance, at: now };
    }
    this.speed = speed ?? 0;
    this.ghost = ghost;
  }

  show(on) {
    if (on === this.on) return;
    this.on = on;
    if (on) { this.prev = 0; requestAnimationFrame(this.loop); }
  }

  frame(t) {
    if (!this.on) return;
    requestAnimationFrame(this.loop);
    if (!this.x) return;
    const dt = this.prev ? Math.min(0.1, (t - this.prev) / 1000) : 0;
    this.prev = t;
    // where you probably are now (the last update, run on at its speed), and a speed that closes the gap gently
    const target = this.last.distance + (this.speed * Math.min(1500, t - this.last.at)) / 1000;
    const want = Math.max(0, this.speed + (target - this.shown) / CATCH_UP_S);
    this.vel += (want - this.vel) * Math.min(1, dt * 3);
    this.shown = Math.min(this.length, this.shown + Math.max(0, this.vel) * dt);
    this.draw(this.shown, dt);
  }

  at(arr, d) {
    const i = Math.max(0, Math.min(arr.length - 2, Math.floor(d / STEP)));
    const f = Math.min(1, Math.max(0, d / STEP - i));
    return arr[i] + (arr[i + 1] - arr[i]) * f;
  }

  draw(d, dt = 0) {
    const { canvas } = this;
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (!w || !h) return;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
    }
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const horizon = h * 0.34;
    const focal = Math.min(w * 0.55, h * 2.6);

    // the camera: behind you, looking along the road (its heading over the next stretch, so it doesn't twitch)
    let hx = 0, hz = 0;
    for (let m = -CAM_BACK; m <= LOOK_M; m += STEP) {
      const a = this.at(this.head, Math.max(0, d + m));
      hx += Math.sin(a); hz += Math.cos(a);
    }
    const tiltNow = ((this.at(this.grade, d + 15) / 100) * LIFT) * PITCH;
    const headNow = Math.atan2(hx, hz);
    if (!this.cam || !dt) this.cam = this.cam ?? { heading: headNow, tilt: tiltNow };
    else {
      const k = Math.min(1, dt / CAMERA_S);
      const turn = Math.atan2(Math.sin(headNow - this.cam.heading), Math.cos(headNow - this.cam.heading));
      this.cam.heading += turn * k;
      this.cam.tilt += (tiltNow - this.cam.tilt) * k;
    }
    const heading = this.cam.heading;
    const cx = this.at(this.x, d) - Math.sin(heading) * CAM_BACK;
    const cz = this.at(this.z, d) - Math.cos(heading) * CAM_BACK;
    const camAlt = this.at(this.alt, Math.max(0, d - CAM_BACK)) * LIFT + CAM_UP;
    const tilt = this.cam.tilt;
    const sin = Math.sin(-heading), cos = Math.cos(-heading);
    // camera space: x right, y up, z ahead; then onto the screen
    const cam = (x, z, alt) => {
      const rx = x - cx, rz = z - cz;
      const vz = -rx * sin + rz * cos;
      return [rx * cos + rz * sin, alt * LIFT - camAlt - tilt * vz, vz];
    };
    const screen = (p) => [w / 2 + (p[0] / p[2]) * focal, horizon - (p[1] / p[2]) * focal];
    this.view = { cam, screen };

    const sky = ctx.createLinearGradient(0, 0, 0, horizon);
    sky.addColorStop(0, rgb(SKY_TOP));
    sky.addColorStop(1, rgb(SKY_LOW));
    ctx.fillStyle = sky;
    ctx.fillRect(0, 0, w, h);
    ctx.fillStyle = rgb(HILL); // the same as the nearest hillside, so no seam shows at the bottom
    ctx.fillRect(0, horizon, w, h - horizon);

    // the road, slice by slice, far to near (by depth: after a hairpin the road comes back nearer). A slice
    // that reaches behind the camera is cut where it passes it, never dropped whole: no popping near you.
    const slices = [];
    const first = Math.max(0, Math.floor((d - CAM_BACK) / STEP) - 1);
    const last = Math.min(this.x.length - 2, Math.ceil((d + VIEW_M) / STEP));
    for (let i = first; i < last; i++) {
      const a = this.edge(i, cam), b = this.edge(i + 1, cam);
      const z = (a.c[2] + b.c[2]) / 2;
      if (Math.max(a.gl[2], a.gr[2], b.gl[2], b.gr[2]) > NEAR) slices.push({ i, a, b, z });
    }
    slices.sort((p, q) => q.z - p.z);
    for (const sl of slices) this.slice(ctx, sl, d, h, screen);

    if (this.ghost != null && this.ghost > d + 2 && this.ghost < d + VIEW_M) this.dot(ctx, this.ghost, true);
    this.dot(ctx, d, false);
  }

  // One road point in camera space: centre, road edges and ground edges.
  edge(i, cam) {
    const x = this.x[i], z = this.z[i], a = this.alt[i], hd = this.head[i];
    const nx = Math.cos(hd), nz = -Math.sin(hd); // to the right of the road
    const p = (off) => cam(x + nx * off, z + nz * off, a);
    const inside = Math.max(ROAD_W / 2, Math.min(VERGE_W, Math.abs(this.radius[i]) * 0.85));
    const right = this.radius[i] > 0 && this.radius[i] < Infinity, left = this.radius[i] < 0;
    return { c: p(0), l: p(-ROAD_W / 2), r: p(ROAD_W / 2), gl: p(-(left ? inside : VERGE_W)), gr: p(right ? inside : VERGE_W) };
  }

  slice(ctx, { i, a, b, z }, d, bottom, screen) {
    const fog = Math.min(1, Math.max(0, z) / VIEW_M);
    // fill a polygon given in camera space, cut at the near plane; its own outline closes the hairline seams
    const fill = (pts, color) => {
      const poly = clipNear(pts).map(screen);
      if (poly.length < 3) return null;
      ctx.beginPath();
      ctx.moveTo(poly[0][0], poly[0][1]);
      for (const q of poly.slice(1)) ctx.lineTo(q[0], q[1]);
      ctx.closePath();
      ctx.fillStyle = color;
      ctx.fill();
      ctx.strokeStyle = color;
      ctx.lineWidth = 0.8;
      ctx.stroke();
      return poly;
    };
    // the hillside under this stretch down to the bottom: a nearer crest hides the road behind it
    const hill = rgb(mix(HILL, SKY_LOW, fog));
    const top = fill([a.gl, b.gl, b.gr, a.gr], hill);
    if (top) {
      for (let k = 0; k < top.length; k++) {
        const p = top[k], q = top[(k + 1) % top.length];
        ctx.beginPath();
        ctx.moveTo(p[0], p[1]); ctx.lineTo(q[0], q[1]);
        ctx.lineTo(q[0], Math.max(bottom, q[1])); ctx.lineTo(p[0], Math.max(bottom, p[1]));
        ctx.closePath();
        ctx.fillStyle = hill;
        ctx.fill();
      }
    }
    fill([a.l, b.l, b.r, a.r], rgb(mix(ASPHALT, SKY_LOW, fog * 0.8)));
    const color = hexRgb(gradeColor(this.grade[i]));
    const alpha = (i * STEP < d ? 0.5 : 1) * (1 - fog * 0.35);
    ctx.lineCap = "round";
    ctx.strokeStyle = rgb(color, alpha);
    ctx.lineWidth = Math.max(1.5, Math.min(4, 70 / Math.max(NEAR, z)));
    for (const [p, q] of [[a.l, b.l], [a.r, b.r]]) {
      const seg = clipNear([p, q], false).map(screen);
      if (seg.length < 2) continue;
      ctx.beginPath(); ctx.moveTo(seg[0][0], seg[0][1]); ctx.lineTo(seg[1][0], seg[1][1]); ctx.stroke();
    }
  }

  // You: a dot in the colour of the road under you. The ghost: a hollow warm-white dot.
  dot(ctx, at, ghost) {
    const i = Math.min(this.x.length - 2, Math.floor(at / STEP));
    const f = at / STEP - i;
    const hd = this.head[i];
    const side = ghost ? -1.2 : 0.9; // you keep right, the ghost passes on your left
    const x = this.x[i] + (this.x[i + 1] - this.x[i]) * f + Math.cos(hd) * side;
    const z = this.z[i] + (this.z[i + 1] - this.z[i]) * f - Math.sin(hd) * side;
    const c = this.view.cam(x, z, this.at(this.alt, at) + 0.6 / LIFT);
    if (c[2] < NEAR) return;
    const p = this.view.screen(c);
    const r = Math.max(3, Math.min(6, 50 / c[2]));
    ctx.save();
    ctx.beginPath(); ctx.arc(p[0], p[1], r, 0, Math.PI * 2);
    if (ghost) {
      ctx.strokeStyle = "rgba(255,246,229,0.9)";
      ctx.lineWidth = 1.5;
      ctx.stroke();
    } else {
      const here = gradeColor(this.at(this.grade, at));
      ctx.fillStyle = here;
      ctx.shadowColor = here;
      ctx.shadowBlur = 8;
      ctx.fill();
      ctx.shadowBlur = 0;
      ctx.fillStyle = "#FFF6E5";
      ctx.beginPath(); ctx.arc(p[0], p[1], r * 0.4, 0, Math.PI * 2); ctx.fill();
    }
    ctx.restore();
  }
}
