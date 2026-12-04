import math
from datetime import UTC, datetime

import pytest

from planner.addons import HosChoice
from planner.domain.checkpoints import place_checkpoints
from planner.domain.geometry import interp, point_at, project_to_polyline
from planner.domain.hos import HosState, build_schedule
from planner.domain.parking import ParkingIndex, fee_of, from_osm, near_stop
from planner.domain.routes import build_route
from planner.domain.sun import elevation_deg, is_dark
from planner.services.addon_service import place_stops

H = 3600.0


def straight(miles=700, mph=50):
    n = miles
    pts = [(35.0 + i / 69.0, -100.0) for i in range(n + 1)]
    return build_route(pts, [3600 / mph] * n)


def test_without_stops_checkpoints_are_unchanged():
    r = straight(120)
    a = place_checkpoints(r, 25)
    assert [p.kind for p in a] == ["interval"] * 5 + ["destination"]
    assert [round(p.mile) for p in a] == [0, 25, 50, 75, 100, round(r.distance_mi)]


def test_a_stop_adds_a_checkpoint_and_owned_miles_still_sum_to_the_route():
    r = straight(120)
    ps = place_checkpoints(r, 25, [1.2 * H])
    stop = [p for p in ps if p.kind == "stop"]
    assert len(stop) == 1 and stop[0].mile == pytest.approx(60, abs=0.1)
    assert sum(p.owned_mi for p in ps) == pytest.approx(r.distance_mi)
    assert [p.index for p in ps] == list(range(len(ps)))
    miles = [p.mile for p in ps]
    assert miles == sorted(miles)


def test_a_stop_on_an_interval_checkpoint_reuses_it():
    r = straight(120)
    ps = place_checkpoints(r, 25, [interp(r.cum_mi, r.cum_s, 25)])
    assert len(ps) == len(place_checkpoints(r, 25))
    assert ps[1].kind == "stop"


def _score_storm_after(drive_s_storm_start):
    def score(s):
        high = 0.0
        d = 0.0
        step = 60.0
        while d < s.total_drive_s:
            t = s.wall_s(d, after_stop=True)
            if d >= drive_s_storm_start and 10 * H <= t < 12 * H:
                high += step / 3600 * 50
            d += step
        return (0.0, 0.0, round(high, 1), 0.0, round(s.elapsed_s / 60))

    return score


def test_weather_placement_takes_the_rest_early_to_wait_out_a_storm():
    choice = HosChoice(HosState(), "weather")
    score = _score_storm_after(0)
    greedy = build_schedule(14 * H, choice.state)
    best, info = place_stops(14 * H, choice, score, lambda: 1.0)
    assert score(best) < score(greedy)
    assert score(best)[2] == 0
    assert info["moved"] >= 1


def test_latest_placement_never_searches():
    choice = HosChoice(HosState(), "latest")
    best, info = place_stops(14 * H, choice, _score_storm_after(0), lambda: 1.0)
    assert best.stops == build_schedule(14 * H, choice.state).stops and info["evaluated"] == 0


def test_no_risk_skips_the_search_and_an_empty_budget_keeps_greedy():
    choice = HosChoice(HosState(), "weather")
    calm = lambda s: (0.0, 0.0, 0.0, 0.0, round(s.elapsed_s / 60))  # noqa: E731
    _, info = place_stops(14 * H, choice, calm, lambda: 1.0)
    assert info["skipped"] == "no_risk"
    best, info = place_stops(14 * H, choice, _score_storm_after(0), lambda: -1.0)
    assert info["skipped"] == "budget" and best.stops == build_schedule(14 * H, choice.state).stops


def el(id_, lat, lon, **tags):
    return {"type": "node", "id": id_, "lat": lat, "lon": lon, "tags": tags}


