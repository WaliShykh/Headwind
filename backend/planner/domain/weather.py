from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .models import WeatherSample


@dataclass(frozen=True)
class HourlySeries:
    start_epoch: int
    wind: tuple[float | None, ...]
    gust: tuple[float | None, ...]
    rain: tuple[float | None, ...]
    snow: tuple[float | None, ...]

    @property
    def end_epoch(self) -> int:
        return self.start_epoch + (len(self.wind) - 1) * 3600

    def to_json(self) -> dict:
        return {"s": self.start_epoch, "w": self.wind, "g": self.gust, "r": self.rain, "n": self.snow}

    @classmethod
    def from_json(cls, d: dict) -> HourlySeries:
        return cls(d["s"], tuple(d["w"]), tuple(d["g"]), tuple(d["r"]), tuple(d["n"]))


def _lerp(values: Sequence[float | None], i: int, t: float) -> float | None:
    a = values[i]
    b = values[i + 1] if i + 1 < len(values) else a
    if a is None or b is None:
        return None
    return a + (b - a) * t


Raw = tuple[float, float | None, float, float]


# Wind is an instantaneous value at the top of the hour. Precipitation at hour
# T is the total over the hour *before* T, so it describes the moment T - 30
# min: precipitation is looked up half an hour later than wind.
PRECIP_LAG_S = 1800


def _pos(series: HourlySeries, epoch: float) -> tuple[int, float]:
    pos = (epoch - series.start_epoch) / 3600.0
    i = min(int(pos), len(series.wind) - 1)
    return i, pos - i


def _raw_at(series: HourlySeries, epoch: float) -> Raw | None:
    n = len(series.wind)
    if n == 0 or epoch < series.start_epoch or epoch > series.end_epoch:
        return None
    i, t = _pos(series, epoch)
    wind = _lerp(series.wind, i, t)
    gust = _lerp(series.gust, i, t)
    j, u = _pos(series, epoch + PRECIP_LAG_S)
    rain = _lerp(series.rain, j, u)
    snow = _lerp(series.snow, j, u)
    if wind is None or rain is None or snow is None:
        return None
    return (wind, gust, rain, snow)


def _rounded(wind: float, gust: float | None, rain: float, snow: float) -> WeatherSample:
    # Round to the precision the UI shows (wind 0.1 mph, precipitation 0.01
    # in/hr) before classifying, so the number on screen is exactly the
    # number judged: "55.0 mph" is always No Travel, "1.00 in/hr" always Severe.
    return WeatherSample(
        wind_mph=round(wind, 1),
        gust_mph=None if gust is None else round(gust, 1),
        rain_inhr=round(rain, 2),
        snow_inhr=round(snow, 2),
    )


def sample_at(series: HourlySeries, epoch: float) -> WeatherSample | None:
    raw = _raw_at(series, epoch)
    return None if raw is None else _rounded(*raw)


def sample_blended(weighted: Sequence[tuple[HourlySeries | None, float]], epoch: float) -> WeatherSample | None:
    acc = [0.0, 0.0, 0.0, 0.0]
    gust_w = total_w = 0.0
    for series, w in weighted:
        if series is None or w <= 0:
            continue
        raw = _raw_at(series, epoch)
        if raw is None:
            continue
        wind, gust, rain, snow = raw
        acc[0] += wind * w
        acc[2] += rain * w
        acc[3] += snow * w
        total_w += w
        if gust is not None:
            acc[1] += gust * w
            gust_w += w
    if total_w <= 0:
        return None
    return _rounded(
        acc[0] / total_w,
        acc[1] / gust_w if gust_w > 0 else None,
        acc[2] / total_w,
        acc[3] / total_w,
    )


def hour_index(series: HourlySeries, epoch: int) -> int | None:
    if epoch < series.start_epoch or epoch > series.end_epoch:
        return None
    return (epoch - series.start_epoch) // 3600
