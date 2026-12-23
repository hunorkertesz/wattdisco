"""Training plans: weeks of built-in workouts that suggest the next ride.

A plan is a list of weeks, each a list of workout ids. The next session is simply the first one not
yet ridden or skipped, so a missed day never puts the rider "behind". The plan only suggests; targets
stay the workouts' own, in % FTP, so an FTP test inside the plan rescales every session after it.
The plans themselves are in plan_library.py; riders can also make their own (OwnPlans below).

Dates are optional: with training days picked, each session still to do gets the next free training day
counted from today, so a missed day moves the plan along instead of breaking it. With an event date the
plan is shortened to fit before it, or starts later.

The training logic (see the plan descriptions):
- FTP grows with time near threshold: sweet spot first (88–94 %, much gain for little fatigue),
  then threshold, with a little VO2 max on top.
- Progressive overload: each build week adds time in zone, about 5–10 % more training load.
- A lighter week every 3–4 weeks, and an easy start to the test week: the body adapts while it
  recovers, and a rested test gives a true number.
- Mostly easy: two key sessions a week (three in the peak week), the rest endurance, and never two
  hard days written back to back.
- Test, train, retest: plans start and end with a ramp test (skip the first if you tested lately).

Progress lives in DATA_DIR/plan.json: the plan, its weeks as they were when it started (so a new version
of the app never changes a running plan), where the rider is (week, session) and a log of what happened
to each session (ridden with a ride id, ridden elsewhere, or skipped). A plan saved before the weeks were
kept goes on with those of plans_before.json.
"""

import functools
import json
import logging
import re
import secrets
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from wattdisco.core.files import write_atomic
from wattdisco.core.plan_library import (
    CHOICES,
    EASIER,
    EXPERIENCE,
    GOALS,
    GROUPS,
    HARDER,
    PLANS,
)
from wattdisco.core.workouts import (
    BUILTIN,
    REST_KINDS,
    TESTS,
    base_id,
    builtin_spec,
    describe,
    fitted_id,
)

__all__ = ["EXPERIENCE", "GOALS", "GROUPS", "PLANS"]  # the plan screen takes these from here

log = logging.getLogger(__name__)

KEY_CATEGORIES = {"sweetspot", "threshold", "vo2", "sprint", "strength", "climb", "test"}  # the hard sessions of a week
COUNTS_FROM = 0.8  # share of a workout's time a ride needs to count for its session (tests: a result)
REPEAT_BELOW_ON_TARGET = 85  # % on target over a week's key sessions; below it, suggest repeating it
REPEAT_AFTER_SKIPS = 2  # skipped sessions in a week that suggest repeating it
MAX_ROUNDS = 2  # a week is suggested for repeating at most this many times
# "How did it feel?" (1-10) over a finished week: when to suggest an easier or a harder week
KEY_TOO_HARD, KEY_TOO_EASY = 9.0, 5.0
EASY_TOO_HARD = 6.0
DRIFT_HIGH, DRIFT_LOW = 10.0, 5.0  # % heart rate drift on the easy rides


# How hard a plan is as written, shown as a colour from easy (green) to very hard (red): the zone
# colours of endurance, tempo, sweet spot and threshold. More days or longer sessions make any plan harder.
LEVELS = {1: "Easy", 2: "Moderate", 3: "Hard", 4: "Very hard"}
LEVEL_ZONE = {1: 2, 2: 3, 3: 4, 4: 5}
EVENT_WEEK = "Short and light, so you start your event fresh. Have a good day."
OWN_LEVEL_LOADS = (140, 220, 290)  # a rider's own plan: its level from the average load of its build weeks


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


# ---------- sessions ----------
# `own` holds the rider's own workouts a plan uses, by id; a running plan carries a copy of them.


def spec_of(workout_id: str, own: dict | None = None) -> dict | None:
    return builtin_spec(workout_id) or (own or {}).get(workout_id)


def is_test(workout_id: str, own: dict | None = None) -> bool:
    return (BUILTIN.get(base_id(workout_id)) or (own or {}).get(workout_id) or {}).get("test") in TESTS


def is_key(workout_id: str, own: dict | None = None) -> bool:
    """Whether a session is one of the week's hard ones (or a test): a built-in by its category, any other by how long
    and how hard its work is."""
    spec = BUILTIN.get(base_id(workout_id))
    if spec:
        return spec["category"] in KEY_CATEGORIES
    spec = (own or {}).get(workout_id)
    if not spec:
        return False
    if spec.get("climb") or spec.get("test"):
        return True
    work = [(p["seconds"], max(p["pct"], p.get("pct_end") or 0)) for p in spec["phases"] if p["kind"] not in REST_KINDS]
    return sum(s for s, pct in work if pct >= 0.88) >= 300 or any(pct >= 1.5 for _, pct in work)


