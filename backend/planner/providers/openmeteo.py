from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime

from django.conf import settings

from ..domain.models import LatLon
from ..domain.weather import HourlySeries
from ..errors import UpstreamError
from .base import parsing, request_json

NAME = "open-meteo"
# "rain" is large-scale rain only; convective rain (thunderstorms, the heavy
# rates) is reported separately as "showers", so both are requested and summed.
HOURLY = "wind_speed_10m,wind_gusts_10m,rain,showers,snowfall"


def _epoch(iso_minute: str) -> int:
    return int(datetime.fromisoformat(iso_minute).replace(tzinfo=UTC).timestamp())


# Units we rely on (requested with precipitation_unit=inch). Checked so a
# silent API change can't turn centimetres of snow into inches.
_EXPECTED_UNITS = {"rain": "inch", "showers": "inch", "snowfall": "inch"}


def _parse(item: dict) -> HourlySeries | None:
    units = item.get("hourly_units") or {}
    for key, unit in _EXPECTED_UNITS.items():
        if key in units and units[key] != unit:
            raise UpstreamError(NAME, f"unexpected_unit_{key}")
    hourly = item.get("hourly") or {}
    times = hourly.get("time") or []
    if not times:
        return None
    n = len(times)
    rain = hourly.get("rain") or [None] * n
    showers = hourly.get("showers") or [0.0] * n
    return HourlySeries(
        start_epoch=_epoch(times[0]),
        wind=tuple(hourly.get("wind_speed_10m") or ()),
        gust=tuple(hourly.get("wind_gusts_10m") or (None,) * n),
        rain=tuple(None if r is None else r + (s or 0.0) for r, s in zip(rain, showers)),
        snow=tuple(hourly.get("snowfall") or ()),
    )


def fetch_series(points: Sequence[LatLon], start: date, end: date) -> list[HourlySeries | None]:
    if not points:
        return []
    cfg = settings.PLANNER
    params = {
        "latitude": ",".join(f"{p[0]:.4f}" for p in points),
        "longitude": ",".join(f"{p[1]:.4f}" for p in points),
        "hourly": HOURLY,
        "wind_speed_unit": "mph",
        "precipitation_unit": "inch",
        "timezone": "UTC",
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
    }
    base = cfg["OPEN_METEO_URL"]
    if cfg["OPEN_METEO_API_KEY"]:
        params["apikey"] = cfg["OPEN_METEO_API_KEY"]
        base = base.replace("://api.", "://customer-api.")
    data = request_json(
        NAME, "GET", f"{base}/v1/forecast", params=params, timeout=cfg["WEATHER_TIMEOUT_S"], retry_on_429=False
    )
    items = data if isinstance(data, list) else [data]
    if len(items) != len(points):
        raise UpstreamError(NAME, "count_mismatch")
    with parsing(NAME):
        return [_parse(i) for i in items]
