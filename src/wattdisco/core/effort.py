"""What a ride says about effort: how close it came to empty (W' balance), whether the intervals held to the end,
the power that was left when tired, the hard efforts of a ride without a workout, and cadence when it gets hard.

Pure functions on 1 Hz ticks, as core/stats.py. The W' balance is an estimate: it needs a critical power that the
rider's own best efforts support, and how fast W' comes back differs a lot between riders.
"""

from collections.abc import Sequence
from datetime import date, datetime

from wattdisco.core import progress, stats

# ---------- W' balance ----------


def w_balance(ticks: Sequence[dict], cp: float, w_prime: float) -> list[float]:
    """The work (J) left above critical power after each tick, starting full.

    The differential model (Froncioni, Clarke, Skiba): above CP every watt is taken from W'; below it W' comes back,
    faster the further below CP you ride and slower the fuller it is. A pause counts as resting at 0 W. It may go
    below 0: then the CP or the W' was too low."""
    out, left, last = [], float(w_prime), None
    for t in ticks:
        now = t["t"]
        for _ in range(0 if last is None else max(0, int(now - last) - 1)):  # paused seconds
            left += cp * (w_prime - left) / w_prime
        p = t.get("power") or 0
        left += cp - p if p >= cp else (cp - p) * (w_prime - left) / w_prime
        out.append(left)
        last = now
    return out


def reserve(ticks: Sequence[dict], rows: list[dict], ftp: int, started: str) -> dict:
    """The ride's energy reserve: W' balance with the critical power of the 90 days up to this ride, or why not.

    `rows` are the history lines; later rides are left out, so an old ride keeps its own number."""
    when = datetime.fromisoformat(started)
    day: date = when.astimezone().date()
    before = [r for r in rows if datetime.fromisoformat(r["started"]) <= when]
    cp = progress.critical_power(before, ftp, day)
    if cp["status"] != "ok" or not ticks:
        return {"status": cp["status"], "message": cp.get("message")}
    w_prime = cp["w_prime_kj"] * 1000
    left = w_balance(ticks, cp["cp"], w_prime)
    share = [100 * v / w_prime for v in left]
    low = min(range(len(share)), key=lambda i: share[i])
    intervals, pos = [], 0
    for group in stats.split_phases(ticks):
        end = pos + len(group)
        if (group[0].get("kind") or "free") not in stats.REST_KINDS:
            intervals.append({"index": group[0].get("index"), "low_pct": round(min(share[pos:end]))})
        pos = end
    return {"status": "ok", "cp": cp["cp"], "w_prime_kj": cp["w_prime_kj"], "low_pct": round(share[low]),
            "low_kj": round(left[low] / 1000, 1), "low_elapsed": ticks[low].get("elapsed"), "low_index": low,
            "intervals": intervals, "series": [round(v, 1) for v in share]}


# ---------- did the intervals hold? ----------

SAME_TARGET = 0.03  # intervals are alike when their targets are within 3 %
SAME_LENGTH = 0.10  # ... and their lengths within 10 %
FADE_MIN_S = 20
FADE_HR_S = 120  # heart rate needs this long to follow an effort
FADED_PCT = -3.0
HARDER_HR = 8
HARDER_RPM = -6


def interval_fade(intervals: Sequence[dict]) -> dict | None:
    """The first against the last of the ride's main set of alike intervals: power, heart rate and cadence.

    "faded": power fell by 3 % or more. "harder": power held, but heart rate rose by 8 bpm or cadence fell by 6 rpm.
    "held": neither. None without two alike intervals of 20 s or more."""
    groups: list[list[dict]] = []
    for iv in intervals:
        if not iv["work"] or iv["kind"] == "test" or iv["seconds"] < FADE_MIN_S or not iv["avg_power"] or not iv["target"]:
            continue
        for g in groups:
            a = g[0]
            if a["kind"] == iv["kind"] and abs(iv["target"] - a["target"]) <= SAME_TARGET * a["target"] \
                    and abs(iv["seconds"] - a["seconds"]) <= SAME_LENGTH * a["seconds"]:
                g.append(iv)
                break
        else:
            groups.append([iv])
    groups = [g for g in groups if len(g) > 1]
    if not groups:
        return None
    g = max(groups, key=lambda g: sum(iv["seconds"] for iv in g))
    first, last = g[0], g[-1]

    def change(key: str) -> int | None:
        return None if first[key] is None or last[key] is None else round(last[key] - first[key])

    pct = round(100 * (last["avg_power"] - first["avg_power"]) / first["avg_power"], 1)
    hr = change("avg_hr") if min(first["seconds"], last["seconds"]) >= FADE_HR_S else None
    rpm = change("avg_cadence")
    verdict = "faded" if pct <= FADED_PCT else "harder" if (hr or 0) >= HARDER_HR or (rpm or 0) <= HARDER_RPM else "held"
    return {"count": len(g), "power_pct": pct, "hr": hr, "cadence": rpm, "verdict": verdict}


