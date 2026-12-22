// The editor's view of a workout: blocks instead of a flat list of phases. A block is one phase, or a set of
// intervals ("5 × 4:00 hard, 3:00 easy") edited once for all its repeats. Workouts are stored as plain phases:
// toBlocks() folds them, flatten() writes them out again, and nothing is lost either way.
// Pure functions without the page, so tests/test_editor_blocks.py can run them.

export const MAX_PHASES = 100;
export const REST = ["warmup", "cooldown", "recovery"];
export const isWork = (p) => !REST.includes(p.kind);
const MAX_PARTS = 4; // a longer pattern is easier to read as several blocks

const samePhase = (a, b) => a.kind === b.kind && a.seconds === b.seconds && a.pct === b.pct
  && (a.pct_end ?? null) === (b.pct_end ?? null) && (a.cadence ?? null) === (b.cadence ?? null);
const copy = (p) => ({ ...p });

/** {parts, reps, open}: `open` leaves out what follows the last hard part (no recovery before the cool-down). */
export const single = (p) => ({ parts: [copy(p)], reps: 1, open: false });
export const isSet = (b) => b.parts.length > 1;
export const phasesIn = (b) => b.parts.length * b.reps - (b.open ? b.parts.length - 1 : 0);
export const countPhases = (blocks) => blocks.reduce((a, b) => a + phasesIn(b), 0);

export function toBlocks(phases) {
  const blocks = [];
  let i = 0;
  while (i < phases.length) {
    let best = null;
    for (let n = 2; n <= MAX_PARTS && isWork(phases[i]); n++) {
      const unit = phases.slice(i, i + n);
      if (unit.length < n || unit.every((p) => samePhase(p, unit[0]))) continue;
      let reps = 1;
      while (unit.every((p, k) => phases[i + reps * n + k] && samePhase(p, phases[i + reps * n + k]))) reps += 1;
      let covered = reps * n;
      let open = false;
      const next = phases[i + covered];
      if (next && !isWork(unit[n - 1]) && n === 2 && samePhase(next, unit[0])) { open = true; reps += 1; covered += 1; }
      if (reps > 1 && covered > (best?.covered ?? 0)) best = { covered, block: { parts: unit.map(copy), reps, open } };
    }
    blocks.push(best ? best.block : single(phases[i]));
    i += best ? best.covered : 1;
  }
  return blocks;
}

/** The phases to store. */
export const flatten = (blocks) => placed(blocks).map((x) => copy(x.phase));

/** Every phase in riding order with where it comes from: block b, part u, repeat r. */
export function placed(blocks) {
  const out = [];
  blocks.forEach((block, b) => {
    for (let r = 0; r < block.reps; r++) {
      const parts = block.open && r === block.reps - 1 ? block.parts.slice(0, 1) : block.parts;
      parts.forEach((phase, u) => out.push({ phase, b, u, r }));
    }
  });
  return out;
}

/** A set written out as single phases, to edit one repeat on its own. */
export const split = (block) => flatten([block]).map(single);

// ---------- − and + ----------
/** The next round value: 5 s steps under a minute, 30 s up to 20 min, then whole minutes. */
export function stepSeconds(seconds, dir) {
  const at = dir > 0 ? seconds : seconds - 1;
  const step = at < 60 ? 5 : at < 1200 ? 30 : 60;
  const next = dir > 0 ? (Math.floor(seconds / step) + 1) * step : (Math.ceil(seconds / step) - 1) * step;
  return Math.min(4 * 3600, Math.max(10, next));
}
export const roundSeconds = (s) => { // the same steps for a length pulled on the chart
  const step = s < 60 ? 5 : s < 1200 ? 30 : 60;
  return Math.min(4 * 3600, Math.max(10, Math.round(s / step) * step));
};
export const wattRange = (ftp) => [Math.ceil(0.2 * ftp), Math.floor(2.5 * ftp)];
export const stepPercent = (pct, dir) => Math.min(250, Math.max(20, dir > 0 ? Math.floor(pct * 100 + 1e-6) + 1 : Math.ceil(pct * 100 - 1e-6) - 1)) / 100;
export function stepWatts(watts, dir, ftp) {
  const [lo, hi] = wattRange(ftp);
  const next = dir > 0 ? (Math.floor(watts / 5) + 1) * 5 : (Math.ceil(watts / 5) - 1) * 5;
  return Math.min(hi, Math.max(lo, next));
}