def follows_target(workout_id: str, own: dict | None = None) -> bool:
    """Whether time on target says how a session went: not for sprints, efforts under a minute (the trainer needs
    seconds to follow) or climbs."""
    spec = spec_of(workout_id, own)
    if not spec or spec.get("mode") == "free" or spec.get("climb"):
        return False
    return all(p["seconds"] >= 60 for p in spec["phases"] if p["kind"] not in REST_KINDS)


# ---------- tailoring: days per week and session length ----------
DAYS_RANGE = (2, 7)
FILLERS = ("endurance-60-cadence", "endurance-45", "endurance-90")  # extra days are easy endurance
LIGHT_FILLER = "easy-spin-30"
OPENERS = "openers-40"
KEEP_LENGTH = {LIGHT_FILLER, OPENERS}  # these stay short whatever the session length
LIGHTER = {45: 30, 60: 45, 75: 45, 90: 60, 120: 75}  # a lighter week's sessions: the next shorter length
SESSION_MINUTES = tuple(LIGHTER)  # what a rider can pick (30 min leaves a lighter week no room to be lighter)


def check_options(days: int | None, minutes: int | None) -> None:
    if days is not None and not DAYS_RANGE[0] <= days <= DAYS_RANGE[1]:
        raise ValueError(f"days per week must be {DAYS_RANGE[0]} to {DAYS_RANGE[1]}")
    if minutes is not None and minutes not in SESSION_MINUTES:
        raise ValueError(f"session length must be one of {list(SESSION_MINUTES)} minutes")


def _seconds(workout_id: str, own: dict | None = None) -> int:
    spec = spec_of(workout_id, own)
    return sum(p["seconds"] for p in spec["phases"]) if spec else 0


def tailor_week(week: dict, days: int | None = None, minutes: int | None = None, own: dict | None = None) -> list[str]:
    """A week's session ids for this many days and this session length.

    Fewer days: the shortest easy rides go first, so the long ride stays longest; then the last hard sessions.
    In a plan whose long ride is the point (`long`), one hard session goes before the last easy ride does.
    In a lighter week the hard sessions go first. An FTP test always stays, and so do the openers before it.
    More days: easy endurance rides are added (a recovery spin in a lighter week), before the openers or the test
    that end a week. A length fits every session but tests, climbs, the rider's own workouts and recovery spins
    to it; in a lighter week sessions use the next shorter length and only get shorter, so the week stays light.
    """
    sessions = list(week["sessions"])
    if days is not None:
        def stays(w: str) -> bool:
            return is_test(w, own) or (w == OPENERS and week["light"])

        def last(pick) -> int | None:
            return max((i for i, w in enumerate(sessions) if pick(w)), default=None)

        while len(sessions) > days:
            hard = [i for i, w in enumerate(sessions) if is_key(w, own) and not stays(w)]
            easy = [i for i, w in enumerate(sessions) if not is_key(w, own) and not stays(w)]
            if week["light"]:  # keeps its easy rides
                i = hard[-1] if hard else (easy[-1] if easy else None)
            elif easy and not (week.get("long") and len(easy) == 1 and hard):
                i = min(easy, key=lambda k: (_seconds(sessions[k], own), -k))
            else:
                i = hard[-1] if hard else None
            if i is None:
                i = last(lambda w: not is_test(w, own))
            if i is None:
                break
            sessions.pop(i)
        n = 0
        while len(sessions) < days:
            filler = LIGHT_FILLER if week["light"] else FILLERS[n % len(FILLERS)]
            at = len(sessions)
            while at > 1 and stays(sessions[at - 1]):
                at -= 1
            if at == 1 and len(sessions) > 1 and stays(sessions[0]):  # openers and test only: the extra day comes first
                at = 0
            sessions.insert(at, filler)
            n += 1
    if minutes is not None:
        length = LIGHTER[minutes] if week["light"] else minutes
        fitted = []
        for w in sessions:
            if w not in BUILTIN or is_test(w) or w in KEEP_LENGTH or BUILTIN[w].get("climb"):
                fitted.append(w)
                continue
            seconds = _seconds(w)
            longer = length * 60 > seconds
            keep = abs(seconds - length * 60) < 120 or (week["light"] and longer)  # a lighter week only gets shorter
            fitted.append(w if keep else fitted_id(w, length))
        sessions = fitted
    return sessions


def _written(plan: dict) -> list[dict]:
    """A plan's weeks as a running plan keeps them."""
    return [{"focus": w["focus"], "about": w.get("about", ""), "light": bool(w.get("light")), "long": bool(plan.get("long")),
             "sessions": list(w["sessions"])} for w in plan["weeks"]]


