from __future__ import annotations

import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as WaitTimeout
from dataclasses import dataclass, field

from django.conf import settings
from django.core.cache import cache

from .. import deadline
from ..concurrency import map_with_context
from ..domain.geometry import encode_polyline, simplify
from ..domain.models import LatLon, Place, Route
from ..domain.routes import compact, dedupe, detour_candidates, is_duplicate, join_routes, leg_waypoints
from ..errors import RouteNotFound, RoutingUnavailable, UpstreamError
from ..providers import osrm, valhalla
from .cache import single_flight, stable_hash

log = logging.getLogger("planner.routing")

TARGET_ROUTES = 3
MAX_DETOUR_DURATION_RATIO = 1.5
MAX_DETOUR_DISTANCE_RATIO = 1.6
DETOUR_WAVE_SIZE = 3
# Don't start a wave of detours with less time than this left: a wave that
# can't finish only burns upstream quota.
MIN_WAVE_BUDGET_S = 4.0
DEGRADED_TTL_S = 120
# Trips too long for one truck-routing request are routed as a chain of legs
# along a car route's corridor. Each leg is kept this far inside the server's
# straight-line limit, and a trucked route may not come out more than this
# much longer than the corridor it follows (a bad snap at a seam adds a loop).
LEG_LIMIT_FRACTION = 0.85
MAX_TRUCKED_STRETCH = 1.25
DISPLAY_TOLERANCE_M = 25.0

Fetcher = Callable[[Place, Place, int, LatLon | None], list[Route]]


@dataclass(frozen=True)
class Provider:
    name: str
    fetch: Fetcher
    max_leg_mi: Callable[[], float | None]


TRUCK = Provider(valhalla.NAME, valhalla.fetch_routes, valhalla.max_locations_distance_mi)
CORRIDORS = Provider(osrm.NAME, osrm.fetch_routes, lambda: None)


@dataclass
class RouteSet:
    routes: list[Route]
    warnings: list[str] = field(default_factory=list)
    provider: str = ""


def get_routes(origin: Place, destination: Place, load_lb: int) -> tuple[RouteSet, bool]:
    key = "routes:v2:" + stable_hash(
        [
            round(origin.lat, 4),
            round(origin.lon, 4),
            round(destination.lat, 4),
            round(destination.lon, 4),
            round(load_lb, -3),
        ]
    )
    cached = cache.get(key)
    if cached is not None:
        return cached, True
    try:
        result, shared = single_flight.do(
            key, lambda: _compute(origin, destination, load_lb), timeout=deadline.cap(60.0)
        )
    except WaitTimeout as exc:
        raise RoutingUnavailable() from exc
    if not shared:
        full = len(result.routes) >= TARGET_ROUTES
        cache.set(key, result, settings.PLANNER["ROUTES_TTL_S"] if full else DEGRADED_TTL_S)
    return result, shared


def _compute(origin: Place, destination: Place, load_lb: int) -> RouteSet:
    try:
        routes = _route_set(TRUCK, origin, destination, load_lb)
    except UpstreamError as exc:
        if exc.reason != "distance_limit":
            raise _routing_error(TRUCK, exc) from exc
        routes = _long_trip(origin, destination, load_lb)
    warnings = ["FEWER_ROUTES"] if len(routes) < TARGET_ROUTES else []
    for i, r in enumerate(routes):
        r.id = f"r{i + 1}"
        r.display = encode_polyline(simplify(r.points, DISPLAY_TOLERANCE_M), 5)
    log.info(
        "routes_ready",
        extra={"provider": TRUCK.name, "count": len(routes), "synthesized": sum(r.synthesized for r in routes)},
    )
    return RouteSet(routes=routes, warnings=warnings, provider=TRUCK.name)


def _route_set(provider: Provider, origin: Place, destination: Place, load_lb: int) -> list[Route]:
    routes = provider.fetch(origin, destination, load_lb, None)
    if not routes:
        raise RouteNotFound()
    routes = dedupe(sorted((compact(r) for r in routes), key=lambda r: r.duration_s))
    if len(routes) < TARGET_ROUTES:
        routes = _synthesize(routes, provider, origin, destination, load_lb)
    return routes


def _long_trip(origin: Place, destination: Place, load_lb: int) -> list[Route]:
    try:
        corridors = _route_set(CORRIDORS, origin, destination, load_lb)
    except UpstreamError as exc:
        raise _routing_error(CORRIDORS, exc) from exc
    trucked = _truck_along(corridors, load_lb)
    if not trucked:
        raise RoutingUnavailable()
    return trucked


