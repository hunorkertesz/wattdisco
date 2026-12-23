"""The full sensor comparison of a finished ride: every power source and heart rate sensor.

Built from the recording only (every sensor's raw samples and the 1 Hz ticks), so it works
for any ride already on disk. Up to three sources per kind, A first (the main sensor, or the
one the rider picked), each other source compared with A:

Power: a verdict in plain words, the line B = slope × A + offset (is the gap a fixed number of
watts, or a share of the power?), the difference per power zone, per steady interval and per
10 minutes (drift), what each source makes of the ride (best efforts, FTP, weighted power, load,
zones), cadence per source, left/right balance, and each source's health (readings per second,
missing seconds, dropouts, spikes, stuck values, noise).

Heart rate: a verdict, the difference and lag, how many seconds each sensor takes to show half the rise
at the start of a hard interval, per interval average and max, cadence lock (an optical sensor that
counts pedal strokes instead of heartbeats), RR intervals and their artefacts, what each sensor
makes of the ride (zones, drift, watts per beat), and each sensor's health.

Everything is on moving seconds (seconds with a tick), so pauses never count as a dropout.
"""

import csv
import io
import math
from collections.abc import Sequence

from wattdisco.config import zone_of
from wattdisco.core import hrv, pedal, stats
from wattdisco.core.recorder import RideData
from wattdisco.core.summary import hr_zone_times

REPORT_VERSION = 6  # bump when the report gains or changes a field, so cached ones (core/rides.py) are rebuilt
LABELS = "ABC"
MAX_SOURCES = len(LABELS)  # per kind; three power sources is already rare

# Verdict bands
POWER_AGREE_PCT = 2.0  # the ±2 % band of the power source difference elsewhere in the app
POWER_CHECK_PCT = 5.0
HR_AGREE_BPM, HR_CHECK_BPM = 2.0, 5.0
HR_AGREE_LAG_S, HR_CHECK_LAG_S = 2.0, 5.0
SCALE_MIN = 0.015  # a slope this far from 1 is a scale error
OFFSET_MIN_W = 3.0  # an intercept this large is a zero offset

MIN_PEDALLING_W = 50  # power fit, bands and drift use seconds where A is at least this
TRIM_START_S, TRIM_END_S = 15, 5  # steady part of an interval: without the change into and out of it
MIN_INTERVAL_S = 30
FREE_STEADY_CV = 0.15  # a stretch without a target counts as steady below this spread
DRIFT_CHUNK_S = 600
MIN_DRIFT_RIDE_S = 1800
DRIFT_FLAG_PCT = 1.5
DROPOUT_S = 3  # this many missing moving seconds in a row is a dropout
POWER_SPIKE_W, POWER_SPIKE_RATIO = 300, 2.0
HR_SPIKE_BPM = 25
STUCK_S = 15
RISE_MIN_PCT_FTP = 0.15  # a hard start: the target rises at least this much
RISE_MIN_BPM = 8
LOCK_WINDOW_S = 30
LOCK_MATCH_BPM = 3  # heart rate within this of cadence…
LOCK_SHARE = 0.8  # …for this share of a window…
LOCK_APART_BPM = 6  # …while the other sensor is this far away
SCATTER_POINTS = 600
OUTLIER_MADS, OUTLIER_MIN_W = 6.0, 20.0


# ---------- small helpers ----------

def _r(x: float | None, digits: int = 1) -> float | None:
    """Rounded, or None as it is."""
    return None if x is None else round(x, digits)


def _sd(xs: Sequence[float]) -> float | None:
    """Standard deviation; None with fewer than two values."""
    if len(xs) < 2:
        return None
    m = sum(xs) / len(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / len(xs))


def _fit(pairs: Sequence[tuple[float, float]]) -> dict | None:
    """The line y = slope × x + offset, with its correlation.

    Both sources have noise (and lag left over in every change of power), so this is the orthogonal
    (Deming) line: ordinary least squares on y would flatten the slope and push it into the offset.
    """
    n = len(pairs)
    if n < stats.MIN_OVERLAP:
        return None
    mx = sum(x for x, _ in pairs) / n
    my = sum(y for _, y in pairs) / n
    sxx = sum((x - mx) ** 2 for x, _ in pairs)
    syy = sum((y - my) ** 2 for _, y in pairs)
    if not sxx or not syy:
        return None
    sxy = sum((x - mx) * (y - my) for x, y in pairs)
    if not sxy:
        return None
    slope = (syy - sxx + math.sqrt((syy - sxx) ** 2 + 4 * sxy ** 2)) / (2 * sxy)
    return {"slope": slope, "offset": my - slope * mx, "r": sxy / math.sqrt(sxx * syy), "seconds": n, "mean_x": mx}