def options_for(state: dict, week: int) -> dict:
    """Days and length that apply to a week: the last choice made at or before it."""
    opts = {"days": None, "minutes": None}
    for o in state.get("options", []):
        if o["from_week"] <= week:
            opts = {"days": o.get("days"), "minutes": o.get("minutes")}
    return opts


def weeks_of(state: dict) -> list[dict]:
    """The plan's weeks as this rider rides them (tailored per week)."""
    out = []
    for w, week in enumerate(state["weeks"]):
        o = options_for(state, w)
        out.append({**week, "sessions": tailor_week(week, o["days"], o["minutes"], state.get("workouts"))})
    return out


def _named(links: dict[str, str]) -> list[dict]:
    return [{"id": k, "name": PLANS[k]["name"], "why": why} for k, why in links.items()]


def plan_info(plan_id: str, ftp: int, days: int | None = None, minutes: int | None = None,
              weeks: list[dict] | None = None, plan: dict | None = None, own: dict | None = None) -> dict:
    """A plan as the plan screen shows it: weeks of sessions with name, minutes and load. `plan` for a rider's own."""
    plan = plan or PLANS[plan_id]
    if weeks is None:
        weeks = [{**w, "sessions": tailor_week(w, days, minutes, own)} for w in _written(plan)]
    plan_weeks, weeks = weeks, []
    total_seconds = 0
    for n, week in enumerate(plan_weeks):
        sessions, seconds, load = [], 0, 0.0
        for workout_id in week["sessions"]:
            spec = spec_of(workout_id, own)
            if spec is None:  # one of the rider's own workouts, deleted since
                sessions.append({"workout_id": workout_id, "base": workout_id, "name": "Deleted workout", "category": "custom",
                                 "fitted": None, "key": False, "test": None, "seconds": 0, "load": 0, "text": "",
                                 "intervals": 0, "phases": [], "missing": True})
                continue
            d = describe(spec, ftp)
            sessions.append({"workout_id": workout_id, "base": base_id(workout_id), "name": spec["name"], "category": spec["category"],
                             "fitted": spec.get("fitted"),
                             "key": is_key(workout_id, own), "test": spec.get("test"), "seconds": d["seconds"],
                             "load": round(d["load"]), "text": d["text"], "intervals": d["intervals"],
                             # a climb's one phase lasts as long as the climb is estimated to
                             "phases": [{**{k: p[k] for k in ("kind", "seconds", "pct", "pct_end")},
                                         **({"seconds": d["seconds"]} if spec.get("climb") else {})} for p in spec["phases"]]})
            seconds += d["seconds"]
            if not spec.get("test"):  # a ramp test's estimate assumes every step; a week's load leaves tests out
                load += d["load"]
        weeks.append({"n": n + 1, "focus": week["focus"], "about": week.get("about", ""), "light": week["light"],
                      "sessions": sessions, "seconds": seconds, "load": round(load)})
        total_seconds += seconds
    level = plan.get("level") or own_level(weeks)
    return {"id": plan_id, "group": plan.get("group", "own"), "name": plan["name"], "for": plan.get("for", ""), "about": plan.get("about", ""),
            **{k: plan.get(k, "") for k in ("suits", "needs", "expect")},
            "instead": _named(plan.get("instead") or {}), "follow": _named(plan.get("next") or {}),
            "event": plan.get("ends") == "event",
            "level": level, "level_name": LEVELS[level], "level_zone": LEVEL_ZONE[level],
            "level_why": plan.get("level_why") or "from the training load of its weeks",
            "weeks": weeks, "seconds": total_seconds, "days": days, "minutes": minutes,
            "per_week": round(sum(len(w["sessions"]) for w in plan_weeks) / len(plan_weeks), 1)}


def own_level(weeks: list[dict]) -> int:
    loads = [w["load"] for w in weeks if not w["light"]] or [w["load"] for w in weeks]
    return 1 + sum(sum(loads) / len(loads) >= edge for edge in OWN_LEVEL_LOADS)


# ---------- dates ----------


def check_dates(weekdays: list[int] | None, event: str | None, today: date) -> None:
    """`weekdays`: 0 Monday to 6 Sunday."""
    if weekdays is not None and (not DAYS_RANGE[0] <= len(set(weekdays)) <= DAYS_RANGE[1] or not set(weekdays) <= set(range(7))):
        raise ValueError("pick 2 to 7 training days")
    if event is not None:
        try:
            day = date.fromisoformat(event)
        except ValueError as e:
            raise ValueError("that is not a date") from e
        if not today < day <= today + timedelta(days=730):
            raise ValueError("the event must be in the next two years")


