"""Provider tests. No network: requests.post is replaced by a fake."""

import pytest
import requests

from backend.services import providers as p

OFFER_RESPONSE = {"data": {"offers": [
    {
        "id": "off_1", "total_amount": "412.50", "total_currency": "CAD",
        "owner": {"name": "Duffel Airways"},
        "slices": [{"duration": "PT7H30M", "segments": [
            {"origin": {"iata_code": "YOW"}, "destination": {"iata_code": "LHR"},
             "departing_at": "2026-04-11T10:00:00", "arriving_at": "2026-04-11T17:30:00"}]}],
    },
    {
        "id": "off_2", "total_amount": "300.00", "total_currency": "CAD",
        "owner": {"name": "Other Air"},
        "slices": [{"duration": "P1DT1H5M", "segments": [
            {"origin": {"iata_code": "YOW"}, "destination": {"iata_code": "YYZ"},
             "departing_at": "2026-04-11T06:00:00", "arriving_at": "2026-04-11T07:00:00"},
            {"origin": {"iata_code": "YYZ"}, "destination": {"iata_code": "LHR"},
             "departing_at": "2026-04-11T09:30:00", "arriving_at": "2026-04-12T08:00:00"}]}],
    },
    {"id": "bad", "total_amount": "not a number", "slices": []},
]}}

STAYS_RESPONSE = {"data": {"results": [
    {"accommodation": {"id": "acc_1", "name": "Duffel Test Hotel", "rating": 3, "review_score": 8.8},
     "cheapest_rate_total_amount": "800.00", "cheapest_rate_currency": "GBP"},
    {"accommodation": {"id": "acc_2", "name": "Stars Only", "rating": 4, "review_score": None},
     "cheapest_rate_total_amount": "400.00", "cheapest_rate_currency": "GBP"},
    {"accommodation": {"name": "No Price"}},
]}}


class FakeResponse:
    def __init__(self, payload, status=200):
        self._payload, self.status_code = payload, status

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


@pytest.fixture
def post(monkeypatch):
    """Capture the outgoing request and return a settable fake answer."""
    box = {"response": FakeResponse({}), "calls": []}

    def fake_post(url, **kwargs):
        box["calls"].append((url, kwargs))
        if isinstance(box["response"], Exception):
            raise box["response"]
        return box["response"]

    monkeypatch.setattr(p.requests, "post", fake_post)
    return box


def test_sample_provider_returns_empty_lists():
    s = p.SampleProvider()
    assert s.name == "sample"
    assert s.search_flights("YOW", "LHR", "2026-04-11") == []
    assert s.search_stays("London", "2026-04-11", "2026-04-14") == []


def test_no_keys_means_sample(monkeypatch):
    monkeypatch.delenv("TRAVEL_PROVIDER", raising=False)
    monkeypatch.delenv("DUFFEL_API_KEY", raising=False)
    assert p.get_provider().name == "sample"


def test_duffel_needs_both_the_switch_and_the_key(monkeypatch):
    monkeypatch.setenv("TRAVEL_PROVIDER", "duffel")
    monkeypatch.delenv("DUFFEL_API_KEY", raising=False)
    assert p.get_provider().name == "sample"
    monkeypatch.setenv("DUFFEL_API_KEY", "duffel_test_x")
    assert p.get_provider().name == "duffel"
    monkeypatch.setenv("TRAVEL_PROVIDER", "sample")
    assert p.get_provider().name == "sample"


def test_flight_mapping(post):
    post["response"] = FakeResponse(OFFER_RESPONSE)
    flights = p.DuffelProvider("k").search_flights("yow", "lhr", "2026-04-11")
    assert [f["id"] for f in flights] == ["off_1", "off_2"]      # unusable offer dropped
    direct, one_stop = flights
    assert direct["price"] == 412.5 and direct["stops"] == 0 and direct["durationMin"] == 450
    assert direct["airline"] == "Duffel Airways" and direct["currency"] == "CAD"
    assert direct["from"] == "YOW" and direct["to"] == "LHR"
    assert "via" not in direct
    assert one_stop["stops"] == 1 and one_stop["durationMin"] == 1440 + 60 + 5
    assert one_stop["via"] == {"code": "YYZ", "layoverMin": 150}


