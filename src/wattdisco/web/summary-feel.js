// "How did it feel?" on the summary: the card, and the one-tap question straight after a ride.
import { el, rpeColor } from "/components.js";
import { $ } from "/summary-base.js";
import { recall, remember, sendJson } from "/util.js";

// How the ride felt: 1–10 and a note, saved as they change.
export const feel = { rated: false, set: () => {} };
const FEEL_WORDS = { 1: "very easy", 3: "easy", 5: "steady", 7: "hard", 9: "very hard", 10: "all out" };
const FEEL_ASK = "wd.feelPrompt"; // "off": no pop-up after a ride (per browser); the panel can switch it on again
export const askAfterRide = () => recall(FEEL_ASK) !== "off";
// Skip holds for the rest of the day: no pop-up after another ride today (per browser, local date)
const FEEL_SKIP = "wd.feelSkipped";
const today = () => new Date().toLocaleDateString("sv"); // YYYY-MM-DD in local time
export const skippedToday = () => recall(FEEL_SKIP) === today();
export function showFeelAsk() {
  $("feel-ask").hidden = false;
  $("feel-ask").textContent = askAfterRide() ? "Ask me after each ride: on" : "Ask me after each ride: off";
  $("feel-ask").setAttribute("aria-pressed", String(askAfterRide()));
}
$("feel-ask").onclick = () => { remember(FEEL_ASK, askAfterRide() ? "off" : "on"); showFeelAsk(); };
function closeFeelPop() { $("feel-pop").hidden = true; removeEventListener("keydown", feelKeys, true); }
function skipFeelPop() { remember(FEEL_SKIP, today()); closeFeelPop(); }
function feelKeys(e) { if (e.key === "Escape") { e.preventDefault(); skipFeelPop(); } }
/** The ten buttons, easy to all out. */
const scale = (pick) => Array.from({ length: 10 }, (_, i) => i + 1).map((n) => el("button", {
  class: "feel__n", type: "button", role: "radio", style: `--c:${rpeColor(n)}`, text: String(n),
  title: `${n}${FEEL_WORDS[n] ? ` · ${FEEL_WORDS[n]}` : ""}`, onclick: () => pick(n) }));
export function openFeelPop() {
  $("feel-pop-scale").replaceChildren(...scale((n) => { feel.set(n); closeFeelPop(); }));
  $("feel-pop").hidden = false;
  addEventListener("keydown", feelKeys, true);
  $("feel-pop-scale").firstChild.focus();
}
$("feel-pop-skip").onclick = skipFeelPop;
$("feel-pop-never").onclick = () => { remember(FEEL_ASK, "off"); closeFeelPop(); showFeelAsk(); };
export async function renderFeel(s) {
  const notes = await fetch(`/api/rides/${s.id}/notes`).then((r) => (r.ok ? r.json() : {})).catch(() => ({}));
  let rpe = notes.rpe ?? null;
  const save = async () => {
    const r = await sendJson("PUT", `/api/rides/${s.id}/notes`, { rpe, note: $("feel-note").value }).catch(() => null);
    $("feel-saved").textContent = r?.ok ? "· saved" : "· not saved";
  };
  const buttons = scale((n) => { rpe = rpe === n ? null : n; show(); save(); });
  const show = () => buttons.forEach((b, i) => b.setAttribute("aria-checked", String(rpe === i + 1)));
  $("feel-scale").replaceChildren(...buttons);
  show();
  feel.rated = rpe != null;
  feel.set = (n) => { rpe = n; show(); save(); };
  $("feel-note").value = notes.note ?? "";
  let timer = null;
  $("feel-note").oninput = () => { clearTimeout(timer); $("feel-saved").textContent = ""; timer = setTimeout(save, 600); };
}