def fit_to_event(weeks: list[dict], event: date, today: date) -> tuple[list[dict], date]:
    """The weeks that fit before the event and the day to start on. A plan too long loses its last build weeks (never
    the easier ones that end it), so no week jumps up in load; with time to spare it starts later."""
    tail = 0
    while tail < len(weeks) and weeks[-1 - tail]["light"]:
        tail += 1
    available = (event - today).days // 7
    least = min(len(weeks), tail + 2)
    if available < least:
        raise ValueError(f"the event is too close: this plan needs at least {least} weeks")
    if available < len(weeks):
        end, n = len(weeks) - tail, available - tail
        kept = weeks[:n]
        if tail and kept[-1]["light"]:  # not a lighter week straight before the easy ones that end the plan
            kept[-1] = weeks[n]
        weeks = kept + weeks[end:]
    return weeks, event - timedelta(days=7 * len(weeks))


def _local_day(at: str) -> date:
    return datetime.fromisoformat(at).astimezone().date()


def schedule(state: dict, today: date) -> dict[tuple[int, int], str]:
    """The day of every session still to do: the next training days from today on (from tomorrow when a session was
    already ridden or marked done today). Empty without training days."""
    days, pos = set(state.get("weekdays") or []), current(state)
    if not days or pos is None:
        return {}
    day = today
    if any(not e.get("skipped") and _local_day(e["at"]) == today for e in state["log"][-7:]):
        day += timedelta(days=1)
    if state.get("start_on"):
        day = max(day, date.fromisoformat(state["start_on"]))
    out = {}
    for w, week in enumerate(weeks_of(state)):
        for s in range(len(week["sessions"])):
            if (w, s) < pos:
                continue
            while day.weekday() not in days:
                day += timedelta(days=1)
            out[(w, s)] = day.isoformat()
            day += timedelta(days=1)
    return out


# ---------- progress ----------


def new_state(plan_id: str, ftp: int, days: int | None = None, minutes: int | None = None, *,
              weekdays: list[int] | None = None, event: str | None = None, plan: dict | None = None,
              workouts: dict | None = None, today: date | None = None) -> dict:
    """A plan started now. `plan` and `workouts`: a rider's own plan, and their own workouts in it."""
    custom, plan = plan, plan or PLANS.get(plan_id)
    if plan is None:
        raise KeyError(plan_id)
    today = today or date.today()
    check_dates(weekdays, event, today)
    if weekdays is not None:
        weekdays = sorted(set(weekdays))
        days = len(weekdays)
    check_options(days, minutes)
    weeks, start_on = _written(plan), None
    if event is not None:
        weeks, start = fit_to_event(weeks, date.fromisoformat(event), today)
        start_on = start.isoformat()
        end = weeks[-1]["sessions"]
        if len(end) > 1 and is_test(end[-1], workouts):  # the event takes the place of the last test
            weeks[-1] = {**weeks[-1], "sessions": end[:-1], "focus": "Event week", "about": EVENT_WEEK}
    state = {"plan": plan_id, "started": _now(), "ftp_start": ftp, "week": 0, "session": 0, "rounds": {}, "log": [],
             "options": [{"from_week": 0, "days": days, "minutes": minutes}], "weeks": weeks,
             "weekdays": weekdays, "event": event, "start_on": start_on}
    if custom:
        state["custom"] = {k: plan.get(k, "") for k in ("name", "for", "about")}
        state["workouts"] = dict(workouts or {})
    return state


def set_options(state: dict, days: int | None, minutes: int | None) -> None:
    """New days per week and session length, from the current week on (weeks already ridden stay)."""
    check_options(days, minutes)
    if current(state) is None:
        raise ValueError("the plan is finished")
    week = state["week"]
    state["options"] = [o for o in state.get("options", []) if o["from_week"] < week]
    state["options"].append({"from_week": week, "days": days, "minutes": minutes})
    if state.get("weekdays") and days != len(state["weekdays"]):
        state["weekdays"] = None  # the picked training days no longer fit
    _settle(state)


def set_dates(state: dict, weekdays: list[int] | None, today: date) -> None:
    """Training days from now on (None: no dates). As many sessions a week as days picked, from the current week on."""
    check_dates(weekdays, None, today)
    if current(state) is None:
        raise ValueError("the plan is finished")
    state["weekdays"] = None if weekdays is None else sorted(set(weekdays))
    if weekdays is not None:
        set_options(state, len(state["weekdays"]), options_for(state, state["week"])["minutes"])


def _settle(state: dict) -> None:
    """A week now shorter than what's done of it (fewer days a week): go on with the next week."""
    if current(state) is not None and state["session"] >= len(weeks_of(state)[state["week"]]["sessions"]):
        state["week"], state["session"] = state["week"] + 1, 0


def current(state: dict) -> tuple[int, int] | None:
    """(week, session) of the next session, or None when the plan is finished."""
    if state["week"] >= len(state["weeks"]):
        return None
    return state["week"], state["session"]


