from datetime import date

import pytest

from wattdisco.core import plans
from wattdisco.core.workouts import BUILTIN


def ride(workout_id, ride_id="r1", seconds=None, sim=False, on_target=95.0, ftp_source=None):
    planned = sum(p["seconds"] for p in BUILTIN[workout_id]["phases"])
    return {"id": ride_id, "workout_id": workout_id, "sim": sim, "duration": planned if seconds is None else seconds,
            "workout": {"seconds": planned}, "nerd": {"on_target_pct": on_target},
            "ftp_estimate": {"source": ftp_source, "ftp": 260} if ftp_source else None}


def state(plan_id="short-4"):
    return plans.new_state(plan_id, 250)


def session(s, week, n):
    return plans.PLANS[s["plan"]]["weeks"][week]["sessions"][n]


@pytest.mark.parametrize("plan_id", list(plans.PLANS))
def test_plans_use_builtins_and_follow_the_training_logic(plan_id):
    plan = plans.PLANS[plan_id]
    weeks = plan["weeks"]
    for week in weeks:
        assert all(w in BUILTIN for w in week["sessions"])
        key = [w for w in week["sessions"] if plans.is_key(w)]
        assert len(key) <= 3  # mostly easy
        for a, b in zip(week["sessions"], week["sessions"][1:]):  # never two hard days written back to back
            assert not (plans.is_key(a) and plans.is_key(b) and BUILTIN[b].get("test") is None), (a, b)
    # test, train, retest
    assert plans.is_test(weeks[0]["sessions"][0]) and (plan.get("ends") == "event" or plans.is_test(weeks[-1]["sessions"][-1]))
    assert weeks[-1]["light"]

    assert 0.2 <= (loads := [w["load"] for w in plans.plan_info(plan_id, 250)["weeks"]])[-1] / max(loads) <= 0.5  # a taper, not a stop
    easy = [w for week in weeks for w in week["sessions"] if not plans.is_key(w)]
    assert max(easy.count(w) for w in set(easy)) <= max(4, 0.6 * len(easy))  # not the same easy ride over and over
    for text in ("suits", "needs", "expect", "for", "about"):
        assert plan[text]
    assert plan["instead"] and plan["next"] and {*plan["instead"], *plan["next"]} <= set(plans.PLANS)
    assert all(week["about"] for week in weeks)
    info = plans.plan_info(plan_id, 250)
    load = [w["load"] for w in info["weeks"]]  # tests left out
    for n in range(1, len(weeks) - 1):
        if weeks[n]["light"]:
            assert load[n] <= 0.6 * load[n - 1]  # a real lighter week
        elif not weeks[n - 1]["light"] and n > 1:
            assert load[n - 1] <= load[n] <= 1.15 * load[n - 1]  # progressive, never a big jump


def test_next_session_and_ticking_off():
    s = state()
    assert plans.current(s) == (0, 0) and plans.next_workout(s) == "ftp-ramp-test"
    assert plans.counts(s, ride("ftp-ramp-test", ftp_source="ramp")) is None
    assert plans.record_ride(s, ride("ftp-ramp-test", ftp_source="ramp"))
    assert plans.current(s) == (0, 1)
    v = plans.view(s, 250)
    assert [x["status"] for x in v["weeks"][0]["sessions"]] == ["done", "next", "todo"]
    assert v["weeks"][0]["sessions"][0]["ride"] == "r1" and v["done"] == 1 and v["total"] == 12
    assert v["next"]["workout_id"] == "endurance-45" and v["next"]["week"] == 1 and v["next"]["session"] == 2
    assert plans.ride_entry(s, "r1") == {"week": 1, "weeks": 4, "session": 1, "sessions": 3}


