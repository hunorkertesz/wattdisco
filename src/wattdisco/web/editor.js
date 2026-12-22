// The workout editor. A workout is edited as blocks (workout-blocks.js) and stored as plain phases in % FTP.
import { PHASE_LABEL, chipGroup, el, neonSelect, renderStrip, setZoneTops, toast, workoutOptions, zoneColor, zoneOf } from "/components.js";
import { drawWorkoutPreview } from "/charts.js";
import { GOALS, MAX_PHASES, MINUTES, REST, assess, autoName, clock, countPhases, countsIntervals, flatten, holdSeconds, isSet, isWork, kindAfter, kindFits,
  parseCadence, parseDuration, parsePower, phasesIn, placed, plan, roundSeconds, single, split, stepPercent, stepSeconds, stepWatts, toBlocks } from "/workout-blocks.js";

const $ = (id) => document.getElementById(id);
renderStrip($("strip"), { active: "workouts" });

async function api(url, options = {}) {
  const r = await fetch(url, { headers: { "Content-Type": "application/json" }, ...options });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.detail ?? `request failed (${r.status})`);
  return body;
}

// climbs are roads, not phases: ridden from the Ready screen, never edited here
const editable = (lib) => ({ ...lib, workouts: lib.workouts.filter((w) => !w.climb && !w.open), // climbs and Just ride: not phases
  categories: lib.categories.filter((c) => c.id !== "climb" && c.id !== "ride") });
const settings = await api("/api/settings");
setZoneTops(settings.zone_tops);
const FTP = settings.ftp;
let library = editable(await api("/api/workouts"));
const DEFAULTS = library.phase_defaults;
// easy to hard; the app's list may come in any order
const KIND_ORDER = ["warmup", "endurance", "tempo", "sweetspot", "threshold", "vo2", "sprint", "recovery", "cooldown", "test"];
const KINDS = Object.keys(DEFAULTS).sort((a, b) => KIND_ORDER.indexOf(a) - KIND_ORDER.indexOf(b));
$("ftp-line").textContent = `Workout editor · FTP ${FTP} W`;

// ---------- state ----------
// {id, builtin, name, category, blocks: [{parts, reps, open}], follows}; `follows`: the name (and category) still come
// from the workout itself and change with it, until the rider types a name or picks a category
let current = null;
let sel = { b: 0, u: 0 }; // the block and which of its parts
let dirty = false;
let hits = [];
let where = []; // the block, part and repeat of each phase on the chart
let scaled = 0; // W (or % of FTP) added to every work interval since this workout was loaded
let drag = null;
let more = false; // the set's extra settings are open
const STEP = 5;
const ZONE_NAMES = ["Recovery", "Endurance", "Tempo", "Sweet spot", "Threshold", "VO2 max"]; // config.ZONE_NAMES
const stored = (key, fallback) => { try { return JSON.parse(localStorage.getItem(key)) ?? fallback; } catch { return fallback; } };
const store = (key, value) => { try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* no storage: nothing is remembered */ } };
let unit = stored("wd.editorUnit", "w"); // powers in watts ("w") or % of FTP ("pct")

const watts = (pct) => Math.round(pct * FTP);
const fourth = (pct) => Math.round(pct * 10000) / 10000;
const toPct = (w) => Math.round((w / FTP) * 10000) / 10000;
const label = (k) => PHASE_LABEL[k] ?? k.toUpperCase();
const block = () => current.blocks[sel.b];
const part = () => block().parts[sel.u];
const pick = (b, u = 0) => { sel = { b: Math.min(Math.max(0, b), current.blocks.length - 1), u }; sel.u = Math.min(u, block().parts.length - 1); };
const percent = (pct) => Math.round(pct * 1000) / 10;
const amount = (pct) => (unit === "w" ? `${watts(pct)} W` : `${percent(pct)} %`);
const fmtDuration = clock;

// ---------- changes and drafts ----------
// Unsaved changes are kept in this browser as a draft per workout ("new" for one never saved), so leaving the page,
// opening another workout or closing the app loses nothing. Save or Discard changes removes the draft.
let saved = null; // the workout as it was last saved; null for a new one
const content = () => JSON.stringify([current.name, current.category, flatten(current.blocks)]);
const drafts = () => stored("wd.drafts", {});
const draftKey = () => current.id ?? "new";
function dropDraft(key) {
  const all = drafts();
  delete all[key];
  store("wd.drafts", all);
}
function keepDraft() {
  if (!dirty) dropDraft(draftKey());
  else {
    const newest = Object.entries({ ...drafts(), [draftKey()]: { ...current, at: Date.now() } }).sort((a, b) => b[1].at - a[1].at);
    store("wd.drafts", Object.fromEntries(newest.slice(0, 20)));
  }
  $("discard").hidden = !dirty;
  $("discard").textContent = current.id ? "Discard changes" : "Discard this workout";
  renderChooser();
}
/** The name and category follow the workout until the rider picks their own. */
function rename() {
  if (!current.follows || current.test) return;
  const { name, category: kind } = autoName(current.blocks);
  current.name = name;
  if ($("name") !== document.activeElement) $("name").value = name;
  if (current.category !== "custom" && library.categories.some((c) => c.id === kind)) { current.category = kind; category.set(kind); }
}
function markDirty() {
  rename();
  dirty = content() !== saved;
  setStatus("");
  if (!drag) { remember(); keepDraft(); } // a pull on the chart is one step, taken when it ends
}

