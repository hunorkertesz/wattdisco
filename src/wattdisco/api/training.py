"""Progress across rides, the home band and the training plan."""

import asyncio
import json
from collections.abc import Callable
from datetime import date, datetime, timedelta

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse

from wattdisco.api.models import PlanIn, PlanOptionsIn
from wattdisco.core import plans, progress
from wattdisco.ride import Ride


def plan_view(ride: Ride, days: int | None = None, minutes: int | None = None) -> dict:
    # shortest plan first: by weeks, then by riding time; previews tailored to days and length
    infos = sorted((plans.plan_info(p, ride.settings.ftp, days, minutes) for p in plans.PLANS),
                   key=lambda i: (len(i["weeks"]), i["seconds"]))
    return {"plans": infos, "groups": [{"id": k, **v} for k, v in plans.GROUPS.items()],
            "active": plans.view(ride.plan, ride.settings.ftp) if ride.plan else None}


def add_routes(app: FastAPI, ride: Ride) -> None:
    # ---------- progress across rides ----------

    @app.get("/api/progress")
    async def get_progress():
        """Fitness, fatigue and form, the power curve, records, FTP history and the power sources over weeks."""
        def build() -> dict:
            rows = ride.store.list(exclude=ride.ride_id)
            today = date.today()
            return {
                "fitness": progress.fitness(rows, today),
                "curve": {"all": progress.power_curve(rows),
                          "90": progress.power_curve(rows, today - timedelta(days=90)),
                          "28": progress.power_curve(rows, today - timedelta(days=28))},
                "ftp": ride.ftp_entries(),
                "sensors": (trend := progress.sensor_trend(rows)),
                "drift": progress.sensor_drift(trend, ride.serviced()),
                "cp": progress.critical_power(rows, ride.settings.ftp, today),
                "climbs": progress.best_climbs(rows),
                "records": progress.records(rows),
                "weight_kg": ride.settings.weight_kg,
                "ftp_now": ride.settings.ftp,
                "rides": len(rows),  # real rides: none yet, and the screen explains what will show
            }

        return await asyncio.to_thread(build)

    @app.get("/api/home")
    async def home():
        """The TRAIN home band: this week (or the plan's week), today's form and the last ride."""
        def build() -> dict:
            rows = ride.store.list(exclude=ride.ride_id)
            today = date.today()
            recent = [r for r in rows if datetime.fromisoformat(r["started"]).astimezone().date() > today - timedelta(days=7)]
            plan = None
            if ride.plan:
                v = plans.view(ride.plan, ride.settings.ftp)
                if v["next"]:
                    week = v["weeks"][v["next"]["week"] - 1]["sessions"]
                    plan = {"name": v["name"], "week": v["next"]["week"], "weeks": v["next"]["weeks"],
                            "week_done": sum(x["status"] in ("done", "elsewhere") for x in week), "week_sessions": len(week)}
                else:
                    plan = {"name": v["name"], "finished": True}
            last = rows[0] if rows else None
            return {
                "week": {"rides": len(recent), "seconds": sum(r.get("duration") or 0 for r in recent),
                         "load": round(sum(r.get("load") or 0 for r in recent))},
                "form": progress.fitness(rows, today)["now"],
                "last": last and {k: last.get(k) for k in ("id", "name", "started", "duration", "load", "avg_power")},
                "plan": plan,
                "sensors": progress.sensor_drift(progress.sensor_trend(rows), ride.serviced()),
            }

        return await asyncio.to_thread(build)

    @app.get("/api/critical-power")
    async def get_critical_power():
        """CP and W' from the best 3–20 min of the last 90 days, next to the FTP."""
        def build() -> dict:
            return progress.critical_power(ride.store.list(exclude=ride.ride_id), ride.settings.ftp)

        return await asyncio.to_thread(build)

    @app.get("/api/ftp-history")
    async def get_ftp_history():
        return await asyncio.to_thread(ride.ftp_entries)

    # ---------- training plan ----------

    async def change_plan(change: Callable[[dict], None]) -> dict:
        if ride.plan is None:
            raise HTTPException(status_code=409, detail="no training plan is running")
        state = json.loads(json.dumps(ride.plan))  # a copy: a refused change leaves the plan as it was
        try:
            change(state)
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        await asyncio.to_thread(ride.save_plan, state)
        return plan_view(ride)

    def options_or_400(days: int | None, minutes: int | None) -> None:
        try:
            plans.check_options(days, minutes)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

    @app.get("/api/plans")
    async def get_plans(days: int | None = None, minutes: int | None = None):
        options_or_400(days, minutes)
        return JSONResponse(await asyncio.to_thread(plan_view, ride, days, minutes))  # plain values, sent as they are

    @app.post("/api/plan")
    async def start_plan(body: PlanIn):
        options_or_400(body.days, body.minutes)
        try:
            state = plans.new_state(body.plan, ride.settings.ftp, body.days, body.minutes)
        except KeyError as e:
            raise HTTPException(status_code=404, detail="no such plan") from e
        await asyncio.to_thread(ride.save_plan, state)
        return plan_view(ride)

    @app.delete("/api/plan")
    async def end_plan():
        await asyncio.to_thread(ride.save_plan, None)
        return plan_view(ride)

    @app.put("/api/plan/options")
    async def plan_options(body: PlanOptionsIn):
        """New days per week and session length, from the current week on."""
        options_or_400(body.days, body.minutes)
        return await change_plan(lambda s: plans.set_options(s, body.days, body.minutes))

    @app.post("/api/plan/skip")
    async def plan_skip():
        return await change_plan(plans.skip)

    @app.post("/api/plan/done")
    async def plan_done():
        """The next session was ridden somewhere else."""
        return await change_plan(plans.mark_done)

    @app.post("/api/plan/undo")
    async def plan_undo():
        return await change_plan(plans.undo)

    @app.post("/api/plan/repeat")
    async def plan_repeat():
        return await change_plan(plans.repeat_week)

    @app.get("/api/plan/next")
    async def plan_next():
        """The plan's next session for the ready screen, or null without a plan."""
        return plans.view(ride.plan, ride.settings.ftp)["next"] if ride.plan else None
