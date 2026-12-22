// A plan of the rider's own: weeks of workouts from the library and their own, new or copied from another plan.
import { el, neonSelect, toast, workoutOptions } from "/components.js";

const minutes = (s) => `${Math.round(s / 60)} min`;
const blank = () => ({ focus: "", about: "", light: false, sessions: [] });

/** Fill `root` with the builder. what: {} for a new plan, {copy: id} or {edit: id}. */
export async function openBuilder(root, data, what) {
  const from = data.plans.find((p) => p.id === (what.copy ?? what.edit));
  if ((what.copy || what.edit) && !from) throw new Error("There is no such plan");
  const { workouts, categories } = await fetch("/api/workouts").then((r) => r.json());
  const byId = new Map(workouts.map((w) => [w.id, w]));
  const options = workoutOptions(workouts, categories).map((o) => ({ ...o, label: byId.get(o.value).name })); // the minutes stand under each session
  const plan = {
    name: from ? (what.copy ? `${from.name} (my version)`.slice(0, 60) : from.name) : "",
    about: what.edit ? from.about : "",
    weeks: from ? from.weeks.map((w) => ({ focus: w.focus, about: w.about, light: w.light, sessions: w.sessions.map((s) => s.workout_id) })) : [blank()],
  };
  let changed = false;
  const change = (fn) => { fn(); changed = true; draw(); };
  addEventListener("beforeunload", (e) => { if (changed) e.preventDefault(); });
  document.title = "Watt Disco – Your plan";

  const name = el("input", { class: "input build__text", type: "text", maxlength: "60", placeholder: "Name your plan", value: plan.name, "aria-label": "Name of the plan",
    oninput: (e) => { plan.name = e.target.value; changed = true; } });
  const about = el("input", { class: "input build__text", type: "text", maxlength: "300", placeholder: "What it is for (optional)", value: plan.about, "aria-label": "What the plan is for",
    oninput: (e) => { plan.about = e.target.value; changed = true; } });
  const status = el("span", { class: "build__status", role: "status" });
  const save = el("button", { class: "btn btn--sm btn--primary", type: "button", text: "Save plan", onclick: async () => {
    status.textContent = "";
    save.disabled = true;
    const r = await fetch(what.edit ? `/api/plans/own/${encodeURIComponent(what.edit)}` : "/api/plans/own",
      { method: what.edit ? "PUT" : "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(plan) }).catch(() => null);
    const answer = await r?.json().catch(() => null);
    save.disabled = false;
    if (!r?.ok) { const m = answer?.detail; status.textContent = typeof m === "string" ? `${m[0].toUpperCase()}${m.slice(1)}` : "That did not work"; return; }
    changed = false;
    try { localStorage.setItem("wd.planGroup", "own"); } catch { /* private window */ }
    location.href = `/plan.html?view=${encodeURIComponent(answer.saved)}`;
  } });
  const list = el("ol", { class: "breakdown__list build__weeks" });
  root.replaceChildren(
    el("div", { class: "plan__head" },
      el("div", { class: "plan__title" },
        el("a", { class: "back-link mono", href: from ? `/plan.html?view=${encodeURIComponent(from.id)}` : "/plan.html", text: from ? `‹ ${from.name}` : "‹ Training plans" }),
        el("h1", { class: "neon-title", text: what.edit ? "Change your plan" : "Your own plan" })),
      el("div", { class: "build__names" }, name, about),
      el("div", { class: "plan__actions" }, status, save)),
    el("section", { class: "card breakdown", "aria-label": "Weeks" }, list));

  const icon = (text, label, onclick, disabled = false) => el("button", { class: "btn btn--icon build__icon", type: "button", text, title: label, "aria-label": label, disabled, onclick });

  function sessionTile(week, i) {
    const id = week.sessions[i];
    const w = byId.get(id);
    const swap = (to) => change(() => { [week.sessions[i], week.sessions[to]] = [week.sessions[to], week.sessions[i]]; });
    return el("li", { class: "build__session", title: w?.name },
      neonSelect({ label: `Session ${i + 1}`, compact: true, value: id, options: w ? options : [{ value: id, label: "Deleted workout" }, ...options],
        onChange: (v) => change(() => { week.sessions[i] = v; }) }),
      el("span", { class: "build__meta", text: w ? `${minutes(w.seconds)} · load ${Math.round(w.load ?? 0)}` : "Pick another" }),
      el("span", { class: "build__tools" },
        icon("‹", "Earlier in the week", () => swap(i - 1), i === 0),
        icon("›", "Later in the week", () => swap(i + 1), i === week.sessions.length - 1),
        icon("×", "Take out", () => change(() => week.sessions.splice(i, 1)))));
  }

  function weekCard(week, n) {
    const known = week.sessions.map((id) => byId.get(id)).filter(Boolean);
    const load = known.filter((w) => !w.test).reduce((a, w) => a + (w.load ?? 0), 0);
    const move = (to) => change(() => { [plan.weeks[n], plan.weeks[to]] = [plan.weeks[to], plan.weeks[n]]; });
    return el("li", { class: "bweek" },
      el("div", { class: "bweek__head build__head" },
        el("b", { text: `Week ${n + 1}` }),
        el("input", { class: "input build__text build__focus", type: "text", maxlength: "60", placeholder: "Focus of the week", value: week.focus, "aria-label": `Focus of week ${n + 1}`,
          oninput: (e) => { week.focus = e.target.value; changed = true; } }),
        el("button", { class: "chip", type: "button", "aria-pressed": String(week.light), text: "Lighter week", title: "A week to recover: never suggested for repeating, and kept short",
          onclick: () => change(() => { week.light = !week.light; }) }),
        el("span", { class: "bweek__sum mono", text: `${week.sessions.length} ride${week.sessions.length === 1 ? "" : "s"} · ${(known.reduce((a, w) => a + w.seconds, 0) / 3600).toFixed(1)} h · load ${Math.round(load)}` }),
        el("span", { class: "build__tools" },
          icon("↑", "Week earlier", () => move(n - 1), n === 0),
          icon("↓", "Week later", () => move(n + 1), n === plan.weeks.length - 1),
          icon("⧉", "Copy this week", () => change(() => plan.weeks.splice(n + 1, 0, structuredClone(week))), plan.weeks.length >= 24),
          icon("×", "Take out this week", () => {
            const gone = plan.weeks[n];
            change(() => plan.weeks.splice(n, 1));
            toast(`Week ${n + 1} taken out`, { action: { label: "Undo", onClick: () => change(() => plan.weeks.splice(n, 0, gone)) } });
          }, plan.weeks.length === 1))),
      el("ol", { class: "build__sessions" }, week.sessions.map((_, i) => sessionTile(week, i)),
        week.sessions.length < 7 ? el("li", { class: "build__session build__session--add" },
          neonSelect({ label: `Add a session to week ${n + 1}`, compact: true, placeholder: "+ Add a session", options,
            onChange: (v) => change(() => week.sessions.push(v)) })) : null));
  }

  function draw() {
    const top = list.scrollTop;
    list.replaceChildren(...plan.weeks.map(weekCard), el("li", {}, el("button", { class: "btn btn--sm", type: "button", text: "+ Add a week",
      disabled: plan.weeks.length >= 24, onclick: () => change(() => plan.weeks.push(blank())) })));
    list.scrollTop = top;
  }
  draw();
  if (!from) name.focus();
}