// ---------- undo and redo ----------
// A snapshot after every change; changes within 0.7 s (typing a number) make one step. Ctrl/⌘+Z and Shift+Ctrl/⌘+Z
// (or Ctrl+Y) outside the text boxes, or the buttons. Loading another workout starts a new list.
let steps = [];
let at = -1;
let lastStep = 0;
const snapshot = () => JSON.stringify({ name: current.name, category: current.category, follows: current.follows, blocks: current.blocks, sel, scaled });
function remember(fresh = false) {
  if (!current) return;
  const now = performance.now();
  const shot = snapshot();
  if (fresh) { steps = [shot]; at = 0; }
  else if (shot !== steps[at]) {
    steps = steps.slice(0, at + 1);
    if (now - lastStep < 700 && at > 0) steps[at] = shot; else { steps.push(shot); at += 1; }
    if (steps.length > 200) { steps.shift(); at -= 1; }
  }
  lastStep = now;
  showSteps();
}
function showSteps() {
  $("undo").disabled = at <= 0;
  $("redo").disabled = at >= steps.length - 1;
}
function goTo(i) {
  if (i < 0 || i >= steps.length) return;
  at = i;
  const s = JSON.parse(steps[at]);
  Object.assign(current, { name: s.name, category: s.category, follows: s.follows, blocks: s.blocks });
  sel = s.sel;
  scaled = s.scaled;
  $("name").value = current.name;
  category.set(current.category);
  dirty = content() !== saved;
  lastStep = 0;
  setStatus("");
  render();
  showSteps();
  keepDraft();
}
$("undo").addEventListener("click", () => goTo(at - 1));
$("redo").addEventListener("click", () => goTo(at + 1));
addEventListener("keydown", (e) => {
  if (!(e.metaKey || e.ctrlKey) || e.target.closest?.("input, textarea")) return; // a text box keeps its own undo
  const k = e.key.toLowerCase();
  if (k === "z" && !e.shiftKey) { e.preventDefault(); goTo(at - 1); }
  else if ((k === "z" && e.shiftKey) || k === "y") { e.preventDefault(); goTo(at + 1); }
});

function setStatus(text, kind = "", link = null) {
  const s = $("status");
  s.className = `mono status${kind ? ` is-${kind}` : ""}`;
  s.replaceChildren(text);
  if (link) s.append(" · ", el("a", { href: link.href, text: link.text }));
}

// ---------- chooser ----------
const chooser = neonSelect({
  label: "Workout to edit",
  placeholder: "Open a workout",
  onChange: (id) => {
    pick0();
    open(id === "draft:new" ? null : library.workouts.find((w) => w.id === id));
  },
});
$("choose").replaceWith(chooser);
function renderChooser() {
  const all = drafts();
  const unsaved = all.new ? [{ value: "draft:new", label: all.new.name, group: "Not saved yet" }] : [];
  chooser.setOptions([...unsaved, ...workoutOptions(library.workouts, library.categories).map((o) => (all[o.value] ? { ...o, label: `${o.label} · edited` } : o))]);
  chooser.set(current?.id ?? (all.new ? "draft:new" : null));
}
const category = neonSelect({
  label: "Category",
  options: library.categories.map((c) => ({ value: c.id, label: c.label })),
  value: "custom",
  onChange: (v) => { current.category = v; current.follows = false; markDirty(); },
});
$("category").replaceWith(category);

const pick0 = () => { sel = { b: 0, u: 0 }; };
/** Opens a saved workout, with its draft if there is one; null opens the new one that was not saved yet. */
function open(spec) {
  const draft = drafts()[spec?.id ?? "new"];
  load(spec ?? draft, spec ? draft : null);
  if (draft) setStatus(spec ? "Your unsaved changes are back" : "Not saved yet", "ok");
}
function load(spec, draft = null) {
  current = { id: spec.id ?? null, builtin: !!spec.builtin, name: spec.name, category: spec.category ?? "custom",
    blocks: spec.blocks ?? toBlocks(spec.phases), test: spec.test ?? null, mode: spec.mode ?? null };
  current.follows = spec.follows ?? (current.builtin ? countsIntervals(current.name) : !!current.id && current.name === autoName(current.blocks).name);
  saved = current.id ? content() : null;
  if (draft) Object.assign(current, { name: draft.name, category: draft.category, follows: draft.follows, blocks: draft.blocks });
  category.set(current.category);
  pick(sel.b, sel.u);
  dirty = content() !== saved;
  scaled = 0;
  setStatus("");
  $("name").value = current.name;
  $("builtin-note").hidden = !current.builtin;
  $("delete-workout").hidden = !current.id || current.builtin;
  $("cancel").href = current.id ? `/ready.html?workout=${current.id}` : "/ready.html";
  history.replaceState(null, "", current.id ? `?id=${current.id}` : location.pathname);
  render();
  remember(true);
  keepDraft();
}
$("discard").addEventListener("click", () => {
  if (current.id) { // a step like any other: Undo brings the changes back
    const [name, kind, phases] = JSON.parse(saved);
    Object.assign(current, { name, category: kind, blocks: toBlocks(phases), follows: false });
    $("name").value = name;
    category.set(kind);
    pick0();
    lastStep = 0;
    markDirty();
    render();
    setStatus("Back to the saved workout · Undo brings your changes back", "ok");
    return;
  }
  if (!confirm("Discard this new workout? It was never saved.")) return;
  dropDraft("new");
  pick0();
  open(library.workouts.find((w) => w.id === library.selected) ?? library.workouts[0]);
});

// ---------- the More menu ----------
const menuOpen = (on) => {
  $("menu-list").hidden = !on;
  $("menu").setAttribute("aria-expanded", String(on));
};
$("menu").addEventListener("click", () => menuOpen($("menu-list").hidden));
addEventListener("pointerdown", (e) => { if (!e.target.closest(".menu")) menuOpen(false); });
$("menu-list").addEventListener("click", (e) => { if (e.target.closest(".btn")) menuOpen(false); });
$("menu-list").addEventListener("keydown", (e) => { if (e.key === "Escape") { menuOpen(false); $("menu").focus(); } });