@pytest.mark.parametrize(("summary", "reason"), [
    (ride("sweet-spot-4x8"), "other"),  # a different workout is recorded, not counted
    (ride("ftp-ramp-test", sim=True, ftp_source="ramp"), "sim"),
    (ride("ftp-ramp-test"), "short"),  # a test without a result
])
def test_rides_that_do_not_count(summary, reason):
    s = state()
    assert plans.counts(s, summary) == reason
    assert not plans.record_ride(s, summary) and plans.current(s) == (0, 0)


def test_a_ride_needs_most_of_the_workout():
    s = state()
    plans.skip(s)
    planned = ride("endurance-45")["duration"]
    assert plans.counts(s, ride("endurance-45", seconds=int(planned * 0.7))) == "short"
    assert plans.counts(s, ride("endurance-45", seconds=int(planned * 0.85))) is None


def test_skip_elsewhere_undo_and_finish():
    s = state()
    plans.skip(s)
    plans.mark_done(s)
    assert plans.current(s) == (0, 2)
    statuses = [x["status"] for x in plans.view(s, 250)["weeks"][0]["sessions"]]
    assert statuses == ["skipped", "elsewhere", "next"]
    plans.undo(s)
    assert plans.current(s) == (0, 1)
    while plans.current(s) is not None:
        plans.mark_done(s)
    v = plans.view(s, 250)
    assert v["finished"] and v["next"] is None and v["done"] == 11  # 12 sessions, the first skipped
    with pytest.raises(ValueError):
        plans.skip(s)


def test_undo_after_fewer_days_a_week_goes_on_with_the_next_week():
    s = plans.new_state("comeback-6", 250)  # 4 sessions in week 1
    plans.skip(s)
    plans.skip(s)
    plans.skip(s)
    plans.set_options(s, 2, None)  # week 1 now has 2 sessions, 3 are done: on with week 2
    assert plans.current(s) == (1, 0)
    plans.undo(s)  # the third session of week 1 is gone from the shorter week
    assert plans.current(s) == (1, 0) and len(s["log"]) == 2
    assert plans.next_workout(s) is not None and plans.view(s, 250)["next"]["week"] == 2


def test_a_plan_saved_past_the_end_of_its_week_loads(tmp_path):
    s = plans.new_state("comeback-6", 250, days=2)
    s["session"] = 3  # saved by a version before undo settled itself
    store = plans.PlanStore(tmp_path)
    store.save(s)
    loaded = store.load()
    assert plans.current(loaded) == (1, 0) and plans.next_workout(loaded) is not None


def test_a_bad_week_suggests_repeating_it():
    s = state()
    plans.skip(s)
    plans.skip(s)
    assert plans.suggestion(s) is None  # still inside the week
    plans.mark_done(s)
    assert plans.suggestion(s) == {"week": 1, "kind": "repeat", "reason": "2 sessions of week 1 were skipped"}
    plans.repeat_week(s)
    assert plans.current(s) == (0, 0) and s["rounds"] == {"0": 1}
    assert [x["status"] for x in plans.view(s, 250)["weeks"][0]["sessions"]] == ["next", "todo", "todo"]


def test_key_sessions_off_target_suggest_repeating():
    s = state()
    plans.mark_done(s)  # week 2 holds two key sessions
    plans.mark_done(s)
    plans.mark_done(s)
    for n in range(3):
        workout_id = session(s, 1, n)
        assert plans.record_ride(s, ride(workout_id, f"w2-{n}", on_target=80.0 if plans.is_key(workout_id) else 99.0))
    assert plans.suggestion(s)["reason"] == "the key sessions of week 2 were 80 % on target"


def test_no_suggestion_after_good_or_light_weeks():
    s = state()
    for _ in range(3):
        plans.mark_done(s)
    assert plans.suggestion(s) is None
    s = state()
    while plans.current(s) != (3, 2):
        plans.mark_done(s)
    plans.skip(s)
    assert plans.suggestion(s) is None  # finished, and the last week is light


def test_store(tmp_path):
    store = plans.PlanStore(tmp_path)
    assert store.load() is None
    s = state()
    store.save(s)
    assert store.load() == s
    (tmp_path / "plan.json").write_text('{"plan": "gone"}')
    assert store.load() is None
    store.clear()
    assert not (tmp_path / "plan.json").exists()


