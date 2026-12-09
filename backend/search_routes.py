import os
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, Field

from backend.services import ai_weights
from backend.services.API_calling import ConfigurationError
from backend.services.algorith import (
    DEFAULT_TOP_N,
    clean_category,
    get_weights,
    rank_activities,
    rank_flights,
    rank_restaurants,
    rank_stays,
)
from backend.services.providers import get_provider

router = APIRouter()

DATE_PATTERN = r"^\d{4}-\d{2}-\d{2}$"
MAX_ITEMS = 500


def provider_call(response: Response, method: str, **kwargs: Any) -> list[dict[str, Any]]:
    """Run a search on the chosen provider and say which one answered (header)."""
    provider = get_provider()
    response.headers["X-Data-Source"] = provider.name
    source = {"X-Data-Source": provider.name}
    try:
        return getattr(provider, method)(**kwargs)
    except ConfigurationError as error:    # also a RuntimeError, so it goes first
        raise HTTPException(status_code=503, detail=str(error), headers=source) from error
    except RuntimeError as error:          # includes ProviderError
        raise HTTPException(status_code=502, detail=str(error), headers=source) from error


@router.get("/flights")
def search_flights(
    response: Response,
    origin: str = Query(min_length=1, max_length=100),
    destination: str = Query(min_length=1, max_length=100),
    date: str = Query(pattern=DATE_PATTERN),
    direction: str = Query("outbound", max_length=20),
) -> list[dict[str, Any]]:
    """Flight options from the chosen provider (sample = empty). Header X-Data-Source says which."""
    return provider_call(response, "search_flights", origin=origin,
                         destination=destination, date=date, direction=direction)


@router.get("/stays")
def search_stays(
    response: Response,
    destination: str = Query(min_length=1, max_length=100),
    check_in: str = Query(pattern=DATE_PATTERN),
    check_out: str = Query(pattern=DATE_PATTERN),
    travelers: int = Query(1, ge=1, le=9),
) -> list[dict[str, Any]]:
    """Stay options from the chosen provider (sample = empty). Header X-Data-Source says which."""
    return provider_call(response, "search_stays", destination=destination,
                         check_in=check_in, check_out=check_out, travelers=travelers)


@router.get("/data-source")
def data_source() -> dict[str, str]:
    """Which data the backend is using right now: travel provider and weights source."""
    return {
        "travel": get_provider().name,
        "weights": "ai" if os.getenv("ANTHROPIC_API_KEY", "").strip() else "preset",
    }


# --- ranking ------------------------------------------------------------------

class TripInfo(BaseModel):
    """Trip details that may go to the AI. No names, emails or login data."""

    destination: Optional[str] = Field(None, max_length=100)
    days: Optional[int] = Field(None, ge=1, le=365)
    travelers: Optional[int] = Field(None, ge=1, le=20)
    budget: Optional[float] = Field(None, ge=0, le=1e9, allow_inf_nan=False)


class RankBase(BaseModel):
    """Fields every rank route shares."""

    budget: float = Field(le=1e9, allow_inf_nan=False,
                          description="The budget for THIS category, not the trip total.")
    mode: str = Field("balanced", max_length=20,
                      description='Preset: "cheapest", "balanced" or "nicest".')
    weights: Optional[dict[str, Any]] = Field(
        None, description='Optional custom weights for this category, e.g. {"price": 0.3, "rating": 0.7}. '
        "Overrides mode and request_text. Cleaned before use.")
    request_text: Optional[str] = Field(
        None, max_length=ai_weights.MAX_TEXT_CHARS,
        description="Optional free text about the trip. If set (and no weights), an AI suggests "
        "weights, blended with the preset. Falls back to the preset on any problem.")
    trip: Optional[TripInfo] = None
    sort_by: str = Field("score", max_length=20, description='"score", "price" or "rating".')
    top_n: int = Field(DEFAULT_TOP_N, ge=1, le=100)