// ---------- a new workout: what for, and how long ----------
let goal = "sweetspot";
let minutes = 60;
const GOAL_KIND = { endurance: "endurance", sweetspot: "sweetspot", threshold: "threshold", vo2: "vo2", sprint: "sprint" };
$("new").addEventListener("click", () => {
  const result = el("div", { class: "start__result", "aria-live": "polite" });
  const show = () => {
    for (const b of goals.children) b.setAttribute("aria-pressed", String(b.dataset.goal === goal));
    const w = plan(goal, minutes);
    const { level, load } = assess(w.blocks, FTP);
    const text = el("p", { class: "describe" });
    text.innerHTML = describe(flatten(w.blocks));
    result.replaceChildren(el("span", { class: "mono", text: `${w.name} · ${level.label} · load ${Math.round(load)}` }), text);
  };
  const goals = el("div", { class: "goals", role: "group", "aria-label": "What to train" }, GOALS.map((g) =>
    el("button", { class: "goal", type: "button", "data-goal": g.id, style: `--c:${zoneColor(zoneOf(DEFAULTS[GOAL_KIND[g.id]].pct * FTP, FTP))}`,
      onclick: () => { goal = g.id; show(); } }, el("b", { text: g.label }), el("span", { text: g.why }))));
  const lengths = chipGroup(MINUTES.map((m) => ({ value: String(m), label: `${m} min` })), { value: String(minutes), size: "lg",
    label: "Length", onChange: (v) => { minutes = Number(v); show(); } });
  const close = () => { box.remove(); removeEventListener("keydown", onKey, true); $("new").focus(); };
  const onKey = (e) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); } };
  const start = (spec, b) => {
    if (drafts().new && !confirm(`This replaces "${drafts().new.name}", which was never saved. Go on?`)) return;
    close();
    sel = { b, u: 0 };
    load({ ...spec, follows: true });
    $("chart").focus({ preventScroll: true });
  };
  const box = el("div", { class: "keys-overlay", role: "dialog", "aria-modal": "true", "aria-label": "New workout",
    onclick: (e) => { if (e.target === box) close(); } },
    el("div", { class: "card start" },
      el("div", { class: "keys-card__head" }, el("h2", { class: "neon-title", text: "New workout" }),
        el("button", { class: "btn btn--sm", type: "button", text: "Cancel", onclick: close })),
      el("h3", { text: "What do you want to train?" }), goals,
      el("h3", { text: "How long?" }), lengths, result,
      el("div", { class: "start__actions" },
        el("button", { class: "btn", type: "button", text: "Build it myself", title: "Start with a warm-up, one block and a cool-down",
          onclick: () => {
            const blocks = ["warmup", "sweetspot", "cooldown"].map((k) => single(phaseOf(k)));
            start({ name: autoName(blocks).name, category: "custom", blocks }, 1);
          } }),
        el("button", { class: "btn btn--primary", type: "button", text: "Create", onclick: () => start(plan(goal, minutes), 1) }))));
  document.body.append(box);
  addEventListener("keydown", onKey, true);
  show();
  goals.querySelector("[aria-pressed=true]").focus();
});

// ---------- import (.zwo, .erg, .mrc) ----------
$("import").addEventListener("click", () => $("import-file").click());
$("import-file").addEventListener("change", async () => {
  const files = [...$("import-file").files];
  $("import-file").value = "";
  let last = null;
  const done = [];
  const failed = [];
  for (const file of files) {
    try {
      const result = await api("/api/workouts/import", { method: "POST",
        body: JSON.stringify({ filename: file.name, text: await file.text() }) });
      last = result.workout;
      done.push(result.notes.length ? `${last.name} (${result.notes.join("; ")})` : last.name);
    } catch (e) {
      failed.push(`${file.name}: ${e.message}`);
    }
  }
  if (last) {
    library = editable(await api("/api/workouts"));
    pick(0);
    load(last);
  }
  const text = [done.length ? `Imported ${done.join(", ")}` : "", ...failed].filter(Boolean).join(" · ");
  setStatus(text, failed.length ? "error" : "ok", last ? { href: `/ready.html?workout=${last.id}`, text: "Ride it ›" } : null);
});

$("name").addEventListener("input", () => {
  current.name = $("name").value;
  current.follows = false;
  markDirty();
});
$("name").addEventListener("keydown", (e) => { if (e.key === "Enter") $("name").blur(); });
$("name").addEventListener("blur", () => { // emptied: the workout names itself again
  if (current.name.trim()) return;
  current.name = autoName(current.blocks).name;
  current.follows = !current.test;
  $("name").value = current.name;
  markDirty();
});

// ---------- palette ----------
function phaseOf(kind) {
  const d = DEFAULTS[kind];
  return { kind, seconds: d.seconds, pct: d.pct, pct_end: d.pct_end, cadence: d.cadence };
}
const intervals = () => ({ parts: [{ ...phaseOf("threshold"), seconds: 240 }, phaseOf("recovery")], reps: 4, open: false });
/** Puts blocks in after the selected one (or in the place of `drop` blocks), if the workout has room. */
function insert(blocks, at = sel.b + 1, drop = 0) {
  const gone = countPhases(current.blocks.slice(at, at + drop));
  if (countPhases(current.blocks) - gone + countPhases(blocks) > MAX_PHASES) { full(); return false; }
  current.blocks.splice(at, drop, ...blocks);
  pick(at);
  markDirty();
  render();
  sheet(true);
  return true;
}
const full = () => setStatus(`A workout can have ${MAX_PHASES} parts at most, counting every repeat`, "error");
$("palette").replaceChildren(
  el("button", { class: "add add--set", type: "button", title: "Add a set of intervals after the selected block: hard, easy, repeated",
    onclick: () => insert([intervals()]) }, el("i", { style: `--c:${zoneColor(5)}` }), el("i", { style: `--c:${zoneColor(1)}` }), "INTERVALS"),
  ...KINDS.filter((kind) => kind !== "test").map((kind) => { // an FTP test is a workout of its own, not a block
    const c = zoneColor(zoneOf(DEFAULTS[kind].pct * FTP, FTP));
    return el("button", { class: "add", type: "button", style: `--c:${c}`, title: `Add ${label(kind).toLowerCase()} after the selected block`,
      onclick: () => insert([single(phaseOf(kind))]) }, el("i"), label(kind));
  }));

// ---------- chart ----------
const inWatts = () => ({ name: current.name, phases: where.map(({ phase: p }) => ({ ...p, watts: watts(p.pct),
  watts_end: p.pct_end == null ? null : watts(p.pct_end) })) });
