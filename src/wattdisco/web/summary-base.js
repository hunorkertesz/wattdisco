// What the parts of the ride summary share: numbers as text, tile colours, the rider's progress data.
import { effortColor, fmtClock } from "/components.js";

export const $ = (id) => document.getElementById(id);

export const num = (v, digits = 0) => (v == null ? "--" : Number(v).toFixed(digits));
export const signed = (v, digits = 1) => (v == null ? "--" : `${v > 0 ? "+" : v < 0 ? "−" : "±"}${Math.abs(v).toFixed(digits)}`);
export const duration = (s) => (s >= 3600 ? fmtClock(s) : `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`);
export const LABEL = { warmup: "Warm-up", endurance: "Endurance", tempo: "Tempo", sweetspot: "Sweet spot", threshold: "Threshold", vo2: "VO2", sprint: "Sprint", recovery: "Recovery", cooldown: "Cool-down", free: "Free" };

// A power tile takes the zone colour of its own number (avg power, weighted power, intensity).
export function accent(metric, watts, ftp) {
  const tile = document.querySelector(`[data-metric="${metric}"]`);
  if (watts == null || !ftp) tile.style.removeProperty("--accent");
  else tile.style.setProperty("--accent", effortColor(watts, ftp));
}

// Progress across real rides (best ever and the records timeline), fetched once; none for a simulated ride.
let progressOnce = null;
export const progressData = (s) => (s.sim ? Promise.resolve(null)
  : (progressOnce ??= fetch("/api/progress").then((r) => r.json()).catch(() => null)));
export const shortDay = (iso) => new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });

// The history lines (real rides, newest first), fetched once for every part of the page.
let rowsOnce = null;
export const rideRows = () => (rowsOnce ??= fetch("/api/rides").then((r) => r.json()).catch(() => []));
