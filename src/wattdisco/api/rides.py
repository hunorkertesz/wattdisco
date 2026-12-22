"""Finished rides: the list, summaries, comparisons and exports."""

import asyncio

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response

from wattdisco.api.common import compare_csv, finished_ride
from wattdisco.core import fit_import, plans
from wattdisco.ride import Ride


def add_routes(app: FastAPI, ride: Ride) -> None:
    @app.get("/api/rides/{ride_id}/plan")
    async def ride_plan(ride_id: str):
        """What this ride did for the plan: the session it ticked off, or why it did not count."""
        if ride.plan is None:
            return None
        summary = await asyncio.to_thread(ride.store.summary, finished_ride(ride, ride_id))
        entry = plans.ride_entry(ride.plan, ride_id)
        view = plans.view(ride.plan, ride.settings.ftp)
        # why it did not count only makes sense for the ride that just ended, against the session still next
        reason = plans.counts(ride.plan, summary) if not entry and ride_id == ride.last_ride_id else None
        return {"counted": entry, "reason": reason, "next": view["next"], "finished": view["finished"],
                "name": view["name"]}

    @app.get("/api/rides")
    async def list_rides(include_sim: bool = False):
        # Finished rides only: the one being recorded has no summary yet. The history is real rides;
        # include_sim=true adds the latest simulated ride, for pages that open "the last ride".
        rows = await asyncio.to_thread(ride.store.list, exclude=ride.ride_id, include_sim=include_sim)
        planned = {e["ride"] for e in (ride.plan or {}).get("log", []) if e.get("ride")}
        out = []
        for row in rows:  # copies: the store keeps its rows between calls
            row = {**row, "plan": row["id"] in planned}  # ticked off a session of the running plan
            if row["id"] in ride.uploading:  # an upload in progress is only known in memory
                row["strava"] = {**ride.uploading[row["id"]], "url": None}
            out.append(row)
        return out

    @app.get("/api/climbs/{workout_id}/times")
    async def climb_times(workout_id: str):
        """Every real ride up this climb that reached the top, fastest first (simulated rides never count)."""
        return await asyncio.to_thread(ride.best_climb_rides, workout_id)

    @app.get("/api/rides/{ride_id}/summary")
    async def ride_summary(ride_id: str):
        return await asyncio.to_thread(ride.store.summary, finished_ride(ride, ride_id))

    @app.get("/api/rides/{ride_id}/reserve")
    async def ride_reserve(ride_id: str):
        """How close the ride came to empty (W' balance), with the critical power the rider had then; or why not."""
        def build() -> dict:
            return ride.store.reserve(ride_id, ride.store.list(exclude=ride.ride_id))
        finished_ride(ride, ride_id)
        return await asyncio.to_thread(build)

    @app.get("/api/rides/{ride_id}/compare")
    async def finished_compare(ride_id: str, power: str | None = None, hr: str | None = None):
        """A finished ride's sensor comparison; `power` / `hr` pick the reference source."""
        return await asyncio.to_thread(ride.store.compare_snapshot, finished_ride(ride, ride_id), {"power": power, "hr": hr})

    @app.get("/api/rides/{ride_id}/sensors")
    async def ride_sensors(ride_id: str, power: str | None = None, hr: str | None = None):
        """The full sensor comparison of a finished ride; `power` / `hr` pick source A."""
        return await asyncio.to_thread(ride.store.sensors, finished_ride(ride, ride_id), {"power": power, "hr": hr})

    @app.post("/api/rides/{ride_id}/import-fit")
    async def ride_import_fit(ride_id: str, request: Request):
        """A .fit from a bike computer that recorded the same ride, as one more source in the sensor comparison.
        The file comes as the request body (no form library needed), its name in X-Filename."""
        data = await request.body()
        try:
            return await asyncio.to_thread(ride.store.import_fit, finished_ride(ride, ride_id), data, request.headers.get("x-filename", ""))
        except fit_import.FitImportError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

    @app.delete("/api/rides/{ride_id}/import-fit")
    async def ride_remove_import(ride_id: str):
        await asyncio.to_thread(ride.store.remove_import, finished_ride(ride, ride_id))
        return {"ok": True}

    @app.get("/api/rides/{ride_id}/compare.csv")
    async def finished_compare_csv(ride_id: str, power: str | None = None, hr: str | None = None):
        text = await asyncio.to_thread(ride.store.compare_csv, finished_ride(ride, ride_id), {"power": power, "hr": hr})
        return compare_csv(text, ride_id)

    @app.get("/api/rides/{ride_id}/export.csv")
    async def ride_csv(ride_id: str):
        text = await asyncio.to_thread(ride.store.csv, finished_ride(ride, ride_id))
        return Response(text, media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="wattdisco-{ride_id}.csv"'})

    @app.get("/api/rides/{ride_id}/export.fit")
    async def ride_fit(ride_id: str):
        try:
            path = await asyncio.to_thread(ride.store.fit_path, finished_ride(ride, ride_id))
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        return FileResponse(path, media_type="application/vnd.ant.fit", filename=f"wattdisco-{ride_id}.fit")