function drawChart() {
  where = placed(current.blocks);
  const mine = where.flatMap((x, i) => (x.b === sel.b ? [i] : []));
  const same = mine.filter((i) => where[i].u === sel.u);
  const shown = same.find((i) => where[i].r === drag?.r) ?? same[0];
  hits = drawWorkoutPreview($("chart"), inWatts(), FTP, { selected: shown, lit: new Set(same), box: [mine[0], mine.at(-1)], scale: drag?.scale });
  if (hits[shown]) drawGrips(hits[shown]);
}
/** Two small bars where the selected part can be pulled: its top edge (power) and its right edge (time). */
function drawGrips(h) {
  const ctx = $("chart").getContext("2d");
  const bar = (x, y, w, tall) => { ctx.beginPath(); ctx.roundRect(x - w / 2, y - tall / 2, w, tall, 2); ctx.fill(); ctx.stroke(); };
  ctx.save();
  ctx.fillStyle = "#FFF6E5";
  ctx.strokeStyle = "#0A0612";
  ctx.lineWidth = 1.5;
  bar((h.x0 + h.x1) / 2, (h.y0 + h.y1) / 2, Math.min(28, Math.max(8, (h.x1 - h.x0) * 0.6)), 6);
  bar(Math.min(h.x1, hits.scale.w - 3), (h.y1 + hits.scale.bottom) / 2, 6, Math.min(28, Math.max(8, (hits.scale.bottom - h.y1) * 0.6)));
  if (drag?.moved && drag.mode !== "move") { // what the pull has reached so far
    const text = drag.mode === "time" ? fmtDuration(part().seconds) : amount(part().pct);
    ctx.font = "700 15px Chakra Petch, sans-serif";
    ctx.textAlign = "center";
    const w = ctx.measureText(text).width + 16;
    const x = Math.min(hits.scale.w - w / 2 - 2, Math.max(w / 2 + 2, drag.at.x));
    const y = Math.max(30, drag.at.y - 24);
    ctx.fillRect(x - w / 2, y - 16, w, 23);
    ctx.fillStyle = "#0A0612";
    ctx.fillText(text, x, y);
  }
  ctx.restore();
}

const point = (e) => { const r = $("chart").getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; };
/** What the pointer is on: {i, mode}. Edges of the selected part go first; a finger pulls only those, so it never changes a block by accident. */
function grab({ x, y }, touch) {
  const near = touch ? 16 : 6;
  const mine = (i) => where[i]?.b === sel.b && where[i]?.u === sel.u;
  const pullable = hits.filter((h) => mine(h.i) || (!touch && h.x1 - h.x0 >= 14)).sort((a, b) => mine(b.i) - mine(a.i));
  for (const h of pullable) {
    const reach = Math.min(near, Math.max(3, (h.x1 - h.x0) / 3));
    const top = h.y0 + (h.y1 - h.y0) * Math.min(1, Math.max(0, (x - h.x0) / (h.x1 - h.x0)));
    if (x > h.x0 + 1 && x < h.x1 - reach && Math.abs(y - top) <= near) return { i: h.i, mode: "power" };
    if (Math.abs(x - h.x1) <= reach && y > Math.min(top, h.y1) - near) return { i: h.i, mode: "time" };
  }
  const h = hits.find((q) => x >= q.x0 && x < q.x1);
  return h ? { i: h.i, mode: "move" } : null;
}
const CURSOR = { power: "ns-resize", time: "ew-resize", move: "pointer" };
$("chart").addEventListener("pointerdown", (e) => {
  if (e.button) return;
  const at = point(e);
  const hit = grab(at, e.pointerType !== "mouse");
  if (!hit) return;
  const { b, u, r } = where[hit.i];
  sel = { b, u };
  const p = part();
  drag = { mode: hit.mode, r, start: at, at, moved: false, scale: hit.mode === "move" ? null : { ...hits.scale },
    seconds: p.seconds, pct: p.pct, slope: p.pct_end == null ? null : p.pct_end - p.pct };
  $("chart").setPointerCapture(e.pointerId);
  render();
});
$("chart").addEventListener("pointermove", (e) => {
  const at = point(e);
  if (!drag) { $("chart").style.cursor = CURSOR[grab(at, e.pointerType !== "mouse")?.mode] ?? "default"; return; }
  if (!drag.moved && Math.hypot(at.x - drag.start.x, at.y - drag.start.y) < (drag.mode === "move" ? 6 : 3)) return;
  drag.moved = true;
  drag.at = at;
  $("chart").classList.toggle("is-dragging", drag.mode === "move");
  const p = part();
  if (drag.mode === "time") { // the r-th repeat's edge moves r + 1 times as far as one part grows
    p.seconds = roundSeconds(drag.seconds + (at.x - drag.start.x) * drag.scale.total / drag.scale.w / (drag.r + 1));
  } else if (drag.mode === "power") {
    const step = unit === "w" ? STEP / FTP : 0.01;
    const by = (drag.start.y - at.y) * drag.scale.pMax / drag.scale.plotH / FTP;
    const low = Math.min(0, drag.slope ?? 0), high = Math.max(0, drag.slope ?? 0); // a ramp keeps its slope
    const to = Math.abs(by) < step / 2 ? drag.pct : Math.round((drag.pct + by) / step) * step;
    p.pct = fourth(Math.min(2.5 - high, Math.max(0.2 - low, to)));
    if (drag.slope !== null) p.pct_end = fourth(p.pct + drag.slope);
    follow();
  } else { // it swaps with a neighbour as the pointer passes that one's middle
    const middle = (b) => { const own = hits.filter((h) => where[h.i].b === b); return own.length ? (own[0].x0 + own.at(-1).x1) / 2 : null; };
    const next = middle(sel.b + 1), prev = middle(sel.b - 1);
    const to = next !== null && at.x > next ? sel.b + 1 : prev !== null && at.x < prev ? sel.b - 1 : sel.b;
    if (to === sel.b) return;
    const [b] = current.blocks.splice(sel.b, 1);
    current.blocks.splice(to, 0, b);
    sel.b = to;
  }
  markDirty();
  render();
});
const endDrag = () => {
  if (!drag) return;
  const { moved } = drag;
  if (!moved) sheet(true); // a tap: its settings
  drag = null;
  $("chart").classList.remove("is-dragging");
  if (moved) { lastStep = 0; remember(); lastStep = 0; keepDraft(); } // each pull is a step of its own
  render();
};
$("chart").addEventListener("pointerup", endDrag);
$("chart").addEventListener("pointercancel", endDrag);
$("chart").addEventListener("keydown", (e) => {
  const dir = { ArrowLeft: -1, ArrowRight: 1, ArrowDown: -1, ArrowUp: 1 }[e.key];
  if (!dir || e.metaKey || e.ctrlKey || e.altKey) return;
  e.preventDefault();
  if (e.key === "ArrowUp" || e.key === "ArrowDown") { setPower(sel.u, stepPower(part().pct, dir)); return; }
  if (e.shiftKey) { change(() => { part().seconds = stepSeconds(part().seconds, dir); }); return; }
  const u = sel.u + dir;
  if (u >= 0 && u < block().parts.length) sel.u = u;
  else if (current.blocks[sel.b + dir]) pick(sel.b + dir, dir < 0 ? 99 : 0);
  render();
});
new ResizeObserver(() => current && drawChart()).observe($("chart"));

