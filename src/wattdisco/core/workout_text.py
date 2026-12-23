"""A workout typed as text, and a workout written out as text, for the editor's "As text" box.

    10m warmup, 5x(4m @105%, 3m @55%), 15m @88% 95rpm, 10m cooldown

Parts are separated by commas or new lines. Each part starts with its length (10m, 30s, 1h, 1h30m, 4:30, 1m30s), then any
of: a power (@105 %, @250 W, a ramp @50-75 % or @120-200 W), a type (warmup, cooldown, recovery, endurance, tempo,
sweet spot, threshold, vo2, sprint) and a cadence (95rpm). "5x(…)" or "5x …" repeats what follows. Without a
power a part takes its type's usual power (a warm-up ramps up, a cool-down down); without a type it follows its
power, as an imported file does (`workout_import`). Powers are kept as % of FTP, like every workout.
"""

import re

from wattdisco.core.workout_import import zone_kind
from wattdisco.core.workouts import MAX_PHASES, PHASE_DEFAULTS

MIN_S, MAX_S = 10, 4 * 3600
MIN_PCT, MAX_PCT = 0.2, 2.5
MAX_REPEAT = 50
WORDS = {
    "warmup": "warmup", "warm-up": "warmup", "wu": "warmup",
    "cooldown": "cooldown", "cool-down": "cooldown", "cd": "cooldown",
    "recovery": "recovery", "rec": "recovery", "rest": "recovery", "easy": "recovery",
    "endurance": "endurance", "z2": "endurance",
    "tempo": "tempo",
    "sweetspot": "sweetspot", "sweet-spot": "sweetspot", "sweet spot": "sweetspot", "ss": "sweetspot",
    "threshold": "threshold", "ftp": "threshold",
    "vo2": "vo2", "vo2max": "vo2",
    "sprint": "sprint",
    "test": "test",
}
TOKEN = re.compile(r"""
    (?P<dur>\d+:\d{2}\b
        |\d+\s*(?:hours?|hrs?|h)\s*\d+\s*(?:minutes?|mins?|m)(?![a-z])
        |\d+(?:\.\d+)?\s*(?:hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)(?![a-z])
        (?:\s*\d+\s*(?:seconds?|secs?|s)(?![a-z]))?)
  | (?P<power>@?\s*\d+(?:\.\d+)?\s*(?:%|w(?![a-z]))?\s*(?:-|–|to)\s*\d+(?:\.\d+)?\s*(?:%|w(?![a-z]))
             | @\s*\d+(?:\.\d+)?\s*(?:%|w(?![a-z]))? | \d+(?:\.\d+)?\s*(?:%|w(?![a-z])))
  | (?P<cad>\d+\s*rpm)
  | (?P<word>sweet\s+spot|[a-z][a-z0-9-]*)
  | (?P<skip>[\s+]+)
""", re.X | re.I)


class WorkoutTextError(ValueError):
    """The text can't be read as a workout; the message says where, in plain words."""


def _seconds(text: str) -> int:
    """A length as typed ("4m", "1h30m", "4:30", "45s") in seconds."""
    t = text.lower().replace(" ", "")
    if ":" in t:
        m, s = t.split(":")
        return int(m) * 60 + int(s)
    total = 0.0
    for num, unit in re.findall(r"(\d+(?:\.\d+)?)([a-z]+)", t):
        n = float(num)
        total += n * (3600 if unit.startswith("h") else 60 if unit.startswith("m") else 1)
    return round(total)


def _power(text: str, ftp: int) -> tuple[float, float | None]:
    t = text.lower().replace("@", "").replace(" ", "").replace("–", "-").replace("to", "-")
    unit = "w" if t.endswith("w") else "%"
    nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", t)]
    k = (lambda v: v / ftp) if unit == "w" else (lambda v: v / 100)
    return (k(nums[0]), k(nums[1]) if len(nums) > 1 else None)


def _split(text: str) -> list[str]:
    """Parts at commas, semicolons and new lines, not inside a repeat's brackets."""
    parts, depth, cur = [], 0, ""
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        if ch in ",;\n" and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    parts.append(cur)
    return [p.strip() for p in parts if p.strip()]


def _segments(text: str, ftp: int, where: str) -> list[dict]:
    """The parts of one stretch of text without repeats. `where` names it in an error."""
    segs: list[dict] = []
    pos = 0
    text = text.replace("(", " ").replace(")", " ").replace(",", " ")
    while pos < len(text):
        m = TOKEN.match(text, pos)
        if not m or m.end() == pos:
            raise WorkoutTextError(f"{where}: can't read “{text[pos:pos + 12].strip()}”")
        pos = m.end()
        kind = m.lastgroup
        if kind == "skip":
            continue
        value = m.group(kind)
        if kind == "dur":
            segs.append({"seconds": _seconds(value), "pct": None, "pct_end": None, "kind": None, "cadence": None})
            continue
        if not segs:
            raise WorkoutTextError(f"{where}: start each part with its length, like 10m or 30s")
        seg = segs[-1]
        if kind == "power":
            seg["pct"], seg["pct_end"] = _power(value, ftp)
        elif kind == "cad":
            seg["cadence"] = int(re.match(r"\d+", value).group())
        else:
            word = re.sub(r"\s+", " ", value.lower())
            if word not in WORDS:
                raise WorkoutTextError(f"{where}: “{value}” isn't a phase type (warmup, recovery, tempo, threshold, vo2…)")
            seg["kind"] = WORDS[word]
    return segs


