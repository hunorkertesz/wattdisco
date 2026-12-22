// Training plans: choose one (or answer three questions), look at its weeks, start it, ride it, see what it brought.
// Making or changing a plan of your own is in plan-build.js.
import { chipGroup, el, fmtClock, helpCard, loading, phaseStrip, renderStrip, setZoneTops, toast, zoneColor } from "/components.js";
import { openBuilder } from "/plan-build.js";

const $ = (id) => document.getElementById(id);
renderStrip($("strip"), { active: "plan" });

// a session's colour: the zone its workout trains
const ZONE = { endurance: 2, tempo: 3, sweetspot: 4, threshold: 5, vo2: 6, sprint: 6, strength: 4, test: 5 };
const minutes = (s) => `${Math.round(s / 60)} min`;
const hours = (s) => { const h = s / 3600; return h >= 10 ? `${Math.round(h)} h` : `${h.toFixed(1)} h`; };

async function call(method, url, body) {
  const r = await fetch(url, { method, headers: body ? { "Content-Type": "application/json" } : {}, body: body && JSON.stringify(body) });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail ?? "That did not work");
  return data;
}

// ---------- tailoring: days per week and session length ----------
// Before a plan starts, the choice previews every plan and is used when one starts (remembered per browser).
// On a running plan it changes the plan from the current week on.
const pref = (key, fallback) => { try { return localStorage.getItem(key) ?? fallback; } catch { return fallback; } };
const keep = (key, value) => { try { localStorage.setItem(key, value); } catch { /* private window */ } };
const DAYS = [{ value: "", label: "As planned" }, ...[2, 3, 4, 5, 6].map((d) => ({ value: String(d), label: String(d) }))];
const LENGTHS = [{ value: "", label: "As planned" }, ...[45, 60, 75, 90, 120].map((m) => ({ value: String(m), label: `${m} min` }))];
const opts = { days: pref("wd.plan.days", ""), minutes: pref("wd.plan.minutes", "") };
const query = () => {
  const q = new URLSearchParams();
  if (opts.days) q.set("days", opts.days);
  if (opts.minutes) q.set("minutes", opts.minutes);
  return q.toString() ? `?${q}` : "";
};
const body = (o) => ({ days: o.days ? Number(o.days) : null, minutes: o.minutes ? Number(o.minutes) : null });

function tailorControls(id, values, onChange) {
  const wrap = el("div", { class: "tailor", id },
    el("div", { class: "tailor__row" }, el("span", { class: "mono", text: "Days a week" }),
      chipGroup(DAYS, { value: values.days, label: "Days a week", onChange: (v) => onChange({ ...values, days: v }) })),
    el("div", { class: "tailor__row" }, el("span", { class: "mono", text: "Session length" }),
      chipGroup(LENGTHS, { value: values.minutes, label: "Session length", onChange: (v) => onChange({ ...values, minutes: v }) })));
  $(id).replaceWith(wrap);
}
async function previewWith(next) {
  Object.assign(opts, next);
  keep("wd.plan.days", opts.days);
  keep("wd.plan.minutes", opts.minutes);
  render(await call("GET", `/api/plans${query()}`));
}
async function changeRunning(next) {
  $("status").textContent = "";
  try { render(await call("PUT", "/api/plan/options", body(next))); } catch (e) { $("status").textContent = e.message; }
}

const params = new URLSearchParams(location.search);
const viewing = params.get("view"); // a plan id: show its breakdown
const building = params.get("new") ? {} : params.get("edit") ? { edit: params.get("edit") } : params.get("copy") ? { copy: params.get("copy") } : null;

// ---------- dates and small cards ----------
const day = (iso) => new Date(`${iso}T12:00`); // noon: the same day in every time zone
const shortDay = (iso) => day(iso).toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" });
const WEEKDAYS = [0, 1, 2, 3, 4, 5, 6].map((d) => new Date(2024, 0, 1 + d).toLocaleDateString(undefined, { weekday: "short" })); // 1 Jan 2024: a Monday
const sentence = (text) => `${text[0].toUpperCase()}${text.slice(1)}`;

