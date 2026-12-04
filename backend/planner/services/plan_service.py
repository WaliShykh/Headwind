from __future__ import annotations

import logging
import math
import threading
import time
from concurrent.futures import TimeoutError as WaitTimeout
from datetime import UTC, date, datetime, timedelta

from django.conf import settings
from django.core.cache import caches

from .. import deadline
from ..domain import sun
from ..domain.checkpoints import place_checkpoints
from ..domain.geometry import MI_PER_DEG_LAT, encode_polyline, point_at, simplify
from ..domain.heatmap_grid import LATTICE_DEG, bilinear_corners, corridor_grid, lattice_to_latlon
from ..domain.hos import Schedule
from ..domain.levels import ALL_LEVELS
from ..domain.models import Checkpoint, Route, TripRequest
from ..domain.ranking import FLOAT_NOISE_DP, recommend, route_key, trip_avg_risk, trip_miles
from ..domain.risk import assess
from ..domain.routes import route_samples
from ..domain.summary import summarize
from ..domain.weather import sample_at, sample_blended
from ..errors import AppError, PlannerBusy, PlanTimeout, WeatherRateLimited, WeatherUnavailable
from ..logging import request_id_var
from . import addon_service, parking_service, routing_service, weather_service
from .cache import single_flight, stable_hash

log = logging.getLogger("planner.plan")

HEATMAP_HOURS = 49
HOS_HEATMAP_MAX_HOURS = 120
FORECAST_MAX_DAYS = 15
# Weather is fetched for a fixed 7-day window from the departure date, so
# every plan departing that day shares the same cached series per grid node.
# 7 days covers the longest case (departure late in the day + ~70 h drive +
# 48 h heatmap) and still counts as one Open-Meteo call per location.
WEATHER_WINDOW_DAYS = 7

# Plans computed at the same time (cache misses). Each holds a thread for a
# few seconds and spends upstream quota, so beyond this we answer 503 at once
# instead of queueing — and threads stay free for cached plans and /health.
_compute_slots = threading.BoundedSemaphore(settings.PLANNER["MAX_CONCURRENT_PLANS"])


class RouteTooLong(AppError):
    status = 422
    code = "ROUTE_TOO_LONG"
    message = "That trip is longer than this planner supports (3,000 mi)."


def plan_key(req: TripRequest) -> str:
    dep = req.departure_utc.astimezone(UTC).replace(second=0, microsecond=0)
    parts = {
        "o": [round(req.origin.lat, 4), round(req.origin.lon, 4)],
        "d": [round(req.destination.lat, 4), round(req.destination.lon, 4)],
        "t": dep.isoformat(),
        "w": req.load_lb,
        "i": req.interval_mi,
    }
    # Only when an add-on is on, so plans without add-ons keep their keys.
    if req.addons and req.addons.cache_key():
        parts["a"] = req.addons.cache_key()
    return "plan:v5:" + stable_hash(parts)


def get_plan(req: TripRequest) -> tuple[dict, str]:
    plans = caches["plans"]
    key = plan_key(req)
    cached = plans.get(key)
    if cached is not None:
        return cached, "cache"
    budget_s = settings.PLANNER["PLAN_BUDGET_S"]
    try:
        (payload, ttl), shared = single_flight.do(key, lambda: _compute_guarded(req), timeout=budget_s + 5)
    except WaitTimeout as exc:
        raise PlanTimeout() from exc
    if shared:
        return payload, "coalesced"
    plans.set(key, payload, ttl)
    return payload, "computed"


def _compute_guarded(req: TripRequest) -> tuple[dict, int]:
    if not _compute_slots.acquire(blocking=False):
        log.warning("plan_rejected", extra={"reason": "busy"})
        raise PlannerBusy()
    try:
        with deadline.budget(settings.PLANNER["PLAN_BUDGET_S"]):
            return _compute(req, plan_key(req))
    finally:
        _compute_slots.release()