def from_text(text: str, ftp: int) -> tuple[list[dict], list[str]]:
    """Phases in % FTP from the typed text, and notes on what was changed (limits)."""
    if not text or not text.strip():
        raise WorkoutTextError("type the workout first, for example: 10m warmup, 3x(8m @90%, 4m @55%), 10m cooldown")
    notes: set[str] = set()
    phases: list[dict] = []
    for n, part in enumerate(_split(text), 1):
        where = f"part {n}"
        repeat = 1
        m = re.match(r"^\s*(\d+)\s*[x×]\s*", part, re.I)
        if m:
            repeat = int(m.group(1))
            part = part[m.end():]
            if not 1 <= repeat <= MAX_REPEAT:
                raise WorkoutTextError(f"{where}: repeat 1 to {MAX_REPEAT} times")
        segs = _segments(part, ftp, where)
        if not segs:
            raise WorkoutTextError(f"{where}: no length found")
        hardest = max((s["pct"] or 0) for s in segs)
        built = []
        for s in segs:
            seconds = s["seconds"]
            if not MIN_S <= seconds <= MAX_S:
                notes.add(f"lengths kept between {MIN_S} s and {MAX_S // 3600} h")
                seconds = min(MAX_S, max(MIN_S, seconds))
            kind = s["kind"]
            pct, end = s["pct"], s["pct_end"]
            if pct is None:  # no power: the type's usual one (endurance when nothing is said)
                d = PHASE_DEFAULTS[kind or "endurance"]
                pct, end = d[1], d[2]
            if kind is None:
                kind = zone_kind(max(pct, end or 0))
                if repeat > 1 and len(segs) > 1 and pct < hardest and kind == "endurance":
                    kind = "recovery"  # the easy part between intervals
            clamp = lambda v: None if v is None else round(min(MAX_PCT, max(MIN_PCT, v)), 4)  # noqa: E731
            if clamp(pct) != round(pct, 4) or (end is not None and clamp(end) != round(end, 4)):
                notes.add("power kept between 20 % and 250 % FTP")
            cadence = s["cadence"] if s["cadence"] and 30 <= s["cadence"] <= 160 else PHASE_DEFAULTS[kind][3]
            built.append({"kind": kind, "seconds": seconds, "pct": clamp(pct), "pct_end": clamp(end), "cadence": cadence})
        phases += [dict(p) for _ in range(repeat) for p in built]
        if len(phases) > MAX_PHASES:
            raise WorkoutTextError(f"that is more than {MAX_PHASES} phases; use fewer repeats")
    return phases, sorted(notes)


# ---------- the other way: phases written as text ----------

def _dur(s: int) -> str:
    """A length as it would be typed: "1h", "4m", "4:30", "45s"."""
    if s % 3600 == 0:
        return f"{s // 3600}h"
    if s >= 60 and s % 60 == 0:
        return f"{s // 60}m"
    if s >= 60:
        return f"{s // 60}m{s % 60}s"
    return f"{s}s"


def _pct(v: float) -> str:
    return f"{round(v * 100, 1):g}"


def _part(p: dict, easy_in_repeat: bool = False) -> str:
    """One phase as text; its type only where the power does not say it."""
    out = [_dur(p["seconds"])]
    out.append(f"@{_pct(p['pct'])}%" if p.get("pct_end") is None else f"@{_pct(p['pct'])}-{_pct(p['pct_end'])}%")
    pct = max(p["pct"], p.get("pct_end") or 0)
    guess = zone_kind(pct)
    if easy_in_repeat and guess == "endurance":
        guess = "recovery"  # what from_text reads for the easy part of a repeat
    if p["kind"] in ("warmup", "cooldown", "test") or guess != p["kind"]:
        out.append(p["kind"] if p["kind"] != "sweetspot" else "sweet spot")
    if p.get("cadence") and p["cadence"] != PHASE_DEFAULTS.get(p["kind"], (0, 0, 0, None))[3]:
        out.append(f"{p['cadence']}rpm")
    return " ".join(out)


def _same(a: dict, b: dict) -> bool:
    return all(a.get(k) == b.get(k) for k in ("kind", "seconds", "pct", "pct_end", "cadence"))


def to_text(phases: list[dict]) -> str:
    """The workout as text, repeats folded (5x(…)), one part per line."""
    lines, i = [], 0
    while i < len(phases):
        best = (1, 1)  # (pattern length, times)
        for size in (1, 2, 3):
            times = 1
            while i + (times + 1) * size <= len(phases) and all(
                    _same(phases[i + k], phases[i + times * size + k]) for k in range(size)):
                times += 1
            if times > 1 and times * size > best[0] * best[1]:
                best = (size, times)
        size, times = best
        group = phases[i:i + size]
        if times > 1:
            hardest = max(p["pct"] for p in group)
            lines.append(f"{times}x({', '.join(_part(p, len(group) > 1 and p['pct'] < hardest) for p in group)})")
        else:
            lines.append(_part(group[0]))
        i += size * times
    return ",\n".join(lines)
