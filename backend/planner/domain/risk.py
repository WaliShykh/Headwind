from __future__ import annotations

from .levels import RiskLevel
from .models import Assessment, Driver, WeatherSample

GUSTY_THRESHOLD_MPH = 45.0

L, M, H, S, NT = (
    RiskLevel.LOW,
    RiskLevel.MODERATE,
    RiskLevel.HIGH,
    RiskLevel.SEVERE,
    RiskLevel.NO_TRAVEL,
)


def classify_wind(mph: float) -> RiskLevel:
    if mph >= 55:
        return NT
    if mph >= 45:
        return S
    if mph >= 35:
        return H
    if mph >= 25:
        return M
    return L


def classify_rain(in_hr: float) -> RiskLevel:
    if in_hr > 1.00:
        return NT
    if in_hr >= 0.50:
        return S
    if in_hr >= 0.25:
        return H
    if in_hr >= 0.10:
        return M
    return L


def classify_snow(in_hr: float) -> RiskLevel:
    if in_hr > 3.0:
        return NT
    if in_hr >= 2.0:
        return S
    if in_hr >= 1.0:
        return H
    if in_hr >= 0.5:
        return M
    return L


def load_rule(wind_mph: float, load_lb: int) -> tuple[RiskLevel, str | None]:
    if wind_mph >= 55:
        return NT, "wind_55_plus_any_load"
    if wind_mph >= 45 and load_lb > 30_000:
        return NT, "wind_45_54_over_30000"
    if wind_mph >= 35 and wind_mph < 45 and load_lb > 40_000:
        return S, "wind_35_44_over_40000"
    return L, None


def assess(weather: WeatherSample, load_lb: int) -> Assessment:
    wind = classify_wind(weather.wind_mph)
    rain = classify_rain(weather.rain_inhr)
    snow = classify_snow(weather.snow_inhr)

    drivers: list[Driver] = []
    if wind > L:
        drivers.append(Driver("wind", wind, weather.wind_mph))
    if rain > L:
        drivers.append(Driver("rain", rain, weather.rain_inhr))
    if snow > L:
        drivers.append(Driver("snow", snow, weather.snow_inhr))

    base = max(wind, rain, snow)
    floor, rule = load_rule(weather.wind_mph, load_lb)
    level = max(base, floor)
    # Only report the load rule when it is what decided the level. The ≥55 mph
    # rule never escalates (wind alone is already No Travel), so it is omitted.
    if rule and floor > base:
        drivers.append(Driver("load_rule", floor, float(load_lb), rule))

    gusty = weather.gust_mph is not None and weather.gust_mph >= GUSTY_THRESHOLD_MPH
    return Assessment(level=level, drivers=tuple(drivers), gusty=gusty)