def test_sessions_carry_their_breakdown():
    first = plans.plan_info("short-4", 250)["weeks"][0]["sessions"][2]
    assert first["workout_id"] == "sweet-spot-4x8" and first["text"].startswith("4 × 8 MIN")
    assert first["phases"][0]["kind"] == "warmup" and set(first["phases"][0]) == {"kind", "seconds", "pct", "pct_end"}


def test_a_deleted_ride_leaves_its_session_done():
    s = state()
    plans.record_ride(s, ride("ftp-ramp-test", "r1", ftp_source="ramp"))
    assert plans.forget_ride(s, "r1") and not plans.forget_ride(s, "r1")
    first = plans.view(s, 250)["weeks"][0]["sessions"][0]
    assert first["status"] == "done" and first.get("ride") is None and plans.ride_entry(s, "r1") is None


@pytest.mark.parametrize("plan_id", list(plans.PLANS))
def test_tailored_plans_keep_the_training_logic(plan_id):
    light = [w["light"] for w in plans.PLANS[plan_id]["weeks"]]
    for days in (None, 2, 3, 5, 7):
        for minutes in (None, 45, 75, 120):
            weeks = plans.plan_info(plan_id, 250, days, minutes)["weeks"]
            assert weeks[0]["sessions"][0]["test"]
            assert weeks[-1]["sessions"][-1]["test"] or plans.PLANS[plan_id].get("ends") == "event"  # test, train, retest
            if days:
                assert all(len(w["sessions"]) == days for w in weeks)
            load = [w["load"] for w in weeks]
            for n in range(1, len(weeks) - 1):
                if light[n]:
                    assert load[n] <= 0.75 * load[n - 1], (days, minutes, load)  # a lighter week stays lighter


def test_tailor_week_days_and_length():
    week = plans.PLANS["ftp-builder-6"]["weeks"][1]  # sweet spot 4x8, endurance, sweet spot 3x12, endurance 90
    assert plans.tailor_week(week, days=2) == ["sweet-spot-4x8", "sweet-spot-3x12"]  # easy rides go first
    assert plans.tailor_week(week, days=1 + 4)[-1] in plans.FILLERS
    fitted = plans.tailor_week(week, minutes=45)
    assert fitted[0] == "sweet-spot-4x8--45m" and all(w.endswith("--45m") for w in fitted)
    test_week = plans.PLANS["ftp-builder-6"]["weeks"][6]
    assert plans.tailor_week(test_week, days=5, minutes=90)[-1] == "ftp-ramp-test"  # the test stays last, as written
    with pytest.raises(ValueError):
        plans.check_options(1, None)
    with pytest.raises(ValueError):
        plans.check_options(None, 50)


def test_options_apply_from_the_current_week_and_a_fitted_ride_counts():
    s = plans.new_state("short-4", 250, days=3, minutes=60)
    plans.mark_done(s)
    nxt = plans.next_workout(s)
    assert nxt == "endurance-45--60m"
    assert plans.counts(s, ride("endurance-45", seconds=3600) | {"workout_id": nxt, "workout": {"seconds": 3600}}) is None
    assert plans.counts(s, ride("endurance-45")) is None  # the workout as written counts too
    plans.mark_done(s)
    plans.set_options(s, days=2, minutes=None)  # week 1 now has 2 sessions, 2 are done: on to week 2
    assert plans.current(s) == (1, 0) and plans.next_workout(s) == "sweet-spot-4x8"
    v = plans.view(s, 250)
    assert v["days"] == 2 and v["minutes"] is None and len(v["weeks"][0]["sessions"]) == 2  # from the current week on
    plans.set_options(s, days=4, minutes=45)  # a later change leaves the weeks before it alone
    assert len(plans.view(s, 250)["weeks"][0]["sessions"]) == 2 and len(plans.view(s, 250)["weeks"][1]["sessions"]) == 4