def _without_outliers(pairs: list[tuple[float, float]]) -> tuple[list[tuple[float, float]], int]:
    """Pairs whose difference is far from the usual one (a spike, a reading caught mid-change) are left out:
    more than OUTLIER_MADS robust deviations from the median difference."""
    if len(pairs) < stats.MIN_OVERLAP:
        return pairs, 0
    diffs = sorted(y - x for x, y in pairs)
    med = diffs[len(diffs) // 2]
    mad = sorted(abs(d - med) for d in diffs)[len(diffs) // 2] * 1.4826
    limit = max(OUTLIER_MADS * mad, OUTLIER_MIN_W)
    kept = [(x, y) for x, y in pairs if abs(y - x - med) <= limit]
    return kept, len(pairs) - len(kept)


def shift(series: list, lag: float | None) -> list:
    """`series` moved back by its lag in whole seconds, so it lines up with A."""
    k = 0 if lag is None else round(lag)
    if k > 0:
        return series[k:] + [None] * k
    if k < 0:
        return [None] * -k + series[:k]
    return series


def _runs(flags: Sequence[bool]) -> list[tuple[int, int]]:
    """(start, end) of each run of True, end exclusive."""
    out, start = [], None
    for i, f in enumerate(flags):
        if f and start is None:
            start = i
        elif not f and start is not None:
            out.append((start, i))
            start = None
    if start is not None:
        out.append((start, len(flags)))
    return out


def _order(devices: Sequence[str], ref: str | None) -> list[str]:
    """The reference (A) first, then the others as they appeared; at most MAX_SOURCES."""
    return sorted(devices, key=lambda d: d != ref)[:MAX_SOURCES]


class _Ride:
    """The ride on moving seconds: ticks, and any sensor's samples averaged into those seconds."""

    def __init__(self, ride: RideData) -> None:
        self.ride = ride
        self.ticks = ride.ticks
        span = int(self.ticks[-1]["t"]) + 1 if self.ticks else 0
        self.span = span
        self.moving = [int(t["t"]) - 1 for t in self.ticks]  # ride second each tick covers
        self.ftp = ride.meta["ftp"]
        self.kinds = [t.get("kind") or "free" for t in self.ticks]
        self.targets = [t.get("target") for t in self.ticks]
        self.cadence = [t.get("cadence") for t in self.ticks]

    def series(self, samples: Sequence[tuple[float, float]]) -> list[float | None]:
        """A sensor's average for each moving second."""
        full = stats.per_second(samples, self.span)
        return [full[i] if 0 <= i < self.span else None for i in self.moving]

    def counts(self, samples: Sequence[tuple[float, float]]) -> list[int]:
        """How many readings a sensor sent in each moving second."""
        full = [0] * self.span
        for t, _ in samples:
            i = math.floor(t)
            if 0 <= i < self.span:
                full[i] += 1
        return [full[i] if 0 <= i < self.span else 0 for i in self.moving]

    def phases(self) -> list[tuple[int, int, dict]]:
        """(start, end, first tick) of each workout phase, in moving-second positions."""
        out, pos = [], 0
        for group in stats.split_phases(self.ticks):
            out.append((pos, pos + len(group), group[0]))
            pos += len(group)
        return out


# ---------- health (both kinds) ----------

def _moves(xs: list, kind: str) -> bool:
    """Another source changed in that time: more than 5 bpm, or more than 5 % of its power."""
    return len(xs) > 1 and max(xs) - min(xs) > (5 if kind == "hr" else 0.05 * max(xs))


def _health(r: _Ride, samples, values: list, others: list[list], kind: str) -> dict:
    """How well one sensor did: `samples` as sent, `values` per moving second, `others` the kind's other sources."""
    counts = r.counts(samples)
    have = [i for i, v in enumerate(values) if v is not None]
    if not have:
        return {"readings": len(samples), "rate_hz": None, "missing_s": None, "dropouts": 0, "longest_dropout_s": 0,
                "spikes": 0, "stuck_s": 0, "noise": None}
    first, last = have[0], have[-1] + 1
    active = last - first
    in_time = stats.bridged_seconds([t for t, _ in samples])
    missing = [values[i] is None and r.moving[i] not in in_time for i in range(first, last)]
    drops = [(a, b) for a, b in _runs(missing) if b - a >= DROPOUT_S]

    spikes = 0
    for i in range(1, len(values) - 1):
        v, a, b = values[i], values[i - 1], values[i + 1]
        if v is None or a is None or b is None:
            continue
        side = (a + b) / 2
        if kind == "power":
            spikes += v - side > POWER_SPIKE_W and v > POWER_SPIKE_RATIO * max(side, 1)
        else:
            spikes += v - side > HR_SPIKE_BPM

    # Stuck: the same reading for STUCK_S seconds while another source of the kind moves.
    stuck = 0
    if others:
        same = [values[i] is not None and values[i - 1] is not None and values[i] == values[i - 1] and values[i] > 0
                for i in range(1, len(values))]
        for a, b in _runs(same):
            if b - a + 1 < STUCK_S:
                continue
            if any(_moves([x for x in o[a:b + 1] if x is not None], kind) for o in others):
                stuck += b - a + 1

    # Noise: spread of the second-to-second change in steady stretches (where the target holds).
    steps = [values[i] - values[i - 1] for i in range(1, len(values))
             if values[i] is not None and values[i - 1] is not None and r.targets[i] and r.targets[i] == r.targets[i - 1]]
    noise = _sd(steps)
    return {
        "readings": len(samples),
        "rate_hz": _r(sum(counts[first:last]) / active, 2) if active else None,
        "missing_s": sum(missing),
        "dropouts": len(drops),
        "longest_dropout_s": max((b - a for a, b in drops), default=0),
        "spikes": spikes,
        "stuck_s": stuck,
        "noise": _r(noise / math.sqrt(2), 1) if noise is not None else None,
    }


# ---------- power ----------

def _ftp_from(r: _Ride, power: list) -> int | None:
    """The FTP this source would give: by the ride's own test, else from its best 20 minutes."""
    test = r.ride.meta["workout"].get("test")
    test = test if test in stats.FTP_RULES else None
    seconds, share = stats.FTP_RULES[test or "20min"]
    if test == "ramp":
        power = [p if k == "test" else None for p, k in zip(power, r.kinds)]
    best = stats.best_average(power, seconds)
    return None if not best else round(best * share)


def _power_source(r: _Ride, device: str, label: str, values: list, health: dict) -> dict:
    """What one power source makes of the ride."""
    wp = stats.weighted_power(values)
    seconds = len([v for v in values if v is not None])
    bests = stats.best_efforts(values)
    cad = r.series(r.ride.cadence.get(device, []))
    return {
        "id": device, "label": label, "name": r.ride.device_name(device),
        "avg": _r(stats.mean(values)), "max": stats.maximum(values),
        "wp": _r(wp), "intensity": _r(stats.intensity(wp, r.ftp), 3),
        "load": _r(stats.training_load(seconds, wp, r.ftp)),
        "work_kj": _r(sum(stats.present(values)) / 1000),
        "bests": {k: bests[k] for k in map(str, stats.KEY_EFFORTS) if k in bests},
        "ftp": _ftp_from(r, values),
        "zones": stats.time_in_zones(values, r.ftp),
        "cadence": {"avg": _r(stats.mean([c for c in cad if c])), "max": stats.maximum(cad)} if any(cad) else None,
        "health": health,
    }


def _steady(r: _Ride, a: list) -> list[tuple[int, int, dict, bool]]:
    """Each phase long enough to compare, trimmed of its edges, and whether it held steady."""
    out = []
    for start, end, first in r.phases():
        lo, hi = start + TRIM_START_S, end - TRIM_END_S
        if end - start < MIN_INTERVAL_S or hi - lo < MIN_INTERVAL_S // 2:
            continue
        targets = {t for t in r.targets[lo:hi] if t}
        if targets:
            steady = len(targets) == 1
        else:
            vals = [x for x in a[lo:hi] if x]
            m = stats.mean(vals)
            steady = bool(m) and (_sd(vals) or 0) / m < FREE_STEADY_CV
        out.append((lo, hi, first, steady))
    return out


def _power_pair(r: _Ride, a: list, b: list, b_label: str, b_name: str, a_name: str, phases) -> dict | None:
    """Everything about source B against A; None when they have too little in common."""
    diff = stats.source_difference(a, b)
    if diff is None:
        return None
    lag = diff["lag_s"]
    bs = shift(b, lag)
    pairs, outliers = _without_outliers(
        [(x, y) for x, y in zip(a, bs) if x is not None and y is not None and x >= MIN_PEDALLING_W and y > 0])
    kept = set(pairs)
    steady = [(x, y) for lo, hi, _, ok in phases if ok
              for x, y in zip(a[lo:hi], bs[lo:hi]) if (x, y) in kept]
    # the steady parts of intervals, when they cover a range of power; else every pedalling second
    spread = max((x for x, _ in steady), default=0) - min((x for x, _ in steady), default=0)
    fit = _fit(steady if len(steady) >= 120 and spread >= 0.2 * r.ftp else pairs)
    # B − A in W and % (B against A reads easier: "the pedals read 3 % higher")
    pct_all = 100 * (sum(y for _, y in pairs) - sum(x for x, _ in pairs)) / sum(x for x, _ in pairs) if pairs else None

    bands = []
    for zone in range(1, 7):
        zp = [(x, y) for x, y in pairs if zone_of(x, r.ftp) == zone]
        if len(zp) >= 10:
            ma, mb = stats.mean(x for x, _ in zp), stats.mean(y for _, y in zp)
            bands.append({"zone": zone, "seconds": len(zp), "a": _r(ma), "b": _r(mb), "diff": _r(mb - ma), "pct": _r(100 * (mb - ma) / ma)})

    intervals = []
    for lo, hi, first, steady in phases:
        seg = [(x, y) for x, y in zip(a[lo:hi], bs[lo:hi]) if (x, y) in kept]
        if len(seg) < MIN_INTERVAL_S // 2:
            continue
        ma, mb = stats.mean(x for x, _ in seg), stats.mean(y for _, y in seg)
        intervals.append({"index": first.get("index"), "kind": first.get("kind") or "free", "steady": steady,
                          "target": _r(stats.mean(t for t in r.targets[lo:hi] if t), 0), "seconds": len(seg),
                          "a": _r(ma), "b": _r(mb), "diff": _r(mb - ma), "pct": _r(100 * (mb - ma) / ma) if ma else None})

    chunks = []
    for start in range(0, len(a), DRIFT_CHUNK_S):
        seg = [(x, y) for x, y in zip(a[start:start + DRIFT_CHUNK_S], bs[start:start + DRIFT_CHUNK_S]) if (x, y) in kept]
        if len(seg) >= 60:
            sa = sum(x for x, _ in seg)
            # off the ride's line in this chunk: drift, not a different mix of power meeting a zero offset
            off = None if fit is None else 100 * sum(y - (fit["slope"] * x + fit["offset"]) for x, y in seg) / sa
            chunks.append({"from_s": start, "seconds": len(seg), "pct": _r(100 * (sum(y for _, y in seg) - sa) / sa),
                           "off_line_pct": _r(off)})
    drift = None
    if len(a) >= MIN_DRIFT_RIDE_S and len(chunks) >= 2 and fit is not None:
        change = chunks[-1]["off_line_pct"] - chunks[0]["off_line_pct"]
        drift = {"first_pct": chunks[0]["pct"], "last_pct": chunks[-1]["pct"], "change_pct": _r(change),
                 "flag": abs(change) >= DRIFT_FLAG_PCT}

    step = max(1, len(pairs) // SCATTER_POINTS)
    verdict = power_verdict(a_name, b_name, pct_all, fit)
    return {
        "label": b_label, "name": b_name,
        "mean_diff": _r(-diff["mean_diff"]), "mean_diff_pct": _r(pct_all),  # B − A
        "lag_s": _r(lag, 2), "correlation": _r(diff["correlation"], 3), "seconds": diff["seconds"], "outliers": outliers,
        "fit": None if fit is None else {"slope": round(fit["slope"], 4), "offset": _r(fit["offset"]), "r": round(fit["r"], 3)},
        "bands": bands, "intervals": intervals, "chunks": chunks, "drift": drift,
        "scatter": [[round(x), round(y)] for x, y in pairs[::step]],
        "verdict": verdict,
    }


def power_verdict(a: str, b: str, pct: float | None, fit: dict | None) -> dict:
    """In plain words how B compares with A: `pct` is B − A in %, `fit` the line (without one, no cause is named)."""
    if pct is None:
        return {"level": None, "pattern": None, "text": f"{b} and {a} have too little power in common to compare."}
    level = "agree" if abs(pct) <= POWER_AGREE_PCT else "noticeable" if abs(pct) <= POWER_CHECK_PCT else "check"
    pattern = None
    if fit:
        scaled, offset = abs(fit["slope"] - 1) >= SCALE_MIN, abs(fit["offset"]) >= OFFSET_MIN_W
        pattern = "both" if scaled and offset else "scale" if scaled else "offset" if offset else None
    way = "higher" if pct > 0 else "lower"
    if level == "agree":
        text = f"{b} and {a} agree within {max(0.1, abs(pct)):.1f} %: fine for training."
    else:
        text = f"{b} reads {abs(pct):.1f} % {way} than {a}."
    if pattern == "scale" and level != "agree":
        text += " The gap grows with power, so it is the scale, not the zero: the meter's maker or a calibration can fix it."
    elif pattern == "both" and level != "agree":
        text += (f" Part of the gap grows with power (the scale) and about {abs(fit['offset']):.0f} W is there at any power:"
                 " a zero offset before the ride fixes that part.")
    elif pattern == "offset" and level != "agree":
        text += f" The gap is about {abs(fit['offset']):.0f} W at any power: a zero offset before the ride should fix it."
    return {"level": level, "pattern": pattern, "text": text}


def _balance(r: _Ride, phases) -> dict | None:
    """Left/right balance of the ride, per power zone and per steady work interval."""
    found = pedal.balance(r.ride)
    if found is None:
        return None
    out, samples = found
    by_zone = []
    for zone in range(1, 7):
        part = [s for s in samples if s[2] > 0 and zone_of(s[2], r.ftp) == zone]
        if len(part) >= 10:
            by_zone.append({"zone": zone, "seconds": len(part), **pedal.left_right(part)})
    intervals = []
    for lo, hi, first, _ in phases:
        if (first.get("kind") or "free") in stats.REST_KINDS:
            continue
        t0, t1 = r.moving[lo], r.moving[hi - 1] + 1
        share = pedal.left_right([s for s in samples if t0 <= s[0] < t1])
        if share:
            intervals.append({"index": first.get("index"), "kind": first.get("kind"), **share})
    return {**out, "by_zone": by_zone, "intervals": intervals}


def _cadence(r: _Ride, devices: list[str]) -> dict | None:
    """Cadence from every power source, each against the first."""
    have = [d for d in devices if r.ride.cadence.get(d)]
    have += [d for d in r.ride.cadence if d not in have][:MAX_SOURCES - len(have)]
    if not have:
        return None
    series = [r.series(r.ride.cadence[d]) for d in have]
    sources = [{"id": d, "label": LABELS[i], "name": r.ride.device_name(d),
                "avg": _r(stats.mean([c for c in s if c])), "max": stats.maximum(s)} for i, (d, s) in enumerate(zip(have, series))]
    diffs = []
    for i in range(1, len(have)):
        both = [(x, y) for x, y in zip(series[0], series[i]) if x and y]
        d = stats.source_difference(series[0], series[i])
        diffs.append({"label": LABELS[i], "name": sources[i]["name"],
                      "mean_diff": _r(stats.mean(y - x for x, y in both)) if both else None,
                      "lag_s": None if d is None else _r(d["lag_s"], 2),
                      "correlation": None if d is None else _r(d["correlation"], 3)})
    return {"sources": sources, "diffs": diffs}


def power_report(r: _Ride, reference: str | None) -> dict | None:
    """The power half of the report; None for a ride without power."""
    ride = r.ride
    if not ride.power:
        return None
    devices = _order(list(ride.power), reference or ride.main_device("main_power_id"))
    series = [r.series(ride.power[d]) for d in devices]
    sources = []
    for i, d in enumerate(devices):
        health = _health(r, ride.power[d], series[i], [s for j, s in enumerate(series) if j != i], "power")
        sources.append(_power_source(r, d, LABELS[i], series[i], health))
    phases = _steady(r, series[0])
    pairs = [_power_pair(r, series[0], series[i], LABELS[i], sources[i]["name"], sources[0]["name"], phases)
             for i in range(1, len(devices))]
    pairs = [p for p in pairs if p]
    return {
        "sources": sources,
        "pairs": pairs,
        "verdict": pairs[0]["verdict"] if pairs else None,
        "cadence": _cadence(r, devices),
        "balance": _balance(r, phases),
    }


# ---------- heart rate ----------

def _centred(values: list, n: int = 5) -> list:
    """A centred n-second average (gaps stay gaps), so one noisy reading does not decide a crossing."""
    half = n // 2
    out = []
    for i, v in enumerate(values):
        part = [x for x in values[max(0, i - half):i + half + 1] if x is not None]
        out.append(None if v is None or not part else sum(part) / len(part))
    return out


def _hr_response(r: _Ride, series: list[list]) -> list[dict]:
    """For each hard start, the seconds each sensor takes to show half of its rise.

    Half, where heart rate climbs steeply: near the top it flattens out, and noise would decide the moment."""
    out = []
    phases = r.phases()
    for (s0, _e0, f0), (s1, e1, f1) in zip(phases, phases[1:]):
        before, now = f0.get("target"), f1.get("target")
        if not before or not now or now - before < RISE_MIN_PCT_FTP * r.ftp or e1 - s1 < 60:
            continue
        times = []
        for s in (_centred(x) for x in series):
            base = stats.mean(s[max(s0, s1 - 10):s1])
            level = stats.mean(s[max(s1, e1 - 30):e1])
            if base is None or level is None or level - base < RISE_MIN_BPM:
                times.append(None)
                continue
            goal = base + 0.5 * (level - base)
            times.append(next((i - s1 for i in range(s1, e1) if s[i] is not None and s[i] >= goal), None))
        if any(t is not None for t in times):
            out.append({"index": f1.get("index"), "kind": f1.get("kind"), "from_w": round(before), "to_w": round(now),
                        "seconds": times})
    return out


def _cadence_lock(r: _Ride, hr: list, other: list | None) -> dict:
    """Stretches where this sensor's heart rate sits on the cadence while the other sensor is elsewhere."""
    if other is None:
        return {"seconds": 0, "stretches": []}
    flags = []
    for i in range(len(hr)):
        h, c, o = hr[i], r.cadence[i], other[i]
        flags.append(h is not None and bool(c) and o is not None and abs(h - c) <= LOCK_MATCH_BPM and abs(h - o) >= LOCK_APART_BPM)
    locked = [False] * len(hr)
    for start in range(max(0, len(hr) - LOCK_WINDOW_S + 1)):
        window = flags[start:start + LOCK_WINDOW_S]
        if sum(window) >= LOCK_SHARE * LOCK_WINDOW_S:
            for i in range(start, start + LOCK_WINDOW_S):
                locked[i] = locked[i] or flags[i]
    # close small gaps inside a lock, then keep stretches of at least a window
    stretches = []
    for a, b in _runs(locked):
        if stretches and a - stretches[-1][1] <= 5:
            stretches[-1] = (stretches[-1][0], b)
        else:
            stretches.append((a, b))
    stretches = [(a, b) for a, b in stretches if b - a >= LOCK_WINDOW_S // 2]
    return {"seconds": sum(b - a for a, b in stretches),
            "stretches": [{"from_s": a, "to_s": b, "ride_t": [r.moving[a], r.moving[b - 1] + 1]} for a, b in stretches]}


def _rr(ride: RideData, device: str) -> dict | None:
    """How many heartbeats a strap sent one by one, and the share that can't be real."""
    samples = ride.rr.get(device)
    if not samples:
        return None
    beats = hrv.beats(samples)
    bad = sum(not good for _, _, good in beats)
    return {"beats": len(beats), "artefact_pct": _r(100 * bad / len(beats)) if beats else None}


def clear_lag(lag: float | None) -> float | None:
    """A lag at the edge of the search is no lag found: the sources did not move together closely enough."""
    return None if lag is None or abs(lag) >= stats.MAX_LAG_S - 0.05 else lag


def hr_verdict(a: str, b: str, diff: float | None, lag: float | None, lock_s: int) -> dict:
    """In plain words how B compares with A: `diff` is B − A in bpm, `lag` how much later B follows, `lock_s` the
    seconds B followed the cadence instead of the heart."""
    if diff is None:
        return {"level": None, "text": f"{b} and {a} have too little heart rate in common to compare."}
    lag = clear_lag(lag) or 0.0
    level = ("agree" if abs(diff) <= HR_AGREE_BPM and abs(lag) <= HR_AGREE_LAG_S
             else "noticeable" if abs(diff) <= HR_CHECK_BPM and abs(lag) <= HR_CHECK_LAG_S else "check")
    if level == "agree":
        text = f"{b} and {a} agree within {max(1, round(abs(diff)))} bpm and {max(1, round(abs(lag)))} s."
    else:
        parts = []
        if abs(diff) >= 1:
            parts.append(f"{abs(diff):.0f} bpm {'higher' if diff > 0 else 'lower'}")
        if abs(lag) >= 1:
            parts.append(f"{abs(lag):.0f} s {'later' if lag > 0 else 'earlier'}")
        text = f"{b} reads {' and '.join(parts) or 'a little apart'} than {a}."
        if lag >= HR_AGREE_LAG_S:
            text += f" For short intervals, {a} as the main sensor follows your efforts sooner."
    if lock_s:
        text += f" {b} followed your cadence instead of your heart for {round(lock_s / 60) or 1} min."
    return {"level": level, "text": text}


def hr_report(r: _Ride, reference: str | None, main_power: list | None) -> dict | None:
    """The heart rate half of the report; None for a ride without heart rate."""
    ride = r.ride
    if not ride.hr:
        return None
    devices = _order(list(ride.hr), reference or ride.main_device("main_hr_id"))
    series = [r.series(ride.hr[d]) for d in devices]
    wp = stats.weighted_power(main_power) if main_power else None
    sources = []
    for i, d in enumerate(devices):
        others = [s for j, s in enumerate(series) if j != i]
        avg = stats.mean(series[i])
        lock = _cadence_lock(r, series[i], others[0] if others else None)
        sources.append({
            "id": d, "label": LABELS[i], "name": ride.device_name(d),
            "avg": _r(avg), "max": stats.maximum(series[i]),
            "zones": hr_zone_times(ride.meta, series[i])["zones"],
            "drift_pct": _r(stats.hr_drift_pct(main_power, series[i], r.kinds)) if main_power else None,
            "watts_per_beat": _r(wp / avg, 2) if wp and avg else None,
            "rr": _rr(ride, d),
            "cadence_lock": lock,
            "health": _health(r, ride.hr[d], series[i], others, "hr"),
        })
    pairs = []
    for i in range(1, len(devices)):
        # the seconds a sensor followed the cadence are counted on their own, not in the difference or the lag
        locked = set()
        for src in (sources[0], sources[i]):
            for st in src["cadence_lock"]["stretches"]:
                locked.update(range(st["from_s"], st["to_s"]))
        sa = [None if j in locked else v for j, v in enumerate(series[0])]
        sb = [None if j in locked else v for j, v in enumerate(series[i])]
        d = stats.source_difference(sa, sb)
        diff = None if d is None else -d["mean_diff"]  # B − A
        intervals = []
        for start, end, first in r.phases():
            if end - start < MIN_INTERVAL_S or (first.get("kind") or "free") in stats.REST_KINDS:
                continue
            ia, ib = sa[start:end], sb[start:end]
            ma, mb = stats.mean(ia), stats.mean(ib)
            intervals.append({"index": first.get("index"), "kind": first.get("kind"), "seconds": end - start,
                              "a_avg": _r(ma), "b_avg": _r(mb), "a_max": stats.maximum(ia), "b_max": stats.maximum(ib),
                              "diff": None if ma is None or mb is None else _r(mb - ma)})
        pairs.append({
            "label": LABELS[i], "name": sources[i]["name"],
            "mean_diff": _r(diff), "lag_s": None if d is None else _r(clear_lag(d["lag_s"]), 2),
            "correlation": None if d is None else _r(d["correlation"], 3), "seconds": None if d is None else d["seconds"],
            "intervals": intervals,
            "verdict": hr_verdict(sources[0]["name"], sources[i]["name"], diff, None if d is None else d["lag_s"],
                                   sources[i]["cadence_lock"]["seconds"]),
        })
    # each sensor's own minutes on the cadence say nothing about how fast it follows the heart
    unlocked = []
    for src, s in zip(sources, series):
        locked = {j for st in src["cadence_lock"]["stretches"] for j in range(st["from_s"], st["to_s"])}
        unlocked.append([None if j in locked else v for j, v in enumerate(s)])
    response = _hr_response(r, unlocked)
    return {
        "sources": sources,
        "pairs": pairs,
        "verdict": pairs[0]["verdict"] if pairs else None,
        "response": response,
        "response_avg": [_r(stats.mean([x["seconds"][i] for x in response]), 1) for i in range(len(devices))],
        "rr_source": next((s["label"] for s in sources if s["rr"]), None),
    }


def sensor_report(ride: RideData, reference: dict[str, str | None] | None = None) -> dict:
    """The whole comparison; `reference` picks source A per kind ({"power": id, "hr": id})."""
    reference = reference or {}
    r = _Ride(ride)
    power = power_report(r, reference.get("power"))
    main_power = [t.get("power") for t in r.ticks]
    return {
        "version": REPORT_VERSION,
        "id": ride.id,
        "name": ride.meta["workout"]["name"],
        "started": ride.meta.get("started"),
        "ftp": r.ftp,
        "sim": ride.meta.get("sim", False),
        "seconds": len(r.ticks),
        "power": power,
        "hr": hr_report(r, reference.get("hr"), main_power if any(main_power) else None),
    }


def report_csv(report: dict) -> str:
    """The report's main numbers as CSV rows (section, source, value, unit), for under the seconds of the comparison CSV."""
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["summary", "source", "value", "unit"])
    units = {"power": "W", "hr": "bpm"}
    for kind in ("power", "hr"):
        data = report.get(kind)
        if not data:
            continue
        unit = units[kind]
        for s in data["sources"]:
            name = f"{s['label']} {s['name']}"
            w.writerow([f"{kind} average", name, s["avg"], unit])
            w.writerow([f"{kind} max", name, s["max"], unit])
            if kind == "power":
                w.writerow(["power weighted", name, s["wp"], unit])
                w.writerow(["power FTP from this ride", name, s["ftp"], unit])
                for sec, watts in s["bests"].items():
                    w.writerow([f"power best {sec} s", name, watts, unit])
            else:
                w.writerow(["hr cadence lock", name, s["cadence_lock"]["seconds"], "s"])
            h = s["health"]
            for key, label, u in (("rate_hz", "readings per second", "/s"), ("missing_s", "missing", "s"),
                                  ("dropouts", "dropouts", ""), ("spikes", "spikes", ""), ("stuck_s", "stuck", "s")):
                w.writerow([f"{kind} {label}", name, h.get(key), u])
        for q in data["pairs"]:
            name = f"{q['label']} {q['name']}"
            w.writerow([f"{kind} verdict", name, q["verdict"]["text"], ""])
            w.writerow([f"{kind} mean difference {q['label']}-A", name, q["mean_diff"], unit])
            if kind == "power":
                w.writerow([f"power mean difference {q['label']}-A", name, q["mean_diff_pct"], "%"])
                if q["fit"]:
                    w.writerow(["power line slope", name, q["fit"]["slope"], ""])
                    w.writerow(["power line offset", name, q["fit"]["offset"], unit])
            w.writerow([f"{kind} lag", name, q["lag_s"], "s"])
            w.writerow([f"{kind} correlation", name, q["correlation"], ""])
    return out.getvalue()