// ---------- the block's settings ----------
const change = (fn) => { fn(); markDirty(); render(); };
/** The type of the selected block's part u after its power changed. */
const follow = (u = sel.u, b = block()) => { b.parts[u].kind = kindAfter(b, u, settings.zone_tops); };
const setPower = (u, pct) => change(() => { block().parts[u].pct = pct; follow(u); });
const stepPower = (pct, dir) => (unit === "w" ? toPct(stepWatts(watts(pct), dir, FTP)) : stepPercent(pct, dir));
const shown = (pct) => (unit === "w" ? watts(pct) : percent(pct));
/** The same power the other way, and its zone by name: "104 % Threshold". */
const zoneText = (pct) => `${unit === "w" ? `${Math.round(pct * 100)} %` : `${watts(pct)} W`} ${ZONE_NAMES[zoneOf(watts(pct), FTP) - 1]}`;
const powerRange = () => (unit === "w" ? `${Math.ceil(0.2 * FTP)} to ${Math.floor(2.5 * FTP)} W` : "20 to 250 %");

/** One setting: its name, then − value +. Holding a button repeats it. `read` gives {value, note}, `step` takes the next
 *  value, `type` what was typed (false when it can't be used: `range` then says what can). */
function row(name, { read, step, type, range, first = false, mode = "numeric", hint = "" }) {
  const note = el("small", { "aria-live": "polite" });
  const input = el("input", { class: "text", inputmode: mode, autocomplete: "off", autocapitalize: "off", spellcheck: "false", "aria-label": name, placeholder: hint });
  let wrong = 0; // until when the note says what can be typed
  const show = () => {
    const { value, note: text = "" } = read();
    const typing = document.activeElement === input;
    if (!typing) { input.value = value; input.setAttribute("aria-invalid", "false"); }
    if (performance.now() < wrong) return;
    note.textContent = text;
    note.classList.remove("is-error");
  };
  const refuse = () => {
    wrong = Infinity;
    note.textContent = range();
    note.classList.add("is-error");
    input.setAttribute("aria-invalid", "true");
  };
  input.addEventListener("input", () => {
    wrong = 0;
    input.setAttribute("aria-invalid", "false");
    if (type(input.value.trim()) === false) refuse();
    else show();
  });
  input.addEventListener("focus", () => input.select());
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") input.blur();
    const dir = { ArrowUp: 1, ArrowDown: -1 }[e.key];
    if (dir) { e.preventDefault(); wrong = 0; step(dir); input.value = read().value; input.setAttribute("aria-invalid", "false"); }
  });
  input.addEventListener("blur", () => { // the last good value comes back; the note stays a moment to say why
    if (wrong) { wrong = performance.now() + 3000; setTimeout(show, 3050); }
    show();
  });
  const button = (dir) => {
    const b = el("button", { class: "btn btn--icon", type: "button", "aria-label": `${name}: ${dir > 0 ? "more" : "less"}`, text: dir > 0 ? "+" : "−" });
    let timer = null;
    let held = false;
    const stop = () => { clearTimeout(timer); timer = null; };
    const again = () => { held = true; wrong = 0; step(dir); timer = b.isConnected ? setTimeout(again, 90) : null; };
    b.addEventListener("pointerdown", (e) => { if (!e.button) { held = false; stop(); timer = setTimeout(again, 450); } });
    for (const type of ["pointerup", "pointerleave", "pointercancel"]) b.addEventListener(type, stop);
    b.addEventListener("click", () => { if (!held) { wrong = 0; step(dir); } held = false; });
    b.addEventListener("contextmenu", (e) => e.preventDefault());
    return b;
  };
  const node = el("div", { class: `setting${first ? " setting--first" : ""}`, role: "group", "aria-label": name },
    el("span", { class: "setting__name" }, name, note), button(-1), input, button(1));
  node.show = show;
  return node;
}

const timeRow = (u, name, first) => row(name, { first, mode: "text", range: () => "10 s to 4 hours",
  read: () => ({ value: fmtDuration(block().parts[u].seconds) }),
  step: (dir) => change(() => { const p = block().parts[u]; p.seconds = stepSeconds(p.seconds, dir); }),
  type: (text) => {
    const s = parseDuration(text);
    if (s === null || s < 10 || s > 4 * 3600) return false;
    change(() => { block().parts[u].seconds = s; });
  } });
const readPower = (text) => { const pct = parsePower(text, FTP, unit); return pct === null || pct < 0.2 || pct > 2.5 ? null : pct; };
const powerRow = (u, name) => row(name, { range: powerRange, mode: "decimal",
  read: () => ({ value: shown(block().parts[u].pct), note: zoneText(block().parts[u].pct) }),
  step: (dir) => setPower(u, stepPower(block().parts[u].pct, dir)),
  type: (text) => { const pct = readPower(text); if (pct === null) return false; setPower(u, pct); } });