def test_every_plan_has_a_difficulty():
    for plan_id, plan in plans.PLANS.items():
        info = plans.plan_info(plan_id, 250)
        assert info["level"] in plans.LEVELS and info["level_name"] == plans.LEVELS[info["level"]]
        assert info["level_zone"] in (2, 3, 4, 5) and plan["level_why"]
    assert plans.PLANS["base-8"]["level"] < plans.PLANS["vo2-5"]["level"]  # easiest and hardest


def test_plans_come_in_five_groups_of_several():
    assert len(plans.GROUPS) == 5
    for plan_id, plan in plans.PLANS.items():
        assert plan["group"] in plans.GROUPS, plan_id
        assert plans.plan_info(plan_id, 250)["group"] == plan["group"]
    for group in plans.GROUPS:
        assert sum(p["group"] == group for p in plans.PLANS.values()) >= 3, group


def written(plan_id, week):
    return plans._written(plans.PLANS[plan_id])[week - 1]


def test_fewer_days_keep_the_long_ride():
    assert plans.tailor_week(written("long-rides-8", 6), days=3) == ["sweet-spot-2x20", "tempo-4x12", "endurance-2h"]
    assert plans.tailor_week(written("long-rides-8", 6), days=2) == ["sweet-spot-2x20", "endurance-2h"]
    assert plans.tailor_week(written("base-8", 6), days=2) == ["tempo-2x20", "endurance-2h"]
    assert plans.tailor_week(written("base-8", 8), days=2) == ["openers-40", "ftp-ramp-test"]


def test_sprint_weeks_are_not_judged_by_time_on_target():
    s = plans.new_state("sprint-4", 250)
    for _ in range(4):
        plans.mark_done(s)
    for n in range(4):
        assert plans.record_ride(s, ride(session(s, 1, n), f"s{n}", on_target=45.0))
    assert plans.suggestion(s) is None
    assert plans.follows_target("vo2-4x4") and not plans.follows_target("vo2-30-30") and not plans.follows_target("climb-alpe-dhuez")


def test_either_ftp_test_counts_for_a_test_session():
    s = state()
    assert plans.counts(s, ride("ftp-20-min-test", ftp_source="20min")) is None
    assert plans.counts(s, ride("ftp-20-min-test")) == "other"  # no result: another workout
    plans.mark_done(s)
    assert plans.counts(s, ride("ftp-20-min-test", ftp_source="20min")) == "other"  # not the endurance ride


def test_a_climb_counts_at_the_top_however_fast():
    s = plans.new_state("climbing-6", 250)
    while plans.next_workout(s) != "climb-alpe-dhuez":
        plans.mark_done(s)
    done = {"id": "c", "workout_id": "climb-alpe-dhuez", "duration": 2600, "workout": {"seconds": 5600}, "climb": {"top": True}}
    assert plans.counts(s, done) is None and plans.counts(s, {**done, "climb": {"top": False}}) == "short"
    climb = plans.view(s, 250)["next"]
    assert climb["key"] and climb["seconds"] > 3600 and climb["phases"][0]["seconds"] == climb["seconds"]


def finish_week(s, rides, key_feel, easy_feel, drift=4.0):
    week = plans.current(s)[0]
    for n, workout_id in enumerate(plans.weeks_of(s)[week]["sessions"]):
        ride_id = f"w{week}-{n}"
        assert plans.record_ride(s, ride(workout_id, ride_id, ftp_source="ramp" if plans.is_test(workout_id) else None))
        rides[ride_id] = {"rpe": key_feel if plans.is_key(workout_id) else easy_feel, "hr_drift_pct": drift}


@pytest.mark.parametrize(("key_feel", "easy_feel", "drift", "kind"), [
    (9.5, 3, 4, "easier"), (7, 7, 4, "easier"), (7, 5, 12, "easier"), (4, 2, 3, "harder"), (7, 3, 4, None), (4, 2, 8, None)])
