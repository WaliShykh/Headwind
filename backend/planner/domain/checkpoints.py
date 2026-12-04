from __future__ import annotations

from collections.abc import Sequence

from .geometry import interp, point_at
from .models import CheckpointPlacement, Route

_EPS = 1e-9


def place_checkpoints(
    route: Route, interval_mi: float, stop_drive_s: Sequence[float] = ()
) -> list[CheckpointPlacement]:
    if interval_mi <= 0:
        raise ValueError("interval_mi must be positive")
    total = route.distance_mi
    points: list[tuple[float, float, str]] = []
    k = 0
    while k * interval_mi < total - _EPS:
        m = k * interval_mi
        points.append((m, interp(route.cum_mi, route.cum_s, m), "interval"))
        k += 1
    for d in stop_drive_s:
        if 0 <= d < route.duration_s:
            m = interp(route.cum_s, route.cum_mi, d)
            near = next((i for i, p in enumerate(points) if abs(p[0] - m) < 0.03), None)
            if near is not None:
                points[near] = (points[near][0], d, "stop")
            elif m < total - _EPS:
                points.append((m, d, "stop"))
    points.sort()
    out: list[CheckpointPlacement] = []
    # The destination has no stretch ahead, so it shares the final one: its weather
    # (sampled at arrival) covers the half driven just before arriving.
    shared = (total - points[-1][0]) / 2
    for i, (m, d, kind) in enumerate(points):
        owned = points[i + 1][0] - m if i + 1 < len(points) else shared
        lat, lon = point_at(route.points, route.cum_mi, m)
        out.append(CheckpointPlacement(index=i, mile=m, lat=lat, lon=lon, eta_offset_s=d, owned_mi=owned, kind=kind))
    lat, lon = route.points[-1]
    out.append(
        CheckpointPlacement(
            index=len(points),
            mile=total,
            lat=lat,
            lon=lon,
            eta_offset_s=route.duration_s,
            owned_mi=shared,
            kind="destination",
        )
    )
    return out
