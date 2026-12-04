from __future__ import annotations

import random

import pytest

from planner.domain.levels import RiskLevel as R
from planner.domain.models import RouteSummary
from planner.domain.ranking import recommend


def summary(*, low=0.0, moderate=0.0, high=0.0, severe=0.0, no_travel=0.0, unknown=0.0, hours=4.0) -> RouteSummary:
    miles = {R.LOW: low, R.MODERATE: moderate, R.HIGH: high, R.SEVERE: severe, R.NO_TRAVEL: no_travel}
    known = sum(miles.values())
    avg = sum(int(level) * mi for level, mi in miles.items()) / known if known else None
    return RouteSummary(
        miles_by_level=miles,
        unknown_mi=unknown,
        avg_risk=avg,
        max_risk=None,
        duration_s=hours * 3600,
        distance_mi=known + unknown,
        incomplete=unknown > 0,
    )


def pdf_key(s: RouteSummary, trip_mi: float) -> tuple:
    risk = sum(int(level) * mi for level, mi in s.miles_by_level.items())
    return (s.miles_by_level[R.SEVERE], s.miles_by_level[R.HIGH], risk / trip_mi, s.duration_s)


def pdf_best(summaries: list[RouteSummary]) -> set[int]:
    trip_mi = min(s.distance_mi for s in summaries)
    keys = [pdf_key(s, trip_mi) for s in summaries]
    return {i for i, k in enumerate(keys) if k == min(keys)}


def picked(summaries: list[RouteSummary]) -> int:
    return recommend(summaries).order[0]


def random_route(rng: random.Random) -> RouteSummary:
    return summary(
        low=rng.choice([0, 50, 100, 150]),
        moderate=rng.choice([0, 0, 0.3, 10, 25]),
        high=rng.choice([0, 0, 0.02, 10, 25]),
        severe=rng.choice([0, 0, 0, 0.04, 10]),
        hours=rng.choice([3.0, 3.5, 3.5 + 1 / 3600, 4.0, 4.5]),
    )


@pytest.mark.parametrize("seed", range(5))
def test_app_picks_what_the_pdf_list_picks(seed):
    rng = random.Random(seed)
    for _ in range(4000):
        routes = [random_route(rng) for _ in range(rng.choice([2, 3]))]
        if all(sum(s.miles_by_level.values()) == 0 for s in routes):
            continue
        routes = [s if sum(s.miles_by_level.values()) else summary(low=100) for s in routes]
        assert picked(routes) in pdf_best(routes), [s.miles_by_level for s in routes]


@pytest.mark.parametrize(
    "a,b,winner,criterion",
    [
        (dict(severe=10, low=90), dict(high=90, low=10), "b", "1. fewest Severe miles, even against many High"),
        (dict(moderate=90, low=10), dict(high=10, low=90), "a", "2. fewest High miles, even with a worse average"),
        (dict(moderate=10, low=90, hours=4.0), dict(low=100, hours=5.0), "b", "3. lower average risk beats faster"),
        (dict(low=100, hours=4.0), dict(low=100, hours=3.5), "b", "4. then shortest travel time"),
    ],
)
def test_each_pdf_criterion_decides_in_order(a, b, winner, criterion):
    routes = [summary(**a), summary(**b)]
    assert picked(routes) == {"a": 0, "b": 1}[winner], criterion


@pytest.mark.parametrize(
    "a,b,reason",
    [
        (dict(severe=0.04, low=99.96), dict(high=5, low=95), "fewer Severe miles (0 vs 0.04)"),
        (dict(high=0.02, low=99.98), dict(moderate=30, low=70), "fewer High miles (0 vs 0.02)"),
        (dict(moderate=0.3, low=99.7, hours=3), dict(moderate=0.2, low=99.8, hours=4), "lower average risk"),
        (dict(low=100, hours=3 + 2 / 3600), dict(low=100, hours=3 + 1 / 3600), "shorter travel time"),
    ],
)
def test_no_tolerance_a_tiny_difference_still_decides(a, b, reason):
    r = recommend([summary(**a), summary(**b)])
    assert r.order[0] == 1
    assert reason in r.reason


def test_same_weather_on_a_longer_route_does_not_lower_its_average():
    short = summary(low=2667, high=25, moderate=125, hours=44.73)
    longer = summary(low=2704, high=25, moderate=125, hours=45.23)
    r = recommend([longer, short])
    assert r.order[0] == 1 and "shorter travel time" in r.reason


def test_the_screenshot_case_detour_with_no_moderate_beats_the_fast_route():
    a = summary(low=230, moderate=10, hours=3 + 47 / 60)
    c = summary(low=283, hours=4 + 44 / 60)
    assert picked([a, c]) == 1


def test_addition_no_travel_miles_rank_worse_than_any_severe_or_high():
    no_travel = summary(no_travel=10, low=90, hours=3.0)
    high = summary(high=40, low=60, hours=4.5)
    assert pdf_best([no_travel, high]) == {0}
    assert picked([no_travel, high]) == 1


def test_addition_unforecast_miles_count_as_high():
    gaps = summary(low=70, unknown=30, hours=3.0)
    known_high = summary(low=80, high=20, hours=4.0)
    assert picked([gaps, known_high]) == 1


def test_without_no_travel_or_gaps_the_additions_change_nothing():
    rng = random.Random(42)
    for _ in range(2000):
        routes = [random_route(rng) for _ in range(3)]
        routes = [s if sum(s.miles_by_level.values()) else summary(low=100) for s in routes]
        assert all(s.miles_by_level[R.NO_TRAVEL] == 0 and s.unknown_mi == 0 for s in routes)
        assert picked(routes) in pdf_best(routes)
