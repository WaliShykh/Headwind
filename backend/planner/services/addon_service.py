from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence

from django.conf import settings
from django.core.cache import cache

from ..domain import parking
from ..domain.geometry import interp
from ..domain.hos import Schedule, build_schedule
from ..domain.models import Route
from ..providers import photon
from . import parking_service

log = logging.getLogger("planner.addons")

STEP_S = 15 * 60
MAX_LEAD_S = {"break": 2 * 3600, "rest": 3 * 3600, "restart": 3 * 3600}
Key = tuple


def risky(key: Key) -> bool:
    return any(key[i] > 0 for i in range(3))


def place_stops(
    total_drive_s: float,
    choice,
    score: Callable[[Schedule], Key],
    time_left: Callable[[], float],
) -> tuple[Schedule, dict]:
    base = build_schedule(total_drive_s, choice.state)
    info = {"evaluated": 0, "moved": 0, "skipped": None}
    if choice.placement != "weather" or not base.stops:
        return base, info
    best, best_key, best_leads = base, score(base), []
    info["evaluated"] = 1
    if not risky(best_key):
        info["skipped"] = "no_risk"
        return base, info
    max_elapsed = base.elapsed_s + settings.PLANNER["HOS_MAX_SLIP_S"]
    k = 0
    while k < len(best.stops):
        prefix = (best_leads + [0.0] * k)[:k]
        stop_leads = best_leads[k] if k < len(best_leads) else 0.0
        for lead in range(STEP_S, MAX_LEAD_S[best.stops[k].kind] + 1, STEP_S):
            if time_left() <= 0:
                info["skipped"] = "budget"
                return best, info
            leads = prefix + [float(lead)]
            cand = build_schedule(total_drive_s, choice.state, leads)
            if cand.elapsed_s > max_elapsed:
                continue
            key = score(cand)
            info["evaluated"] += 1
            if key < best_key:
                best, best_key, stop_leads = cand, key, float(lead)
        best_leads = prefix + [stop_leads]
        k += 1
    info["moved"] = sum(1 for s in best.stops if s.lead_s > 0)
    return best, info


def stop_mile(route: Route, at_drive_s: float) -> float:
    return interp(route.cum_s, route.cum_mi, at_drive_s)


def parking_for_stops(route: Route, stop_miles: Sequence[float]) -> list[list[dict]] | None:
    idx = parking_service.index()
    if idx is None:
        return None
    cfg = settings.PLANNER
    out = []
    prev = 0.0
    for m in stop_miles:
        out.append(
            parking.near_stop(
                idx,
                route.points,
                route.cum_mi,
                planned_mile=m,
                from_mile=max(0.0, prev, m - cfg["PARKING_BACK_MI"]),
                corridor_mi=cfg["PARKING_CORRIDOR_MI"],
                detour_factor=cfg["PARKING_DETOUR_FACTOR"],
                limit=cfg["PARKING_PER_STOP"],
            )
        )
        prev = m
    return out


def town_near(lat: float, lon: float) -> str | None:
    key = f"geo:v1:rev:{lat:.2f}:{lon:.2f}"
    hit = cache.get(key)
    if hit is not None:
        return hit or None
    name = photon.reverse(lat, lon)
    cache.set(key, name or "", settings.PLANNER["GEOCODE_TTL_S"])
    return name


def departure_window(
    routes: Sequence[Route],
    evaluate: Callable[[Route, float, Schedule | None], Key],
    hos_choice,
    hours: int = 24,
    budget_s: float | None = None,
) -> tuple[list[dict], bool]:
    if budget_s is None:
        budget_s = settings.PLANNER["ADDON_BUDGET_MS"] / 1000
    t0 = time.perf_counter()
    entries = []
    for h in range(hours):
        if time.perf_counter() - t0 > budget_s:
            return entries, False
        best = None
        by_route = []
        for i, r in enumerate(routes):
            sched = build_schedule(r.duration_s, hos_choice.state) if hos_choice else None
            key = evaluate(r, h * 3600.0, sched)
            by_route.append(_window_figures(r, key, sched))
            if best is None or (key, i) < (best[0], best[1]):
                best = (key, i, r, sched)
        key, _, r, sched = best
        entries.append({"offset_h": h, **_window_figures(r, key, sched), "by_route": by_route})
    return entries, True


def _window_figures(route: Route, key: Key, sched: Schedule | None) -> dict:
    return {
        "route_id": route.id,
        "no_travel_mi": key[0],
        "severe_mi": key[1],
        "high_or_unknown_mi": key[2],
        "avg_risk": key[3],
        "elapsed_s": int(round(sched.elapsed_s if sched else route.duration_s)),
    }