/** A small card over the page, closed with Close or Escape. Returns its close function. */
function sheet(title, ...content) {
  document.querySelector(".plan-sheet")?.remove();
  const card = el("div", { class: "help-card plan-sheet", role: "dialog", "aria-modal": "false", "aria-label": title });
  const close = () => { card.remove(); removeEventListener("keydown", onKey, true); };
  const onKey = (e) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); } };
  card.append(el("div", { class: "help-card__head" }, el("span", { class: "mono", text: title }),
    el("button", { class: "btn btn--sm", type: "button", text: "Close", onclick: close })), ...content.filter(Boolean));
  document.body.append(card);
  addEventListener("keydown", onKey, true);
  card.querySelector(".help-card__head button").focus();
  return close;
}

/** Monday to Sunday as chips, any number of them. `onChange` gets the picked days, sorted, or null for none. */
function dayPicker(value, onChange) {
  const picked = new Set(value ?? []);
  const chips = WEEKDAYS.map((name, d) => el("button", { class: "chip", type: "button", "aria-pressed": String(picked.has(d)), text: name,
    onclick: (e) => {
      if (!picked.delete(d)) picked.add(d);
      e.currentTarget.setAttribute("aria-pressed", String(picked.has(d)));
      onChange(picked.size ? [...picked].sort() : null);
    } }));
  return el("div", { class: "chip-group", role: "group", "aria-label": "Training days" }, chips);
}
const daysNote = (days) => !days ? "No dates: ride the next session whenever you can."
  : days.length < 2 ? "Pick at least two days."
    : `${days.length} rides a week, each with its day. Miss one and the rest move along.`;

const row = (label, ...what) => el("div", { class: "sheet__row" }, el("span", { class: "mono", text: label }), ...what);

/** Start a plan: training days and an event date, both optional. */
function startSheet(p, active) {
  let weekdays = null;
  const note = el("p", { class: "sheet__note", text: daysNote(null) });
  const error = el("p", { class: "sheet__error", role: "status" });
  const date = el("input", { class: "input sheet__date is-empty", type: "date", "aria-label": "Event date",
    oninput: () => date.classList.toggle("is-empty", !date.value) });
  const go = el("button", { class: "btn btn--primary", type: "button", text: "Start plan", onclick: async () => {
    go.disabled = true;
    error.textContent = "";
    try {
      await call("POST", "/api/plan", { plan: p.id, ...body(opts), weekdays, event: date.value || null });
      location.href = "/plan.html";
    } catch (e) { go.disabled = false; error.textContent = sentence(e.message); }
  } });
  sheet(`Start ${p.name}`,
    active ? el("p", { class: "sheet__note", text: `This ends ${active.name}. Your rides stay in History.` }) : null,
    row("Training days (optional)", dayPicker(null, (v) => {
      weekdays = v;
      note.textContent = daysNote(v);
      go.disabled = v?.length === 1;
    }), note),
    row("Event date (optional)", date, el("p", { class: "sheet__note", text: p.event
      ? "The plan ends just before it. With less time it gets shorter, with more it starts later."
      : "The plan ends just before it, and the event takes the place of the last test." })),
    error, go);
}

/** Three questions that lead to one plan. */
function chooseSheet(data) {
  const answer = { goal: null, days: opts.days || null, experience: null };
  const result = el("div", { class: "sheet__result", role: "status" }, el("p", { class: "sheet__note", text: "Three answers, one plan." }));
  const ask = async () => {
    if (!answer.goal || !answer.days || !answer.experience) return;
    let r;
    try { r = await call("GET", `/api/plans/choose?${new URLSearchParams(answer)}`); }
    catch (e) { result.replaceChildren(el("p", { class: "sheet__error", text: sentence(e.message) })); return; }
    const p = data.plans.find((x) => x.id === r.plan);
    result.replaceChildren(
      el("h2", { class: "next__name" }, r.name, " ", levelTag(p)),
      el("p", { class: "sheet__note", text: r.why }),
      el("div", { class: "btn-row" },
        el("button", { class: "btn btn--primary", type: "button", text: "Look at the plan", onclick: () => {
          keep("wd.plan.days", answer.days);
          location.href = `/plan.html?view=${r.plan}`;
        } })));
  };
  const question = (label, key, options) => row(label, chipGroup(options, { value: answer[key], label, onChange: (v) => { answer[key] = v; ask(); } }));
  sheet("Help me choose",
    question("What do you want?", "goal", data.goals.map((g) => ({ value: g.id, label: g.name }))),
    question("How many days a week?", "days", ["2", "3", "4", "5", "6"].map((d) => ({ value: d, label: d }))),
    question("How much have you trained?", "experience", data.experience.map((g) => ({ value: g.id, label: g.name }))),
    result);
}