def weather_window(departure: datetime, longest_s: float, today: date) -> tuple[date, date]:
    start = (departure - timedelta(hours=1)).date()
    needed = (departure + timedelta(seconds=longest_s) + timedelta(hours=HEATMAP_HOURS + 1)).date()
    end = max(start + timedelta(days=WEATHER_WINDOW_DAYS - 1), needed)
    return start, min(end, today + timedelta(days=FORECAST_MAX_DAYS))


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _compute(req: TripRequest, key: str) -> tuple[dict, int]:
    t_start = time.perf_counter()
    departure = req.departure_utc.astimezone(UTC)
    dep_epoch = departure.timestamp()

    # 1. Routes, leaving part of the budget for the weather fetch.
    cfg = settings.PLANNER
    with deadline.budget(cfg["PLAN_BUDGET_S"] - cfg["WEATHER_RESERVE_S"]):
        route_set, routes_cached = routing_service.get_routes(req.origin, req.destination, req.load_lb)
    routes = route_set.routes
    max_mi = cfg["MAX_ROUTE_MI"]
    if min(r.distance_mi for r in routes) > max_mi * 1.25:
        raise RouteTooLong()
    t_routes = time.perf_counter()

    # 2. Checkpoints, and the corridor grid where weather is fetched. Each
    #    checkpoint is interpolated from the 4 grid nodes around it.
    addons = req.addons
    hos = addons.hos if addons else None
    placements = {r.id: place_checkpoints(r, req.interval_mi) for r in routes}
    corridor = [p for r in routes for p in route_samples(r, 2.0)]
    k, grid_cells = corridor_grid(corridor, cfg["HEATMAP_MAX_CELLS"])
    spacing_deg = round(k * LATTICE_DEG, 4)
    cp_corners = {(rid, p.index): bilinear_corners(p.lat, p.lon, k) for rid, ps in placements.items() for p in ps}
    extra = {c for corners in cp_corners.values() for c, _ in corners}
    if hos:
        extra |= {c for lat, lon in corridor for c, _ in bilinear_corners(lat, lon, k)}
    grid_cells = sorted(set(grid_cells).union(extra))

    # 3. Weather window: covers every checkpoint ETA and 48 h of heatmap.
    longest = max(r.duration_s for r in routes)
    start, end = weather_window(departure, longest, datetime.now(UTC).date())
    wx = weather_service.fetch_cells(grid_cells, start, end)
    if wx.total_failure:
        raise WeatherRateLimited() if wx.rate_limited else WeatherUnavailable()
    t_weather = time.perf_counter()

    # 4. Pure compute: assess checkpoints, summarize, rank.
    def evaluate(r: Route, schedule: Schedule | None, shift_s: float = 0.0):
        base = dep_epoch + shift_s
        ps = placements[r.id] if schedule is None else place_checkpoints(r, req.interval_mi, schedule.stop_positions())
        cps = []
        for p in ps:
            if schedule is None:
                eta = depart = base + p.eta_offset_s
                corners = cp_corners[(r.id, p.index)]
            else:
                eta = base + schedule.wall_s(p.eta_offset_s)
                depart = base + schedule.wall_s(p.eta_offset_s, after_stop=True)
                corners = bilinear_corners(p.lat, p.lon, k)
            sample = sample_blended([(wx.series.get(c), w) for c, w in corners], depart)
            assessment = assess(sample, req.load_lb) if sample else None
            cps.append(
                Checkpoint(
                    p,
                    datetime.fromtimestamp(eta, UTC),
                    sample,
                    assessment,
                    datetime.fromtimestamp(depart, UTC) if schedule else None,
                )
            )
        summary = summarize(cps, r.distance_mi, r.duration_s)
        if schedule is not None:
            summary.elapsed_s = schedule.elapsed_s
        return cps, summary

    route_payloads = []
    summaries = []
    schedules: dict[str, Schedule] = {}
    search_log: dict[str, dict] = {}
    addon_deadline = time.perf_counter() + cfg["ADDON_BUDGET_MS"] / 1000
    for r in routes:
        schedule = None
        if hos:
            schedule, search_log[r.id] = addon_service.place_stops(
                r.duration_s,
                hos,
                lambda s, r=r: route_key(evaluate(r, s)[1], r.distance_mi),
                lambda: addon_deadline - time.perf_counter(),
            )
            schedules[r.id] = schedule
        cps, summary = evaluate(r, schedule)
        summaries.append(summary)
        route_payloads.append((r, cps, summary))
    rec = recommend(summaries)

    heatmap_hours = HEATMAP_HOURS
    if hos:
        longest_h = math.ceil(max(s.elapsed_s for s in summaries) / 3600)
        heatmap_hours = min(HOS_HEATMAP_MAX_HOURS, max(HEATMAP_HOURS, longest_h + 6))
    heatmap_start = departure.replace(minute=0, second=0, microsecond=0)
    heatmap = _heatmap(grid_cells, wx.series, heatmap_start, spacing_deg, req.load_lb, heatmap_hours)
    trip_mi = trip_miles(summaries)
    routes_json = [_route_json(r, cps, s, trip_mi) for r, cps, s in route_payloads]
    addon_warnings: list[str] = []
    addon_block: dict = {}
    if addons and addons.enabled():
        addon_block = _apply_addons(
            addons, routes, route_payloads, routes_json, schedules, search_log, evaluate, addon_warnings, departure
        )
    t_compute = time.perf_counter()

    warnings = list(route_set.warnings)
    if wx.failed:
        warnings.append("WEATHER_PARTIAL")
    warnings += addon_warnings
    degraded = wx.failed or any(s.incomplete for s in summaries) or "FEWER_ROUTES" in warnings
    # Don't keep a degraded plan around: the next try may get full data.
    payload_ttl = 60 if degraded else cfg["PLAN_TTL_S"]
    if any(s.incomplete for s in summaries) and "WEATHER_PARTIAL" not in warnings:
        warnings.append("BEYOND_FORECAST")
    grid_mi = round(spacing_deg * MI_PER_DEG_LAT)

    best = routes[rec.order[0]]
    payload = {
        "generated_at": _iso(datetime.now(UTC)),
        "departure": _iso(departure),
        "recommended_route_id": best.id,
        "recommendation": {"reason": rec.reason, "advisory": rec.advisory},
        "warnings": warnings,
        "routes": routes_json,
        "heatmap": heatmap,
        "bounds": _bounds(routes),
        **({"addons": addon_block} if addon_block else {}),
        "meta": {
            "plan_key": key,
            "computed_by_request_id": request_id_var.get(),
            "interval_mi": req.interval_mi,
            "load_lb": req.load_lb,
            "routing_provider": route_set.provider,
            "routes_cached": routes_cached,
            "weather_cells": len(wx.series),
            "weather_grid_mi": grid_mi,
            "weather_cache_hits": wx.cache_hits,
            "timings": {
                "routing_ms": _ms(t_start, t_routes),
                "weather_ms": _ms(t_routes, t_weather),
                "compute_ms": _ms(t_weather, t_compute),
                "total_ms": _ms(t_start, time.perf_counter()),
            },
        },
    }
    log.info(
        "plan_ready",
        extra={
            "plan_key": key,
            "origin": [round(req.origin.lat, 2), round(req.origin.lon, 2)],
            "destination": [round(req.destination.lat, 2), round(req.destination.lon, 2)],
            "departure": _iso(departure),
            "load_lb": req.load_lb,
            "interval_mi": req.interval_mi,
            "provider": route_set.provider,
            "warnings": warnings,
            "recommended": best.id,
            "routes": len(routes),
            "checkpoints": sum(len(v) for v in placements.values()),
            "cells": len(grid_cells),
            "incomplete_routes": sum(s.incomplete for s in summaries),
            "addons": addons.enabled() if addons else [],
            "hos_search": search_log or None,
            **payload["meta"]["timings"],
        },
    )
    return payload, payload_ttl