const setRamp = (u, pct) => change(() => { block().parts[u].pct_end = pct; follow(u); });
const rampRow = (u) => row(`Ramp to · ${unitSign()}`, { hint: "steady", range: powerRange, mode: "decimal",
  read: () => { const e = block().parts[u].pct_end; return { value: e == null ? "" : shown(e), note: e == null ? "" : zoneText(e) }; },
  step: (dir) => { // back at the start power it is steady again
    const p = block().parts[u];
    const pct = stepPower(p.pct_end ?? p.pct, dir);
    setRamp(u, shown(pct) === shown(p.pct) ? null : pct);
  },
  type: (text) => {
    const pct = text ? readPower(text) : null;
    if (text && pct === null) return false;
    setRamp(u, pct);
  } });
const cadenceRow = (u, name) => row(name, { hint: "free", range: () => "30 to 160 rpm",
  read: () => ({ value: block().parts[u].cadence ?? "" }),
  step: (dir) => change(() => { // below 50 rpm there is no target
    const p = block().parts[u];
    const c = p.cadence == null ? (dir > 0 ? 90 : null) : dir > 0 ? (Math.floor(p.cadence / 5) + 1) * 5 : (Math.ceil(p.cadence / 5) - 1) * 5;
    p.cadence = c === null || c < 50 ? null : Math.min(160, c);
  }),
  type: (text) => {
    const c = parseCadence(text);
    if (text && (c === null || c < 30 || c > 160)) return false;
    change(() => { block().parts[u].cadence = text ? c : null; });
  } });
const unitSign = () => (unit === "w" ? "W" : "%");
/** The most repeats the selected set can have. */
const mostReps = () => {
  const b = block();
  const room = MAX_PHASES - countPhases(current.blocks) + phasesIn(b) + (b.open ? b.parts.length - 1 : 0);
  return Math.min(50, Math.floor(room / b.parts.length));
};
function setReps(reps) {
  if (reps < 1 || reps > mostReps()) return false;
  change(() => { block().reps = reps; });
}
const repsRow = () => row("Repeats", { read: () => ({ value: block().reps }), step: (dir) => setReps(block().reps + dir),
  range: () => `1 to ${mostReps()}`, type: (text) => (/^\d+\s*x?$/i.test(text) ? setReps(parseInt(text, 10)) : false) });
function kindRow(u) {
  const pickKind = neonSelect({ label: "Type", value: block().parts[u].kind,
    options: KINDS.filter((k) => k !== "test" || block().parts[u].kind === "test").map((k) => ({ value: k, label: word(k), color: zoneColor(zoneOf(DEFAULTS[k].pct * FTP, FTP)) })),
    onChange: (v) => change(() => { // a type the power does not suit brings its own power, and its length when this one is too long for it
      const p = block().parts[u];
      p.kind = v;
      if (!kindFits(v, p, settings.zone_tops)) {
        Object.assign(p, { pct: DEFAULTS[v].pct, pct_end: DEFAULTS[v].pct_end ?? null });
        if (p.seconds > holdSeconds(p.pct)) p.seconds = DEFAULTS[v].seconds;
      }
    }) });
  pickKind.classList.add("nsel--field");
  const node = el("div", { class: "setting" }, el("span", { class: "setting__name", text: "Type" }), pickKind);
  node.show = () => pickKind.set(block().parts[u].kind);
  return node;
}
/** What the parts of a set are called: hard and easy, or by number when there are more. */
const partName = (b, u) => (b.parts.length === 2 ? ["Hard", "Easy"][u] : `Part ${u + 1}`);
$("unit").replaceWith(chipGroup([{ value: "w", label: "W" }, { value: "pct", label: "%" }], { value: unit, label: "Power in watts or in % of FTP",
  onChange: (v) => { unit = v; scaled = 0; store("wd.editorUnit", v); render(); } }));

let built = ""; // which rows are on the card: rebuilt only when another kind of block is picked, so a box keeps the cursor
let rows = [];
function renderCard() {
  const b = block();
  const p = part();
  const set = isSet(b);
  $("phase-title").textContent = `${set ? "Intervals" : "Block"} · ${sel.b + 1} of ${current.blocks.length}`;
  $("phase-title").style.setProperty("--c", zoneColor(zoneOf(watts(Math.max(p.pct, p.pct_end ?? 0)), FTP)));
  $("left").disabled = sel.b === 0;
  $("right").disabled = sel.b === current.blocks.length - 1;
  $("delete").disabled = current.blocks.length === 1;
  const key = `${unit}/${sel.b}/${current.blocks.length}/${set ? `${b.parts.map((x, u) => partName(b, u))}/${more ? sel.u : ""}` : "one"}`;
  if (key !== built) {
    built = key;
    if (!set) rows = [kindRow(0), timeRow(0, "Time"), powerRow(0, `Power · ${unitSign()}`), rampRow(0), cadenceRow(0, "Cadence · rpm")];
    else {
      rows = [repsRow(), ...b.parts.flatMap((_, u) => {
        const name = partName(b, u);
        return [timeRow(u, `${name} time`, true), powerRow(u, `${name} · ${unitSign()}`), cadenceRow(u, `${name} · rpm`)];
      })];
    }
    $("rows").replaceChildren(...rows);
    if (set) {
      const foot = el("div", { class: "rows__foot" },
        el("button", { class: "btn btn--sm", type: "button", text: more ? "Less" : "More", "aria-expanded": String(more), title: "Type, ramp and the last recovery",
          onclick: () => { more = !more; built = ""; renderCard(); } }),
        el("button", { class: "btn btn--sm", type: "button", text: "Split", title: "Turn the repeats into single blocks, to change just one of them",
          onclick: () => insert(split(block()), sel.b, 1) }));
      $("rows").append(foot);
      if (more) {
        const parts = chipGroup(b.parts.map((_, u) => ({ value: String(u), label: partName(b, u) })), { value: String(sel.u), label: "Part",
          onChange: (v) => { sel.u = Number(v); render(); } });
        const extra = [kindRow(sel.u), rampRow(sel.u)];
        rows.push(...extra);
        const last = el("button", { class: "chip", type: "button", text: "Easy part after the last repeat" });
        last.addEventListener("click", () => change(() => { block().open = !block().open; }));
        last.show = () => last.setAttribute("aria-pressed", String(!block().open));
        rows.push(last);
        $("rows").append(parts, ...extra, last);
      }
    }
  }
  for (const r of rows) r.show();
}