// what a workout is for, how it feels and how to ride it
let notes = {};
const NOTE_LABELS = { trains: "What it trains", feel: "How it should feel", how: "How to ride it", easier: "Too hard today?" };
const noteOf = (s) => notes[s.base] ?? null;
const showNote = (s) => helpCard("plan-note", { title: s.name, items: Object.entries(NOTE_LABELS).map(([k, label]) => [label, noteOf(s)[k]]) }).open();

function render(data) {
  notes = data.notes;
  if (building) {
    $("plan-wait").hidden = true;
    $("build").hidden = false;
    openBuilder($("build"), data, building).catch((e) => { toast(sentence(e.message), { warn: true }); location.href = "/plan.html"; });
    return;
  }
  const detail = viewing && (data.plans.find((p) => p.id === viewing) ?? (data.active?.id === viewing ? data.active : null));
  const a = data.active;
  const activeOpts = a ? { days: a.days ? String(a.days) : "", minutes: a.minutes ? String(a.minutes) : "" } : null;
  tailorControls("tailor-choose", opts, previewWith);
  tailorControls("tailor-running", activeOpts ?? opts, changeRunning);
  if (detail && a?.id === detail.id) tailorControls("tailor-detail", activeOpts, changeRunning);
  else tailorControls("tailor-detail", opts, previewWith);
  $("plan-wait").hidden = true;
  $("detail").hidden = !detail;
  $("choose").hidden = !!detail || !!data.active;
  $("running").hidden = !!detail || !data.active;
  if (detail) renderDetail(data.active?.id === detail.id ? data.active : detail, data.active);
  else if (data.active) renderActive(data.active);
  else renderChoices(data.plans, data.groups);
  $("help-choose").onclick = () => chooseSheet(data);
}

