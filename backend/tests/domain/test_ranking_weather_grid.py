from datetime import UTC, datetime

import pytest

from planner.domain.heatmap_grid import bilinear_corners, corridor_grid, snap
from planner.domain.levels import ALL_LEVELS
from planner.domain.levels import RiskLevel as R
from planner.domain.models import (
    Assessment,
    Checkpoint,
    CheckpointPlacement,
    RouteSummary,
)
from planner.domain.ranking import recommend
from planner.domain.summary import summarize
from planner.domain.weather import HourlySeries, sample_at, sample_blended


def summ(nt=0.0, sev=0.0, high=0.0, mod=0.0, dur=3600, unknown=0.0):
    miles = {lvl: 0.0 for lvl in ALL_LEVELS}
    miles[R.NO_TRAVEL], miles[R.SEVERE], miles[R.HIGH], miles[R.MODERATE] = nt, sev, high, mod
    avg = 0.5
    return RouteSummary(miles, unknown, avg, R.HIGH, dur, 100, unknown > 0)


def test_fewest_severe_wins_over_faster():
    s = [summ(sev=10, dur=3000), summ(sev=0, dur=5000)]
    rec = recommend(s)
    assert rec.order[0] == 1
    assert "Severe" in rec.reason


def test_no_travel_dominates_severe():
    s = [summ(nt=5, sev=0), summ(nt=0, sev=40)]
    assert recommend(s).order[0] == 1


@pytest.mark.parametrize(
    "a,b,word",
    [
        (dict(high=0), dict(high=5), "High"),
        (dict(mod=20), dict(mod=30), "average risk"),
        (dict(dur=3000), dict(dur=3600), "travel time"),
    ],
)
def test_tie_breaks_in_order(a, b, word):
    rec = recommend([summ(**b), summ(**a)])
    assert rec.order[0] == 1 and word in rec.reason


def test_unforecast_miles_rank_as_high():
    gaps, high, severe = summ(unknown=30), summ(high=20), summ(sev=1)
    rec = recommend([gaps, high, severe])
    assert rec.order == [1, 0, 2]
    assert rec.reason == "fewer High or unforecast miles (20 vs 30)"


def test_route_with_no_forecast_at_all_ranks_after_forecast_routes():
    blank = RouteSummary({lvl: 0.0 for lvl in ALL_LEVELS}, 100.0, None, None, 3000, 100, True)
    known = summ(high=100, dur=4000)
    assert recommend([blank, known]).order == [1, 0]


def test_float_noise_does_not_decide():
    s = [summ(sev=10.0000001, dur=3000), summ(sev=10.0, dur=3600)]
    assert recommend(s).order[0] == 0


def test_all_no_travel_advisory_and_ranks():
    s = [summ(nt=1), summ(nt=2), summ(nt=3)]
    rec = recommend(s)
    assert rec.advisory == "ALL_ROUTES_NO_TRAVEL"
    assert [x.rank for x in s] == [1, 2, 3] and s[0].recommended


def _cp(level, owned):
    p = CheckpointPlacement(0, 0, 0, 0, 0, owned)
    a = None if level is None else Assessment(level, (), False)
    return Checkpoint(p, datetime.now(UTC), None, a)


def test_summary_mile_weighting_and_unknown():
    cps = [_cp(R.LOW, 25), _cp(R.SEVERE, 25), _cp(None, 10), _cp(R.HIGH, 0)]
    s = summarize(cps, 60, 3600)
    assert s.miles(R.SEVERE) == 25 and s.unknown_mi == 10
    assert s.avg_risk == pytest.approx((0 * 25 + 3 * 25) / 50)
    assert s.max_risk == R.SEVERE
    assert s.incomplete is True
    assert sum(s.miles_by_level.values()) + s.unknown_mi == 60


T0 = 1_767_225_600


def series(**kw):
    base = dict(wind=(10.0, 30.0, 50.0), gust=(15.0, 40.0, 60.0), rain=(0.0, 0.2, 0.0), snow=(0.0, 0.0, 0.0))
    base.update(kw)
    return HourlySeries(T0, *(tuple(base[k]) for k in ("wind", "gust", "rain", "snow")))


def test_linear_interpolation_between_hours():
    w = sample_at(series(), T0 + 1800)
    assert w.wind_mph == 20.0 and w.gust_mph == 27.5