def _routing_error(provider: Provider, exc: UpstreamError) -> Exception:
    if exc.reason == "no_route":
        return RouteNotFound()
    log.warning(
        "routing_provider_failed", extra={"provider": provider.name, "reason": exc.reason, "status": exc.status}
    )
    return RoutingUnavailable()


def _synthesize(
    routes: list[Route], provider: Provider, origin: Place, destination: Place, load_lb: int
) -> list[Route]:
    fastest = routes[0]
    limit = provider.max_leg_mi()
    candidates = detour_candidates(fastest, max_leg_mi=None if limit is None else limit * 0.98)
    kept = list(routes)

    dropped = {"failed": 0, "too_slow": 0, "too_long": 0, "duplicate": 0}

    def attempt(via: LatLon) -> Route | None:
        try:
            found = provider.fetch(origin, destination, load_lb, via)
        except UpstreamError as exc:
            log.info(
                "detour_candidate_failed",
                extra={"provider": provider.name, "reason": exc.reason, "status": exc.status},
            )
            return None
        return compact(found[0]) if found else None

    with ThreadPoolExecutor(max_workers=DETOUR_WAVE_SIZE) as pool:
        for start in range(0, len(candidates), DETOUR_WAVE_SIZE):
            left = deadline.remaining()
            if left is not None and left < MIN_WAVE_BUDGET_S:
                log.info("detours_stopped", extra={"reason": "deadline", "kept": len(kept)})
                break
            wave = candidates[start : start + DETOUR_WAVE_SIZE]
            for route in map_with_context(pool, attempt, wave):
                if len(kept) >= TARGET_ROUTES:
                    continue
                if route is None:
                    dropped["failed"] += 1
                    continue
                if route.duration_s > fastest.duration_s * MAX_DETOUR_DURATION_RATIO:
                    dropped["too_slow"] += 1
                    continue
                if route.distance_mi > fastest.distance_mi * MAX_DETOUR_DISTANCE_RATIO:
                    dropped["too_long"] += 1
                    continue
                if any(is_duplicate(route, k) for k in kept):
                    dropped["duplicate"] += 1
                    continue
                route.synthesized = True
                kept.append(route)
            if len(kept) >= TARGET_ROUTES:
                break
    log.info(
        "detours_done", extra={"provider": provider.name, "candidates": len(candidates), "kept": len(kept), **dropped}
    )
    return sorted(kept, key=lambda r: (r.synthesized, r.duration_s))


def _truck_along(corridors: list[Route], load_lb: int) -> list[Route]:
    limit = valhalla.max_locations_distance_mi() * LEG_LIMIT_FRACTION
    plans = []
    for corridor in corridors:
        cuts = leg_waypoints(corridor, limit)
        plans.append([(a, b, ha, hb) for (a, ha), (b, hb) in zip(cuts, cuts[1:])])
    jobs = [(i, leg) for i, legs in enumerate(plans) for leg in legs]

    def attempt(job: tuple[int, tuple]) -> Route | None:
        left = deadline.remaining()
        if left is not None and left < MIN_WAVE_BUDGET_S:
            return None
        _, (a, b, ha, hb) = job
        try:
            return compact(valhalla.fetch_leg(a, b, load_lb, ha, hb))
        except UpstreamError as exc:
            log.info("truck_leg_failed", extra={"reason": exc.reason, "status": exc.status})
            return None

    with ThreadPoolExecutor(max_workers=DETOUR_WAVE_SIZE) as pool:
        results = list(map_with_context(pool, attempt, jobs))

    by_corridor: dict[int, list[Route | None]] = {}
    for (i, _), leg in zip(jobs, results):
        by_corridor.setdefault(i, []).append(leg)
    trucked: list[Route] = []
    dropped = {"leg_failed": 0, "stretched": 0, "duplicate": 0}
    for i, corridor in enumerate(corridors):
        legs = by_corridor.get(i, [])
        if not legs or any(leg is None for leg in legs):
            dropped["leg_failed"] += 1
            continue
        route = legs[0]
        for leg in legs[1:]:
            route = join_routes(route, leg)
        route = compact(route)
        if route.distance_mi > corridor.distance_mi * MAX_TRUCKED_STRETCH:
            dropped["stretched"] += 1
            continue
        if any(is_duplicate(route, k) for k in trucked):
            dropped["duplicate"] += 1
            continue
        route.synthesized = corridor.synthesized
        trucked.append(route)
    log.info(
        "truck_legs_done",
        extra={"corridors": len(corridors), "legs": len(jobs), "kept": len(trucked), **dropped},
    )
    trucked.sort(key=lambda r: (r.synthesized, r.duration_s))
    return trucked
