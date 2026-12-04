from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from django.core.cache import caches

from planner.domain.geometry import encode_polyline

VALHALLA = "https://valhalla1.openstreetmap.de/route"
OSRM = "https://router.project-osrm.org/route/v1/driving/"
OPEN_METEO = "https://api.open-meteo.com/v1/forecast"
PHOTON = "https://photon.komoot.io/api/"

ORIGIN = (40.0, -100.0)
DEST = (42.0, -100.0)


@pytest.fixture(autouse=True)
def _clean_cache(settings):
    settings.REST_FRAMEWORK = {**settings.REST_FRAMEWORK}
    for alias in settings.CACHES:
        caches[alias].clear()
    yield
    for alias in settings.CACHES:
        caches[alias].clear()


@pytest.fixture(autouse=True)
def _no_backoff(monkeypatch):
    monkeypatch.setattr("planner.providers.base._backoff", lambda: None)


def line(*waypoints, steps=40):
    pts = []
    for (a_lat, a_lon), (b_lat, b_lon) in zip(waypoints, waypoints[1:]):
        for i in range(steps):
            t = i / steps
            pts.append((a_lat + (b_lat - a_lat) * t, a_lon + (b_lon - a_lon) * t))
    pts.append(waypoints[-1])
    return pts


ROUTE_STRAIGHT = line(ORIGIN, DEST)
ROUTE_EAST = line(ORIGIN, (41.0, -99.0), DEST)
ROUTE_WEST = line(ORIGIN, (41.0, -101.0), DEST)


def valhalla_trip(points, seconds):
    n = len(points) - 1
    return {
        "legs": [
            {
                "shape": encode_polyline(points, 6),
                "maneuvers": [
                    {"begin_shape_index": 0, "end_shape_index": n, "time": seconds},
                    {"begin_shape_index": n, "end_shape_index": n, "time": 0},
                ],
            }
        ],
        "summary": {"time": seconds},
    }


def valhalla_body(*routes):
    trips = [valhalla_trip(p, s) for p, s in routes]
    body = {"trip": trips[0]}
    if len(trips) > 1:
        body["alternates"] = [{"trip": t} for t in trips[1:]]
    return body


def osrm_body(*routes):
    out = []
    for points, seconds in routes:
        n = len(points) - 1
        out.append(
            {
                "geometry": encode_polyline(points, 6),
                "legs": [{"annotation": {"duration": [seconds / n] * n}}],
                "duration": seconds,
            }
        )
    return {"code": "Ok", "routes": out}


def open_meteo_responder(wind_fn=lambda lat, lon: 10.0, rain_fn=lambda lat, lon: 0.0, wind_at=None, until=None):
    def handler(request: httpx.Request):
        q = parse_qs(urlparse(str(request.url)).query)
        lats = [float(x) for x in q["latitude"][0].split(",")]
        lons = [float(x) for x in q["longitude"][0].split(",")]
        start = date.fromisoformat(q["start_date"][0])
        end = date.fromisoformat(q["end_date"][0])
        hours = int(((end - start).days + 1) * 24)
        t0 = datetime(start.year, start.month, start.day, tzinfo=UTC)
        if until is not None:
            hours = min(hours, int((until - t0).total_seconds() // 3600) + 1)
        stamps = [t0 + timedelta(hours=h) for h in range(hours)]
        times = [t.strftime("%Y-%m-%dT%H:%M") for t in stamps]
        items = []
        for lat, lon in zip(lats, lons):
            items.append(
                {
                    "latitude": lat,
                    "longitude": lon,
                    "hourly": {
                        "time": times,
                        "wind_speed_10m": [wind_at(t) for t in stamps] if wind_at else [wind_fn(lat, lon)] * hours,
                        "wind_gusts_10m": [wind_fn(lat, lon) * 1.3] * hours,
                        "rain": [rain_fn(lat, lon)] * hours,
                        "snowfall": [0.0] * hours,
                    },
                }
            )
        return httpx.Response(200, json=items if len(items) > 1 else items[0])

    return handler


def trip_body(**over):
    dep = (datetime.now(UTC) + timedelta(hours=2)).replace(minute=0, second=0, microsecond=0)
    body = {
        "origin": {"lat": ORIGIN[0], "lon": ORIGIN[1], "label": "Origin"},
        "destination": {"lat": DEST[0], "lon": DEST[1], "label": "Destination"},
        "departure": dep.isoformat().replace("+00:00", "Z"),
        "load_lb": 35_000,
        "interval_mi": 25,
    }
    body.update(over)
    return body