// ---------- description ----------
const same = (a, b) => a.kind === b.kind && a.seconds === b.seconds && a.pct === b.pct && (a.pct_end ?? null) === (b.pct_end ?? null);
const power = (p) => (p.pct_end == null ? amount(p.pct) : `${shown(p.pct)}–${amount(p.pct_end)}`);
const one = (p) => `${fmtDuration(p.seconds)} @ <b>${power(p)}</b>`;
const word = (k) => ({ vo2: "VO2", test: "FTP test" }[k] ?? label(k).charAt(0) + label(k).slice(1).toLowerCase());
const named = (p) => `${word(p.kind)} ${one(p)}`;
const rest = (p) => one(p).replace(" @", " recovery @");

/** A run of phases in words, folding repeats: "5 × 8:00 @ 297 W, 4:00 recovery @ 150 W". */
function sequence(list, top = false) {
  if (!list.length) return [];
  // the repeating block that covers most of the run from its start (shortest block on a tie)
  let best = { n: 1, reps: 1, covered: 1 };
  for (let n = 1; n < list.length; n++) {
    let reps = 1;
    while ((reps + 1) * n <= list.length && list.slice(reps * n, (reps + 1) * n).every((p, i) => same(p, list[i]))) reps += 1;
    let covered = reps * n;
    const tail = list.slice(covered, covered + n);
    if (n > 1 && tail.length === n - 1 && tail.every((p, i) => same(p, list[i])) && covered + tail.length === list.length) {
      reps += 1; // the last repeat without its recovery
      covered = list.length;
    }
    if (reps > 1 && covered > best.covered) best = { n, reps, covered };
  }
  if (best.reps === 1) {
    const [p, ...more] = list;
    return [top ? named(p) : isWork(p) ? one(p) : rest(p), ...sequence(more, top)];
  }
  const block = list.slice(0, best.n);
  const inner = block.length === 1 ? one(block[0])
    : block.length === 2 && isWork(block[0]) && !isWork(block[1]) ? `${one(block[0])}, ${rest(block[1])}`
    : `(${sequence(block).join(" + ")})`;
  return [`${best.reps} × ${inner}`, ...sequence(list.slice(best.covered), top)];
}

/** Plain words: "Warm-up 10:00 @ 120–190 W · 5 × 8:00 @ 297 W, 4:00 recovery @ 150 W · Cool-down …" */
function describe(phases) {
  const first = phases.findIndex(isWork);
  if (first < 0) return phases.map(named).join(" · ");
  let last = phases.length - 1 - [...phases].reverse().findIndex(isWork);
  // recoveries straight after the last interval belong to the set
  while (last + 1 < phases.length && phases[last + 1].kind === "recovery") last += 1;
  const main = phases.slice(first, last + 1);
  const parts = phases.slice(0, first).map(named);
  const work = main.filter(isWork);
  if (work.length > 6 && work.length === main.length && work.every((p) => p.seconds === work[0].seconds && p.pct_end == null)) {
    parts.push(`${work.length} steps of ${fmtDuration(work[0].seconds)} from <b>${shown(work[0].pct)}</b> to <b>${amount(work.at(-1).pct)}</b>`);
  } else parts.push(...sequence(main, true));
  parts.push(...phases.slice(last + 1).map(named));
  return parts.join(" · ");
}

// ---------- scale all intervals ----------
function scale(dir) {
  const by = dir * (unit === "w" ? STEP : 1);
  const shift = (pct) => (unit === "w" ? toPct(watts(pct) + by) : fourth(pct + by / 100));
  const work = current.blocks.flatMap((b) => b.parts.map((p, u) => ({ b, p, u }))).filter(({ p }) => isWork(p));
  const all = work.flatMap(({ p }) => [p.pct, p.pct_end ?? p.pct]).map(shift);
  if (!all.length || Math.min(...all) < 0.2 || Math.max(...all) > 2.5) return; // the same limits as a single block
  for (const { b, p, u } of work) {
    p.pct = shift(p.pct);
    if (p.pct_end != null) p.pct_end = shift(p.pct_end);
    const kind = kindAfter(b, u, settings.zone_tops);
    p.kind = REST.includes(kind) ? "endurance" : kind; // it stays an interval, so + brings it back
  }
  scaled += by;
  markDirty();
  render();
}
$("scale-up").addEventListener("click", () => scale(1));
$("scale-down").addEventListener("click", () => scale(-1));

function renderAdvice(warnings) {
  $("advice").replaceChildren(...warnings.slice(0, 1).flatMap((w) => [
    el("span", { text: `⚠ ${w.text}` }),
    w.fix === "warmup" ? el("button", { class: "btn btn--sm", type: "button", text: "Add a warm-up", onclick: () => insert([single(phaseOf("warmup"))], 0) })
      : w.block !== undefined && w.block !== sel.b ? el("button", { class: "btn btn--sm", type: "button", text: "Show it", onclick: () => { pick(w.block); render(); } }) : null,
  ]).filter(Boolean));
}

function render() {
  drawChart();
  renderCard();
  const phases = flatten(current.blocks);
  $("describe").innerHTML = describe(phases);
  $("scale-v").textContent = `${scaled > 0 ? "+" : scaled < 0 ? "−" : "±"}${Math.abs(scaled)} ${unitSign()}`;
  $("scale-up").disabled = $("scale-down").disabled = !phases.some(isWork);
  const work = phases.filter(isWork).length;
  const { level, load, seconds, warnings } = assess(current.blocks, FTP, { test: current.test });
  $("level").textContent = level?.label ?? "";
  if (level) $("level").style.setProperty("--c", zoneColor(level.zone));
  $("total").textContent = `Total ${fmtDuration(seconds)}`;
  $("load").textContent = `Load ${Math.round(load)}`;
  $("count").textContent = `${work} interval${work === 1 ? "" : "s"}`;
  renderAdvice(warnings);
}