def test_flight_request_shape_and_key_only_in_header(post):
    post["response"] = FakeResponse(OFFER_RESPONSE)
    p.DuffelProvider("secret-key").search_flights("yow", "lhr", "2026-04-11")
    url, kwargs = post["calls"][0]
    assert url == "https://api.duffel.com/air/offer_requests"
    assert kwargs["timeout"] == p.TIMEOUT_SECONDS
    assert kwargs["headers"]["Authorization"] == "Bearer secret-key"
    assert kwargs["headers"]["Duffel-Version"] == "v2"
    assert kwargs["json"]["data"]["slices"] == [
        {"origin": "YOW", "destination": "LHR", "departure_date": "2026-04-11"}]
    assert "secret-key" not in str(kwargs["json"])


def test_flights_reject_non_airport_codes(post):
    with pytest.raises(p.ProviderError, match="3-letter"):
        p.DuffelProvider("k").search_flights("Ottawa", "London", "2026-04-11")
    assert post["calls"] == []


def test_stay_mapping(post, monkeypatch):
    monkeypatch.setattr("backend.services.API_calling.get_coordinates",
                        lambda place: {"latitude": 51.5, "longitude": -0.14})
    post["response"] = FakeResponse(STAYS_RESPONSE)
    stays = p.DuffelProvider("k").search_stays("London", "2026-06-04", "2026-06-08", travelers=2)
    assert [s["name"] for s in stays] == ["Duffel Test Hotel", "Stars Only"]
    first, second = stays
    assert first["pricePerNight"] == 200.0 and first["totalPrice"] == 800.0
    assert first["rating"] == 4.4                  # 8.8 / 10 -> 5-point scale
    assert second["rating"] == 4.0                 # no review score: star class
    body = post["calls"][0][1]["json"]["data"]
    assert body["guests"] == [{"type": "adult"}, {"type": "adult"}]
    assert body["check_in_date"] == "2026-06-04" and body["rooms"] == 1
    assert body["location"]["geographic_coordinates"] == {"latitude": 51.5, "longitude": -0.14}


def test_stays_reject_bad_dates_and_unknown_place(post, monkeypatch):
    with pytest.raises(p.ProviderError, match="check_out"):
        p.DuffelProvider("k").search_stays("London", "2026-06-08", "2026-06-04")
    monkeypatch.setattr("backend.services.API_calling.get_coordinates", lambda place: None)
    with pytest.raises(p.ProviderError, match="not found"):
        p.DuffelProvider("k").search_stays("Nowhereville", "2026-06-04", "2026-06-08")


@pytest.mark.parametrize("answer", [
    FakeResponse({"errors": [{"message": "bad"}]}, status=401),
    FakeResponse({}, status=500),
    FakeResponse(ValueError("not json")),
    FakeResponse(["a list"]),
    FakeResponse({"data": {"no_offers": 1}}),
])
def test_provider_failure_raises_a_clear_error(post, answer):
    post["response"] = answer
    with pytest.raises(p.ProviderError):
        p.DuffelProvider("k").search_flights("YOW", "LHR", "2026-04-11")


def test_timeout_raises_provider_error_without_leaking_the_key(post):
    post["response"] = requests.Timeout("Bearer secret-key timed out")
    with pytest.raises(p.ProviderError) as info:
        p.DuffelProvider("secret-key").search_flights("YOW", "LHR", "2026-04-11")
    assert "secret-key" not in str(info.value) and "Timeout" in str(info.value)


def test_duration_parser():
    assert p.parse_duration_minutes("PT02H26M") == 146
    assert p.parse_duration_minutes("PT45M") == 45
    assert p.parse_duration_minutes("P1D") == 1440
    assert p.parse_duration_minutes("garbage") is None
    assert p.parse_duration_minutes(None) is None
    assert p.parse_duration_minutes("P") is None