@pytest.mark.parametrize(
    "tags,fee",
    [
        ({"fee": "no"}, "free"),
        ({"fee": "yes"}, "paid"),
        ({"fee:conditional": "yes @ (19:00-07:00)"}, "conditional"),
        ({}, "unknown"),
        ({"fee": "donation"}, "unknown"),
    ],
)
def test_fee_only_from_explicit_tags(tags, fee):
    assert fee_of(tags) == fee


@pytest.mark.parametrize(
    "tags,kind",
    [
        ({"amenity": "truck_stop"}, "truck_stop"),
        ({"amenity": "fuel", "brand": "Love's"}, "truck_stop"),
        ({"amenity": "fuel", "name": "Pilot Travel Center"}, "truck_stop"),
        ({"highway": "services"}, "services"),
        ({"amenity": "parking", "hgv": "designated"}, "truck_parking"),
        ({"amenity": "parking", "capacity:hgv": "40"}, "truck_parking"),
        ({"amenity": "fuel", "hgv": "yes"}, "truck_fuel"),
        ({"highway": "rest_area"}, "rest_area"),
        ({"amenity": "parking"}, None),
        ({"amenity": "fuel", "brand": "Shell"}, None),
        ({"amenity": "truck_stop", "access": "private"}, None),
        ({"highway": "rest_area", "hgv": "no"}, None),
    ],
)
def test_kinds(tags, kind):
    p = from_osm(el(1, 35, -100, **tags))
    assert (p.kind if p else None) == kind


def test_way_uses_its_center():
    p = from_osm({"type": "way", "id": 9, "center": {"lat": 35.1, "lon": -100.2}, "tags": {"highway": "services"}})
    assert (p.osm_type, p.lat, p.lon) == ("way", 35.1, -100.2)


def test_projection_measures_along_and_off_the_route():
    r = straight(100)
    lat, lon = at(r, 40, 2)
    mile, off = project_to_polyline(r.points, r.cum_mi, lat, lon, 0, 100)
    assert mile == pytest.approx(40, abs=0.05) and off == pytest.approx(2, abs=0.02)
    assert project_to_polyline(r.points, r.cum_mi, *at(r, 30), 80, 100)[0] >= 79


def at(r, mile, off_mi=0.0):
    lat, lon = point_at(r.points, r.cum_mi, mile)
    return lat, lon + off_mi / (69.09 * math.cos(math.radians(lat)))


def _index(*places):
    return ParkingIndex(from_osm(e) for e in places)


def test_only_places_reachable_by_the_stop_are_legal():
    r = straight(400)
    idx = _index(
        el(1, *at(r, 295), amenity="truck_stop"),
        el(2, *at(r, 301), amenity="truck_stop"),
        el(3, *at(r, 299, 1.0), amenity="truck_stop"),
        el(4, *at(r, 200), amenity="truck_stop"),
        el(5, *at(r, 280, 5), amenity="truck_stop"),
    )
    found = near_stop(idx, r.points, r.cum_mi, planned_mile=300, from_mile=240)
    assert [p["osm_id"] for p in found] == [1]
    assert found[0]["mi_before_stop"] == pytest.approx(5, abs=0.1)
    assert found[0]["osm_url"] == "https://www.openstreetmap.org/node/1"


def test_ranking_prefers_a_truck_stop_within_25_mi_then_nearest_and_merges_duplicates():
    r = straight(400)
    idx = _index(
        el(1, *at(r, 298), highway="rest_area"),
        el(2, *at(r, 285), amenity="truck_stop", fee="no"),
        el(3, *at(r, 285.1), amenity="fuel", hgv="yes"),
        el(4, *at(r, 260), amenity="parking", hgv="yes"),
    )
    found = near_stop(idx, r.points, r.cum_mi, planned_mile=300, from_mile=240)
    assert [p["osm_id"] for p in found] == [2, 1, 4]
    assert found[0]["fee"] == "free"


def _t(s):
    return datetime.fromisoformat(s).replace(tzinfo=UTC).timestamp()


