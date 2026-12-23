// Shared by the ride screens (workout, big numbers): the menu that steps aside while riding, the small moments
// between phases, the finished intervals, and a few words that never break in the middle.

import { PHASE_LABEL, effortColor, el, fmtClock, zoneColor } from "/components.js";

const ON_TARGET = 0.05; // ±5 %, as everywhere (config.py)
const REST = new Set(["warmup", "cooldown", "recovery"]); // not counted as intervals (core/workout.py REST_KINDS)
const NOTE_MS = 6000; // how long "Interval 3 done" stays
const calm = matchMedia("(prefers-reduced-motion: reduce)");

export const phaseLabel = (kind) => PHASE_LABEL[kind] ?? String(kind ?? "").toUpperCase();

/** A line made of parts that wrap between each other, never inside one ("650 M TO CLIMB" stays together). */
export function setParts(node, parts) {
  const text = parts.filter(Boolean);
  const key = text.join("|");
  if (node.dataset.parts === key) return;
  node.dataset.parts = key;
  node.classList.add("parts");
  node.replaceChildren(...text.map((t) => el("span", { text: t })));
}

/** A phase as it is being ridden: made harder or easier by the rider (W for one, % for the rest). */
export function ridden(phase, i, w) {
  const pct = w.intensities?.[i] ?? 100, add = w.adjustments?.[i] ?? 0;
  if (pct === 100 && !add) return phase;
  const at = (watts) => (watts == null ? null : Math.max(20, Math.round((watts * pct) / 100) + add));
  return { ...phase, watts: at(phase.watts), watts_end: at(phase.watts_end) };
}

// ---------- the menu while riding ----------

/**
 * The top strip leaves the layout while a ride runs, so the numbers and the chart get its height. A thin line in the
 * colour of the power zone stays; the strip slides back over the page with the pointer at the top edge, a tap
 * there, or the Tab key, and is always there while paused, when the workout is over and when no ride runs.
 * Returns { entry (for setupDock), update(state, dock) }.
 */
export function quietStrip(app, strip) {
  strip.id ||= "strip";
  const zone = el("div", { class: "dock-zone dock-zone--menu no-picture" },
    el("button", { class: "dock-handle", type: "button", "aria-label": "Show the menu" }));
  app.append(zone);
  let quiet = false;
  try { quiet = sessionStorage.getItem("wd.quiet") === "1"; } catch { /* the menu then hides with the first message */ }
  if (quiet) { // already hidden on the page before: no slide over this one's numbers as it opens
    strip.style.transition = "none";
    setTimeout(() => { strip.style.transition = ""; }, 400);
  }
  app.classList.toggle("is-quiet", quiet);
  return {
    entry: { dock: strip, zone, pinned: () => !quiet },
    update(s, dock) {
      const now = !!(s.ride?.active && !s.ride.paused && !s.workout?.done);
      if (now === quiet) return;
      quiet = now;
      try { sessionStorage.setItem("wd.quiet", now ? "1" : "0"); } catch { /* this page only */ }
      app.classList.toggle("is-quiet", now);
      if (now) dock.settle(); else dock.show();
    },
  };
}

// ---------- finished intervals ----------

/** The work phases already behind you: number, average power, share on target, and how the average sits. */
function doneIntervals(store, w) {
  const phases = store.workout?.phases ?? [];
  const upTo = w.done ? phases.length : w.index ?? 0;
  const seen = witnessed(store.state?.ride?.id);
  const out = [];
  let s0 = 0, n = 0;
  for (let i = 0; i < upTo; i++) {
    const phase = ridden(phases[i], i, w);
    const s1 = s0 + phase.seconds;
    if (!REST.has(phase.kind)) {
      n++;
      const end = phase.watts_end ?? phase.watts;
      let sum = 0, count = 0, hit = 0, wanted = 0, last = s0;
      for (const [t, power] of store.history) {
        if (t <= s0) continue;
        if (t > s1) break;
        if (power == null) continue;
        const target = phase.watts + ((end - phase.watts) * (t - s0)) / phase.seconds;
        last = t;
        sum += power; count++; wanted += target;
        hit += Math.abs(power - target) <= ON_TARGET * target;
      }
      const watts = count ? sum / count : null;
      const off = count ? watts / (wanted / count) - 1 : 0;
      // skipped by the clock, not by the number of points: a sped-up simulation has fewer of them
      out.push({ n, index: i, watts: watts == null ? null : Math.round(watts),
        on: count ? Math.round(seen[i] ?? (100 * hit) / count) : null,
        skipped: last - s0 < phase.seconds / 2, how: Math.abs(off) <= ON_TARGET ? "on" : off > 0 ? "over" : "under" });
    }
    s0 = s1;
  }
  return out;
}

// The on-target share the screen showed as an interval ended (it follows every ±5 W made on the way), per ride.
let kept = { ride: null, pct: {} };
function witnessed(ride) {
  if (ride && kept.ride !== ride) {
    kept = { ride, pct: {} };
    try { const k = JSON.parse(sessionStorage.getItem("wd.onTarget") ?? "null"); if (k?.ride === ride) kept = k; } catch { /* counted from the ride's points */ }
  }
  return kept.pct;
}
function witness(ride, w, pct) {
  if (!ride || w.index == null || pct == null) return;
  witnessed(ride)[w.index] = pct;
}
const keepWitnessed = () => { try { sessionStorage.setItem("wd.onTarget", JSON.stringify(kept)); } catch { /* this page only */ } };