def _ms(a: float, b: float) -> int:
    return int(round((b - a) * 1000))


def _bounds(routes: list[Route]) -> list[float]:
    lats = [p[0] for r in routes for p in r.points]
    lons = [p[1] for r in routes for p in r.points]
    return [round(min(lons), 5), round(min(lats), 5), round(max(lons), 5), round(max(lats), 5)]


def _route_json(r: Route, cps: list[Checkpoint], s, trip_mi: float) -> dict:
    letter = chr(ord("A") + int(r.id[1:]) - 1)
    return {
        "id": r.id,
        "label": f"Route {letter}",
        "synthesized": r.synthesized,
        "distance_mi": round(r.distance_mi, 1),
        "duration_s": int(round(r.duration_s)),
        "geometry": r.display or encode_polyline(simplify(r.points, 25.0), 5),
        "summary": {
            "miles_by_level": {lvl.slug: round(s.miles(lvl), FLOAT_NOISE_DP) for lvl in ALL_LEVELS},
            "unknown_mi": round(s.unknown_mi, FLOAT_NOISE_DP),
            "avg_risk": round(trip_avg_risk(s, trip_mi), FLOAT_NOISE_DP),
            "max_risk": None if s.max_risk is None else s.max_risk.slug,
            "incomplete": s.incomplete,
            "rank": s.rank,
            "recommended": s.recommended,
        },
        "checkpoints": [_checkpoint_json(c) for c in cps],
    }


