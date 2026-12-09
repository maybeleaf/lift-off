"""Tests for ranking defects found in the Dec 2026 review, plus flights/activities/restaurants."""

import math

from backend.services import algorith as a


def names(results):
    return [r["name"] for r in results]


# --- defects in the existing stays ranker ------------------------------------

STAYS = [
    {"name": "A", "pricePerNight": 100, "rating": 4.0},
    {"name": "B", "pricePerNight": 100, "rating": 4.0},
    {"name": "C", "pricePerNight": 50, "rating": 4.0},
]


def test_negative_top_n_returns_nothing_not_all_but_last():
    results, _ = a.rank_stays(STAYS, budget=1000, nights=2, top_n=-1)
    assert results == []


def test_zero_top_n_returns_nothing():
    results, _ = a.rank_stays(STAYS, budget=1000, nights=2, top_n=0)
    assert results == []


def test_ties_are_broken_the_same_way_whatever_the_input_order():
    tied = [{"name": "Z", "pricePerNight": 100, "rating": 4}, {"name": "B", "pricePerNight": 100, "rating": 4}]
    one, _ = a.rank_stays(tied, budget=1000, nights=2)
    two, _ = a.rank_stays(list(reversed(tied)), budget=1000, nights=2)
    assert names(one) == names(two) == ["B", "Z"]


def test_equal_score_prefers_the_cheaper_item():
    # Same weights, price weight 0 -> equal scores; the cheaper one must lead.
    results, _ = a.rank_stays(STAYS, budget=1000, nights=2, weights={"price": 0, "rating": 1})
    assert names(results)[0] == "C"


def test_non_numeric_or_negative_price_is_skipped_not_a_crash():
    bad = STAYS + [
        {"name": "Str", "pricePerNight": "cheap", "rating": 5},
        {"name": "Neg", "pricePerNight": -20, "rating": 5},
        {"name": "Nan", "pricePerNight": float("nan"), "rating": 5},
    ]
    results, _ = a.rank_stays(bad, budget=1000, nights=2)
    assert set(names(results)) == {"A", "B", "C"}


def test_garbage_rating_counts_as_missing_not_a_crash():
    stays = [{"name": "X", "pricePerNight": 50, "rating": "n/a"}, {"name": "Y", "pricePerNight": 60, "rating": 4.5}]
    results, _ = a.rank_stays(stays, budget=1000, nights=2)
    assert len(results) == 2


def test_zero_rating_counts_as_missing():
    assert a.rating_or_neutral({"rating": 0}) == 3.0
    assert a.rating_or_neutral({"rating": -1}) == 3.0
    assert a.rating_or_neutral({"rating": 4.2}) == 4.2


def test_sort_by_price_puts_missing_prices_last():
    items = [{"name": "none"}, {"name": "cheap", "price": 5}]
    out = a.finish(items, [0.5, 0.5], "price", 10)
    assert names(out) == ["cheap", "none"]


def test_blank_interest_does_not_match_everything():
    assert a.interest_match({"name": "Museum"}, ["", "  "]) == 0.0


def test_huge_weights_still_give_finite_weights_summing_to_one():
    cleaned = a.clean_category({"price": 1e308, "rating": 1e308}, "stays")
    assert all(math.isfinite(v) for v in cleaned.values())
    assert abs(sum(cleaned.values()) - 1) < 1e-9


# --- flights -----------------------------------------------------------------

FLIGHTS = [
    {"name": "Direct", "price": 500, "stops": 0, "durationMin": 300},
    {"name": "OneStop", "price": 300, "stops": 1, "durationMin": 480, "via": {"layoverMin": 90}},
    {"name": "TwoStop", "price": 200, "stops": 2, "durationMin": 700},
    {"name": "LongLayover", "price": 250, "stops": 1, "durationMin": 600, "via": {"layoverMin": 400}},
    {"name": "NoPrice", "stops": 0, "durationMin": 300},
]


def test_flights_strict_filter_drops_two_stops_long_layovers_and_unpriced():
    results, warning = a.rank_flights(FLIGHTS, budget=600)
    assert warning is None
    assert set(names(results)) == {"Direct", "OneStop"}