// ---------- what riders type ----------
/** Seconds from "4:15", "1:30:00", "4 min", "4m15s", "90s", "1h", "1h30", "4.5" or "4,5" (minutes); null when it is none of these. */
export function parseDuration(text) {
  const s = String(text).trim().toLowerCase();
  let m = s.match(/^(?:(\d+):)?(\d{1,3}):([0-5]\d)$/);
  if (m) return Number(m[1] ?? 0) * 3600 + Number(m[2]) * 60 + Number(m[3]);
  m = s.match(/^(\d+(?:[.,]\d+)?)$/);
  if (m) return Math.round(Number(m[1].replace(",", ".")) * 60); // a plain number is minutes
  const full = s.replace(/(h|hrs?|hours?)\s*(\d+)$/, "$1 $2m").replace(/(m|mins?|minutes?|')\s*(\d+)$/, "$1 $2s"); // "1h30", "4m15"
  m = full.match(/^(?:(\d+(?:[.,]\d+)?)\s*(?:h|hrs?|hours?)\s*)?(?:(\d+(?:[.,]\d+)?)\s*(?:m|mins?|minutes?|')\s*)?(?:(\d+(?:[.,]\d+)?)\s*(?:s|secs?|seconds?|")\s*)?$/);
  if (!m || !(m[1] || m[2] || m[3])) return null;
  const v = (x) => Number((x ?? "0").replace(",", "."));
  return Math.round(v(m[1]) * 3600 + v(m[2]) * 60 + v(m[3]));
}

/** A power as a share of FTP from "250", "250w" or "105%"; a plain number is in `unit` ("w" or "pct"). Null when unreadable. */
export function parsePower(text, ftp, unit = "w") {
  const m = String(text).trim().toLowerCase().match(/^(\d+(?:[.,]\d+)?)\s*(w|watts?|%)?(?:\s*(?:of\s*)?ftp)?$/);
  if (!m) return null;
  const v = Number(m[1].replace(",", "."));
  const percent = m[2] ? m[2] === "%" : unit === "pct";
  return Math.round((percent ? v / 100 : v / ftp) * 10000) / 10000;
}

/** Whole rpm from "90" or "90 rpm"; null when unreadable. */
export function parseCadence(text) {
  const m = String(text).trim().toLowerCase().match(/^(\d+)\s*(?:rpm)?$/);
  return m ? Number(m[1]) : null;
}

// ---------- names that follow the power ----------
const ZONE_TOPS = [0.55, 0.75, 0.87, 0.94, 1.05];
const SPRINT_FROM = 1.5; // as in core/workout_import.py
export function zoneKind(pct, tops = ZONE_TOPS) {
  const i = tops.findIndex((top) => pct <= top + 1e-9);
  return i >= 0 ? ["recovery", "endurance", "tempo", "sweetspot", "threshold"][i] : pct > SPRINT_FROM ? "sprint" : "vo2";
}
const highest = (p) => Math.max(p.pct, p.pct_end ?? 0);

/** The type part u of a block has after its power changed. Warm-up, cool-down and FTP test stay what they are. */
export function kindAfter(block, u, tops) {
  const { kind } = block.parts[u];
  if (["warmup", "cooldown", "test"].includes(kind)) return kind;
  const next = zoneKind(highest(block.parts[u]), tops);
  if (kind === "recovery" && next === "endurance") return "recovery";
  if (next === "recovery" && u === 0 && kind !== "recovery") return "endurance"; // the hard part of a set stays one
  return next;
}

/** Whether a type suits a power, so that picking it can leave the power alone. */
export function kindFits(kind, p, tops) {
  if (kind === "test") return true;
  if (kind === "warmup" || kind === "cooldown") return highest(p) <= 0.8;
  if (kind === "recovery") return highest(p) <= 0.65;
  const zone = zoneKind(highest(p), tops);
  return zone === kind || (kind === "endurance" && zone === "recovery");
}

const TITLES = { endurance: "Easy endurance", tempo: "Tempo", sweetspot: "Sweet spot", threshold: "Threshold", vo2: "VO2 max", sprint: "Sprints", test: "FTP test" };
const spoken = (s) => (s < 60 ? `${s} s` : s % 60 === 0 ? `${s / 60} min` : clock(s));
/** {name, category} from what a workout mostly trains: "Sweet spot 3 × 12 min", "Easy endurance 60 min". */
export function autoName(blocks) {
  const phases = flatten(blocks);
  const total = `${Math.round(phases.reduce((a, p) => a + p.seconds, 0) / 60)} min`;
  const work = phases.filter(isWork);
  if (!work.length) return { name: `Easy spin ${total}`, category: "endurance" };
  // the kind and length that takes the most out of a rider, all its repeats together
  const groups = new Map();
  for (const p of work) {
    const key = `${p.kind}/${p.seconds}`;
    const g = groups.get(key) ?? { p, n: 0, cost: 0 };
    g.n += 1;
    g.cost += p.seconds * (strainOf(meanPct(p)) + 0.05);
    groups.set(key, g);
  }
  const { p, n } = [...groups.values()].reduce((a, b) => (b.cost > a.cost ? b : a));
  const name = p.kind === "endurance" ? `${TITLES.endurance} ${total}` : `${TITLES[p.kind]} ${n > 1 ? `${n} × ` : ""}${spoken(p.seconds)}`;
  return { name, category: p.kind };
}
/** A built-in's name that only counts its intervals ("Threshold 4 × 8"): it follows the changes made to a copy. */
export const countsIntervals = (name) => /^(Tempo|Sweet spot|Threshold|VO2 max|Sprints?) \d+ × \d+( s| min)?$/.test(name);

// ---------- how hard it is ----------
/** Target watts for each second, as the ride asks for them. */
function targets(phases, ftp) {
  const out = [];
  for (const p of phases) {
    const a = Math.round(p.pct * ftp);
    const b = p.pct_end == null ? a : Math.round(p.pct_end * ftp);
    for (let s = 0; s < p.seconds; s++) out.push(a === b ? a : Math.round(a + (b - a) * s / p.seconds));
  }
  return out;
}

/** Training load, the same sum as core/stats.py (weighted power over 30 s windows). */
export function trainingLoad(phases, ftp) {
  const p = targets(phases, ftp);
  let wp = 0;
  if (p.length < 30) wp = p.reduce((a, v) => a + v, 0) / (p.length || 1);
  else {
    let window = 0;
    let fourth = 0;
    for (let i = 0; i < p.length; i++) {
      window += p[i] - (i >= 30 ? p[i - 30] : 0);
      if (i >= 29) fourth += (window / 30) ** 4;
    }
    wp = (fourth / (p.length - 29)) ** 0.25;
  }
  return p.length / 3600 * (wp / ftp) ** 2 * 100;
}

// About how long most riders can hold a power, as a share of FTP: a rule of thumb for the warnings, on the generous side.
const HOLD = [[0.76, 14400], [0.85, 9000], [0.9, 7200], [0.95, 5400], [1, 3600], [1.05, 1800], [1.1, 900],
  [1.2, 420], [1.3, 210], [1.5, 100], [1.75, 50], [2, 30], [2.5, 15]];
export function holdSeconds(pct) {
  if (pct <= HOLD[0][0]) return Infinity;
  for (let i = 1; i < HOLD.length; i++) {
    const [p0, s0] = HOLD[i - 1];
    const [p1, s1] = HOLD[i];
    if (pct <= p1) return s0 * (s1 / s0) ** ((pct - p0) / (p1 - p0));
  }
  return HOLD.at(-1)[1];
}
const meanPct = (p) => (p.pct + (p.pct_end ?? p.pct)) / 2;

/** What is left of the work a rider can do above FTP (1 = fresh, 0 = empty), lowest point of the workout. */
function lowestReserve(phases) {
  const full = 85; // FTP-seconds of work above FTP: about 20 kJ for a 240 W rider
  let left = full;
  let lowest = full;
  for (const p of phases) {
    const over = meanPct(p) - 1;
    if (over > 0) left -= over * p.seconds;
    else left = full - (full - left) * Math.exp(over * p.seconds / full);
    lowest = Math.min(lowest, left);
  }
  return lowest / full;
}

export const LEVELS = [
  { id: "easy", label: "Easy", zone: 2 }, { id: "moderate", label: "Moderate", zone: 3 },
  { id: "hard", label: "Hard", zone: 4 }, { id: "very-hard", label: "Very hard", zone: 5 },
];

const strainOf = (pct) => (pct <= 0.76 ? 0 : pct <= 0.88 ? 0.5 : pct <= 0.94 ? 1 : pct <= 1.05 ? 1.7 : pct <= 1.5 ? 3.5 : 8);

/** {level, load, seconds, warnings: [{text, block?, fix?}]} for the blocks; an FTP test has no level and no warnings. */
export function assess(blocks, ftp, { test = null } = {}) {
  const phases = flatten(blocks);
  const seconds = phases.reduce((a, p) => a + p.seconds, 0);
  const load = trainingLoad(phases, ftp);
  if (test) return { level: null, load, seconds, warnings: [] };

  // minutes in the harder zones, each counted for how much it takes out of a rider
  let strain = 0;
  for (const p of phases) {
    strain += p.seconds / 60 * strainOf(meanPct(p));
  }
  const at = (v, tops) => tops.findIndex((top) => v < top) === -1 ? 3 : tops.findIndex((top) => v < top);
  let level = Math.max(at(strain, [12, 40, 80]), at(load, [70, 100, 150]));

  const warnings = [];
  blocks.forEach((block, b) => {
    const worst = block.parts.find((p) => p.seconds > holdSeconds(meanPct(p)));
    if (!worst) return;
    const most = holdSeconds(meanPct(worst));
    const about = most >= 90 ? `${Math.round(most / 60)} min` : `${Math.round(most / 5) * 5} s`;
    warnings.push({ block: b, text: `${clock(worst.seconds)} at ${Math.round(meanPct(worst) * 100)} % of FTP is longer than most riders can hold (about ${about})` });
  });
  // steady work up to FTP adds up whatever the rests: each part as a share of how long its power can be held
  const used = phases.reduce((sum, p) => sum + (meanPct(p) <= 1.05 ? p.seconds / holdSeconds(meanPct(p)) : 0), 0);
  if (!warnings.length && used > 1.3) {
    warnings.push({ text: "Too much hard riding in one workout: most riders could not finish it" });
  }
  if (!warnings.length && lowestReserve(phases) < 0) {
    warnings.push({ text: "The recoveries are too short for this power: most riders could not finish it" });
  }
  if (phases.some((p) => meanPct(p) > 1.05)) level = Math.max(level, 1); // short sprints cost little load, but they are not easy
  if (warnings.length) level = 3;
  const first = phases.findIndex((p) => meanPct(p) > 0.85);
  const before = phases.slice(0, Math.max(0, first)).reduce((a, p) => a + p.seconds, 0);
  if (first >= 0 && before < 300) warnings.push({ text: "No warm-up before the hard part", fix: "warmup" });
  return { level: LEVELS[level], load, seconds, warnings };
}

export const clock = (s) => (s >= 3600 ? `${Math.floor(s / 3600)}:${String(Math.floor(s % 3600 / 60)).padStart(2, "0")}`
  : String(Math.floor(s / 60))) + `:${String(s % 60).padStart(2, "0")}`;

// ---------- a new workout from two questions ----------
export const GOALS = [
  { id: "endurance", label: "Easy endurance", why: "Steady and relaxed: you can talk all the way" },
  { id: "sweetspot", label: "Sweet spot", why: "Comfortably hard: a lot of fitness for the time" },
  { id: "threshold", label: "Threshold", why: "Hard: raises the power you can hold for an hour" },
  { id: "vo2", label: "VO2 max", why: "Very hard, 3 minutes at a time" },
  { id: "sprint", label: "Sprints", why: "Short and all out, with long rests" },
];
export const MINUTES = [30, 45, 60, 75, 90];
const part = (kind, seconds, pct, cadence, pct_end = null) => ({ kind, seconds, pct, pct_end, cadence });
// repeats and minutes of each interval by length of the workout
const RECIPES = {
  sweetspot: { pct: 0.9, cadence: 90, rest: 240, sets: { 30: [2, 8], 45: [2, 12], 60: [3, 12], 75: [3, 15], 90: [4, 15] } },
  threshold: { pct: 1, cadence: 90, rest: 300, sets: { 30: [2, 6], 45: [3, 6], 60: [3, 10], 75: [4, 10], 90: [4, 10] } },
  vo2: { pct: 1.15, cadence: 100, rest: 180, sets: { 30: [3, 3], 45: [5, 3], 60: [6, 3], 75: [7, 3], 90: [7, 3] } },
  sprint: { pct: 2, cadence: 110, rest: 165, closed: true, sets: { 30: [5, 0.25], 45: [8, 0.25], 60: [10, 0.25], 75: [12, 0.25], 90: [12, 0.25] } },
};

/** {name, category, blocks} for a goal and a length; exactly as long as asked. */
export function plan(goal, minutes) {
  const total = minutes * 60;
  const warm = (s) => single(part("warmup", s, 0.4, 85, 0.7));
  const cool = (s) => single(part("cooldown", s, 0.6, 85, 0.4));
  if (goal === "endurance") {
    const ends = minutes <= 30 ? 300 : 600;
    return { name: `Easy endurance ${minutes} min`, category: "endurance",
      blocks: [warm(ends), single(part("endurance", total - 2 * ends, 0.65, 88)), cool(ends)] };
  }
  const r = RECIPES[goal];
  const [reps, mins] = r.sets[minutes];
  const set = { parts: [part(goal, mins * 60, r.pct, r.cadence), part("recovery", r.rest, 0.5, 85)], reps, open: !r.closed };
  let left = total - flatten([set]).reduce((a, p) => a + p.seconds, 0);
  const extra = [];
  if (left > 25 * 60) { extra.push(single(part("endurance", left - 20 * 60, 0.65, 88))); left = 20 * 60; }
  const first = Math.max(300, Math.round(left * 0.6 / 60) * 60);
  const label = GOALS.find((g) => g.id === goal).label;
  return { name: `${label} ${reps} × ${mins < 1 ? `${mins * 60} s` : `${mins} min`}`, category: goal,
    blocks: [warm(first), set, ...extra, cool(left - first)] };
}