class RankStaysRequest(RankBase):
    """What the frontend sends to have its stays ranked."""

    stays: list[dict[str, Any]] = Field(
        max_length=MAX_ITEMS,
        description="Stay listings. Each needs pricePerNight; rating is optional.")
    nights: int = Field(le=365, description="Number of nights.")


class RankFlightsRequest(RankBase):
    flights: list[dict[str, Any]] = Field(
        max_length=MAX_ITEMS,
        description="Flights. Each needs price; stops, durationMin and via.layoverMin are optional.")


class RankActivitiesRequest(RankBase):
    activities: list[dict[str, Any]] = Field(max_length=MAX_ITEMS)
    interests: list[str] = Field(default_factory=list, max_length=20)


class RankRestaurantsRequest(RankBase):
    restaurants: list[dict[str, Any]] = Field(
        max_length=MAX_ITEMS, description="Restaurants. priceLevel is 1-4.")
    interests: list[str] = Field(default_factory=list, max_length=20)


def resolve_weights(req: RankBase, category: str) -> tuple[dict[str, float], str, Optional[dict]]:
    """
    Weights to use for one category.
    Returns (weights actually used, source, weights to hand the ranker or None for the preset).
    source: "custom" (caller sent weights), "ai", or "preset".
    """
    if req.weights is not None:
        used = clean_category(req.weights, category)
        return used, "custom", req.weights
    if req.request_text:
        trip = req.trip.model_dump() if req.trip else None
        full, source = ai_weights.weights_for_request(req.request_text, trip, req.mode)
        if source == "ai":
            return full[category], "ai", full[category]
    return get_weights(req.mode, category), "preset", None


def ranked_response(results: list, warning: Optional[str], used: dict, source: str) -> dict[str, Any]:
    return {"results": results, "warning": warning, "weights": used, "weights_source": source}


@router.post("/stays/rank")
def rank_stays_route(req: RankStaysRequest) -> dict[str, Any]:
    """
    Rank stays the frontend already has (split by job: the backend ranks,
    the frontend planner picks one and builds the days).

    Returns:
        results: the top stays, best first, each with a "score" (0..1) added
        warning: None, or a short message the UI can show
                 (e.g. nothing fit the budget, so the closest options are shown)
        weights: the stays weights actually used, after cleaning
        weights_source: "custom", "ai" or "preset"
    """
    used, source, given = resolve_weights(req, "stays")
    results, warning = rank_stays(
        req.stays, budget=req.budget, nights=req.nights, mode=req.mode,
        sort_by=req.sort_by, top_n=req.top_n, weights=given,
    )
    return ranked_response(results, warning, used, source)


@router.post("/flights/rank")
def rank_flights_route(req: RankFlightsRequest) -> dict[str, Any]:
    """Rank flights. Same response shape as /stays/rank."""
    used, source, given = resolve_weights(req, "flights")
    results, warning = rank_flights(
        req.flights, budget=req.budget, mode=req.mode,
        sort_by=req.sort_by, top_n=req.top_n, weights=given,
    )
    return ranked_response(results, warning, used, source)


@router.post("/activities/rank")
def rank_activities_route(req: RankActivitiesRequest) -> dict[str, Any]:
    """Rank activities. Same response shape as /stays/rank."""
    used, source, given = resolve_weights(req, "activities")
    results, warning = rank_activities(
        req.activities, budget=req.budget, interests=req.interests, mode=req.mode,
        sort_by=req.sort_by, top_n=req.top_n, weights=given,
    )
    return ranked_response(results, warning, used, source)


@router.post("/restaurants/rank")
def rank_restaurants_route(req: RankRestaurantsRequest) -> dict[str, Any]:
    """Rank restaurants. Same response shape as /stays/rank."""
    used, source, given = resolve_weights(req, "restaurants")
    results, warning = rank_restaurants(
        req.restaurants, budget=req.budget, interests=req.interests, mode=req.mode,
        sort_by=req.sort_by, top_n=req.top_n, weights=given,
    )
    return ranked_response(results, warning, used, source)
