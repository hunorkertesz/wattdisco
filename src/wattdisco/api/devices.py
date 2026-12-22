"""Devices: scan, connect, roles, zero offset, calibration."""

import asyncio

from fastapi import FastAPI, HTTPException

from wattdisco.api.models import AutoConnectIn, RolesIn
from wattdisco.ride import Ride


def add_routes(app: FastAPI, ride: Ride) -> None:
    # ---------- devices ----------

    @app.get("/api/diagnostics")
    async def get_diagnostics():
        """Plain text for a bug report (the Copy diagnostics button); nothing is sent anywhere."""
        return {"text": await asyncio.to_thread(ride.diagnostics)}

    @app.get("/api/devices")
    async def get_devices():
        return ride.device_list()

    @app.post("/api/scan")
    async def scan():
        ride.source.scan()
        return {"scanning": True}

    def device_call(fn, *args):
        try:
            fn(*args)
        except KeyError as e:
            raise HTTPException(status_code=404, detail=f"unknown device {e}") from e
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return ride.device_list()

    @app.post("/api/devices/{device_id}/connect")
    async def connect_device(device_id: str):
        return device_call(ride.source.connect, device_id)

    @app.post("/api/devices/{device_id}/disconnect")
    async def disconnect_device(device_id: str):
        return device_call(ride.source.disconnect, device_id)

    @app.post("/api/devices/{device_id}/role")
    async def device_roles(device_id: str, body: RolesIn):
        return device_call(ride.set_roles, device_id, set(body.roles))

    @app.post("/api/devices/{device_id}/calibrate")
    async def calibrate(device_id: str):
        try:
            return ride.start_calibration(device_id)
        except ValueError as e:
            raise HTTPException(409, str(e)) from e

    @app.get("/api/calibration")
    async def calibration():
        return ride.calibration() or {"stage": None}

    @app.post("/api/devices/{device_id}/zero-offset")
    async def zero_offset(device_id: str):
        try:
            return await ride.zero_offset(device_id)
        except KeyError as e:
            raise HTTPException(status_code=404, detail=f"unknown device {e}") from e
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e

    @app.put("/api/devices/auto-connect")
    async def auto_connect(body: AutoConnectIn):
        ride.known.auto_connect = body.enabled
        await asyncio.to_thread(ride.known.save)
        return ride.device_list()