def test_sun_matches_published_dallas_solstice_times():
    assert elevation_deg(32.78, -96.8, _t("2026-06-21T18:31:00")) == pytest.approx(80.66, abs=0.3)
    assert is_dark(32.78, -96.8, _t("2026-06-21T10:45:00"))
    assert not is_dark(32.78, -96.8, _t("2026-06-21T11:00:00"))
    assert is_dark(32.78, -96.8, _t("2026-06-21T06:00:00"))


def test_a_long_straight_segment_with_no_vertex_in_the_window_still_finds_places():
    r = build_route([(35.0, -100.0), (40.0, -100.0)], [36000.0])
    idx = _index(el(1, *at(r, 290, 0.5), amenity="truck_stop"))
    assert [p["osm_id"] for p in near_stop(idx, r.points, r.cum_mi, planned_mile=300, from_mile=240)] == [1]


def test_an_early_stop_that_does_not_score_better_is_not_taken():
    choice = HosChoice(HosState(), "weather")
    flat = lambda s: (0.0, 0.0, 10.0, 1.0, round(s.elapsed_s / 60))  # noqa: E731
    best, info = place_stops(25 * H, choice, flat, lambda: 1.0)
    assert best.stops == build_schedule(25 * H, choice.state).stops
    assert info["moved"] == 0 and info["evaluated"] > 1


def test_with_hos_the_earlier_arrival_wins_not_the_shorter_drive():
    from planner.domain.levels import ALL_LEVELS
    from planner.domain.models import RouteSummary
    from planner.domain.ranking import recommend

    def summary(drive_h, elapsed_h):
        return RouteSummary({lvl: 0.0 for lvl in ALL_LEVELS}, 0.0, 0.0, None, drive_h * H, 100, False, elapsed_h * H)

    a, b = summary(20, 33), summary(21, 31.5)
    rec = recommend([a, b])
    assert rec.order == [1, 0]
    assert rec.reason == "earlier arrival (31h 30m vs 33h 00m door to door)"


@pytest.mark.parametrize("seed", range(20))
def test_the_segment_grid_finds_exactly_what_a_full_scan_finds(seed):
    import random

    from planner.domain import parking as pk

    rng = random.Random(seed)
    pts, lat, lon = [], 39.0, -100.0
    for i in range(1500):
        step = 25 if 600 <= i < 610 else 1
        lat += 0.0012 * math.sin(i / rng.uniform(20, 80)) * step
        lon -= 0.0015 * step
        pts.append((lat, lon))
    r = build_route(pts, [10.0] * (len(pts) - 1))
    elements = []
    for i in range(400):
        la, lo = point_at(r.points, r.cum_mi, rng.uniform(0, r.distance_mi))
        elements.append(el(i, la + rng.uniform(-0.06, 0.06), lo + rng.uniform(-0.06, 0.06), amenity="truck_stop"))
    idx = ParkingIndex(p for p in (from_osm(e) for e in elements) if p)
    planned = rng.uniform(80, r.distance_mi)
    fast = near_stop(idx, r.points, r.cum_mi, planned, planned - 60, limit=1000)

    class FullScan:
        def __init__(self, points, cum_mi, seg, *box, reach_mi):
            self.seg = list(seg)

        def near(self, lat, lon):
            return self.seg

    orig, pk._SegmentGrid = pk._SegmentGrid, FullScan
    try:
        full = near_stop(idx, r.points, r.cum_mi, planned, planned - 60, limit=1000)
    finally:
        pk._SegmentGrid = orig
    assert fast == full and len(full) > 0


def test_only_real_osm_element_types_are_kept():
    for bad in ("javascript", "../x", "", None):
        e = el(1, 35.0, -100.0, amenity="truck_stop")
        e["type"] = bad
        assert from_osm(e) is None


def test_mapped_text_is_capped():
    p = from_osm(el(2, 35.0, -100.0, amenity="truck_stop", name="N" * 5000, brand="B" * 5000, opening_hours="O" * 5000))
    assert len(p.name) <= 120 and len(p.brand) <= 120 and len(p.opening_hours) <= 120