def test_flights_cheapest_mode_keeps_multi_stop():
    results, _ = a.rank_flights(FLIGHTS, budget=600, mode="cheapest")
    assert "TwoStop" in names(results)


def test_flights_direct_wins_when_stops_matter_most():
    results, _ = a.rank_flights(FLIGHTS, budget=600, mode="nicest")
    assert names(results)[0] == "Direct"


def test_flights_cheap_wins_when_price_matters_most():
    results, _ = a.rank_flights(FLIGHTS, budget=600, weights={"price": 1, "stops": 0, "duration": 0})
    assert names(results)[0] == "OneStop"


def test_flights_relax_when_nothing_fits_the_budget():
    results, warning = a.rank_flights(FLIGHTS, budget=270, mode="balanced")
    assert warning is not None and results   # 300 is within 120% of 270? 324 -> yes
    assert all(r["price"] <= 270 * 1.2 for r in results)


def test_flights_nothing_at_all_gives_warning_and_empty():
    results, warning = a.rank_flights(FLIGHTS, budget=10)
    assert results == [] and warning


def test_flights_zero_budget_skips_category_and_empty_list_is_fine():
    assert a.rank_flights(FLIGHTS, budget=0) == ([], None)
    assert a.rank_flights([], budget=500)[0] == []


def test_flights_scores_are_between_zero_and_one():
    results, _ = a.rank_flights(FLIGHTS, budget=600)
    assert all(0 <= r["score"] <= 1 for r in results)


# --- activities and restaurants ----------------------------------------------

ACTS = [
    {"name": "Museum", "price": 20, "rating": 4.5, "category": "museum"},
    {"name": "Free walk", "price": 0, "rating": 4.0, "category": "walking"},
    {"name": "Helicopter", "price": 400, "rating": 5.0, "category": "adventure"},
    {"name": "Mystery", "rating": None},
]


def test_activities_free_ones_pass_and_over_budget_dropped():
    results, warning = a.rank_activities(ACTS, budget=100, interests=[])
    assert warning is None
    assert "Free walk" in names(results) and "Helicopter" not in names(results)


def test_activities_interest_boosts_rank():
    results, _ = a.rank_activities(ACTS, budget=100, interests=["walking"], weights={"price": 0, "rating": 0, "interest": 1})
    assert names(results)[0] == "Free walk"


def test_activities_missing_price_and_rating_do_not_crash():
    results, _ = a.rank_activities(ACTS, budget=100, interests=[])
    assert "Mystery" in names(results)


def test_activities_zero_budget_and_empty():
    assert a.rank_activities(ACTS, budget=0, interests=[]) == ([], None)
    assert a.rank_activities([], budget=100, interests=[])[0] == []


REST = [
    {"name": "Cheap eats", "priceLevel": 1, "rating": 4.0, "cuisine": "ramen"},
    {"name": "Fancy", "priceLevel": 4, "rating": 4.8, "cuisine": "french"},
    {"name": "Unknown", "rating": 4.1},
]


def test_restaurants_cheapest_prefers_low_price_level():
    results, _ = a.rank_restaurants(REST, budget=200, interests=[], mode="cheapest")
    assert names(results)[0] == "Cheap eats"


def test_restaurants_nicest_prefers_rating():
    results, _ = a.rank_restaurants(REST, budget=200, interests=[], mode="nicest")
    assert names(results)[0] == "Fancy"


def test_restaurants_zero_budget_and_empty():
    assert a.rank_restaurants(REST, budget=0, interests=[]) == ([], None)
    assert a.rank_restaurants([], budget=50, interests=[])[0] == []


def test_top_n_cuts_every_category():
    assert len(a.rank_activities(ACTS, 1000, [], top_n=2)[0]) == 2
    assert len(a.rank_restaurants(REST, 100, [], top_n=1)[0]) == 1
    assert len(a.rank_flights(FLIGHTS, 600, top_n=1)[0]) == 1
