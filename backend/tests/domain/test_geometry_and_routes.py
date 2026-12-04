import math

import pytest

from planner.domain.checkpoints import place_checkpoints
from planner.domain.geometry import (
    decode_polyline,
    destination_point,
    encode_polyline,
    haversine_mi,
    interp,
    overlap_ratio,
    point_at,
    sample_every,
    simplify,
)
from planner.domain.routes import build_route, dedupe, detour_candidates, join_routes, seconds_from_spans


def straight_route(miles: float, n: int = 200, seconds=None, lat0=40.0):
    dlat = miles / 69.0
    pts = [(lat0 + dlat * i / n, -100.0) for i in range(n + 1)]
    seg = seconds or [60.0] * n
    return build_route(pts, seg)


def test_haversine_known_distance():
    assert haversine_mi((41.8781, -87.6298), (39.7392, -104.9903)) == pytest.approx(920, rel=0.01)


def test_polyline_roundtrip_precision5():
    pts = [(38.5, -120.2), (40.7, -120.95), (43.252, -126.453)]
    assert encode_polyline(pts, 5) == "_p~iF~ps|U_ulLnnqC_mqNvxq`@"
    assert decode_polyline(encode_polyline(pts, 6), 6) == pytest.approx(pts)


def test_interp_clamps_and_interpolates():
    assert interp([0, 10], [0, 100], -5) == 0
    assert interp([0, 10], [0, 100], 5) == 50
    assert interp([0, 10], [0, 100], 15) == 100


def test_point_at_and_sampling():
    r = straight_route(100)
    lat, lon = point_at(r.points, r.cum_mi, r.distance_mi / 2)
    assert lat == pytest.approx(40 + 100 / 69 / 2, abs=1e-6)
    s = sample_every(r.points, r.cum_mi, 10)
    assert len(s) == 11 or len(s) == 12
    assert s[-1] == r.points[-1]


def test_simplify_keeps_endpoints_and_drops_collinear():
    r = straight_route(50, n=5000)
    out = simplify(r.points, 25)
    assert out[0] == r.points[0] and out[-1] == r.points[-1]
    assert len(out) < 10


def test_destination_point_distance():
    p = destination_point((40, -100), 90, 50)
    assert haversine_mi((40, -100), p) == pytest.approx(50, rel=1e-3)


def test_seconds_from_spans_preserves_total_and_weights_by_length():
    pts = [(40, -100), (40.01, -100), (40.03, -100)]
    out = seconds_from_spans(pts, [(0, 2, 300.0)])
    assert sum(out) == pytest.approx(300)
    assert out[1] == pytest.approx(2 * out[0], rel=1e-3)


def test_overlap_and_dedupe():
    a = straight_route(100)
    b = straight_route(100)
    far = build_route([(p[0], p[1] + 1.0) for p in a.points], [60.0] * 200)
    assert overlap_ratio(sample_every(a.points, a.cum_mi, 1), sample_every(b.points, b.cum_mi, 1)) == 1
    assert len(dedupe([a, b, far])) == 2


def test_detour_candidates_are_perpendicular_at_offset():
    r = straight_route(200)
    c = detour_candidates(r)
    mid = point_at(r.points, r.cum_mi, 100)
    assert haversine_mi(mid, c[0]) == pytest.approx(24, rel=0.02)
    assert c[0][1] < -100 < c[1][1]


@pytest.mark.parametrize("miles,interval", [(100, 25), (110, 25), (10, 25), (37.3, 10), (500, 50)])
def test_owned_miles_sum_to_route_length(miles, interval):
    r = straight_route(miles)
    cps = place_checkpoints(r, interval)
    assert sum(c.owned_mi for c in cps) == pytest.approx(r.distance_mi, abs=1e-6)
    assert cps[0].mile == 0 and cps[-1].mile == pytest.approx(r.distance_mi)
    final = r.distance_mi - cps[-2].mile
    assert cps[-2].owned_mi == pytest.approx(final / 2) and cps[-1].owned_mi == pytest.approx(final / 2)