def test_precipitation_is_read_for_the_hour_it_fell():
    assert sample_at(series(), T0 + 1800).rain_inhr == 0.2
    assert sample_at(series(), T0 + 3600).rain_inhr == 0.1
    assert sample_at(series(), T0 + 5400).rain_inhr == 0.0


def test_exact_hour_and_horizon():
    assert sample_at(series(), T0 + 7200).wind_mph == 50.0
    assert sample_at(series(), T0 + 7201) is None
    assert sample_at(series(), T0 - 1) is None


def test_missing_value_yields_unknown():
    assert sample_at(series(rain=(0.0, None, 0.0)), T0 + 3600) is None


def test_series_json_roundtrip():
    s = series()
    assert HourlySeries.from_json(s.to_json()) == s


def test_grid_cap_and_adaptive_spacing():
    short = [(40 + i * 0.01, -100.0) for i in range(100)]
    k, cells = corridor_grid(short, max_cells=180)
    assert k == 2 and 0 < len(cells) <= 180

    long = [(35.0, -120 + i * 0.05) for i in range(900)]
    k2, cells2 = corridor_grid(long, max_cells=180)
    assert k2 > k and len(cells2) <= 180


def test_grid_cells_on_shared_lattice():
    k, cells = corridor_grid([(40.0, -100.0)])
    assert snap(40.0, -100.0) in cells
    assert all(i % k == 0 and j % k == 0 for i, j in cells)


def test_bilinear_corners_on_grid_lattice():
    pts = [(40 + i * 0.01, -100.0 + i * 0.013) for i in range(300)]
    k, cells = corridor_grid(pts, max_cells=180)
    grid = set(cells)
    for lat, lon in pts:
        corners = bilinear_corners(lat, lon, k)
        assert sum(w for _, w in corners) == pytest.approx(1)
        assert all(i % k == 0 and j % k == 0 for (i, j), _ in corners)
        assert max(corners, key=lambda cw: cw[1])[0] in grid


def test_bilinear_blend_values_and_missing_corners():
    a = series(wind=(10.0, 10.0, 10.0))
    b = series(wind=(30.0, 30.0, 30.0))
    w = sample_blended([(a, 0.75), (b, 0.25)], T0)
    assert w.wind_mph == 15.0
    assert sample_blended([(a, 0.5), (None, 0.5)], T0).wind_mph == 10.0
    assert sample_blended([(None, 1.0)], T0) is None


def _cp(level, owned):
    from datetime import datetime

    from planner.domain.models import Assessment, Checkpoint, CheckpointPlacement

    placement = CheckpointPlacement(0, 0.0, 0.0, 0.0, 0.0, owned)
    assessment = None if level is None else Assessment(level, (), False)
    return Checkpoint(placement, datetime.now(UTC), None, assessment)


def test_no_travel_at_the_destination_counts_as_no_travel_miles():
    from planner.domain.summary import summarize

    s = summarize([_cp(R.LOW, 25.0), _cp(R.LOW, 5.0), _cp(R.NO_TRAVEL, 5.0)], 35.0, 1800)
    assert s.miles(R.NO_TRAVEL) == 5.0 and s.miles(R.LOW) == 30.0
    assert recommend([s]).advisory == "ALL_ROUTES_NO_TRAVEL"


def test_destination_without_forecast_counts_its_miles_as_unknown():
    from planner.domain.summary import summarize

    s = summarize([_cp(R.LOW, 25.0), _cp(R.LOW, 5.0), _cp(None, 5.0)], 35.0, 1800)
    assert s.incomplete is True and s.unknown_mi == 5.0


def test_advisories():
    assert recommend([summ(nt=1), summ()]).advisory is None
    assert recommend([summ(unknown=5), summ(unknown=1)]).advisory == "INCOMPLETE_WEATHER"


def test_reason_compares_the_winner_with_the_runner_up():
    rec = recommend([summ(sev=50), summ(sev=0), summ(sev=5)])
    assert rec.order == [1, 2, 0] and rec.reason == "fewer Severe miles (0 vs 5)"


def test_blend_averages_gust_over_corners_that_have_one():
    from planner.domain.weather import sample_blended

    calm = series(gust=(None, None, None))
    gusty = series(gust=(40.0, 40.0, 40.0))
    w = sample_blended([(calm, 0.75), (gusty, 0.25)], T0)
    assert w.gust_mph == 40.0 and w.wind_mph == 10.0
