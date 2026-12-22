"""Workouts and climbs: the library, the editor, imports."""

import asyncio
import json

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse

from wattdisco.api.models import WorkoutFileIn, WorkoutIn, WorkoutTextIn
from wattdisco.core import plans, workout_text
from wattdisco.core.climb import Profile
from wattdisco.core.climb_import import ClimbFileError, import_climb
from wattdisco.core.workout_import import WorkoutFileError, import_workout
from wattdisco.core.workouts import (
    CATEGORIES,
    DEFAULT_WORKOUT_ID,
    KINDS,
    PHASE_DEFAULTS,
    describe,
)
from wattdisco.ride import Ride


def add_routes(app: FastAPI, ride: Ride) -> None:
    # ---------- workouts ----------

    def workout_info(spec: dict) -> dict:
        info = {**spec, **describe(spec, ride.settings.ftp), "ftp": ride.settings.ftp}
        if spec.get("climb"):  # its one phase is as long as the estimate; the profile draws the preview
            profile = Profile.from_segments(spec["climb"]["segments"])
            info["phases"] = [{**spec["phases"][0], "seconds": info["seconds"]}]
            info["profile"] = profile.points()
            info["length"] = round(profile.length, 1)
            info["ascent"] = round(profile.total_ascent, 1)
        return info

    @app.get("/api/workouts")
    async def list_workouts(include: str | None = None):
        specs = await asyncio.to_thread(ride.workouts.list)
        # a plan session fitted to a length is made on the fly: list it when it is picked or asked for
        listed = {s["id"] for s in specs}
        for extra in dict.fromkeys(x for x in (ride.workout_id, include) if x and x not in listed):
            try:
                specs.append(await asyncio.to_thread(ride.workouts.get, extra))
            except (KeyError, ValueError):
                pass
        defaults = {k: dict(zip(("seconds", "pct", "pct_end", "cadence"), PHASE_DEFAULTS[k])) for k in KINDS}
        # a long list of plain values: sent as it is, without FastAPI walking through every phase first
        return JSONResponse({"selected": ride.workout_id, "ftp": ride.settings.ftp, "phase_defaults": defaults,
                             "categories": [{"id": k, "label": v} for k, v in CATEGORIES.items()],
                             "workouts": [workout_info(s) for s in specs]})

    @app.get("/api/workouts/{workout_id}")
    async def get_workout_spec(workout_id: str):
        try:
            return workout_info(await asyncio.to_thread(ride.workouts.get, workout_id))
        except (KeyError, ValueError) as e:
            raise HTTPException(status_code=404, detail="no such workout") from e

    @app.post("/api/workouts")
    async def create_workout(body: WorkoutIn):
        try:
            workout_id = await asyncio.to_thread(ride.workouts.save, body.model_dump())
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return workout_info(await asyncio.to_thread(ride.workouts.get, workout_id))

    @app.post("/api/workouts/from-text")
    async def workout_from_text(body: WorkoutTextIn):
        """The editor's "As text" box: phases in % FTP from what was typed, and notes on what was limited."""
        try:
            phases, notes = workout_text.from_text(body.text[:20_000], ride.settings.ftp)
        except workout_text.WorkoutTextError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return {"phases": phases, "notes": notes}

    @app.post("/api/workouts/to-text")
    async def workout_to_text(body: WorkoutTextIn):
        """The workout in the editor, written as text (repeats folded), to edit in the "As text" box."""
        try:
            return {"text": workout_text.to_text(body.phases or [])}
        except (KeyError, TypeError, ValueError) as e:
            raise HTTPException(status_code=400, detail="those phases can't be written as text") from e

    @app.post("/api/workouts/import")
    async def import_workout_file(body: WorkoutFileIn):
        """A .zwo, .erg or .mrc file, saved as one of the rider's own workouts."""
        def run() -> tuple[dict, list[str]]:
            spec, notes = import_workout(body.filename, body.text, ride.settings.ftp)
            return ride.workouts.get(ride.workouts.save(spec)), notes

        try:
            spec, notes = await asyncio.to_thread(run)
        except WorkoutFileError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return {"workout": workout_info(spec), "notes": notes}

    @app.post("/api/climbs/import")
    async def import_climb_file(body: WorkoutFileIn):
        """A .gpx file, saved as one of the rider's own climbs (distance and gradients only, no positions)."""
        def run() -> tuple[dict, list[str]]:
            spec, notes = import_climb(body.filename, body.text)
            return ride.workouts.get(ride.workouts.save(spec)), notes

        try:
            spec, notes = await asyncio.to_thread(run)
        except ClimbFileError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return {"workout": workout_info(spec), "notes": notes}

    @app.put("/api/workouts/{workout_id}")
    async def save_workout(workout_id: str, body: WorkoutIn):
        try:
            new_id = await asyncio.to_thread(ride.workouts.save, body.model_dump(), workout_id)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        spec = await asyncio.to_thread(ride.workouts.get, new_id)
        if plans.uses_workout(ride.plan, new_id):  # the running plan shows the workout as it is now
            state = json.loads(json.dumps(ride.plan))
            state["workouts"][new_id] = spec
            await asyncio.to_thread(ride.save_plan, state)
        if new_id == ride.workout_id and not ride.active:
            ride.use_workout(new_id, spec)
        return workout_info(spec)

    @app.delete("/api/workouts/{workout_id}")
    async def delete_workout(workout_id: str):
        if plans.uses_workout(ride.plan, workout_id):
            raise HTTPException(status_code=409, detail="your training plan uses this workout: end the plan first")
        try:
            await asyncio.to_thread(ride.workouts.delete, workout_id)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        if ride.workout_id == workout_id and not ride.active:
            ride.use_workout(DEFAULT_WORKOUT_ID)
        return {"deleted": workout_id}

    @app.post("/api/workouts/{workout_id}/select")
    async def select_workout(workout_id: str):
        if ride.active:
            raise HTTPException(status_code=409, detail="a ride is running")
        try:
            ride.use_workout(workout_id, await asyncio.to_thread(ride.workouts.get, workout_id))
        except (KeyError, ValueError) as e:
            raise HTTPException(status_code=404, detail="no such workout") from e
        text = json.dumps(ride.hello())
        await asyncio.gather(*(ride._send(ws, text) for ws in list(ride.clients)))
        return {"selected": workout_id}