def test_how_the_rides_felt_suggests_an_easier_or_harder_week(key_feel, easy_feel, drift, kind):
    s, rides = plans.new_state("ftp-builder-6", 250), {}
    finish_week(s, rides, 7, 3)
    finish_week(s, rides, key_feel, easy_feel, drift)
    hint = plans.suggestion(s, rides)
    assert (hint and hint["kind"]) == kind
    if kind:
        assert hint["for_week"] == 3 and hint["week"] == 2
        before = plans.weeks_of(s)[2]["sessions"]
        plans.adjust(s, kind)
        after = plans.weeks_of(s)[2]["sessions"]
        assert after != before and plans.suggestion(s, rides) is None
        load = [plans.plan_info("x", 250, weeks=[{**s["weeks"][2], "sessions": w}], plan={"name": "x", "level": 1})["weeks"][0]["load"]
                for w in (before, after)]
        assert (load[1] < load[0]) == (kind == "easier")
        assert plans.view(s, 250)["weeks"][2]["adjusted"] == kind
        plans.adjust(s, "back")
        assert plans.weeks_of(s)[2]["sessions"] == before


def test_keep_as_it_is_stops_asking():
    s, rides = plans.new_state("ftp-builder-6", 250), {}
    finish_week(s, rides, 7, 3)
    finish_week(s, rides, 10, 3)
    plans.adjust(s, "keep")
    assert plans.suggestion(s, rides) is None
    with pytest.raises(ValueError):
        plans.adjust(s, "back")


def test_ladders_only_use_built_ins():
    for ladder in (plans.EASIER, plans.HARDER):
        assert {*ladder, *ladder.values()} <= set(BUILTIN)


def test_training_days_give_each_session_a_date():
    monday = date(2026, 11, 2)
    s = plans.new_state("short-4", 250, weekdays=[1, 3, 5], today=monday)
    dates = [x["date"] for x in plans.view(s, 250, monday)["weeks"][0]["sessions"]]
    assert dates == ["2026-11-03", "2026-11-05", "2026-11-07"]
    # three days missed: everything moves along, nothing is late
    assert plans.view(s, 250, date(2026, 11, 6))["next"]["date"] == "2026-11-07"
    plans.set_dates(s, [0, 2], monday)
    v = plans.view(s, 250, monday)
    assert v["days"] == 2 and v["weeks"][1]["sessions"][0]["date"] == "2026-11-09" and len(v["weeks"][1]["sessions"]) == 2
    plans.set_options(s, 4, None)  # another number of days: the picked days no longer fit
    assert plans.view(s, 250, monday)["next"]["date"] is None


def test_an_event_date_shortens_the_plan_or_starts_it_later():
    today = date(2026, 11, 2)
    s = plans.new_state("event-8", 250, event="2027-03-07", weekdays=[1, 3, 5, 6], today=today)
    v = plans.view(s, 250, today)
    assert len(v["weeks"]) == 8 and v["start_on"] == "2027-01-10" and v["event_late"] == 0
    assert "2027-02-28" <= v["ends_on"] < "2027-03-07" and v["next"]["date"] == "2027-01-10"
    s = plans.new_state("event-8", 250, event="2026-12-14", today=today)  # six weeks: the build is cut, never the taper
    weeks = plans.view(s, 250, today)["weeks"]
    assert [w["light"] for w in weeks] == [False] * 4 + [True, True]
    s = plans.new_state("ftp-builder-6", 250, event="2026-12-28", today=today)
    assert not plans.is_test(s["weeks"][-1]["sessions"][-1]) and s["weeks"][-1]["focus"] == "Event week"
    for bad in ("2026-11-09", "2026-11-01", "soon"):
        with pytest.raises(ValueError):
            plans.new_state("event-8", 250, event=bad, today=today)