def test_exact_multiple_has_no_zero_length_interval_checkpoint():
    r = straight_route(100)
    cps = place_checkpoints(r, r.distance_mi / 4)
    assert len(cps) == 5
    assert all(c.owned_mi > 0 for c in cps[:-1])


def test_route_shorter_than_interval():
    r = straight_route(10)
    cps = place_checkpoints(r, 25)
    assert [c.owned_mi for c in cps] == [pytest.approx(r.distance_mi / 2), pytest.approx(r.distance_mi / 2)]


@pytest.mark.parametrize("miles,interval,full", [(60, 25, 2), (49.9, 50, 0)])
def test_destination_weather_covers_the_second_half_of_the_final_stretch(miles, interval, full):
    r = straight_route(miles)
    cps = place_checkpoints(r, interval)
    half = (r.distance_mi - full * interval) / 2
    assert [c.owned_mi for c in cps] == [pytest.approx(o) for o in [interval] * full + [half, half]]
    assert cps[-1].kind == "destination"


def test_eta_uses_provider_times_not_constant_speed():
    n = 200
    secs = [120.0] * (n // 2) + [30.0] * (n // 2)
    r = straight_route(100, n=n, seconds=secs)
    cps = place_checkpoints(r, r.distance_mi / 4)
    halfway = next(c for c in cps if math.isclose(c.mile, r.distance_mi / 2))
    assert halfway.eta_offset_s == pytest.approx(r.duration_s * 0.8, rel=1e-6)
    etas = [c.eta_offset_s for c in cps]
    assert etas == sorted(etas)
    assert etas[-1] == pytest.approx(r.duration_s)


def test_detour_candidates_respect_leg_limit():
    r = straight_route(800)
    for c in detour_candidates(r, max_leg_mi=430):
        assert haversine_mi(r.points[0], c) <= 430 + 1e-6
        assert haversine_mi(c, r.points[-1]) <= 430 + 1e-6


def test_join_routes_trims_out_and_back_spur():
    main = [(40.0 + i * 0.01, -100.0) for i in range(11)]
    spur = [(40.05, -100.0 + j * 0.01) for j in range(1, 4)]
    a = build_route(main[:6] + spur, [60.0] * 8)
    b = build_route(list(reversed(spur)) + main[5:], [60.0] * 8)
    j = join_routes(a, b)
    assert j.points == main
    assert j.duration_s == pytest.approx(600)


@pytest.mark.parametrize("limit", [30.0, 84.0, 200.0])
def test_leg_waypoints_keep_every_leg_inside_the_limit(limit):
    from planner.domain.routes import leg_waypoints

    pts = [(40 + 0.01 * i, -100 + 0.5 * math.sin(i / 40)) for i in range(400)]
    route = build_route(pts, [10.0] * (len(pts) - 1))
    cuts = leg_waypoints(route, limit)
    assert cuts[0][0] == route.points[0] and cuts[-1][0] == pytest.approx(route.points[-1])
    for (a, _), (b, _) in zip(cuts, cuts[1:]):
        assert haversine_mi(a, b) <= limit
    assert len(cuts) - 1 <= math.ceil(route.distance_mi / (limit * 0.8)) + 1
    for p, h in cuts:
        assert min(abs(h - 0), abs(h - 360)) < 60, (p, h)


def test_leg_waypoints_cut_inside_one_long_straight_segment():
    from planner.domain.routes import leg_waypoints

    route = build_route([(40.0, -100.0), (44.0, -100.0)], [10_000.0])
    cuts = leg_waypoints(route, 84.0)
    assert len(cuts) >= 5
    assert all(haversine_mi(a, b) <= 84.0 for (a, _), (b, _) in zip(cuts, cuts[1:]))