const move = (by) => change(() => {
  const [b] = current.blocks.splice(sel.b, 1);
  sel.b += by;
  current.blocks.splice(sel.b, 0, b);
});
$("left").addEventListener("click", () => move(-1));
$("right").addEventListener("click", () => move(1));
// a set that ends on its hard part gets its last recovery back, so the copy does not follow without a rest
$("duplicate").addEventListener("click", () => insert([{ ...structuredClone(block()), open: false }, structuredClone(block())], sel.b, 1) && (pick(sel.b + 1), render()));
$("delete").addEventListener("click", () => change(() => {
  current.blocks.splice(sel.b, 1);
  pick(sel.b - 1);
}));

// ---------- the workout as text (core/workout_text.py) ----------
// Opens with the workout written out; Apply puts what was typed in its place (one step: Undo takes it back).
$("as-text").addEventListener("click", async () => {
  const r = await fetch("/api/workouts/to-text", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ phases: flatten(current.blocks) }) }).then((x) => x.json()).catch(() => ({ text: "" }));
  const area = el("textarea", { class: "text-box__area", rows: 8, spellcheck: "false", "aria-label": "The workout as text" });
  area.value = r.text ?? "";
  const msg = el("p", { class: "mono text-box__msg", role: "status" });
  const close = () => { box.remove(); removeEventListener("keydown", onKey, true); $("as-text").focus(); };
  const onKey = (e) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); } };
  const apply = async () => {
    const res = await fetch("/api/workouts/from-text", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: area.value }) });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) { msg.textContent = body.detail ?? "Can't read that"; msg.classList.add("is-error"); return; }
    current.blocks = toBlocks(body.phases);
    pick(0);
    scaled = 0;
    markDirty();
    render();
    close();
    setStatus(body.notes.length ? `From text · ${body.notes.join(" · ")}` : "From text · Undo puts it back", "ok");
  };
  const box = el("div", { class: "keys-overlay", role: "dialog", "aria-label": "The workout as text",
    onclick: (e) => { if (e.target === box) close(); } },
    el("div", { class: "card text-box" },
      el("div", { class: "keys-card__head" }, el("h2", { class: "neon-title", text: "As text" }),
        el("button", { class: "btn btn--sm", type: "button", text: "Cancel", onclick: close })),
      el("p", { class: "mono text-box__help", text: "Each part: its length, then any of a power, a type and a cadence. "
        + "10m warmup · 4m @105% · 30s @400W · 10m @50-75% · 8m sweet spot · 95rpm · 5x(4m @105%, 3m @55%) · commas or new lines between parts." }),
      area, msg,
      el("div", { class: "text-box__actions" },
        el("button", { class: "btn btn--primary", type: "button", text: "Apply", onclick: apply }))));
  document.body.append(box);
  addEventListener("keydown", onKey, true);
  area.focus();
});

// ---------- save / delete ----------
async function save() {
  const body = JSON.stringify({ name: current.name, category: current.category, phases: flatten(current.blocks),
    test: current.test, mode: current.mode });
  const { follows } = current;
  const key = draftKey();
  $("save").disabled = $("save-ride").disabled = true;
  try {
    const spec = current.id
      ? await api(`/api/workouts/${current.id}`, { method: "PUT", body })
      : await api("/api/workouts", { method: "POST", body });
    library = editable(await api("/api/workouts"));
    dropDraft(key);
    load({ ...spec, follows });
    return spec;
  } catch (e) {
    setStatus(e.message, "error");
    return null;
  } finally {
    $("save").disabled = $("save-ride").disabled = false;
  }
}
$("save").addEventListener("click", async () => {
  const spec = await save();
  if (!spec) return;
  setStatus("Saved", "ok");
  toast(`"${spec.name}" saved to your workouts`);
});
$("save-ride").addEventListener("click", async () => { // nothing changed: just ride it, without making a copy
  const spec = current.id && !dirty ? current : await save();
  if (spec) location.href = `/ready.html?workout=${encodeURIComponent(spec.id)}`;
});

// ---------- phones: the block's settings at the bottom ----------
const phone = matchMedia("(max-width: 600px)");
function sheet(on) {
  const was = document.body.classList.contains("is-sheet");
  document.body.classList.toggle("is-sheet", on);
  if (on && !was && phone.matches) $("chart").scrollIntoView({ block: "start", behavior: "smooth" });
}
$("sheet-done").addEventListener("click", () => sheet(false));
// the on-screen keyboard covers the bottom of the page: the settings move up above it, with the field in view
const seen = window.visualViewport;
seen?.addEventListener("resize", () => {
  const keys = Math.max(0, innerHeight - seen.height - seen.offsetTop);
  document.body.style.setProperty("--keys", `${keys > 100 ? Math.round(keys) : 0}px`);
  const field = document.activeElement;
  if (keys > 100 && phone.matches && field?.closest(".card")) requestAnimationFrame(() => field.scrollIntoView({ block: "center" }));
});

$("delete-workout").addEventListener("click", async () => {
  if (!confirm(`Delete "${current.name}"? This cannot be undone.`)) return;
  try {
    await api(`/api/workouts/${current.id}`, { method: "DELETE" });
    dropDraft(current.id);
    library = editable(await api("/api/workouts"));
    pick0();
    open(library.workouts[0]);
    setStatus("Workout deleted", "ok");
  } catch (e) { setStatus(e.message, "error"); }
});

// a link to a workout opens it; the tab alone goes back to the newest draft, else to the picked workout
const wanted = new URLSearchParams(location.search).get("id");
const byId = (id) => library.workouts.find((w) => w.id === id);
const newest = Object.entries(drafts()).sort((a, b) => b[1].at - a[1].at).map(([key]) => key).find((key) => key === "new" || byId(key));
if (byId(wanted)) open(byId(wanted));
else if (!wanted && newest === "new") open(null);
else open((!wanted && byId(newest)) || byId(library.selected) || library.workouts[0]);
