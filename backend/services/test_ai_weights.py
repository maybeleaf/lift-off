"""AI weights tests. The Claude client is replaced by a fake; nothing touches the network."""

import json
from types import SimpleNamespace

import pytest

from backend.services import ai_weights as ai
from backend.services import algorith as a

GOOD = {
    "stays": {"price": 0.2, "rating": 0.8},
    "flights": {"price": 0.3, "stops": 0.5, "duration": 0.2},
    "activities": {"price": 0.2, "rating": 0.3, "interest": 0.5},
    "restaurants": {"price": 0.2, "rating": 0.5, "interest": 0.3},
}


class FakeClient:
    def __init__(self, text=None, error=None):
        self.text, self.error, self.kwargs = text, error, None
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.kwargs = kwargs
        if self.error:
            raise self.error
        # a thinking block first, like a real reply may have
        return SimpleNamespace(content=[SimpleNamespace(type="thinking"),
                                        SimpleNamespace(type="text", text=self.text)])


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.delenv("CLAUDE_MODEL", raising=False)
    box = {"client": FakeClient(json.dumps(GOOD))}
    monkeypatch.setattr(ai, "_make_client", lambda key: box["client"])
    return box


def test_happy_path_blends_model_answer_with_preset(client):
    weights, source = ai.weights_for_request("honeymoon in Paris", {"destination": "Paris"}, "cheapest")
    assert source == "ai"
    # stays price: AI 0.2 averaged with "cheapest" 0.8 = 0.5
    assert abs(weights["stays"]["price"] - 0.5) < 1e-9
    for category in weights.values():
        assert abs(sum(category.values()) - 1) < 1e-9


def test_json_in_a_code_fence_is_accepted(client):
    client["client"] = FakeClient("Here you go:\n```json\n" + json.dumps(GOOD) + "\n```")
    assert ai.weights_for_request("x", None, "balanced")[1] == "ai"


def test_partial_answer_is_filled_in_not_fatal(client):
    client["client"] = FakeClient(json.dumps({"stays": {"price": "high"}, "flights": "nope"}))
    weights, source = ai.weights_for_request("cheap trip", None, "balanced")
    assert source == "ai"
    assert set(weights) == set(a.PRESETS["balanced"])
    assert all(abs(sum(c.values()) - 1) < 1e-9 for c in weights.values())


@pytest.mark.parametrize("text", ["I think price matters.", "{not json", "[1, 2]", "", "{}",
                                  '{"vibes": 1}'])
def test_malformed_model_answer_falls_back_to_preset(client, text):
    client["client"] = FakeClient(text)
    weights, source = ai.weights_for_request("anything", None, "nicest")
    assert source == "preset" and weights == a.PRESETS["nicest"]


def test_missing_key_falls_back_without_calling_the_model(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(ai, "_make_client", lambda key: pytest.fail("must not be called"))
    weights, source = ai.weights_for_request("anything", None, "balanced")
    assert source == "preset" and weights == a.PRESETS["balanced"]


def test_api_error_or_timeout_falls_back(client):
    client["client"] = FakeClient(error=TimeoutError("slow sk-test"))
    weights, source = ai.weights_for_request("anything", None, "cheapest")
    assert source == "preset" and weights == a.PRESETS["cheapest"]


def test_api_error_is_logged_without_the_key(client, caplog):
    client["client"] = FakeClient(error=TimeoutError("slow sk-test"))
    with caplog.at_level("WARNING"):
        ai.weights_for_request("anything", None, "cheapest")
    assert "TimeoutError" in caplog.text and "sk-test" not in caplog.text


def test_blank_text_does_not_call_the_model(client):
    client["client"] = FakeClient(error=AssertionError("must not be called"))
    assert ai.weights_for_request("   ", None, "balanced")[1] == "preset"
    assert ai.weights_for_request(None, None, "balanced")[1] == "preset"


def test_unknown_mode_uses_balanced_preset(client):
    client["client"] = FakeClient("nonsense")
    assert ai.weights_for_request("x", None, "wild")[0] == a.PRESETS["balanced"]


def test_default_model_and_override(client, monkeypatch):
    ai.ask_model_for_weights("x")
    assert client["client"].kwargs["model"] == "claude-haiku-5-5"
    monkeypatch.setenv("CLAUDE_MODEL", "claude-sonnet-5-5")
    ai.ask_model_for_weights("x")
    assert client["client"].kwargs["model"] == "claude-sonnet-5-5"


def test_only_trip_text_and_allowed_trip_fields_are_sent(client):
    trip = {"destination": "Paris", "days": 5, "email": "me@example.com", "name": "Sam", "password": "pw"}
    ai.ask_model_for_weights("honeymoon", trip)
    sent = client["client"].kwargs["messages"][0]["content"]
    assert json.loads(sent) == {"request": "honeymoon", "trip": {"destination": "Paris", "days": 5}}
    for secret in ("me@example.com", "Sam", "sk-test"):
        assert secret not in sent and secret not in client["client"].kwargs["system"]


def test_long_text_is_cut(client):
    ai.ask_model_for_weights("x" * 5000)
    sent = json.loads(client["client"].kwargs["messages"][0]["content"])
    assert len(sent["request"]) == ai.MAX_TEXT_CHARS
