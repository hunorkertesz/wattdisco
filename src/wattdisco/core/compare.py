"""Sensor comparison: every power source and every heart rate sensor side by side.

Runs with the ride: it starts when the ride starts, skips paused time and stops when
the ride ends. It listens to the bus directly, so any device that measures power or
heart rate is compared, even one whose role is switched off (up to MAX_SOURCES per
kind). Samples are averaged into whole seconds of ride time. A finished ride is
rebuilt from its recording with `from_ride`, so its comparison and CSV stay available.

Each source is compared with the reference source (A, the main sensor by default):
difference A − B, mean difference, lag and correlation, the same over the last minute, and
a verdict in plain words. Each source has a health line (readings per second, seconds missing
in the last minute, the last dropout); a heart rate sensor that follows the cadence instead of
the heart is flagged (cadence lock). Cadence from every power source and left/right balance
from a dual-sided meter are shown too. `alerts` are the short warnings the ride screen shows.
The full breakdown of a finished ride is core/sensor_report.py.
"""

import csv
import io
import math
from collections.abc import Callable
from dataclasses import dataclass, field

from wattdisco.core import stats
from wattdisco.core.bus import Bus
from wattdisco.core.clock import Clock
from wattdisco.core.pedal import left_right
from wattdisco.core.recorder import RideData
from wattdisco.core.sensor_report import (
    DROPOUT_S,
    LABELS,
    LOCK_APART_BPM,
    LOCK_MATCH_BPM,
    LOCK_SHARE,
    LOCK_WINDOW_S,
    MAX_SOURCES,
    POWER_CHECK_PCT,
    clear_lag,
    hr_verdict,
    power_verdict,
    shift,
)
from wattdisco.models import HrSample, PowerSample

KINDS = ("power", "hr")
CHART_SECONDS = 120  # live charts show the last two minutes; a finished ride shows all of it
MAX_SECONDS = 4 * 3600  # stats over at most the last four hours
STALE_S = 5  # a "now" value older than this is shown as no signal
RECENT_S = 60  # the "last minute" numbers and the health line
MIN_VERDICT_S = 60  # seconds in common before a verdict is given
WHOLE_RIDE_EVERY_S = 10  # the whole-ride difference, lag and correlation are worked out this often while riding
DROPOUT_LOOKBACK_S = 600  # the last dropout is looked for in the last 10 minutes
ALERT_PAIRS_S = 30  # seconds with both sources reading before the ride screen hears they disagree (not at the start)
ALERT_MISSING_S = 5  # seconds missing in the last minute before the ride screen hears about it


@dataclass
class Channel:
    """One device: per-second averages and its latest raw value."""

    device_id: str
    sums: dict[int, float] = field(default_factory=dict)
    counts: dict[int, int] = field(default_factory=dict)
    latest: float | None = None
    latest_t: float | None = None
    first_second: int | None = None  # with its first reading
    last_second: int | None = None  # ... and its latest
    done: list[float | None] = field(default_factory=list)  # the averages of seconds 0, 1, …, worked out once
    in_time: set[int] = field(default_factory=set)  # empty seconds between readings that were not late (stats.LATE_S)

    def add(self, second: int, value: float, t: float) -> None:
        """A reading at time `t`, in the ride's `second`."""
        if self.first_second is None:
            self.first_second = second
        if self.latest_t is not None and t - self.latest_t < stats.LATE_S:
            self.in_time.update(range(self.last_second + 1, second))
        self.last_second = second
        if second < len(self.done):
            del self.done[second:]
        self.sums[second] = self.sums.get(second, 0.0) + value
        self.counts[second] = self.counts.get(second, 0) + 1
        self.latest, self.latest_t = value, t

    def series(self, first: int, last: int) -> list[float | None]:
        """The averages of seconds first … last-1, None where nothing was sent."""
        if last > len(self.done):
            self.done.extend(self.sums[s] / self.counts[s] if s in self.counts else None for s in range(len(self.done), last))
        return self.done[first:last]

    def readings(self, first: int, last: int) -> int:
        """How many readings came in those seconds."""
        return sum(self.counts.get(s, 0) for s in range(first, last))


