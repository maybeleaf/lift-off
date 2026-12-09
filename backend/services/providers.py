"""
Travel data providers: where /flights and /stays get their results.

One small interface (search_flights, search_stays) and two implementations:
  SampleProvider  the default. No keys, no network. Returns [] like the routes
                  always did; the response header says source = "sample".
  DuffelProvider  real flights + stays from the Duffel API (https://duffel.com/docs).

Choose with TRAVEL_PROVIDER=duffel plus DUFFEL_API_KEY. If either is missing
the sample provider is used. Keys are read from the environment only and are
never put in logs or error messages.

Duffel is tested against mocked responses only. It has not been run against
the live service.
"""

import os
import re
from datetime import date, datetime
from typing import Any, Protocol

import requests

DUFFEL_BASE_URL = "https://api.duffel.com"
DUFFEL_VERSION = "v2"
TIMEOUT_SECONDS = 20   # flight search can be slow; every call has a timeout
STAY_SEARCH_RADIUS_KM = 5

IATA_RE = re.compile(r"^[A-Za-z]{3}$")
DURATION_RE = re.compile(r"^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?)?$")


class ProviderError(RuntimeError):
    """The travel service failed or answered with something we cannot read."""


class TravelProvider(Protocol):
    name: str

    def search_flights(self, origin: str, destination: str, date: str,
                       direction: str = "outbound") -> list[dict[str, Any]]: ...

    def search_stays(self, destination: str, check_in: str, check_out: str,
                     travelers: int = 1) -> list[dict[str, Any]]: ...


class SampleProvider:
    """Default provider: no keys, no network, nothing to book."""

    name = "sample"

    def search_flights(self, origin, destination, date, direction="outbound"):
        return []

    def search_stays(self, destination, check_in, check_out, travelers=1):
        return []


# ---------------------------------------------------------------------------
# Duffel
# ---------------------------------------------------------------------------

def parse_duration_minutes(value: Any) -> int | None:
    """ISO 8601 duration like "PT2H26M" or "P1DT3H" -> minutes, or None."""
    match = DURATION_RE.match(value) if isinstance(value, str) else None
    if not match or not any(match.groups()):
        return None
    days, hours, minutes = (int(g or 0) for g in match.groups())
    return days * 1440 + hours * 60 + minutes