def test_every_answer_leads_to_a_plan():
    for goal in plans.GOALS:
        for experience in plans.EXPERIENCE:
            for days in range(2, 7):
                assert plans.choose(goal, days, experience)["plan"] in plans.PLANS
    assert plans.choose("ftp", 3, "trained")["plan"] == "short-4" and plans.choose("ftp", 2, "some")["plan"] == "upkeep-6"
    with pytest.raises(ValueError):
        plans.choose("ftp", 3, "")


def test_report_compares_before_and_after():
    s = state()
    s["started"] = "2026-11-02T08:00:00+00:00"
    rows = [{"id": "old", "started": "2026-10-20T10:00:00+00:00", "bests": {"300": 280, "1200": 240}, "load": 50},
            {"id": "r1", "started": "2026-11-03T10:00:00+00:00", "bests": {"300": 300}, "load": 60, "duration": 1800, "work_kj": 400, "rpe": 8}]
    assert plans.record_ride(s, ride("ftp-ramp-test", "r1", ftp_source="ramp"))
    s["log"][0]["at"] = "2026-11-03T10:40:00+00:00"
    plans.skip(s)
    s["log"][1]["at"] = "2026-11-04T10:40:00+00:00"
    r = plans.report(s, 262, rows)
    assert r["sessions"] == {"ridden": 1, "elsewhere": 0, "skipped": 1} and r["days"] == 3 and r["load"] == 60
    assert (r["ftp_before"], r["ftp_after"], r["feel"], r["week_loads"]) == (250, 262, 8, [60, 0, 0, 0])
    assert r["efforts"][2] == {"seconds": 300, "before": 280, "during": 300} and r["efforts"][3]["during"] is None
    assert r["follow"][0]["name"] == "Sweet spot"


def test_a_plan_from_before_the_weeks_were_kept_goes_on(tmp_path):
    (tmp_path / "plan.json").write_text(
        '{"plan": "ftp-builder-6", "started": "2026-10-01T08:00:00+00:00", "ftp_start": 240, "week": 5, "session": 2, "rounds": {}, "log": []}')
    s = plans.PlanStore(tmp_path).load()
    assert len(s["weeks"]) == 6 and plans.next_workout(s) == "ftp-ramp-test"  # its six weeks, not today's seven


def test_own_plans(tmp_path):
    store = plans.OwnPlans(tmp_path / "plans")
    mine = {"id": "my-ride-ab12cd", "name": "My ride", "category": "custom",
            "phases": [{"kind": "threshold", "seconds": 1200, "pct": 1.0, "pct_end": None, "cadence": None}]}
    own = {mine["id"]: mine}
    data = {"name": " My plan ", "weeks": [{"focus": "", "sessions": ["endurance-45", mine["id"]]}, {"focus": "Test", "light": True, "sessions": ["ftp-ramp-test"]}]}
    plan_id = store.save(data, lambda w: w in BUILTIN or w in own)
    plan = store.get(plan_id)
    assert plan["name"] == "My plan" and plan["weeks"][0]["focus"] == "Week 1" and list(store.list()) == [plan_id]
    s = plans.new_state(plan_id, 250, plan=plan, workouts=own)
    plans.PlanStore(tmp_path).save(s)
    s = plans.PlanStore(tmp_path).load()
    v = plans.view(s, 250)
    assert v["custom"] and v["weeks"][0]["sessions"][1]["name"] == "My ride" and v["weeks"][0]["sessions"][1]["key"]
    assert plans.uses_workout(s, mine["id"]) and not plans.uses_workout(s, "endurance-45")
    for bad in ({"name": ""}, {"weeks": []}, {"weeks": [{"sessions": []}]}, {"weeks": [{"sessions": ["gone"]}]}, {"weeks": ["x"]}):
        with pytest.raises(ValueError):
            store.save({**data, **bad}, lambda w: w in BUILTIN)
    with pytest.raises(KeyError):
        store.get("../plan")
    store.delete(plan_id)
    assert store.list() == {}