def next_workout(state: dict | None) -> str | None:
    pos = current(state) if state else None
    return None if pos is None else weeks_of(state)[pos[0]]["sessions"][pos[1]]


def _round(state: dict, week: int) -> int:
    return state["rounds"].get(str(week), 0)


def _advance(state: dict, entry: dict) -> None:
    """Write down what happened to the current session and move on to the next one, or the next week."""
    week, session = state["week"], state["session"]
    state["log"].append({"week": week, "session": session, "round": _round(state, week), "at": _now(), **entry})
    if session + 1 < len(weeks_of(state)[week]["sessions"]):
        state["session"] += 1
    else:
        state["week"], state["session"] = week + 1, 0


def counts(state: dict, summary: dict) -> str | None:
    """Why a finished ride does not count for the next session, or None when it does."""
    workout_id, own = next_workout(state), state.get("workouts")
    est = summary.get("ftp_estimate") or {}
    tested = est.get("source") in TESTS
    # the session as fitted to the rider's length, or the workout as written; for a test, either FTP test
    if workout_id is None or not (summary.get("workout_id") in (workout_id, base_id(workout_id)) or (is_test(workout_id, own) and tested)):
        return "other"  # a different workout: recorded, not counted
    if summary.get("sim"):
        return "sim"
    if is_test(workout_id, own):
        return None if tested else "short"
    if (summary.get("climb") or {}).get("top"):  # at the top, however fast
        return None
    planned = (summary.get("workout") or {}).get("seconds") or 0
    return None if summary.get("duration", 0) >= COUNTS_FROM * planned else "short"


def record_ride(state: dict, summary: dict) -> bool:
    """Tick off the next session with this ride if it counts. True when it did."""
    if counts(state, summary) is not None:
        return False
    _advance(state, {"ride": summary["id"], "on_target": (summary.get("nerd") or {}).get("on_target_pct")})
    return True


def mark_done(state: dict) -> None:
    """The session was ridden somewhere else (outdoors, another app)."""
    if current(state) is None:
        raise ValueError("the plan is finished")
    _advance(state, {"elsewhere": True})


def skip(state: dict) -> None:
    if current(state) is None:
        raise ValueError("the plan is finished")
    _advance(state, {"skipped": True})


def undo(state: dict) -> None:
    """Take back the last ticked-off or skipped session (the ride itself stays recorded)."""
    if not state["log"]:
        raise ValueError("nothing to undo")
    last = state["log"].pop()
    state["week"], state["session"] = last["week"], last["session"]
    _settle(state)  # the session it ticked off may be gone from a week made shorter since


def repeat_week(state: dict) -> None:
    """Ride the week before the current one again (or the current one, from its start)."""
    pos = current(state)
    if pos is not None and pos[1] > 0:
        week = pos[0]
    elif state["week"] > 0:
        week = state["week"] - 1
    else:
        raise ValueError("nothing to repeat yet")
    state["rounds"][str(week)] = _round(state, week) + 1
    state["week"], state["session"] = week, 0


def _entries(state: dict, week: int) -> dict[int, dict]:
    """This round's log entry per session of a week."""
    r = _round(state, week)
    return {e["session"]: e for e in state["log"] if e["week"] == week and e.get("round", 0) == r}


def _mean(values: list) -> float | None:
    return sum(values) / len(values) if values else None


