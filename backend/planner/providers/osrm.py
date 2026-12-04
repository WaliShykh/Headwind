from __future__ import annotations

from django.conf import settings

from ..domain.geometry import decode_polyline
from ..domain.models import LatLon, Place, Route
from ..domain.routes import build_route
from ..errors import UpstreamError
from .base import parsing, request_json

NAME = "osrm"
_NO_ROUTE = {"NoRoute", "NoSegment", "NoMatch"}


def _parse(route: dict) -> Route:
    points = decode_polyline(route["geometry"], 6)
    seconds: list[float] = []
    for leg in route["legs"]:
        seconds.extend(float(x) for x in leg["annotation"]["duration"])
    if len(seconds) != len(points) - 1:
        raise UpstreamError(NAME, "annotation_mismatch")
    return build_route(points, seconds, profile="car", provider=NAME)


def fetch_routes(origin: Place, destination: Place, load_lb: int, via: LatLon | None = None) -> list[Route]:
    cfg = settings.PLANNER
    coords = [(origin.lat, origin.lon)] + ([via] if via else []) + [(destination.lat, destination.lon)]
    path = ";".join(f"{lon:.6f},{lat:.6f}" for lat, lon in coords)
    params = {
        "overview": "full",
        "geometries": "polyline6",
        "annotations": "duration",
        "steps": "false",
        "alternatives": "false" if via else "2",
    }
    try:
        data = request_json(
            NAME, "GET", f"{cfg['OSRM_URL']}/route/v1/driving/{path}", params=params, timeout=cfg["ROUTING_TIMEOUT_S"]
        )
    except UpstreamError as exc:
        if exc.status == 400 and exc.body.get("code") in _NO_ROUTE:
            raise UpstreamError(NAME, "no_route", exc.status, exc.body) from exc
        raise
    with parsing(NAME):
        code = data.get("code")
        if code != "Ok":
            raise UpstreamError(NAME, "no_route" if code in _NO_ROUTE else f"code_{code}")
        return [_parse(r) for r in data["routes"]]