// ---------- breakdown ----------
function renderDetail(p, active) {
  const running = active?.id === p.id;
  document.title = `Watt Disco – ${p.name}`;
  const perWeek = p.seconds / p.weeks.length;
  $("d-kicker").textContent = `${running ? "Your plan" : "Training plan"} · ${p.weeks.length} weeks · ${p.per_week} rides a week · ${hours(perWeek)} a week`;
  $("d-title").replaceChildren(p.name, " ", levelTag(p));
  $("d-about").textContent = [p.for, p.about].filter(Boolean).map((x) => x.replace(/\.$/, "")).join(". ") + (p.for || p.about ? "." : "");
  $("d-back").href = "/plan.html";
  $("d-start").hidden = running;
  $("d-start").onclick = () => startSheet(p, active);
  const own = p.group === "own" && !p.custom;
  $("d-copy").hidden = !!p.custom;
  $("d-copy").textContent = own ? "Change" : "Copy and change";
  $("d-copy").href = `/plan.html?${own ? "edit" : "copy"}=${encodeURIComponent(p.id)}`;
  $("d-delete").hidden = !own;
  $("d-delete").onclick = async () => {
    if (!confirm(`Delete ${p.name}? This can't be undone. Your rides and workouts stay.`)) return;
    try { await call("DELETE", `/api/plans/own/${encodeURIComponent(p.id)}`); location.href = "/plan.html"; }
    catch (e) { toast(sentence(e.message), { warn: true }); }
  };
  const status = { done: "✓", elsewhere: "✓", skipped: "–", next: "›" };
  const links = (list) => list.flatMap((x, i) => [i ? "; " : "", el("a", { href: `/plan.html?view=${x.id}`, text: x.name }), ` ${x.why}`]);
  const guide = p.suits ? el("li", { class: "guide" }, el("dl", {}, ...[
    ["For you if", p.suits], ["Before you start", p.needs], ["What to expect", p.expect],
    ["Or rather", links(p.instead)], ["Afterwards", links(p.follow)],
  ].map(([term, text]) => el("div", {}, el("dt", { class: "mono", text: term }), el("dd", {}, text))))) : null;
  $("d-weeks").replaceChildren(...[guide].filter(Boolean), ...p.weeks.map((w) => el("li", { class: "bweek" },
    el("div", { class: "bweek__head" },
      el("b", { text: `Week ${w.n}` }),
      el("span", { text: w.focus }),
      w.light ? el("span", { class: "tag tag--light", text: "Lighter" }) : null,
      w.adjusted ? el("span", { class: "tag tag--test", text: `Made ${w.adjusted}` }) : null,
      el("span", { class: "bweek__sum mono", text: `${w.sessions.length} ride${w.sessions.length === 1 ? "" : "s"} · ${hours(w.seconds)} · load ${w.load}` })),
    w.about ? el("p", { class: "bweek__about", text: w.about }) : null,
    el("ol", { class: "bweek__sessions" }, w.sessions.map((s, i) => el("li", { class: `bsess${s.status ? ` bsess--${s.status}` : ""}` },
      el("span", { class: "bsess__n mono", text: status[s.status] ?? String(i + 1) }),
      el("span", { class: "bsess__name" },
        el("b", { text: s.name }),
        s.test ? el("span", { class: "tag tag--test", text: "FTP test" })
          : el("span", { class: `tag${s.key ? " tag--key" : ""}`, text: s.key ? "Key" : "Easy" }),
        noteOf(s) ? el("button", { class: "info-btn", type: "button", text: "i", title: "What it is for and how to ride it",
          "aria-label": `About ${s.name}`, onclick: () => showNote(s) }) : null),
      phaseStrip(s.phases),
      el("span", { class: "bsess__text mono", text: `${s.date ? `${shortDay(s.date)} · ` : ""}${s.text}` }),
      el("span", { class: "bsess__num", text: minutes(s.seconds) }),
      el("span", { class: "bsess__num muted", text: s.test ? "--" : `load ${s.load}` }),
      s.missing ? el("span") : el("a", { class: "bsess__open", href: `/ready.html?workout=${encodeURIComponent(s.workout_id)}&from=plan&plan=${encodeURIComponent(p.id)}`, text: "Open ›",
        title: "Look at it on the ready screen" })))))));
}

// difficulty as written: a tag in the level's colour (easy green … very hard red)
const levelTag = (p) => el("span", { class: "level", style: `--lvl: var(--zone-${p.level_zone})`,
  title: `${p.level_name} as written: ${p.level_why}. More days or longer sessions make it harder.`, text: p.level_name });

// ---------- choosing ----------
// Four groups of plans, one shown at a time; the group last looked at is remembered per browser.
let group = null;
try { group = localStorage.getItem("wd.planGroup"); } catch {}