def suggestion(state: dict, rides: dict | None = None) -> dict | None:
    """What to do about the week just finished, asked once at the start of the next: repeat it (sessions skipped, or
    key sessions off target), or make the next one easier or harder (how the rides felt, and heart rate drift on
    the easy ones). `rides`: the ride list's lines by ride id. Only ever a suggestion."""
    pos = current(state)
    if state["week"] == 0 or (pos is not None and pos[1] > 0):
        return None  # only at the start of a week, about the week just finished
    week = state["week"] - 1
    plan_week = weeks_of(state)[week]
    if plan_week["light"] or state.get("answered") == [week, _round(state, week)]:
        return None
    own = state.get("workouts")
    entries = _entries(state, week).values()
    ids = plan_week["sessions"]
    entries = [e for e in entries if e["session"] < len(ids)]
    skipped = sum(1 for e in entries if e.get("skipped"))
    keys = [e for e in entries if is_key(ids[e["session"]], own) and not is_test(ids[e["session"]], own)]
    avg = _mean([e["on_target"] for e in keys if e.get("on_target") is not None and follows_target(ids[e["session"]], own)])
    if _round(state, week) < MAX_ROUNDS:
        if skipped >= REPEAT_AFTER_SKIPS:
            return {"week": week + 1, "kind": "repeat", "reason": f"{skipped} sessions of week {week + 1} were skipped"}
        if avg is not None and avg < REPEAT_BELOW_ON_TARGET:
            return {"week": week + 1, "kind": "repeat", "reason": f"the key sessions of week {week + 1} were {round(avg)} % on target"}
    if pos is None or not rides:
        return None

    def line(e: dict) -> dict:
        return rides.get(e.get("ride")) or {}

    easy = [e for e in entries if not is_key(ids[e["session"]], own)]
    key_feel = _mean([line(e)["rpe"] for e in keys if line(e).get("rpe")])
    easy_feel = _mean([line(e)["rpe"] for e in easy if line(e).get("rpe")])
    drift = _mean([line(e)["hr_drift_pct"] for e in easy if line(e).get("hr_drift_pct") is not None])
    n, reason, kind = week + 1, None, "easier"
    if key_feel is not None and key_feel >= KEY_TOO_HARD:
        reason = f"the key sessions of week {n} felt {round(key_feel)} out of 10"
    elif easy_feel is not None and easy_feel >= EASY_TOO_HARD:
        reason = f"the easy rides of week {n} felt {round(easy_feel)} out of 10, and they should feel easy"
    elif drift is not None and drift >= DRIFT_HIGH and easy_feel is not None and easy_feel >= KEY_TOO_EASY:
        reason = f"your heart rate rose {round(drift)} % during the easy rides of week {n}"
    elif (keys and not skipped and all(line(e).get("rpe") for e in keys) and key_feel <= KEY_TOO_EASY
          and (drift is None or drift < DRIFT_LOW)):
        kind, reason = "harder", f"the key sessions of week {n} felt only {round(key_feel)} out of 10"
    if reason is None or stepped(state["weeks"][pos[0]], kind) is None:
        return None
    return {"week": n, "kind": kind, "for_week": pos[0] + 1, "reason": reason}


def stepped(week: dict, how: str) -> list[str] | None:
    """A week's sessions one step easier or harder: each interval session by the next one on its ladder, easy rides
    and tests as they are. None when nothing changes, and always for a lighter week."""
    ladder = EASIER if how == "easier" else HARDER
    sessions = [ladder.get(w, w) for w in week["sessions"]]
    return None if week["light"] or sessions == week["sessions"] else sessions


def adjust(state: dict, how: str) -> None:
    """The rider's answer: make the week about to start "easier" or "harder", "keep" it as it is (and stop asking about
    the week before), or put an adjusted week "back" as written."""
    pos = current(state)
    if pos is None:
        raise ValueError("the plan is finished")
    if how == "back":
        change = state.get("adjusted", {}).pop(str(pos[0]), None)
        if change is None:
            raise ValueError("this week is as written")
        state["weeks"][pos[0]]["sessions"] = change["before"]
        _settle(state)
        return
    if pos[1] > 0:
        raise ValueError("this week has already started")
    if how in ("easier", "harder"):
        week = state["weeks"][pos[0]]
        sessions = stepped(week, how)
        if sessions is None:
            raise ValueError(f"this week can't be made {how}")
        adjusted = state.setdefault("adjusted", {})
        before = adjusted.get(str(pos[0]), {}).get("before", week["sessions"])
        adjusted[str(pos[0])] = {"how": how, "before": before}
        week["sessions"] = sessions
    elif how != "keep":
        raise ValueError("easier, harder, keep or back")
    if pos[0] > 0:
        state["answered"] = [pos[0] - 1, _round(state, pos[0] - 1)]


def view(state: dict, ftp: int, today: date | None = None, rides: dict | None = None) -> dict:
    """The plan with each session's status ("done", "elsewhere", "skipped", "next", "todo") for the screen."""
    today = today or date.today()
    info = plan_info(state["plan"], ftp, weeks=weeks_of(state), plan=state.get("custom"), own=state.get("workouts"))
    pos = current(state)
    o = options_for(state, pos[0] if pos else len(info["weeks"]) - 1)
    info["days"], info["minutes"] = o["days"], o["minutes"]
    dates = schedule(state, today)
    done_sessions = total = 0
    for w, week in enumerate(info["weeks"]):
        entries = _entries(state, w)
        week["round"] = _round(state, w)
        week["adjusted"] = state.get("adjusted", {}).get(str(w), {}).get("how")
        for s, session in enumerate(week["sessions"]):
            total += 1
            entry = entries.get(s) if (pos is None or (w, s) < pos) else None
            session["date"] = dates.get((w, s))
            if (w, s) == pos:
                session["status"] = "next"
            elif entry is None:
                session["status"] = "todo"
            else:
                session["status"] = "skipped" if entry.get("skipped") else "elsewhere" if entry.get("elsewhere") else "done"
                session["ride"] = entry.get("ride")
                done_sessions += session["status"] != "skipped"
    nxt = None
    if pos is not None:
        week = info["weeks"][pos[0]]
        nxt = {"week": pos[0] + 1, "weeks": len(info["weeks"]), "session": pos[1] + 1,
               "sessions": len(week["sessions"]), "focus": week["focus"], **week["sessions"][pos[1]]}
    event = state.get("event")
    return {**info, "started": state["started"], "ftp_start": state["ftp_start"], "ftp": ftp, "custom": bool(state.get("custom")),
            "done": done_sessions, "total": total, "finished": pos is None, "next": nxt,
            "weekdays": state.get("weekdays"), "start_on": state.get("start_on"),
            "ends_on": max(dates.values(), default=None),
            "event_date": event, "event_days": (date.fromisoformat(event) - today).days if event else None,
            "event_late": sum(d >= event for d in dates.values()) if event else 0,  # sessions that no longer fit before it
            "suggest": suggestion(state, rides), "can_undo": bool(state["log"]),
            "rides": [e["ride"] for e in state["log"] if e.get("ride")]}


