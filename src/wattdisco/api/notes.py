"""Deleting a ride and undoing it, and how it felt."""

import asyncio
import json

from fastapi import FastAPI, HTTPException

from wattdisco.api.common import finished_ride
from wattdisco.api.models import NotesIn
from wattdisco.core import plans
from wattdisco.core.recorder import RIDE_ID
from wattdisco.ride import Ride


def add_routes(app: FastAPI, ride: Ride) -> None:
    @app.delete("/api/rides/{ride_id}")
    async def ride_delete(ride_id: str):
        await asyncio.to_thread(ride.store.delete, finished_ride(ride, ride_id))
        if ride.plan is not None:
            state = json.loads(json.dumps(ride.plan))
            if plans.forget_ride(state, ride_id):
                await asyncio.to_thread(ride.save_plan, state)
        if ride.interrupted and ride.interrupted["id"] == ride_id:  # nothing left to continue
            ride.interrupted = None
        if ride.last_ride_id == ride_id:
            ride.last_ride_id = None
        if ride.review_id == ride_id:
            await asyncio.to_thread(ride.set_review, None)
        return {"deleted": ride_id}

    @app.post("/api/rides/{ride_id}/restore")
    async def ride_restore(ride_id: str):
        """Undo a delete: the ride comes back from deleted/ (kept there for a week)."""
        if not RIDE_ID.match(ride_id) or not await asyncio.to_thread(ride.store.restore, ride_id):
            raise HTTPException(status_code=404, detail="nothing to restore")
        return {"restored": ride_id}

    @app.get("/api/rides/{ride_id}/notes")
    async def ride_notes(ride_id: str):
        return await asyncio.to_thread(ride.store.notes, finished_ride(ride, ride_id))

    @app.put("/api/rides/{ride_id}/notes")
    async def ride_set_notes(ride_id: str, body: NotesIn):
        try:
            return await asyncio.to_thread(ride.store.set_notes, finished_ride(ride, ride_id), body.rpe, body.note)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
