"""What several route modules share."""

from datetime import datetime

from fastapi import HTTPException
from fastapi.responses import Response

from wattdisco.ride import Ride


def finished_ride(ride: Ride, ride_id: str) -> str:
    """The id of a ride that can be opened: 404 when it does not exist, 409 while it is still running."""
    if not ride.store.exists(ride_id):
        raise HTTPException(status_code=404, detail="no such ride")
    if ride_id == ride.ride_id:
        raise HTTPException(status_code=409, detail="ride is still running")
    return ride_id


def compare_csv(text: str, ride_id: str | None) -> Response:
    """A sensor comparison as a CSV download."""
    stamp = ride_id or datetime.now().strftime("%Y%m%d-%H%M%S")
    return Response(text, media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="wattdisco-compare-{stamp}.csv"'})
