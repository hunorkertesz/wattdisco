"""The live sensor comparison."""


from fastapi import FastAPI, HTTPException

from wattdisco.api.common import compare_csv
from wattdisco.api.models import ReferenceIn
from wattdisco.ride import Ride


def add_routes(app: FastAPI, ride: Ride) -> None:
    # ---------- sensor comparison ----------
    # It runs with the ride on its own; a finished ride's comparison is rebuilt from its file.

    @app.get("/api/compare")
    async def get_compare():
        return ride.bench_snapshot()

    @app.post("/api/compare/reference")
    async def compare_reference(body: ReferenceIn):
        try:
            ride.bench.set_reference(body.kind, body.id)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return ride.bench_snapshot()

    @app.get("/api/compare/export.csv")
    async def live_compare_csv():
        return compare_csv(ride.bench.to_csv(), ride.bench.ride_id)