def _minutes_between(start: Any, end: Any) -> int | None:
    try:
        delta = datetime.fromisoformat(str(end)) - datetime.fromisoformat(str(start))
    except ValueError:
        return None
    return max(int(delta.total_seconds() // 60), 0)


def _to_price(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def map_duffel_offer(offer: dict[str, Any]) -> dict[str, Any] | None:
    """One Duffel offer -> the flight shape the ranker reads. None if unusable."""
    price = _to_price(offer.get("total_amount"))
    slices = offer.get("slices")
    if price is None or not isinstance(slices, list) or not slices:
        return None
    first = slices[0]
    segments = first.get("segments") or []
    if not segments:
        return None
    flight: dict[str, Any] = {
        "id": offer.get("id"),
        "airline": (offer.get("owner") or {}).get("name"),
        "price": price,
        "currency": offer.get("total_currency"),
        "from": segments[0].get("origin", {}).get("iata_code"),
        "to": segments[-1].get("destination", {}).get("iata_code"),
        "depart": segments[0].get("departing_at"),
        "arrive": segments[-1].get("arriving_at"),
        "stops": len(segments) - 1,
        "durationMin": parse_duration_minutes(first.get("duration")),
    }
    if len(segments) > 1:
        layover = _minutes_between(segments[0].get("arriving_at"), segments[1].get("departing_at"))
        flight["via"] = {
            "code": segments[0].get("destination", {}).get("iata_code"),
            "layoverMin": layover,
        }
    return flight


def map_duffel_stay(result: dict[str, Any], nights: int) -> dict[str, Any] | None:
    """One Duffel stays search result -> the stay shape the ranker reads."""
    accommodation = result.get("accommodation") or {}
    total = _to_price(result.get("cheapest_rate_total_amount"))
    if total is None or nights < 1:
        return None
    review = accommodation.get("review_score")      # 0-10; ranker uses 0-5
    stars = accommodation.get("rating")             # 1-5 star class
    if isinstance(review, (int, float)) and review > 0:
        rating = round(review / 2, 2)
    elif isinstance(stars, (int, float)) and stars > 0:
        rating = float(stars)
    else:
        rating = None
    return {
        "id": accommodation.get("id"),
        "name": accommodation.get("name"),
        "pricePerNight": round(total / nights, 2),
        "totalPrice": total,
        "currency": result.get("cheapest_rate_currency"),
        "rating": rating,
    }


class DuffelProvider:
    name = "duffel"

    def __init__(self, api_key: str):
        self._api_key = api_key

    def _post(self, path: str, body: dict[str, Any]) -> Any:
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Duffel-Version": DUFFEL_VERSION,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        try:
            response = requests.post(DUFFEL_BASE_URL + path, json={"data": body},
                                     headers=headers, timeout=TIMEOUT_SECONDS)
        except requests.RequestException as error:
            # type name only: the message could echo request details
            raise ProviderError(f"Duffel request failed ({type(error).__name__}).") from None
        if response.status_code >= 400:
            raise ProviderError(f"Duffel answered with HTTP {response.status_code}.")
        try:
            payload = response.json()
        except ValueError:
            raise ProviderError("Duffel returned something that is not JSON.") from None
        data = payload.get("data", payload) if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            raise ProviderError("Duffel returned an unexpected response.")
        return data

    def search_flights(self, origin, destination, date, direction="outbound"):
        if not (IATA_RE.match(origin) and IATA_RE.match(destination)):
            raise ProviderError("Flight search needs 3-letter airport codes, e.g. YOW and LHR.")
        data = self._post("/air/offer_requests", {
            "slices": [{"origin": origin.upper(), "destination": destination.upper(),
                        "departure_date": date}],
            "passengers": [{"type": "adult"}],
            "cabin_class": "economy",
        })
        offers = data.get("offers")
        if not isinstance(offers, list):
            raise ProviderError("Duffel returned no offers list.")
        return [f for f in (map_duffel_offer(o) for o in offers if isinstance(o, dict)) if f]

    def search_stays(self, destination, check_in, check_out, travelers=1):
        from backend.services.API_calling import get_coordinates  # Geoapify
        try:
            nights = (date.fromisoformat(check_out) - date.fromisoformat(check_in)).days
        except ValueError:
            raise ProviderError("Dates must look like 2026-04-11.") from None
        if nights < 1:
            raise ProviderError("check_out must be after check_in.")
        place = get_coordinates(destination)
        if place is None:
            raise ProviderError(f"Location not found: {destination}")
        data = self._post("/stays/search", {
            "location": {
                "radius": STAY_SEARCH_RADIUS_KM,
                "geographic_coordinates": {"latitude": place["latitude"],
                                           "longitude": place["longitude"]},
            },
            "check_in_date": check_in,
            "check_out_date": check_out,
            "rooms": 1,
            "guests": [{"type": "adult"} for _ in range(travelers)],
        })
        results = data.get("results")
        if not isinstance(results, list):
            raise ProviderError("Duffel returned no results list.")
        return [s for s in (map_duffel_stay(r, nights) for r in results if isinstance(r, dict)) if s]


def get_provider() -> TravelProvider:
    """Duffel only when TRAVEL_PROVIDER=duffel AND DUFFEL_API_KEY is set; else sample."""
    key = os.getenv("DUFFEL_API_KEY", "").strip()
    if os.getenv("TRAVEL_PROVIDER", "sample").strip().lower() == "duffel" and key:
        return DuffelProvider(key)
    return SampleProvider()
