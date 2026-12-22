"""Settings and the zones they give."""


from fastapi import FastAPI, HTTPException

from wattdisco.api.models import SettingsIn
from wattdisco.config import (
    FTP_RANGE,
    HR_METHODS,
    hr_zones,
    zones,
)
from wattdisco.ride import Ride


def add_routes(app: FastAPI, ride: Ride) -> None:
    @app.get("/api/settings")
    async def get_settings():
        return ride.settings.to_dict()

    @app.get("/api/zones")
    async def get_zones(ftp: int):
        """Zones for any FTP, so the settings page can preview before saving."""
        if not FTP_RANGE[0] <= ftp <= FTP_RANGE[1]:
            raise HTTPException(status_code=400, detail=f"FTP must be between {FTP_RANGE[0]} and {FTP_RANGE[1]} W")
        return zones(ftp)

    @app.get("/api/hr-zones")
    async def get_hr_zones(method: str, reference: int):
        """HR zones for a method and reference heart rate, so the zones page can preview."""
        if method not in HR_METHODS:
            raise HTTPException(status_code=400, detail=f"method must be one of {list(HR_METHODS)}")
        lo, hi = HR_METHODS[method]["range"]
        if not lo <= reference <= hi:
            raise HTTPException(status_code=400, detail=f"{HR_METHODS[method]['label']} must be between {lo} and {hi} bpm")
        return hr_zones(method, reference)

    @app.put("/api/settings")
    async def put_settings(body: SettingsIn):
        fields = ("ftp", "weight_kg", "hr_method", "max_hr", "lthr", "auto_pause", "sound", "units", "setup_done", "favourites")
        change = {k: getattr(body, k) for k in fields if getattr(body, k) is not None}
        source = body.ftp_source if body.ftp_source in ("ramp", "20min", "best20") else "manual"
        ride_id = body.ride_id if source != "manual" and body.ride_id and ride.store.exists(body.ride_id) else None
        try:  # keep the Strava preferences, change only what was sent
            settings = await ride.change_settings(change, source=source, ride_id=ride_id)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return settings.to_dict()
