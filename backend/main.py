"""FastAPI application for the Lift Off backend."""

import json
import os
from typing import Any, Optional

from fastapi import Body, Depends, FastAPI, HTTPException, Path, Query
from fastapi.middleware.cors import CORSMiddleware

from backend.auth import current_user
from backend.auth import router as auth_router
from backend.db import get_connection, init_db
from backend.search_routes import router as search_router
from backend.services.API_calling import (
    get_coordinates,
    get_historical_weather,
    ConfigurationError,
)


app = FastAPI(title="Lift Off API")

init_db()
app.include_router(search_router)
app.include_router(auth_router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        origin.strip()
        for origin in os.getenv(
            "CORS_ORIGINS",
            "http://localhost:5173,https://lift-off.tech",
        ).split(",")
        if origin.strip()
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict[str, str]:
    """Return a simple status response for server checks."""
    return {"status": "ok"}


@app.get("/weather")
def weather(
    start_date: str,
    end_date: str,
    location: Optional[str] = None,
    lat: Optional[float] = Query(default=None, ge=-90, le=90),
    lon: Optional[float] = Query(default=None, ge=-180, le=180),
) -> dict[str, Any]:
    """Find a location and return its historical daily weather."""
    try:
        if (lat is None) != (lon is None):
            raise HTTPException(
                status_code=400,
                detail="lat and lon must be provided together.",
            )

        if lat is not None and lon is not None:
            coordinates = {
                "name": location or "Requested coordinates",
                "latitude": lat,
                "longitude": lon,
            }
        else:
            if not location:
                raise HTTPException(
                    status_code=400,
                    detail="Provide location or both lat and lon.",
                )
            coordinates = get_coordinates(location)
            if coordinates is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"Location not found: {location}",
                )

        latitude = coordinates["latitude"]
        longitude = coordinates["longitude"]
        if not isinstance(latitude, (int, float)) or not isinstance(
            longitude, (int, float)
        ):
            raise RuntimeError("Location did not include valid coordinates.")

        weather_data = get_historical_weather(
            latitude,
            longitude,
            start_date,
            end_date,
        )
    except HTTPException:
        raise
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except ConfigurationError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except RuntimeError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error

    return {
        "location": coordinates,
        "weather": weather_data,
    }

@app.get("/trips")
def list_trips(user: dict = Depends(current_user)) -> list[dict[str, Any]]:
    """Return the logged-in user's trips, newest first."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT data FROM trips WHERE user_id = ? ORDER BY updated_at DESC",
            (user["id"],),
        ).fetchall()
    return [json.loads(row["data"]) for row in rows]


@app.put("/trips/{trip_id}")
def save_trip(
    trip_id: str = Path(min_length=1, max_length=100),
    trip: dict[str, Any] = Body(...),
    user: dict = Depends(current_user),
) -> dict[str, str]:
    """Create or update one of the logged-in user's trips."""
    with get_connection() as conn:
        existing = conn.execute(
            "SELECT user_id FROM trips WHERE id = ?", (trip_id,)
        ).fetchone()
        if existing is not None and existing["user_id"] != user["id"]:
            raise HTTPException(status_code=409, detail="That trip id is already taken.")
        conn.execute(
            """
            INSERT INTO trips (id, data, user_id) VALUES (?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                data = excluded.data,
                updated_at = CURRENT_TIMESTAMP
            """,
            (trip_id, json.dumps(trip), user["id"]),
        )
    return {"id": trip_id}

    
@app.delete("/trips/{trip_id}")
def delete_trip(trip_id: str, user: dict = Depends(current_user)) -> dict[str, str]:
    """Delete one of the logged-in user's trips."""
    with get_connection() as conn:
        conn.execute(
            "DELETE FROM trips WHERE id = ? AND user_id = ?", (trip_id, user["id"])
        )
    return {"id": trip_id}