REPORT_EFFORTS = (5, 60, 300, 1200)


def report(state: dict, ftp: int, rows: list[dict]) -> dict:
    """What a plan brought: sessions, time and load of its rides, the FTP and the best efforts of the plan against the
    90 days before it, week by week load, and which plans go on from here. `rows`: the ride list's lines."""
    by_id = {r["id"]: r for r in rows}
    log = state["log"]
    ridden = [by_id[e["ride"]] for e in log if e.get("ride") in by_id]
    start = _local_day(state["started"])
    end = _local_day(log[-1]["at"]) if log else start

    def best(rides: list[dict], seconds: int) -> int | None:
        return round(max(((r.get("bests") or {}).get(str(seconds)) or 0 for r in rides), default=0)) or None

    real = [(r, _local_day(r["started"])) for r in rows if not r.get("sim")]
    before = [r for r, d in real if start - timedelta(days=90) <= d < start]
    during = [r for r, d in real if start <= d <= end]
    feel = _mean([r["rpe"] for r in ridden if r.get("rpe")])
    plan = PLANS.get(state["plan"]) if not state.get("custom") else None
    loads = [round(sum((by_id.get(e.get("ride")) or {}).get("load") or 0 for e in log if e["week"] == w)) for w in range(len(state["weeks"]))]
    return {"started": start.isoformat(), "ended": end.isoformat(), "days": (end - start).days + 1,
            "sessions": {"ridden": sum(1 for e in log if not e.get("skipped") and not e.get("elsewhere")),
                         "elsewhere": sum(1 for e in log if e.get("elsewhere")), "skipped": sum(1 for e in log if e.get("skipped"))},
            "seconds": sum(r.get("duration") or 0 for r in ridden), "load": round(sum(r.get("load") or 0 for r in ridden)),
            "work_kj": round(sum(r.get("work_kj") or 0 for r in ridden)), "feel": None if feel is None else round(feel, 1),
            "ftp_before": state["ftp_start"], "ftp_after": ftp, "week_loads": loads,
            "efforts": [{"seconds": s, "before": best(before, s), "during": best(during, s)} for s in REPORT_EFFORTS],
            "follow": _named((plan or {}).get("next") or {})}


def forget_ride(state: dict, ride_id: str) -> bool:
    """A deleted ride: its session stays done, without a link to the ride. True when the plan changed."""
    changed = False
    for e in state["log"]:
        if e.get("ride") == ride_id:
            del e["ride"]
            changed = True
    return changed


def ride_entry(state: dict, ride_id: str) -> dict | None:
    """Which session a ride ticked off, if any: {"week", "session", "sessions"} (1-based)."""
    for e in state["log"]:
        if e.get("ride") == ride_id:
            weeks = weeks_of(state)
            return {"week": e["week"] + 1, "weeks": len(weeks), "session": e["session"] + 1,
                    "sessions": len(weeks[e["week"]]["sessions"])}
    return None


def choose(goal: str, days: int, experience: str) -> dict:
    """"Help me choose": the plan for a goal, the days a week there are and how much training there has been."""
    if goal not in CHOICES or experience not in EXPERIENCE or not 2 <= days <= 6:
        raise ValueError("answer all three questions")
    plan_id = CHOICES[goal][experience]
    why = PLANS[plan_id]["suits"]
    tight = {"ftp-builder-6", "threshold-6", "vo2-5"}  # two hard days a week and little left without a fourth day
    if days == 2 and experience != "new" and goal not in ("start", "keep"):
        plan_id, why = "upkeep-6", "Two rides a week hold what you have. A third day is what makes it grow."
    elif days == 3 and goal == "ftp" and plan_id in tight:
        plan_id, why = "short-4", "Made for three rides a week, so nothing has to be left out."
    return {"plan": plan_id, "name": PLANS[plan_id]["name"], "why": why, "days": days}