const MARK = { on: "✓", over: "▲", under: "▼" };
const WORDS = { on: "on target", over: "over target", under: "under target" };

/** Nerd mode: the last finished intervals as small tags, each with its average and a mark. */
export function renderIntervals(box, store, w, most = 6) {
  const key = `${store.state?.ride?.id}|${w.done ? "done" : w.index}|${store.settings?.ftp}`;
  if (box.dataset.key === key) return;
  box.dataset.key = key;
  const all = doneIntervals(store, w);
  box.hidden = !all.length;
  box.replaceChildren(...all.slice(-most).map((d) => {
    const how = d.skipped ? "skipped" : `${d.watts} W, ${WORDS[d.how]}, ${d.on} % of the time within ±5 %`;
    return el("span", { class: `done-int${d.skipped ? " is-skipped" : ` is-${d.how}`}`, title: `Interval ${d.n}: ${how}`,
      style: d.skipped ? "" : `--z: ${effortColor(d.watts, store.settings?.ftp ?? store.workout?.ftp)}` },
      el("small", { text: String(d.n) }), el("b", { text: d.skipped ? "–" : String(d.watts) }),
      el("i", { "aria-hidden": "true", text: d.skipped ? "" : MARK[d.how] }));
  }));
}

// ---------- moments ----------

/**
 * Around a phase change: 3 · 2 · 1 over `host`, a short sweep in the new zone's colour as the phase starts, and
 * "Interval 3 done · 284 W · 96 % on target" for a few seconds. Fed with every message; nothing for what had
 * happened before the page opened, nothing while paused, on a climb or just riding.
 */
export function rideMoments(app, host) {
  const count = el("div", { class: "count-in no-picture", "aria-hidden": "true", hidden: "" });
  const note = el("div", { class: "ride-note no-picture", role: "status", hidden: "" });
  const sweep = el("div", { class: "phase-sweep no-picture", "aria-hidden": "true" });
  host.append(count, note);
  app.append(sweep);
  let at = { ride: null, index: null };
  let timer = null;

  return (store) => {
    const s = store.state, w = s?.workout;
    if (!w) return;
    const plain = !store.workout?.climb && !store.workout?.open;
    const running = s.ride?.active && !s.ride.paused && plain;
    const left = Math.ceil(w.seconds_left ?? 99);
    const show = running && !w.done && w.next && left >= 1 && left <= 3;
    count.hidden = !show;
    if (show && count.textContent !== String(left)) {
      count.textContent = left;
      count.classList.remove("is-new");
      void count.offsetWidth; // start the small pop again
      count.classList.add("is-new");
    }
    const ride = s.ride?.id ?? null;
    const index = w.done ? -1 : w.index;
    if (at.ride !== ride) { at = { ride, index }; note.hidden = true; }
    if (index !== at.index) {
      const before = at.index;
      at = { ride, index };
      if (!running) return;
      keepWitnessed();
      if (!w.done && !calm.matches) {
        sweep.style.setProperty("--z", zoneColor(w.target_zone));
        sweep.classList.remove("is-on");
        void sweep.offsetWidth;
        sweep.classList.add("is-on");
      }
      const d = doneIntervals(store, w).find((x) => x.index === before);
      if (d && !d.skipped) {
        note.textContent = `Interval ${d.n} done · ${d.watts} W · ${d.on} % on target`;
        note.hidden = false;
        clearTimeout(timer);
        timer = setTimeout(() => { note.hidden = true; }, NOTE_MS);
      }
    }
    if (running && !w.done) witness(ride, w, s.nerd?.on_target_interval_pct);
  };
}

/** How much of the phase is left, as a bar that empties (on a climb: how far up you are, as one that fills). */
export function phaseBar(bar, store, w) {
  const climb = store.workout?.climb ? store.state?.climb : null;
  const phase = w.index == null ? null : store.workout?.phases?.[w.index];
  bar.hidden = !!store.workout?.open || (!climb && (w.done || !phase));
  if (bar.hidden) return;
  const share = climb ? climb.distance / climb.length : (w.seconds_left ?? 0) / phase.seconds;
  bar.style.setProperty("--left", `${(100 * Math.max(0, Math.min(1, share))).toFixed(2)}%`);
  bar.style.setProperty("--z", climb ? "" : zoneColor(w.target_zone));
}

/** The pause card: why the ride stands still, and what gets it going (`ride.auto_paused` from the server). */
export function showPause({ title, why, resume, pause }, ride, climbing) {
  const paused = !!ride.paused, reason = ride.auto_paused;
  title.textContent = reason === "waiting" ? "Pedal to start" : reason === "stopped" ? "Paused · pedal to go on" : "Paused";
  why.textContent = reason === "waiting" ? "The workout clock starts with your first pedal strokes"
    : reason === "stopped" ? "You stopped pedalling · nothing is recorded · auto-pause can be switched off on the ready screen"
    : climbing ? "Clock stopped · trainer on a flat road · nothing is recorded"
    : "Workout clock stopped · trainer released · nothing is recorded";
  resume.firstChild.textContent = reason === "waiting" ? "Start now " : "Resume "; // the key's hint stays behind it
  pause.firstChild.textContent = paused ? "Resume " : "Pause ";
  return paused;
}

/** What comes next, in one sentence, for a screen reader and the tooltip. */
export const nextWords = (w) => (w.next
  ? `Next: ${phaseLabel(w.next.kind).toLowerCase()}, ${w.next.watts} W for ${fmtClock(w.next.seconds)}` : "Last phase");
