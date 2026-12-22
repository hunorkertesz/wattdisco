"""Strava: sign in, options, uploads."""

import asyncio
import logging
from urllib.parse import urlencode

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import RedirectResponse

from wattdisco.api.common import finished_ride
from wattdisco.api.models import StravaOptions, UploadIn
from wattdisco.export.strava import SPORT_TYPES, StravaError
from wattdisco.ride import Ride, default_description, default_title

log = logging.getLogger(__name__)


def add_routes(app: FastAPI, ride: Ride) -> None:
    # ---------- Strava ----------

    def strava_status() -> dict:
        s = ride.settings
        return {**ride.strava.status(), "auto_upload": s.strava_auto_upload,
                "sport_type": s.strava_sport_type, "private": s.strava_private}

    @app.get("/api/strava/status")
    async def get_strava_status():
        return await asyncio.to_thread(strava_status)

    @app.get("/api/strava/connect")
    async def strava_connect(request: Request, return_to: str = "/upload.html"):
        try:
            url = ride.strava.authorize_url(str(request.url_for("strava_callback")), return_to)
        except StravaError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        return RedirectResponse(url)

    @app.get("/api/strava/callback", name="strava_callback")
    async def strava_callback(state: str = "", code: str = "", scope: str = "", error: str = ""):
        def back(page: str, **params) -> RedirectResponse:
            sep = "&" if "?" in page else "?"
            return RedirectResponse(f"{page}{sep}{urlencode(params)}")

        if error:  # the rider pressed "Cancel" on Strava
            return back(ride.strava._states.pop(state, "/upload.html"), strava="denied")
        try:
            return_to = await asyncio.to_thread(ride.strava.finish_sign_in, code, state, scope)
        except StravaError as e:
            return back("/upload.html", strava="error", message=str(e))
        except Exception:
            log.exception("Strava sign-in failed")
            return back("/upload.html", strava="error", message="Strava sign-in failed, please try again")
        return back(return_to, strava="connected")

    @app.post("/api/strava/disconnect")
    async def strava_disconnect():
        await asyncio.to_thread(ride.strava.disconnect)
        return await asyncio.to_thread(strava_status)

    @app.put("/api/strava/options")
    async def strava_options(body: StravaOptions):
        if body.sport_type is not None and body.sport_type not in SPORT_TYPES:
            raise HTTPException(status_code=400, detail=f"activity type must be one of {list(SPORT_TYPES)}")
        sent = {"strava_auto_upload": body.auto_upload, "strava_sport_type": body.sport_type or None,
                "strava_private": body.private}
        await ride.change_settings({k: v for k, v in sent.items() if v is not None})
        return await asyncio.to_thread(strava_status)

    @app.get("/api/rides/{ride_id}/upload")
    async def ride_upload_status(ride_id: str):
        finished_ride(ride, ride_id)
        if ride_id in ride.uploading:
            return ride.uploading[ride_id]
        return await asyncio.to_thread(ride.store.upload_status, ride_id)

    @app.post("/api/rides/{ride_id}/upload")
    async def ride_upload(ride_id: str, body: UploadIn):
        finished_ride(ride, ride_id)
        if not ride.strava.connected:
            raise HTTPException(status_code=409, detail="connect Strava first")
        if body.sport_type not in SPORT_TYPES:
            raise HTTPException(status_code=400, detail=f"activity type must be one of {list(SPORT_TYPES)}")
        summary = await asyncio.to_thread(ride.store.summary, ride_id)
        if summary.get("sim") and not body.allow_sim:
            raise HTTPException(status_code=409, detail="this is a simulated ride")
        if not summary["duration"]:
            raise HTTPException(status_code=409, detail="ride too short to upload")
        try:
            ride.start_upload(ride_id, body.model_dump(exclude={"allow_sim"}))
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        # remember the choices for next time and for auto-upload
        await ride.change_settings({"strava_sport_type": body.sport_type, "strava_private": body.private})
        return {"state": "uploading"}

    @app.get("/api/rides/{ride_id}/description")
    async def ride_description(ride_id: str):
        summary = await asyncio.to_thread(ride.store.summary, finished_ride(ride, ride_id))
        return {"name": default_title(summary), "description": default_description(summary, ride.settings.units)}