def uses_workout(state: dict | None, workout_id: str) -> bool:
    """Whether a running plan still needs one of the rider's own workouts."""
    return bool(state) and current(state) is not None and workout_id in (state.get("workouts") or {})


@functools.lru_cache(maxsize=1)
def _weeks_before() -> dict:
    """The plans' weeks as they were before a running plan kept its own (up to version 1.6.3)."""
    return json.loads(Path(__file__).with_name("plans_before.json").read_text(encoding="utf-8"))


class PlanStore:
    """The rider's active plan in DATA_DIR/plan.json (none: no file)."""

    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / "plan.json"

    def load(self) -> dict | None:
        """The running plan's state, or None. A state this version can't use counts as no plan."""
        try:
            state = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return None
        if not isinstance(state, dict) or not (state.get("plan") in PLANS or state.get("custom")):
            return None
        if not state.get("weeks"):
            before = _weeks_before().get(state["plan"])
            if before is None:
                return None
            state["weeks"] = [{"focus": focus, "about": "", "light": light, "long": False, "sessions": list(sessions)}
                              for focus, light, sessions in before]
        try:
            _settle(state)  # a plan saved before undo settled itself
            state["log"], state["rounds"], state["started"], state["ftp_start"]  # noqa: B018  all there?
        except (KeyError, IndexError, TypeError, AttributeError):  # a damaged file must not stop the app from starting
            log.warning("%s can't be read; no plan is running", self.path.name)
            return None
        return state

    def save(self, state: dict) -> None:
        write_atomic(self.path, json.dumps(state, indent=2))

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)


# ---------- a rider's own plans ----------
OWN_ID = re.compile(r"^own-[a-z0-9][a-z0-9-]{0,59}$")
MAX_OWN_WEEKS = 24


def validate_own(data: dict, exists) -> dict:
    """A clean copy of a rider's plan, or ValueError in plain words. `exists(workout_id)`: whether it can be ridden."""
    name = str(data.get("name") or "").strip()
    if not 1 <= len(name) <= 60:
        raise ValueError("give the plan a name (up to 60 characters)")
    weeks = data.get("weeks")
    if not isinstance(weeks, list) or not 1 <= len(weeks) <= MAX_OWN_WEEKS:
        raise ValueError(f"a plan needs 1 to {MAX_OWN_WEEKS} weeks")
    clean = []
    for n, week in enumerate(weeks, 1):
        sessions = week.get("sessions") if isinstance(week, dict) else None
        if not isinstance(sessions, list) or not 1 <= len(sessions) <= 7:
            raise ValueError(f"week {n} needs 1 to 7 sessions")
        for w in sessions:
            if not isinstance(w, str) or not exists(w):
                raise ValueError(f"week {n} has a workout that no longer exists")
        clean.append({"focus": str(week.get("focus") or "").strip()[:60] or f"Week {n}", "about": str(week.get("about") or "").strip()[:300],
                      "light": bool(week.get("light")), "sessions": list(sessions)})
    return {"name": name, "for": str(data.get("for") or "").strip()[:120], "about": str(data.get("about") or "").strip()[:300], "weeks": clean}


class OwnPlans:
    """The rider's own plans, one JSON file each in DATA_DIR/plans/."""

    def __init__(self, directory: Path) -> None:
        self.dir = directory

    def _path(self, plan_id: str) -> Path:
        if not OWN_ID.match(plan_id):
            raise KeyError(plan_id)
        return self.dir / f"{plan_id}.json"

    def get(self, plan_id: str) -> dict:
        try:
            return validate_own(json.loads(self._path(plan_id).read_text()), lambda w: True)
        except (OSError, ValueError, AttributeError) as e:
            raise KeyError(plan_id) from e

    def list(self) -> dict[str, dict]:
        """The rider's own plans by id. A damaged file is left out, never deleted."""
        out = {}
        for path in sorted(self.dir.glob("own-*.json")) if self.dir.exists() else []:
            try:
                out[path.stem] = self.get(path.stem)
            except KeyError:
                continue  # a broken file should not hide the rest
        return dict(sorted(out.items(), key=lambda kv: kv[1]["name"].lower()))

    def save(self, data: dict, exists, plan_id: str | None = None) -> str:
        """Check and store a plan; without an id it is a new one. Returns its id."""
        plan = validate_own(data, exists)
        if plan_id is None:
            slug = re.sub(r"[^a-z0-9]+", "-", plan["name"].lower()).strip("-")[:40] or "plan"
            plan_id = f"own-{slug}-{secrets.token_hex(3)}"
        write_atomic(self._path(plan_id), json.dumps(plan, indent=2))
        return plan_id

    def delete(self, plan_id: str) -> None:
        self._path(plan_id).unlink(missing_ok=True)