def _apply_addons(addons, routes, route_payloads, routes_json, schedules, search_log, evaluate, warnings, departure):
    by_id = {r.id: (r, cps, s) for r, cps, s in route_payloads}
    block: dict = {"enabled": addons.enabled()}

    if addons.hos:
        if any(info.get("skipped") == "budget" for info in search_log.values()):
            warnings.append("HOS_PLACEMENT_SKIPPED")
        for rj in routes_json:
            r = by_id[rj["id"]][0]
            sched = schedules[r.id]
            stops, miles = [], []
            for st in sched.stops:
                mile = addon_service.stop_mile(r, st.at_drive_s)
                lat, lon = point_at(r.points, r.cum_mi, mile)
                miles.append(mile)
                stop = {
                    "kind": st.kind,
                    "reason": st.reason,
                    "start": _iso(departure + timedelta(seconds=st.start_s)),
                    "end": _iso(departure + timedelta(seconds=st.end_s)),
                    "mile": round(mile, 1),
                    "lat": round(lat, 5),
                    "lon": round(lon, 5),
                    "early_min": int(round(st.lead_s / 60)),
                }
                stops.append(stop)
            if addons.parking:
                for stop, places in zip(stops, addon_service.parking_for_stops(r, miles) or []):
                    stop["parking"] = places
            rj["hos"] = {
                "placement": addons.hos.placement,
                "driving_s": int(round(r.duration_s)),
                "elapsed_s": int(round(sched.elapsed_s)),
                "arrival": _iso(departure + timedelta(seconds=sched.elapsed_s)),
                "stops": stops,
            }
        if any(st.kind == "restart" for sched in schedules.values() for st in sched.stops):
            warnings.append("HOS_CYCLE_RESTART")
        if any(sched.elapsed_s > (HOS_HEATMAP_MAX_HOURS - 6) * 3600 for sched in schedules.values()):
            warnings.append("HOS_BEYOND_TIMELINE")
        if addons.parking:
            block["parking_data"] = parking_service.meta()
            block["attribution"] = "Truck parking: © OpenStreetMap contributors, ODbL"

    if addons.night:
        for rj in routes_json:
            _, cps, _ = by_id[rj["id"]]
            dark_mi = 0.0
            for i, (cj, c) in enumerate(zip(rj["checkpoints"], cps)):
                leave = (c.depart_utc or c.eta_utc).timestamp()
                arrive = cps[i + 1].eta_utc.timestamp() if i + 1 < len(cps) else leave
                dark = sun.is_dark(c.placement.lat, c.placement.lon, (leave + arrive) / 2)
                cj["dark"] = dark
                dark_mi += c.placement.owned_mi if dark else 0.0
            rj["night"] = {"dark_mi": round(dark_mi, 1)}

    if addons.departure_window:
        entries, complete = addon_service.departure_window(
            routes,
            lambda r, shift, sched: route_key(evaluate(r, sched, shift)[1], min(x.distance_mi for x in routes)),
            addons.hos,
        )
        for e in entries:
            e["departure"] = _iso(departure + timedelta(hours=e["offset_h"]))
        block["departure_window"] = entries
        if not complete:
            warnings.append("DEPARTURE_WINDOW_PARTIAL")
    return block


def _checkpoint_json(c: Checkpoint) -> dict:
    p, a, w = c.placement, c.assessment, c.weather
    return {
        "index": p.index,
        "mile": round(p.mile, 1),
        "owned_mi": round(p.owned_mi, 2),
        "lat": round(p.lat, 5),
        "lon": round(p.lon, 5),
        "eta": _iso(c.eta_utc),
        "data_status": "ok" if a else "unknown",
        "risk": a.level.slug if a else None,
        "gusty": a.gusty if a else False,
        "weather": None
        if w is None
        else {"wind_mph": w.wind_mph, "gust_mph": w.gust_mph, "rain_inhr": w.rain_inhr, "snow_inhr": w.snow_inhr},
        **({"depart": _iso(c.depart_utc), "kind": p.kind} if c.depart_utc is not None else {}),
        "drivers": []
        if a is None
        else [
            {
                k: v
                for k, v in {"type": d.type, "level": d.level.slug, "value": d.value, "rule": d.rule}.items()
                if v is not None
            }
            for d in a.drivers
        ],
    }


def _heatmap(
    cells, series_by_cell, start: datetime, spacing_deg: float, load_lb: int, hours: int = HEATMAP_HOURS
) -> dict:
    start_epoch = int(start.timestamp())
    coverage = 0
    out_cells = []
    for cell in cells:
        series = series_by_cell.get(cell)
        levels, wind, rain, snow = [], [], [], []
        for h in range(hours):
            sample = sample_at(series, start_epoch + h * 3600) if series else None
            if sample is None:
                levels.append(-1), wind.append(-1), rain.append(-1), snow.append(-1)
                continue
            levels.append(int(assess(sample, load_lb).level))
            wind.append(math.floor(sample.wind_mph))
            rain.append(round(sample.rain_inhr * 100))
            snow.append(round(sample.snow_inhr * 100))
        last_known = max((h for h, v in enumerate(levels) if v >= 0), default=-1)
        coverage = max(coverage, last_known + 1)
        lat, lon = lattice_to_latlon(cell)
        out_cells.append([lat, lon, levels, wind, rain, snow])
    return {
        "start": _iso(start),
        "hours": hours,
        "coverage_hours": coverage,
        "spacing_deg": spacing_deg,
        # [lat, lon, levels, wind whole mph rounded down, rain 0.01 in/hr, snow 0.01 in/hr], one value per hour
        "cells": out_cells,
    }
