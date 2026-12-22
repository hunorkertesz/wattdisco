// "How did it feel?" on the summary: the card, and the one-tap question straight after a ride.
import { el, rpeColor } from "/components.js";
import { $ } from "/summary-base.js";

// How the ride felt: 1–10 and a note, saved as they change.
export const feel = { rated: false, set: () => {} };
const FEEL_ASK = "wd.feelPrompt"; // "off": no pop-up after a ride (per browser); the panel can switch it on again
export const askAfterRide = () => { try { return localStorage.getItem(FEEL_ASK) !== "off"; } catch { return true; } };
// Skip holds for the rest of the day: no pop-up after another ride today (per browser, local date)
const FEEL_SKIP = "wd.feelSkipped";
const today = () => new Date().toLocaleDateString("sv"); // YYYY-MM-DD in local time
export const skippedToday = () => { try { return localStorage.getItem(FEEL_SKIP) === today(); } catch { return false; } };
export function showFeelAsk() {
  $("feel-ask").hidden = false;
  $("feel-ask").textContent = askAfterRide() ? "Ask me after each ride: on" : "Ask me after each ride: off";
  $("feel-ask").setAttribute("aria-pressed", String(askAfterRide()));
}
$("feel-ask").onclick = () => { try { localStorage.setItem(FEEL_ASK, askAfterRide() ? "off" : "on"); } catch {} showFeelAsk(); };
function closeFeelPop() { $("feel-pop").hidden = true; removeEventListener("keydown", feelKeys, true); }
function skipFeelPop() { try { localStorage.setItem(FEEL_SKIP, today()); } catch {} closeFeelPop(); }
function feelKeys(e) { if (e.key === "Escape") { e.preventDefault(); skipFeelPop(); } }
export function openFeelPop() {
  $("feel-pop-scale").replaceChildren(...Array.from({ length: 10 }, (_, i) => el("button", {
    class: "feel__n", type: "button", role: "radio", style: `--c:${rpeColor(i + 1)}`, text: String(i + 1),
    title: `${i + 1}${FEEL_WORDS[i + 1] ? ` · ${FEEL_WORDS[i + 1]}` : ""}`,
    onclick: () => { feel.set(i + 1); closeFeelPop(); } })));
  $("feel-pop").hidden = false;
  addEventListener("keydown", feelKeys, true);
  $("feel-pop-scale").firstChild.focus();
}
$("feel-pop-skip").onclick = skipFeelPop;
$("feel-pop-never").onclick = () => { try { localStorage.setItem(FEEL_ASK, "off"); } catch {} closeFeelPop(); showFeelAsk(); };
const FEEL_WORDS = { 1: "very easy", 3: "easy", 5: "steady", 7: "hard", 9: "very hard", 10: "all out" };
export async function renderFeel(s) {
  const notes = await fetch(`/api/rides/${s.id}/notes`).then((r) => (r.ok ? r.json() : {})).catch(() => ({}));
  let rpe = notes.rpe ?? null;
  const save = async () => {
    const r = await fetch(`/api/rides/${s.id}/notes`, { method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ rpe, note: $("feel-note").value }) }).catch(() => null);
    $("feel-saved").textContent = r?.ok ? "· saved" : "· not saved";
  };
  const buttons = Array.from({ length: 10 }, (_, i) => {
    const n = i + 1;
    return el("button", { class: "feel__n", type: "button", role: "radio", style: `--c:${rpeColor(n)}`,
      title: `${n}${FEEL_WORDS[n] ? ` · ${FEEL_WORDS[n]}` : ""}`, text: String(n),
      onclick: () => { rpe = rpe === n ? null : n; show(); save(); } });
  });
  const show = () => buttons.forEach((b, i) => b.setAttribute("aria-checked", String(rpe === i + 1)));
  $("feel-scale").replaceChildren(...buttons);
  show();
  feel.rated = rpe != null;
  feel.set = (n) => { rpe = n; show(); save(); };
  $("feel-note").value = notes.note ?? "";
  let timer = null;
  $("feel-note").oninput = () => { clearTimeout(timer); $("feel-saved").textContent = ""; timer = setTimeout(save, 600); };
}