function renderChoices(plans, groups) {
  document.title = "Watt Disco – Training plans";
  if (!groups.some((g) => g.id === group)) group = groups[0].id;
  const pick = (id) => {
    group = id;
    try { localStorage.setItem("wd.planGroup", id); } catch {}
    renderChoices(plans, groups);
  };
  $("groups").replaceChildren(chipGroup(groups.map((g) => ({ value: g.id, label: g.name })),
    { value: group, label: "Kind of plan", size: "lg", onChange: pick }));
  $("group-about").textContent = groups.find((g) => g.id === group).about;
  const top = Math.max(...plans.flatMap((p) => p.weeks.map((w) => w.load))); // one scale for every group
  const shown = plans.filter((p) => p.group === group);
  $("choices").style.setProperty("--n", String(shown.length));
  $("choices").classList.toggle("choices--own", group === "own");
  const make = el("article", { class: "card choice choice--make", style: "--lvl: var(--cyan)" },
    el("h2", { text: "Make your own" }),
    el("p", { class: "choice__for", text: "Put weeks together from the library and your own workouts." }),
    el("p", { class: "choice__about", text: "Or open any plan, choose Copy and change, and swap what you like." }),
    el("div", { class: "choice__buttons" }, el("a", { class: "btn btn--primary", href: "/plan.html?new=1", text: "New plan" })));
  $("choices").replaceChildren(...shown.map((p) => {
    const perWeek = p.seconds / p.weeks.length;
    return el("article", { class: "card choice", "aria-label": `${p.name}, ${p.level_name}`, style: `--lvl: var(--zone-${p.level_zone})` },
      el("div", { class: "choice__top" }, el("h2", { text: p.name }), levelTag(p)),
      el("p", { class: "choice__for", text: p.for }),
      el("div", { class: "facts facts--line" },
        el("span", {}, el("b", { text: String(p.weeks.length) }), " weeks"),
        el("span", {}, el("b", { text: String(p.per_week) }), " rides / week"),
        el("span", {}, el("b", { text: hours(perWeek) }), " / week")),
      el("div", { class: "choice__chart" },
        el("div", { class: "loadbars", role: "img", "aria-label": "Training load per week" },
          p.weeks.map((w) => el("span", { class: w.light ? "is-light" : "", title: `Week ${w.n} · ${w.focus} · load ${w.load}`,
            style: `height: ${Math.max(6, (w.load / top) * 100)}%` }))),
        el("div", { class: "loadbars__axis mono", "aria-hidden": "true" }, p.weeks.map((w) => el("span", { text: String(w.n) })))),
      el("p", { class: "choice__about", text: p.about }),
      el("div", { class: "choice__buttons" },
        el("button", { class: "btn btn--primary", type: "button", text: "Start plan",
          onclick: () => startSheet(p, null) }),
        el("a", { class: "btn", href: `/plan.html?view=${p.id}`, text: "View plan" })));
  }), ...(group === "own" ? [make] : []));
}

// ---------- running ----------
function sessionChip(s) {
  const mark = { done: "✓", elsewhere: "✓", skipped: "–", next: "›", todo: "" }[s.status];
  const label = { done: "ridden", elsewhere: "done outdoors", skipped: "skipped", next: "next", todo: "to do" }[s.status];
  const attrs = {
    class: `sess sess--${s.status}`,
    style: `--zone: ${zoneColor(ZONE[s.category] ?? 2)}`,
    title: `${s.name} · ${minutes(s.seconds)} · ${label}${s.date ? ` · ${shortDay(s.date)}` : ""}`,
  };
  const inner = [
    el("span", { class: "sess__dot", "aria-hidden": "true" }),
    el("span", { class: "sess__text" },
      el("span", { class: "sess__name", text: s.name.replaceAll(" × ", "\u00a0×\u00a0") }),
      el("span", { class: "sess__min", text: s.date ? shortDay(s.date) : minutes(s.seconds) })),
    mark ? el("span", { class: "sess__mark", "aria-hidden": "true", text: mark }) : null,
  ];
  return s.status === "done" && s.ride
    ? el("a", { ...attrs, href: `/summary.html?ride=${encodeURIComponent(s.ride)}` }, inner)
    : el("span", attrs, inner);
}