# ---------- power when tired ----------

TIRED_LEVELS = (10, 20, 30)  # kJ of work per kg of body weight, so light and heavy riders compare
TIRED_SECONDS = (60, 300, 1200)


def tired_bests(power: Sequence[int | None], weight_kg: float) -> dict[str, dict[str, float]]:
    """Best 1, 5 and 20 min that started after 10, 20 and 30 kJ/kg of work: {"10": {"60": 301.2, …}, …}."""
    out: dict[str, dict[str, float]] = {}
    done, i = 0.0, 0
    for level in TIRED_LEVELS:
        while i < len(power) and done < level * weight_kg * 1000:
            done += power[i] or 0
            i += 1
        if done < level * weight_kg * 1000:
            break
        bests = {str(s): round(b, 1) for s in TIRED_SECONDS if (b := stats.best_average(power[i:], s))}
        if bests:
            out[str(level)] = bests
    return out


# ---------- the hard efforts of a ride without a workout ----------

FOUND_START = 0.85  # an effort starts when 10 s average 85 % of FTP
FOUND_END = 0.75  # and ends when 10 s average under 75 %, so a short dip does not cut it in two
FOUND_WINDOW = 10
FOUND_MIN_S = 30


def found_efforts(ticks: Sequence[dict], ftp: int) -> list[tuple[int, int]]:
    """Where a ride was hard for 30 s or more: (first tick, one past the last tick) of each effort."""
    power = [t.get("power") or 0 for t in ticks]
    hard = FOUND_START * ftp
    out: list[tuple[int, int]] = []
    start = None

    def close(end: int) -> None:  # up to the last second that was hard itself
        while end > start and power[end - 1] < hard:
            end -= 1
        if end - start >= FOUND_MIN_S:
            out.append((start, end))

    fresh = 0  # the first tick after a pause or after the last effort
    for i in range(len(ticks)):
        if i and ticks[i]["t"] - ticks[i - 1]["t"] > 2:
            if start is not None:
                close(i)
            start, fresh = None, i
        if i - fresh + 1 < FOUND_WINDOW:
            continue
        window = sum(power[i - FOUND_WINDOW + 1:i + 1]) / FOUND_WINDOW
        if start is None and window >= hard:
            start = next(j for j in range(i - FOUND_WINDOW + 1, i + 1) if power[j] >= hard)
        elif start is not None and window < FOUND_END * ftp:
            close(i + 1)
            start, fresh = None, i + 1
    if start is not None:
        close(len(ticks))
    return out


# ---------- cadence when it gets hard ----------

CADENCE_EASY = 0.75
CADENCE_HARD = 0.85
CADENCE_MIN_S = 60


def cadence_split(ticks: Sequence[dict], ftp: int) -> dict | None:
    """Average cadence while riding easy (under 75 % of FTP) and hard (85 % and up), pedalling only."""
    def part(keep) -> dict | None:
        rpm = [t["cadence"] for t in ticks if t.get("cadence") and t.get("power") and keep(t["power"])]
        return {"seconds": len(rpm), "cadence": round(sum(rpm) / len(rpm))} if len(rpm) >= CADENCE_MIN_S else None

    easy, hard = part(lambda p: p < CADENCE_EASY * ftp), part(lambda p: p >= CADENCE_HARD * ftp)
    return {"easy": easy, "hard": hard} if easy or hard else None
