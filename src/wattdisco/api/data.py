"""About, new versions, pictures, backup and restore, demo mode."""

import asyncio
from datetime import date
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response

from wattdisco import __version__
from wattdisco.api.models import DemoIn, UpdateIn
from wattdisco.core import backup
from wattdisco.core.updates import Updates
from wattdisco.ride import MAX_PICTURE, PICTURE_NAME, Ride


def add_routes(app: FastAPI, ride: Ride, updates: Updates | None) -> None:
    @app.get("/api/about")
    async def about():
        """The About screen: which app this is and its version."""
        return {"version": __version__, "app": "desktop"}

    @app.get("/api/update")
    async def get_update():
        """A newer version, if there is one (core/updates.py). Off with simulated sensors and in tests."""
        return {"supported": False, "available": None} if updates is None else await asyncio.to_thread(updates.status)

    @app.put("/api/update")
    async def put_update(body: UpdateIn):
        if updates is None:
            raise HTTPException(status_code=404, detail="this app doesn't look for new versions")
        await asyncio.to_thread(updates.set_on, body.on)
        return await asyncio.to_thread(updates.status)

    # ---------- pictures: saved into one folder, never a Save dialog (nothing pops up during a ride) ----------

    @app.post("/api/pictures")
    async def save_picture(request: Request):
        """A PNG the page made (body), named in X-Filename (wattdisco-….png), saved into the pictures folder."""
        name = request.headers.get("x-filename", "")
        if not PICTURE_NAME.match(name):
            raise HTTPException(status_code=400, detail="not a Watt Disco picture name")
        data = await request.body()
        if len(data) > MAX_PICTURE or not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise HTTPException(status_code=400, detail="not a picture")

        def write() -> Path:
            folder = ride.pictures_dir
            folder.mkdir(parents=True, exist_ok=True)
            path, n = folder / name, 2
            while path.exists():  # never over an earlier picture
                path = folder / f"{name[:-4]}-{n}.png"
                n += 1
            tmp = path.with_suffix(".png.part")
            tmp.write_bytes(data)
            tmp.replace(path)
            return path

        try:
            path = await asyncio.to_thread(write)
        except OSError as e:
            raise HTTPException(status_code=500, detail=f"could not save: {e.strerror or e}") from e
        return {"path": str(path), "name": path.name, "folder": str(ride.pictures_dir)}

    @app.get("/api/pictures/folder")
    async def pictures_folder():
        return {"path": str(ride.pictures_dir)}

    @app.get("/api/data-folder")
    async def data_folder():
        """Where the rides, workouts and settings live, for the About screen."""
        return {"path": str(ride.data_dir)}

    # ---------- backup and restore (core/backup.py) ----------

    @app.get("/api/backup")
    async def get_backup():
        """Rides, workouts, settings, FTP history and plan as one .zip (no Strava sign-in, no device ids)."""
        data = await asyncio.to_thread(backup.make_backup, ride.data_dir, __version__)
        name = f"wattdisco-backup-{date.today().isoformat()}.zip"
        return Response(data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.post("/api/restore")
    async def post_restore(request: Request):
        """A backup .zip as the request body; the data as it was is kept in backups/ first."""
        if ride.active:
            raise HTTPException(status_code=409, detail="End the ride first")
        data = await request.body()
        try:
            return await ride.restore(data)
        except backup.BackupError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except OSError as e:
            raise HTTPException(status_code=500, detail=f"could not restore: {e.strerror or e}") from e

    # ---------- demo mode ----------

    @app.put("/api/demo")
    async def demo(body: DemoIn):
        """Demo mode: simulated sensors instead of Bluetooth, to try the app without a trainer."""
        try:
            await ride.set_demo(body.on)
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        return ride.device_list()