async function renderActive(p) {
  document.title = `Watt Disco – ${p.name}`;
  const started = new Date(p.started).toLocaleDateString(undefined, { day: "numeric", month: "short" });
  $("kicker").textContent = `Training plan · started ${started}` + (p.ftp !== p.ftp_start ? ` · FTP ${p.ftp_start} → ${p.ftp} W` : "")
    + (p.event_date ? (p.event_days > 0 ? ` · ${p.event_days} day${p.event_days === 1 ? "" : "s"} to your event` : p.event_days === 0 ? " · your event is today" : "") : "");
  $("title").replaceChildren(p.name, " ", levelTag(p));
  $("progress-text").textContent = `${p.done} of ${p.total} sessions`;
  $("progress-bar").style.width = `${(100 * p.done) / p.total}%`;
  $("undo").disabled = !p.can_undo;
  $("breakdown").href = `/plan.html?view=${p.id}`;

  const nowWeek = p.next ? p.next.week : null;
  $("weeks").replaceChildren(...p.weeks.map((w) => el("li", { class: `week${w.n === nowWeek ? " is-now" : ""}` },
    el("div", { class: "week__name" },
      el("b", { text: `Week ${w.n}${w.round ? " · again" : ""}${w.adjusted ? ` · ${w.adjusted}` : ""}` }),
      el("span", { text: w.focus, title: w.about })),
    el("div", { class: "week__sessions" }, w.sessions.map(sessionChip)),
    el("span", { class: "week__total", text: hours(w.seconds) }))));
  const list = $("weeks"); // on a phone the page scrolls, not the list: it opens at the top, at the next session
  if (list.scrollHeight > list.clientHeight + 1) document.querySelector(".week.is-now")?.scrollIntoView({ block: "nearest" });

  const n = p.next;
  for (const id of ["next-name", "next-tags", "next-text", "ride-it", "elsewhere", "skip", "next-when", "next-why"]) $(id).hidden = !n;
  document.querySelector(".next .facts").hidden = !n;
  $("finished").hidden = !p.finished;
  if (p.finished) renderReport(p);
  if (n) {
    $("next-where").textContent = `Next · week ${n.week}/${n.weeks} · session ${n.session}/${n.sessions}`;
    $("next-name").textContent = n.name;
    $("next-tags").replaceChildren(
      el("span", { class: "tag", text: n.focus }),
      n.test ? el("span", { class: "tag tag--test", text: "FTP test" })
        : el("span", { class: `tag${n.key ? " tag--key" : ""}`, text: n.key ? "Key session" : "Easy day" }));
    $("next-time").textContent = fmtClock(n.seconds);
    $("next-load").textContent = n.test ? "--" : String(n.load); // a test's load depends on how far you get
    $("ride-it").href = `/ready.html?workout=${encodeURIComponent(n.workout_id)}&from=plan`;
    $("next-text").textContent = n.text;
    const why = noteOf(n);
    $("next-why").replaceChildren(...(why ? Object.entries(NOTE_LABELS).flatMap(([k, label]) => [el("dt", { class: "mono", text: label }), el("dd", { text: why[k] })]) : []));
    $("next-when").replaceChildren(
      el("span", { text: n.date ? sentence(shortDay(n.date)) : p.start_on && day(p.start_on) > new Date() ? `Starts ${shortDay(p.start_on)}` : "Whenever you can" }),
      el("button", { class: "btn btn--sm", type: "button", text: "Training days", onclick: () => datesSheet(p) }));
  }
  renderHint(p);
}

function datesSheet(p) {
  let weekdays = p.weekdays;
  const note = el("p", { class: "sheet__note", text: daysNote(weekdays) });
  const error = el("p", { class: "sheet__error", role: "status" });
  const save = el("button", { class: "btn btn--primary", type: "button", text: "Save", onclick: async () => {
    try { const data = await call("PUT", "/api/plan/dates", { weekdays }); close(); render(data); }
    catch (e) { error.textContent = sentence(e.message); }
  } });
  const close = sheet("Training days",
    dayPicker(weekdays, (v) => { weekdays = v; note.textContent = daysNote(v); save.disabled = v?.length === 1; }), note, error, save);
}

// One suggestion at a time: repeat a week, make the next one easier or harder. It only ever suggests.
function renderHint(p) {
  const s = p.suggest;
  const answer = (text, how, primary) => el("button", { class: `btn btn--sm${primary ? " btn--primary" : ""}`, type: "button", text,
    onclick: (e) => act("POST", how === "repeat" ? "/api/plan/repeat" : "/api/plan/adjust", e.currentTarget, how === "repeat" ? undefined : { how }) });
  const now = p.next && p.weeks[p.next.week - 1];
  let text = null, buttons = [];
  if (s?.kind === "repeat") {
    text = `Repeat week ${s.week}? ${sentence(s.reason)}. A week again is better than pushing into one you are not ready for.`;
    buttons = [answer(`Repeat week ${s.week}`, "repeat", true), ...(p.finished ? [] : [answer("Go on", "keep")])];
  } else if (s) {
    text = s.kind === "easier" ? `An easier week ${s.for_week}? ${sentence(s.reason)}. Each hard session becomes one step easier.`
      : `A harder week ${s.for_week}? ${sentence(s.reason)}. Each hard session becomes one step harder.`;
    buttons = [answer(`Make it ${s.kind}`, s.kind, true), answer("Keep as it is", "keep")];
  } else if (p.event_late > 0) {
    text = `${p.event_late} session${p.event_late === 1 ? "" : "s"} no longer fit before your event. Add a training day, or skip an easy ride. Leave the easy last week as it is.`;
  } else if (now?.adjusted) {
    text = `This week was made ${now.adjusted}.`;
  }
  if (!s && now?.adjusted) {
    buttons = [answer("Back as written", "back")];
  }
  $("hint").hidden = !text;
  $("hint").replaceChildren(...(text ? [el("span", { text }), ...(buttons.length ? [el("div", { class: "btn-row" }, buttons)] : [])] : []));
}