class CompareBench:
    """The comparison of one ride: live from the bus, or a finished one from `from_ride`."""

    def __init__(self, bus: Bus | None, clock: Clock | None, name_of: Callable[[str], str] = str) -> None:
        self.clock = clock
        self.name_of = name_of
        self.running = False
        self.paused = False
        self.started: float | None = None
        self.stopped: float | None = None
        self.ride_id: str | None = None
        self.channels: dict[str, list[Channel]] = {kind: [] for kind in KINDS}
        self.cadence: list[Channel] = []
        self.balance: dict[str, list[tuple[float, float, int]]] = {}  # device -> (t, left %, watts)
        self.live_seconds: set[int] = set()  # seconds any sensor sent something (not paused)
        self._second: tuple[tuple, dict] = ((), {})  # (which second, what was worked out in it): see _once
        self._whole: dict[tuple, tuple[int, dict]] = {}  # (kind, A, B) -> (second it was worked out, result)
        self._alerts_at: tuple[int, list[dict]] | None = None  # (second, alerts): the ride state asks 4 times a second
        self.reference: dict[str, str | None] = dict.fromkeys(KINDS)
        if bus is not None:
            bus.subscribe("power", self._on_power)
            bus.subscribe("hr", self._on_hr)

    # ---------- control (follows the ride) ----------

    def start(self, started: float, ride_id: str | None = None, reference: dict[str, str | None] | None = None) -> None:
        """A new ride began at clock time `started`; `reference` is the main sensor per kind."""
        self.started, self.stopped = started, None
        self.ride_id = ride_id
        self.running, self.paused = True, False
        self.channels = {kind: [] for kind in KINDS}
        self.cadence, self.balance, self.live_seconds, self._whole, self._alerts_at = [], {}, set(), {}, None
        self.reference = {kind: (reference or {}).get(kind) for kind in KINDS}

    def stop(self) -> None:
        """The ride ended; what was compared stays to look at."""
        if self.running:
            self.running = self.paused = False
            self.stopped = self.clock.now()

    def set_reference(self, kind: str, device_id: str) -> None:
        """Make a source the one the others are compared with (A)."""
        if kind not in KINDS:
            raise ValueError(f"kind must be one of {list(KINDS)}")
        if device_id not in (c.device_id for c in self.channels[kind]):
            raise ValueError("that device has sent no data")
        self.reference[kind] = device_id

    @classmethod
    def from_ride(cls, ride: RideData, reference: dict[str, str | None] | None = None) -> "CompareBench":
        """A finished ride's comparison, rebuilt from every sensor's recorded samples."""
        bench = cls(None, None, name_of=ride.device_name)
        bench.started = 0.0
        last_tick = ride.ticks[-1]["t"] if ride.ticks else 0.0
        bench.stopped = ride.ended_t if ride.ended_t is not None else last_tick
        bench.ride_id = ride.id
        mains = {"power": "main_power_id", "hr": "main_hr_id"}
        for kind, samples in (("power", ride.power), ("hr", ride.hr)):
            for device_id, values in samples.items():
                for t, value in values:
                    bench._add(kind, device_id, value, t)
            main = next((tick.get(mains[kind]) for tick in ride.ticks if tick.get(mains[kind])), None)
            bench.reference[kind] = (reference or {}).get(kind) or main
        for device_id, values in ride.cadence.items():
            for t, rpm in values:
                bench._add_cadence(device_id, rpm, t)
        for device_id, values in ride.balance.items():
            bench.balance[device_id] = [v for v in values if v[0] >= 0]
        return bench

    # ---------- samples ----------

    @staticmethod
    def _channel(channels: list[Channel], device_id: str) -> Channel | None:
        """The device's channel, made on its first reading; None when there are MAX_SOURCES already."""
        for channel in channels:
            if channel.device_id == device_id:
                return channel
        if len(channels) >= MAX_SOURCES:
            return None
        channels.append(Channel(device_id))
        return channels[-1]

    def _add(self, kind: str, device_id: str, value: float, t: float) -> None:
        """Take one reading of a source into its second."""
        if self.started is None or t < self.started or self.paused:
            return
        channel = self._channel(self.channels[kind], device_id)
        if channel is not None:
            second = math.floor(t - self.started)
            channel.add(second, value, t)
            self.live_seconds.add(second)

    def _add_cadence(self, device_id: str, rpm: float, t: float) -> None:
        if self.started is None or t < self.started or self.paused:
            return
        channel = self._channel(self.cadence, device_id)
        if channel is not None:
            channel.add(math.floor(t - self.started), rpm, t)

    def _on_power(self, sample: PowerSample) -> None:
        """A power sample brings power, and often cadence and balance too."""
        if self.running:
            self._add("power", sample.device_id, sample.watts, sample.t)
            if sample.cadence is not None:
                self._add_cadence(sample.device_id, sample.cadence, sample.t)
            if sample.balance is not None and not self.paused and self.started is not None:
                self.balance.setdefault(sample.device_id, []).append((sample.t - self.started, sample.balance, sample.watts))

    def _on_hr(self, sample: HrSample) -> None:
        if self.running:
            self._add("hr", sample.device_id, sample.bpm, sample.t)

    # ---------- results ----------

    @property
    def elapsed(self) -> float:
        """Seconds since the ride started, up to now or to its end."""
        if self.started is None:
            return 0.0
        end = self.clock.now() if self.running else self.stopped
        return max(0.0, end - self.started)

    def _seconds(self) -> tuple[int, int]:
        """Whole seconds that are complete: [first, last)."""
        last = math.floor(self.elapsed)
        return max(0, last - MAX_SECONDS), last

    def ordered(self, kind: str) -> list[Channel]:
        """Reference source first (A), then the others in the order they appeared."""
        ref = self.reference[kind]
        return sorted(self.channels[kind], key=lambda c: c.device_id != ref)

    def _ordered_cadence(self) -> list[Channel]:
        """Cadence in the same order as power: it comes from the same devices."""
        ref = self.reference["power"]
        return sorted(self.cadence, key=lambda c: c.device_id != ref)

    def _now(self, channel: Channel) -> float | None:
        """The latest reading, or None once it is too old to be the value now."""
        if not self.running or channel.latest_t is None or self.clock.now() - channel.latest_t >= STALE_S:
            return None
        return channel.latest

    def _health(self, channel: Channel, last: int) -> dict:
        """Readings per second and seconds missing over the last minute, and the last dropout."""
        began = last if channel.first_second is None else channel.first_second
        first = max(0, last - RECENT_S, began)
        live = [sec for sec in range(first, last) if sec in self.live_seconds]
        # the next reading can still come in time
        waiting = channel.latest_t is not None and self.elapsed - (channel.latest_t - self.started) < stats.LATE_S

        def is_missing(sec: int) -> bool:
            return sec not in channel.counts and sec not in channel.in_time and not (waiting and sec > channel.last_second)

        last_drop, run = None, 0
        for sec in range(max(0, began, last - DROPOUT_LOOKBACK_S), last):
            if sec not in self.live_seconds:  # paused, or nothing sent at all
                continue
            run = run + 1 if is_missing(sec) else 0
            if run >= DROPOUT_S:
                last_drop = sec
        return {
            "rate_hz": round(channel.readings(first, last) / len(live), 2) if live else None,
            "missing_60s": sum(map(is_missing, live)),
            "last_dropout_ago_s": None if last_drop is None else last - last_drop,
        }

    @staticmethod
    def _cadence_lock(series: list[list], i: int, cadence: list | None) -> bool:
        """The last half minute: heart rate source `i` on the cadence while the other sensor is elsewhere."""
        if len(series) < 2 or cadence is None:
            return False
        hr, other = series[i], series[1 if i == 0 else 0]
        window = list(zip(hr[-LOCK_WINDOW_S:], other[-LOCK_WINDOW_S:], cadence[-LOCK_WINDOW_S:]))
        if len(window) < LOCK_WINDOW_S:
            return False
        hits = sum(h is not None and o is not None and bool(c) and abs(h - c) <= LOCK_MATCH_BPM and abs(h - o) >= LOCK_APART_BPM
                   for h, o, c in window)
        return hits >= LOCK_SHARE * LOCK_WINDOW_S

    def _main_cadence(self, first: int, last: int) -> list | None:
        channels = self._ordered_cadence()
        return channels[0].series(first, last) if channels else None

    def _kind(self, kind: str) -> dict | None:
        """Everything the screen shows for power or heart rate; None without a source."""
        channels = self.ordered(kind)
        if not channels:
            return None
        first, last = self._seconds()
        series = [c.series(first, last) for c in channels]
        nows = [self._now(c) for c in channels]
        cadence = self._main_cadence(first, last) if kind == "hr" else None
        sources = [{
            "id": c.device_id,
            "label": LABELS[i],
            "name": self.name_of(c.device_id),
            "now": nows[i],
            "mean": self._once(("mean", kind, c.device_id), lambda s=s: stats.mean(s)),
            "max": self._once(("max", kind, c.device_id), lambda s=s: stats.maximum(s)),
            "health": self._health(c, last),
            **({"cadence_lock": self._cadence_lock(series, i, cadence)} if kind == "hr" else {}),
        } for i, (c, s) in enumerate(zip(channels, series))]
        diffs = []
        for i in range(1, len(channels)):
            result = self._whole_ride(kind, channels[0], channels[i], series[0], series[i], last)
            diff = None if nows[0] is None or nows[i] is None else nows[0] - nows[i]
            recent = [(x, y) for x, y in zip(series[0][-RECENT_S:], series[i][-RECENT_S:]) if x is not None and y is not None]
            recent_diff = stats.mean(x - y for x, y in recent) if recent else None
            recent_b = stats.mean(y for _, y in recent) if recent else None
            diffs.append({
                "id": channels[i].device_id,
                "label": f"A − {LABELS[i]}",
                "diff_now": diff,
                "diff_pct_now": None if diff is None or not nows[i] else 100 * diff / nows[i],
                "mean_diff_60s": recent_diff,
                "mean_diff_pct_60s": None if recent_diff is None or not recent_b else 100 * recent_diff / recent_b,
                "pairs_60s": len(recent),  # seconds both read in the last minute: under ALERT_PAIRS_S, no warning yet
                **{k: result.get(k) for k in ("mean_diff", "mean_diff_pct", "lag_s", "correlation", "seconds")},
                "verdict": self._verdict(kind, sources[0], sources[i], result),
            })
        chart_from = max(0, len(series[0]) - CHART_SECONDS) if self.running else 0
        return {
            "sources": sources,
            "diffs": diffs,
            "series": {"t": list(range(first + chart_from, last)), "values": [s[chart_from:] for s in series]},
        }

    def _once(self, key: tuple, work: Callable[[], float | None]) -> float | None:
        """A number over the whole seconds so far: the page asks four times a second, it changes once."""
        now = (self.started, *self._seconds())
        if self._second[0] != now or not self.running:
            self._second = (now, {})
        kept = self._second[1]
        if key not in kept:
            kept[key] = work()
        return kept[key]

    def _whole_ride(self, kind: str, a: Channel, b: Channel, sa: list, sb: list, last: int) -> dict:
        """Mean difference, lag and correlation over the whole ride. They change slowly and cost the most
        on a long ride, so while riding they are worked out every WHOLE_RIDE_EVERY_S seconds."""
        key = (kind, a.device_id, b.device_id)
        cached = self._whole.get(key)
        if self.running and cached and 0 <= last - cached[0] < WHOLE_RIDE_EVERY_S:
            return cached[1]
        result = stats.source_difference(sa, sb) or {}
        self._whole[key] = (last, result)
        return result

    @staticmethod
    def _verdict(kind: str, a: dict, b: dict, result: dict) -> dict | None:
        """The finished ride's verdict sentence, from the ride so far (B against A)."""
        if (result.get("seconds") or 0) < MIN_VERDICT_S or result.get("mean_diff") is None:
            return None
        if kind == "power":
            pct = None if result.get("mean_diff_pct") is None else -result["mean_diff_pct"]
            return power_verdict(a["name"], b["name"], pct, None)
        locked = a.get("cadence_lock") or b.get("cadence_lock")  # a sensor on the cadence has no lag worth telling
        return hr_verdict(a["name"], b["name"], -result["mean_diff"], None if locked else result.get("lag_s"), 0)

    def _cadence_block(self) -> dict | None:
        """Cadence from every power source, each against the first."""
        if not self.cadence:
            return None
        first, last = self._seconds()
        channels = self._ordered_cadence()
        series = [c.series(first, last) for c in channels]
        nows = [self._now(c) for c in channels]
        sources = [{"id": c.device_id, "label": LABELS[i], "name": self.name_of(c.device_id), "now": nows[i],
                    "mean": self._once(("cadence", c.device_id), lambda s=s: stats.mean([x for x in s if x]))}
                   for i, (c, s) in enumerate(zip(channels, series))]
        diffs = []
        for i in range(1, len(channels)):
            diffs.append({"label": f"A − {LABELS[i]}",
                          "diff_now": None if nows[0] is None or nows[i] is None else nows[0] - nows[i],
                          "mean_diff": self._once(("cadence", channels[0].device_id, channels[i].device_id),
                                                  lambda b=series[i]: stats.mean(x - y for x, y in zip(series[0], b) if x and y))})
        return {"sources": sources, "diffs": diffs}

    def _balance_block(self) -> dict | None:
        """Left/right balance: now, over the last minute and over the ride."""
        if not self.balance:
            return None
        ref = self.reference["power"]
        device = ref if ref in self.balance else max(self.balance, key=lambda d: len(self.balance[d]))
        samples = self.balance[device]
        end = self.elapsed

        def left(part) -> float | None:
            shares = left_right(part)
            return shares and shares["left"]

        latest = samples[-1] if samples else None
        return {
            "device": self.name_of(device),
            "now": latest[1] if latest and self.running and end - latest[0] < STALE_S else None,
            "left_60s": self._once(("balance 60 s", device), lambda: left([x for x in samples if x[0] >= end - RECENT_S])),
            "left": self._once(("balance", device), lambda: left(samples)),
        }

    def _alerts(self, kinds: dict) -> list[dict]:
        """Short warnings for the ride screen: sources far apart, cadence lock, a source missing readings."""
        if not self.running:
            return []
        out = []
        power = kinds.get("power")
        if power:
            for d in power["diffs"]:
                pct = d.get("mean_diff_pct_60s")
                if d.get("pairs_60s", ALERT_PAIRS_S) < ALERT_PAIRS_S:
                    continue  # a few readings at the start are no verdict
                if pct is not None and abs(pct) > POWER_CHECK_PCT:
                    out.append({"kind": "power_apart", "text": f"Power sources differ by {abs(pct):.0f} %"})
        for data in kinds.values():
            for src in (data or {}).get("sources", []):
                if src.get("cadence_lock"):
                    out.append({"kind": "cadence_lock", "text": f"{src['name']} may follow your cadence"})
                if src["health"]["missing_60s"] >= ALERT_MISSING_S and src["now"] is not None:
                    out.append({"kind": "missing", "text": f"{src['name']}: readings missing"})
        return out

    def alerts(self) -> list[dict]:
        """The ride screen's warnings, from the last minute only, so they cost little with every ride state."""
        if not self.running:
            return []
        last = math.floor(self.elapsed)
        if self._alerts_at and self._alerts_at[0] == last:
            return self._alerts_at[1]
        first = max(0, last - RECENT_S)
        cadence = self._main_cadence(first, last)
        kinds = {}
        for kind in KINDS:
            channels = self.ordered(kind)
            if not channels:
                continue
            series = [c.series(first, last) for c in channels]
            sources = [{
                "name": self.name_of(c.device_id),
                "now": self._now(c),
                "health": self._health(c, last),
                "cadence_lock": kind == "hr" and self._cadence_lock(series, i, cadence),
            } for i, c in enumerate(channels)]
            diffs = []
            for i in range(1, len(channels)):
                recent = [(x, y) for x, y in zip(series[0], series[i]) if x is not None and y is not None]
                if len(recent) < ALERT_PAIRS_S:  # a few readings at the start (a meter waking up) are no verdict
                    recent = []
                b = stats.mean(y for _, y in recent) if recent else None
                diff = stats.mean(x - y for x, y in recent) if recent else None
                diffs.append({"mean_diff_pct_60s": None if diff is None or not b else 100 * diff / b})
            kinds[kind] = {"sources": sources, "diffs": diffs}
        out = self._alerts(kinds)
        self._alerts_at = (last, out)
        return out

    def snapshot(self) -> dict:
        """What the comparison screen shows, sent to it four times a second while riding."""
        kinds = {kind: self._kind(kind) for kind in KINDS}
        return {
            "type": "compare",
            "running": self.running,
            "paused": self.paused,
            "started": self.started is not None,
            "ride_id": self.ride_id,
            "elapsed": self.elapsed,
            **kinds,
            "cadence": self._cadence_block(),
            "balance": self._balance_block(),
            "alerts": self._alerts(kinds),
        }

    def to_csv(self) -> str:
        """One row per second of the ride: every source and its difference to A, the difference with the
        lag lined up, cadence from every power source and left/right balance."""
        def minus(a: list, b: list) -> list:
            return [None if x is None or y is None else x - y for x, y in zip(a, b)]

        last = math.floor(self.elapsed)
        columns: list[tuple[str, list]] = []
        units = {"power": "W", "hr": "bpm"}
        lined: list[tuple[str, list]] = []
        for kind in KINDS:
            channels = self.ordered(kind)
            series = [c.series(0, last) for c in channels]
            unit = units[kind]
            for i, (c, s) in enumerate(zip(channels, series)):
                columns.append((f"{kind} {LABELS[i]} {self.name_of(c.device_id)} ({unit})", s))
            for i in range(1, len(channels)):
                columns.append((f"{kind} A-{LABELS[i]} ({unit})", minus(series[0], series[i])))
                lag = clear_lag((stats.source_difference(series[0], series[i]) or {}).get("lag_s"))
                lined.append((f"{kind} A-{LABELS[i]} lag lined up {0 if lag is None else round(lag):+d} s ({unit})",
                              minus(series[0], shift(series[i], lag))))
        columns += lined
        cad = self._ordered_cadence()
        cad_series = [c.series(0, last) for c in cad]
        for i, (c, s) in enumerate(zip(cad, cad_series)):
            columns.append((f"cadence {LABELS[i]} {self.name_of(c.device_id)} (rpm)", s))
        for i in range(1, len(cad)):
            columns.append((f"cadence A-{LABELS[i]} (rpm)", minus(cad_series[0], cad_series[i])))
        for device, samples in self.balance.items():
            columns.append((f"balance left {self.name_of(device)} (%)", stats.per_second([(t, b) for t, b, _ in samples], last)))
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(["second", *(name for name, _ in columns)])
        for i in range(last):
            writer.writerow([i, *("" if col[i] is None else round(col[i], 2) for _, col in columns)])
        return out.getvalue()
