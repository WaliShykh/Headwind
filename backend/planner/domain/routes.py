from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import replace

from .geometry import (
    bearing_deg,
    cumulative,
    destination_point,
    haversine_mi,
    overlap_ratio,
    point_at,
    sample_every,
    segment_lengths,
    simplify_indices,
)
from .models import LatLon, Route


def build_route(points: Sequence[LatLon], seg_seconds: Sequence[float], **kw) -> Route:
    if len(seg_seconds) != len(points) - 1:
        raise ValueError("seg_seconds must have len(points) - 1 entries")
    seg_mi = segment_lengths(points)
    return Route(
        points=list(points),
        cum_mi=cumulative(seg_mi),
        cum_s=cumulative(max(0.0, s) for s in seg_seconds),
        **kw,
    )


def compact(route: Route, tolerance_m: float = 5.0) -> Route:
    keep = simplify_indices(route.points, tolerance_m)
    if len(keep) == len(route.points):
        return route
    return replace(
        route,
        points=[route.points[i] for i in keep],
        cum_mi=[route.cum_mi[i] for i in keep],
        cum_s=[route.cum_s[i] for i in keep],
    )


def seconds_from_spans(points: Sequence[LatLon], spans: Sequence[tuple[int, int, float]]) -> list[float]:
    seg_mi = segment_lengths(points)
    out = [0.0] * len(seg_mi)
    for begin, end, seconds in spans:
        if seconds <= 0:
            continue
        begin = max(0, begin)
        end = min(len(seg_mi), end)
        length = sum(seg_mi[begin:end])
        if end <= begin or length <= 0:
            target = min(max(begin, 0), len(out) - 1)
            if target >= 0:
                out[target] += seconds
            continue
        for i in range(begin, end):
            out[i] += seconds * seg_mi[i] / length
    return out


def route_samples(route: Route, step_mi: float = 1.0) -> list[LatLon]:
    return sample_every(route.points, route.cum_mi, step_mi)


def is_duplicate(a: Route, b: Route, threshold: float = 0.9) -> bool:
    return overlap_ratio(route_samples(a), route_samples(b)) > threshold


def dedupe(routes: Sequence[Route], threshold: float = 0.9) -> list[Route]:
    kept: list[Route] = []
    kept_samples: list[list[LatLon]] = []
    for r in routes:
        s = route_samples(r)
        if any(overlap_ratio(s, ks) > threshold for ks in kept_samples):
            continue
        kept.append(r)
        kept_samples.append(s)
    return kept


def join_routes(a: Route, b: Route, tol_mi: float = 0.03) -> Route:
    i, j = len(a.points) - 1, 0
    while i > 0 and j < len(b.points) - 1 and haversine_mi(a.points[i - 1], b.points[j + 1]) <= tol_mi:
        i -= 1
        j += 1
    pts = list(a.points[: i + 1]) + list(b.points[j + 1 :])
    secs_a = [a.cum_s[n + 1] - a.cum_s[n] for n in range(i)]
    secs_b = [b.cum_s[n + 1] - b.cum_s[n] for n in range(j, len(b.points) - 1)]
    return build_route(pts, secs_a + secs_b, profile=a.profile, provider=a.provider)


def detour_candidates(
    base: Route, max_candidates: int = 6, max_leg_mi: float | None = None, min_offset_mi: float = 10.0
) -> list[LatLon]:
    length = base.distance_mi
    origin, dest = base.points[0], base.points[-1]
    near = min(max(0.12 * length, 15.0), 100.0)
    far = min(max(0.25 * length, 25.0), 150.0)
    plan = [(0.5, near), (0.35, near), (0.65, near), (0.5, far)]
    out: list[LatLon] = []
    window = max(length * 0.02, 0.5)

    def longest_leg(p: LatLon) -> float:
        return max(haversine_mi(origin, p), haversine_mi(p, dest))

    for frac, offset in plan:
        m = length * frac
        a = point_at(base.points, base.cum_mi, max(0.0, m - window))
        b = point_at(base.points, base.cum_mi, min(length, m + window))
        mid = point_at(base.points, base.cum_mi, m)
        heading = bearing_deg(a, b)
        for side in (-90.0, 90.0):
            brg = (heading + side) % 360
            p = destination_point(mid, brg, offset)
            if max_leg_mi is not None and longest_leg(p) > max_leg_mi:
                lo, hi = 0.0, offset
                for _ in range(20):
                    mid_off = (lo + hi) / 2
                    if longest_leg(destination_point(mid, brg, mid_off)) > max_leg_mi:
                        hi = mid_off
                    else:
                        lo = mid_off
                if lo < min_offset_mi:
                    continue
                p = destination_point(mid, brg, lo)
            if all(haversine_mi(p, q) > 5 for q in out):
                out.append(p)
    return out[:max_candidates]


def leg_waypoints(route: Route, max_leg_mi: float, step_mi: float = 5.0) -> list[tuple[LatLon, float]]:
    total = route.distance_mi
    if total <= 0 or max_leg_mi <= step_mi:
        raise ValueError("route too short or leg limit too small")
    n = max(1, math.ceil(total / step_mi))
    miles = [total * i / n for i in range(n + 1)]
    cuts = [0.0]
    prev = 0.0
    for m in miles[1:]:
        start = point_at(route.points, route.cum_mi, cuts[-1])
        if haversine_mi(start, point_at(route.points, route.cum_mi, m)) > max_leg_mi:
            cuts.append(prev)
        prev = m
    if cuts[-1] < total:
        cuts.append(total)
    window = min(0.5, total / 4)

    def heading(m: float) -> float:
        a = point_at(route.points, route.cum_mi, max(0.0, m - window))
        b = point_at(route.points, route.cum_mi, min(total, m + window))
        return bearing_deg(a, b)

    return [(point_at(route.points, route.cum_mi, m), heading(m)) for m in cuts]
