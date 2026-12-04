import pytest

from planner.domain.levels import RiskLevel as R
from planner.domain.models import WeatherSample
from planner.domain.risk import assess, classify_rain, classify_snow, classify_wind, load_rule


@pytest.mark.parametrize(
    "mph,expected",
    [
        (0, R.LOW),
        (24.9, R.LOW),
        (24.99, R.LOW),
        (25, R.MODERATE),
        (34.99, R.MODERATE),
        (35, R.HIGH),
        (44.99, R.HIGH),
        (45, R.SEVERE),
        (54.99, R.SEVERE),
        (55, R.NO_TRAVEL),
        (80, R.NO_TRAVEL),
    ],
)
def test_wind_bins(mph, expected):
    assert classify_wind(mph) == expected


@pytest.mark.parametrize(
    "x,expected",
    [
        (0, R.LOW),
        (0.0999, R.LOW),
        (0.10, R.MODERATE),
        (0.2499, R.MODERATE),
        (0.25, R.HIGH),
        (0.4999, R.HIGH),
        (0.50, R.SEVERE),
        (0.99, R.SEVERE),
        (1.00, R.SEVERE),
        (1.0001, R.NO_TRAVEL),
        (2.0, R.NO_TRAVEL),
    ],
)
def test_rain_bins(x, expected):
    assert classify_rain(x) == expected


@pytest.mark.parametrize(
    "x,expected",
    [
        (0, R.LOW),
        (0.4999, R.LOW),
        (0.5, R.MODERATE),
        (0.9999, R.MODERATE),
        (1.0, R.HIGH),
        (1.9999, R.HIGH),
        (2.0, R.SEVERE),
        (3.0, R.SEVERE),
        (3.0001, R.NO_TRAVEL),
    ],
)
def test_snow_bins(x, expected):
    assert classify_snow(x) == expected


@pytest.mark.parametrize(
    "wind,load,expected",
    [
        (55, 1, R.NO_TRAVEL),
        (60, 80_000, R.NO_TRAVEL),
        (45, 30_000, R.LOW),
        (45, 30_001, R.NO_TRAVEL),
        (54.9, 30_001, R.NO_TRAVEL),
        (44.9, 30_001, R.LOW),
        (35, 40_000, R.LOW),
        (35, 40_001, R.SEVERE),
        (44.9, 40_001, R.SEVERE),
        (34.9, 80_000, R.LOW),
    ],
)
def test_load_rule_floor(wind, load, expected):
    assert load_rule(wind, load)[0] == expected


def _ws(wind=0.0, rain=0.0, snow=0.0, gust=None):
    return WeatherSample(wind_mph=wind, gust_mph=gust, rain_inhr=rain, snow_inhr=snow)


def test_assessment_takes_worst_condition():
    a = assess(_ws(wind=26, rain=0.3, snow=0.6), 10_000)
    assert a.level == R.HIGH
    assert {d.type for d in a.drivers} == {"wind", "rain", "snow"}


def test_load_rule_escalates_and_is_reported():
    a = assess(_ws(wind=40), 45_000)
    assert a.level == R.SEVERE
    assert a.drivers[-1].type == "load_rule"
    assert a.drivers[-1].rule == "wind_35_44_over_40000"


def test_load_rule_never_downgrades():
    assert assess(_ws(wind=36, snow=2.5), 41_000).level == R.SEVERE
    assert assess(_ws(wind=5, rain=1.5), 1).level == R.NO_TRAVEL


def test_load_rule_not_reported_when_it_does_not_decide():
    a = assess(_ws(wind=40, rain=1.5), 45_000)
    assert a.level == R.NO_TRAVEL
    assert all(d.type != "load_rule" for d in a.drivers)


def test_gusts_flag_but_do_not_change_level():
    a = assess(_ws(wind=20, gust=50), 79_000)
    assert a.level == R.LOW
    assert a.gusty is True
    assert assess(_ws(wind=20, gust=44.9), 1).gusty is False


def test_load_rule_not_reported_when_it_ties_the_weather():
    a = assess(_ws(wind=36, snow=2.5), 41_000)
    assert a.level == R.SEVERE
    assert [d.type for d in a.drivers] == ["wind", "snow"]


def test_drivers_carry_their_own_level_and_value():
    a = assess(_ws(wind=30, rain=0.3, snow=0.6), 1)
    assert {(d.type, d.level, d.value) for d in a.drivers} == {
        ("wind", R.MODERATE, 30),
        ("rain", R.HIGH, 0.3),
        ("snow", R.MODERATE, 0.6),
    }


def test_gusty_from_exactly_45_mph():
    assert assess(_ws(wind=10, gust=45.0), 1).gusty is True