// ---------- the plan is finished: what it brought ----------
const EFFORT = { 5: "Best 5 s", 60: "Best 1 min", 300: "Best 5 min", 1200: "Best 20 min" };
async function renderReport(p) {
  $("next-where").textContent = "Plan complete";
  const r = await call("GET", "/api/plan/report").catch(() => null);
  const change = (from, to, best) => {
    if (from == null || to == null) return el("span", { class: "muted", text: "--" });
    const d = to - from;
    return el("b", { class: d > 0 ? "is-up" : "", text: d === 0 ? "same" : d > 0 ? `+${d} W` : best ? "no new best" : `−${-d} W` });
  };
  const line = (name, from, to, best = false) => el("div", { class: "report__line" }, el("span", { text: name }),
    el("span", { class: "mono", text: `${from ?? "--"} → ${to ?? "--"} W` }), change(from, to, best));
  const next = el("button", { class: "btn btn--primary", type: "button", text: "Choose the next plan", onclick: async () => render(await call("DELETE", "/api/plan")) });
  if (!r) { $("finished").replaceChildren(next); return; }
  $("finished").replaceChildren(
    el("div", { class: "facts" },
      el("div", {}, el("span", { class: "mono", text: "Sessions" }), el("b", { text: `${p.done} of ${p.total}` })),
      el("div", {}, el("span", { class: "mono", text: "Time" }), el("b", { text: hours(r.seconds) })),
      el("div", {}, el("span", { class: "mono", text: "Load" }), el("b", { text: String(r.load) })),
      r.feel ? el("div", {}, el("span", { class: "mono", text: "Felt" }), el("b", { text: `${r.feel} / 10` })) : null),
    el("div", { class: "report__lines" }, line("FTP", r.ftp_before, r.ftp_after), ...r.efforts.map((e) => line(EFFORT[e.seconds], e.before, e.during, true))),
    el("p", { class: "report__note", text: "Best efforts: the 90 days before the plan, then during it. A plan without all-out efforts of a length shows no gain there." }),
    r.follow.length ? el("div", { class: "report__next" }, el("span", { class: "mono", text: "Where to go from here" }),
      ...r.follow.map((f) => el("a", { href: `/plan.html?view=${f.id}` }, el("b", { text: f.name }), ` ${f.why}`))) : null,
    next);
}

async function act(method, url, button, send) {
  if (button) button.disabled = true;
  $("status").textContent = "";
  let data;
  try { data = await call(method, url, send); } catch (e) { $("status").textContent = e.message; }
  if (button) button.disabled = false;
  if (data) render(data);
}
$("skip").onclick = (e) => act("POST", "/api/plan/skip", e.currentTarget);
$("elsewhere").onclick = (e) => act("POST", "/api/plan/done", e.currentTarget);
$("undo").onclick = (e) => act("POST", "/api/plan/undo", e.currentTarget);
$("end").onclick = (e) => {
  if (confirm("End this plan? Your rides stay in History.")) act("DELETE", "/api/plan", e.currentTarget);
};

try { setZoneTops((await call("GET", "/api/settings")).zone_tops); } catch { /* default zones */ }
render(await loading(call("GET", `/api/plans${building ? "" : query()}`))); // a copy starts from the plan as written
