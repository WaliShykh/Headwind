from __future__ import annotations

from django.conf import settings

from ..domain.geometry import decode_polyline, haversine_mi
from ..domain.models import LatLon, Place, Route
from ..domain.routes import build_route, join_routes, seconds_from_spans
from ..errors import UpstreamError
from .base import parsing, request_json

LB_TO_TONNES = 0.000453592
# Valhalla's truck `weight` is gross vehicle weight; the user enters cargo.
# A typical empty tractor + 53 ft trailer weighs about 35,000 lb.
TRUCK_TARE_LB = 35_000
_NO_ROUTE_CODES = {170, 171, 172, 442, 443}
# 154: the server's limit on the straight-line distance between successive
# locations (summed). The public instance allows 1,500 km for every costing.
_DISTANCE_LIMIT_CODE = 154

NAME = "valhalla"


def max_locations_distance_mi() -> float:
    return settings.PLANNER["VALHALLA_MAX_DISTANCE_KM"] / 1.609344


def locations_distance_mi(points: list[LatLon]) -> float:
    return sum(haversine_mi(points[i], points[i + 1]) for i in range(len(points) - 1))


def _parse_trip(trip: dict) -> Route:
    points: list[LatLon] = []
    spans: list[tuple[int, int, float]] = []
    for leg in trip["legs"]:
        shape = decode_polyline(leg["shape"], 6)
        offset = 0 if not points else len(points) - 1
        if points:
            shape = shape[1:]
        points.extend(shape)
        for m in leg.get("maneuvers", []):
            spans.append((m["begin_shape_index"] + offset, m["end_shape_index"] + offset, float(m.get("time", 0))))
    if len(points) < 2:
        raise UpstreamError(NAME, "empty_geometry")
    return build_route(points, seconds_from_spans(points, spans), profile="truck", provider=NAME)


def fetch_routes(
    origin: Place, destination: Place, load_lb: int, via: LatLon | None = None, alternates: int = 2
) -> list[Route]:
    limit = max_locations_distance_mi()
    chain = [(origin.lat, origin.lon)] + ([via] if via else []) + [(destination.lat, destination.lon)]
    if locations_distance_mi(chain) > limit:
        if via and all(locations_distance_mi(chain[i : i + 2]) <= limit for i in range(2)):
            # Each leg fits the server limit on its own: route them separately.
            v = Place(via[0], via[1])
            first = fetch_routes(origin, v, load_lb, alternates=0)[0]
            second = fetch_routes(v, destination, load_lb, alternates=0)[0]
            return [join_routes(first, second)]
        raise UpstreamError(NAME, "distance_limit")
    locations = [{"lat": origin.lat, "lon": origin.lon, "type": "break"}]
    if via:
        locations.append({"lat": via[0], "lon": via[1], "type": "through"})
    locations.append({"lat": destination.lat, "lon": destination.lon, "type": "break"})
    return _route(locations, load_lb, alternates if not via else 0)


def fetch_leg(start: LatLon, end: LatLon, load_lb: int, start_heading: float, end_heading: float) -> Route:
    if locations_distance_mi([start, end]) > max_locations_distance_mi():
        raise UpstreamError(NAME, "distance_limit")
    locations = [
        {"lat": start[0], "lon": start[1], "type": "break", "heading": round(start_heading), "heading_tolerance": 45},
        {"lat": end[0], "lon": end[1], "type": "break", "heading": round(end_heading), "heading_tolerance": 45},
    ]
    return _route(locations, load_lb, 0)[0]


def _route(locations: list[dict], load_lb: int, alternates: int) -> list[Route]:
    cfg = settings.PLANNER
    body = {
        "locations": locations,
        "costing": "truck",
        "costing_options": {"truck": {"weight": round((TRUCK_TARE_LB + load_lb) * LB_TO_TONNES, 2)}},
        "directions_type": "maneuvers",
        "units": "miles",
    }
    if alternates:
        body["alternates"] = alternates
    try:
        data = request_json(NAME, "POST", f"{cfg['VALHALLA_URL']}/route", json=body, timeout=cfg["ROUTING_TIMEOUT_S"])
    except UpstreamError as exc:
        code = exc.body.get("error_code") if exc.status == 400 else None
        if code in _NO_ROUTE_CODES:
            raise UpstreamError(NAME, "no_route", exc.status, exc.body) from exc
        if code == _DISTANCE_LIMIT_CODE:
            raise UpstreamError(NAME, "distance_limit", exc.status, exc.body) from exc
        raise
    with parsing(NAME):
        trips = [data["trip"]] + [alt["trip"] for alt in data.get("alternates", []) if "trip" in alt]
        return [_parse_trip(t) for t in trips]
