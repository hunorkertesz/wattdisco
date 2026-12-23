// Small helpers every screen shares: what the browser remembers, requests to the app, numbers and times.
// No page elements in here (those are in components.js).

// ---------- remembered per browser ----------
// A private window or a full disk can refuse storage. A view setting is never worth an error, so these fall back
// to the default instead of throwing. Keys start with "wd.".

/** A remembered text, or `fallback` when there is none (or storage is not allowed). */
export function recall(key, fallback = null) {
  try { return localStorage.getItem(key) ?? fallback; } catch { return fallback; }
}

/** A remembered list or object, or `fallback` when there is none or it can't be read. */
export function recallJson(key, fallback = null) {
  try { return JSON.parse(localStorage.getItem(key)) ?? fallback; } catch { return fallback; }
}

/** Remember a value under `key` (lists and objects as JSON); null forgets it. */
export function remember(key, value) {
  try {
    if (value == null) localStorage.removeItem(key);
    else localStorage.setItem(key, typeof value === "object" ? JSON.stringify(value) : String(value));
  } catch { /* only this page then */ }
}

// ---------- requests to the app ----------

/** Send `body` as JSON: sendJson("POST", "/api/ride/start", { workout_id }). Returns fetch's response. */
export const sendJson = (method, url, body) =>
  fetch(url, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

/**
 * Ask the app for something and get its answer as an object: api("GET", "/api/plans"). A refusal, or an app that does
 * not answer, throws an Error whose message can be shown to the rider as it is.
 */
export async function api(method, url, body) {
  const asked = body === undefined ? fetch(url, { method }) : sendJson(method, url, body);
  const r = await asked.catch(() => { throw new Error("Watt Disco does not answer. Is the app still open?"); });
  if (!r.ok) throw new Error(await whyNot(r, `That did not work (${r.status})`));
  return r.json().catch(() => ({}));
}

/** Change some of the app's settings; the others stay. */
export const saveSettings = (patch) => sendJson("PUT", "/api/settings", patch);

/** Why a request was refused, in the app's own words (FastAPI's `detail`), else `otherwise`. */
export async function whyNot(response, otherwise) {
  const { detail } = await response.json().catch(() => ({}));
  return typeof detail === "string" ? detail : otherwise;
}

// ---------- numbers and times ----------

const two = (n) => String(n).padStart(2, "0");

/** Minutes and seconds, minutes without a leading zero: 245 → "4:05". */
export function minSec(seconds) {
  const s = Math.round(seconds); // rounded first, so 59.7 s is 1:00 and never 0:60
  return `${Math.floor(s / 60)}:${two(s % 60)}`;
}

/** Hours and minutes: 5400 → "1:30". */
export function hourMin(seconds) {
  const m = Math.round(seconds / 60);
  return `${Math.floor(m / 60)}:${two(m % 60)}`;
}

// The smallest and largest of a list. Math.min(...list) passes every value as an argument, and browsers stop at
// about 65,000 of them: a long ride with several sensors has more.
export const least = (list, start = Infinity) => list.reduce((a, v) => (v < a ? v : a), start);
export const most = (list, start = -Infinity) => list.reduce((a, v) => (v > a ? v : a), start);

/** A length of time as a rider says it: "4:05" under an hour, "1:04:05" from an hour. */
export function duration(seconds) {
  const s = Math.round(seconds);
  return s < 3600 ? minSec(s) : `${Math.floor(s / 3600)}:${two(Math.floor((s % 3600) / 60))}:${two(s % 60)}`;
}

/** Hours and minutes in words, for sums: "1 h 05", "45 min". */
export function hoursText(seconds) {
  const m = Math.round(seconds / 60);
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${two(m % 60)}`;
}

/** The best efforts shown on every screen, in seconds. */
export const EFFORTS = [5, 60, 300, 1200];

/** The length of a best effort: "5 s", "20 min". */
export const effortLength = (seconds) => (seconds < 60 ? `${seconds} s` : `${seconds / 60} min`);

/** A difference with its sign: "+3.2", "−3.2", "±0.0" when it rounds to nothing, "--" when there is none. */
export function signed(value, digits = 1, unit = "") {
  if (value == null) return "--";
  const r = Number(value.toFixed(digits));
  return `${r > 0 ? "+" : r < 0 ? "−" : "±"}${Math.abs(r).toFixed(digits)}${unit}`;
}

/** A day: "21 Dec", or with a year: dayText(date, "numeric") "21 Dec 2026", dayText(date, "2-digit") "21 Dec 26". */
export const dayText = (date, year) =>
  new Date(date).toLocaleDateString("en-GB", { day: "numeric", month: "short", ...(year ? { year } : {}) });

/** The average of each value and the n − 1 before it. Gaps (null) stay gaps and do not count. */
export function trailing(values, n) {
  if (n <= 1) return values;
  const out = new Array(values.length);
  let sum = 0;
  let count = 0;
  for (let i = 0; i < values.length; i++) {
    if (values[i] != null) { sum += values[i]; count++; }
    const gone = values[i - n];
    if (gone != null) { sum -= gone; count--; }
    out[i] = values[i] == null ? null : sum / count;
  }
  return out;
}
