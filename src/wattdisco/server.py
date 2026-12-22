"""FastAPI app: serves the pages in wattdisco/web, pushes live state over a WebSocket, takes commands back.

The browser is only a view. The ride engine is in ride.py, the rules in core/, and the routes in api/, one
module per area.
"""

import asyncio
import contextlib
import json
import logging

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import RedirectResponse

from wattdisco.api import (
    compare,
    data,
    devices,
    notes,
    rides,
    settings,
    strava,
    training,
    workouts,
)
from wattdisco.api.files import SameSiteOnly, WebFiles
from wattdisco.api.models import MainSensors, RideStartIn, Smoothing
from wattdisco.config import (
    WEB_DIR,
)
from wattdisco.core.updates import Updates
from wattdisco.core.workouts import (
    describe,
)
from wattdisco.ride import Ride

log = logging.getLogger(__name__)


def create_app(ride: Ride, warm: bool = False, local_only: bool = False, updates: Updates | None = None) -> FastAPI:
    """`warm`: work out the workout and plan numbers in the background at start, so the first visit to
    Ready, the plans or the editor does not wait for them (the app and `serve` do; tests need not).
    `local_only`: the server listens on this computer only, so refuse any other host name (SameSiteOnly)."""

    def warm_up() -> None:
        try:
            ride.store.list()  # every ride's history line (about 30 ms a ride the first time): History, Progress
            for spec in ride.workouts.list():  # and the TRAIN home band then open at once
                describe(spec, ride.settings.ftp)
            training.plan_view(ride)
        except Exception:  # only a head start: a page still works it out itself
            log.exception("could not prepare the workout list")

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI):
        task = asyncio.create_task(ride.run())
        warming = asyncio.create_task(asyncio.to_thread(warm_up)) if warm else None
        try:
            yield
        finally:
            task.cancel()
            await asyncio.gather(task, *([warming] if warming else []), return_exceptions=True)

    app = FastAPI(title="Watt Disco", lifespan=lifespan)
    app.state.ride = ride
    app.add_middleware(SameSiteOnly, local_only=local_only)

    @app.get("/", include_in_schema=False)
    async def index():
        # Start-up flow: launch -> connect -> (sensors) -> ready -> workout. Mid-ride, straight back in.
        return RedirectResponse("/workout.html" if ride.active else "/launch.html")

    # pages renamed: Settings is now Zones, the test bench is now Compare
    def moved(new: str):
        return lambda: RedirectResponse(new)

    for old, new in (("/settings.html", "/zones.html"), ("/testbench.html", "/compare.html")):
        app.add_api_route(old, moved(new), include_in_schema=False)

    @app.get("/train", include_in_schema=False)
    async def train():
        # the running ride, else the finished ride not yet discarded or uploaded, else the ready screen
        if ride.active:
            return RedirectResponse("/workout.html")
        if ride.review_id and ride.store.exists(ride.review_id):
            return RedirectResponse(f"/summary.html?ride={ride.review_id}")
        return RedirectResponse("/ready.html")

    @app.post("/api/ride/review/done")
    async def review_done():
        """The rider is done with the last ride's summary: TRAIN goes to the ready screen again."""
        await asyncio.to_thread(ride.set_review, None)
        return {"review_id": None}

    @app.get("/api/state")
    async def get_state():
        return ride.state()

    @app.get("/api/workout")
    async def get_workout():
        return ride.hello()["workout"]

    @app.post("/api/main-sensors")
    async def set_main_sensors(body: MainSensors):
        try:
            if body.power:
                ride.session.set_main_power(body.power)
            if body.hr:
                ride.session.set_main_hr(body.hr)
        except (KeyError, ValueError) as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return {"main_power_id": ride.session.main_power_id, "main_hr_id": ride.session.main_hr_id}

    @app.post("/api/smoothing")
    async def set_smoothing(body: Smoothing):
        try:
            ride.session.set_smoothing(body.value)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return {"smoothing": ride.session.smoothing}

    @app.post("/api/ride/start")
    async def ride_start(body: RideStartIn | None = None):
        body = body or RideStartIn()
        try:
            ride.check_can_start()
            if body.workout_id:
                ride.use_workout(body.workout_id, await asyncio.to_thread(ride.workouts.get, body.workout_id))
            ride_id = ride.start_ride(mode=body.mode, smoothing=body.smoothing, power_source=body.power_source,
                                      ease=body.ease, wait_for_pedal=body.wait_for_pedal, difficulty=body.difficulty)
        except KeyError as e:
            raise HTTPException(status_code=404, detail=f"unknown workout or device {e}") from e
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        text = json.dumps(ride.hello())
        await asyncio.gather(*(ride._send(ws, text) for ws in list(ride.clients)))
        return {"id": ride_id}

    @app.post("/api/ride/continue")
    async def ride_continue():
        """Continue the ride the app never stopped (after a crash), where it was."""
        try:
            ride_id = ride.continue_ride()
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        text = json.dumps(ride.hello())
        await asyncio.gather(*(ride._send(ws, text) for ws in list(ride.clients)))
        return {"id": ride_id}

    @app.post("/api/ride/interrupted/save")
    async def ride_interrupted_save():
        """Keep the interrupted ride as it is: it gets its end, summary and .fit, and TRAIN shows it."""
        ride_id = await asyncio.to_thread(ride.save_interrupted)
        if ride_id is None:
            raise HTTPException(status_code=404, detail="no interrupted ride")
        return {"id": ride_id}

    @app.post("/api/ride/pause")
    async def ride_pause():
        try:
            ride.pause()
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        return ride.state()["ride"]

    @app.post("/api/ride/resume")
    async def ride_resume():
        try:
            ride.resume()
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        return ride.state()["ride"]

    @app.post("/api/ride/stop")
    async def ride_stop():
        try:
            return {"id": await ride.stop_ride()}
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e

    devices.add_routes(app, ride)
    data.add_routes(app, ride, updates)
    compare.add_routes(app, ride)
    workouts.add_routes(app, ride)
    training.add_routes(app, ride)
    rides.add_routes(app, ride)
    strava.add_routes(app, ride)
    notes.add_routes(app, ride)
    settings.add_routes(app, ride)

    @app.websocket("/ws")
    async def ws(websocket: WebSocket):
        await websocket.accept()
        await websocket.send_text(json.dumps(ride.hello()))
        ride.clients.add(websocket)
        try:
            while True:
                try:
                    msg = await websocket.receive_json()
                except ValueError:  # not JSON: ignored, the screen stays connected
                    continue
                if not isinstance(msg, dict):
                    continue
                if msg.get("cmd") == "watch_compare":  # per-browser, so handled here
                    (ride.compare_clients.add if msg.get("value") else ride.compare_clients.discard)(websocket)
                    continue
                try:
                    ride.command(msg)
                except (KeyError, ValueError, TypeError) as e:  # a command with missing or wrong values
                    await websocket.send_text(json.dumps({"type": "error", "message": str(e)}))
        except WebSocketDisconnect:
            pass
        finally:
            ride.clients.discard(websocket)
            ride.compare_clients.discard(websocket)

    app.mount("/", WebFiles(directory=WEB_DIR, html=True), name="web")
    return app
