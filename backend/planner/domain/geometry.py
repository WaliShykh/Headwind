from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Iterable, Sequence

from .models import LatLon

EARTH_RADIUS_MI = 3958.7613
MI_PER_DEG_LAT = 69.0


def haversine_mi(a: LatLon, b: LatLon) -> float:
    lat1, lon1 = math.radians(a[0]), math.radians(a[1])
    lat2, lon2 = math.radians(b[0]), math.radians(b[1])
    dlat, dlon = lat2 - lat1, lon2 - lon1
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * EARTH_RADIUS_MI * math.asin(min(1.0, math.sqrt(h)))


def segment_lengths(points: Sequence[LatLon]) -> list[float]:
    return [haversine_mi(points[i], points[i + 1]) for i in range(len(points) - 1)]


def cumulative(values: Iterable[float]) -> list[float]:
    out = [0.0]
    total = 0.0
    for v in values:
        total += v
        out.append(total)
    return out


def interp(xs: Sequence[float], ys: Sequence[float], x: float) -> float:
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    i = bisect_right(xs, x) - 1
    x0, x1 = xs[i], xs[i + 1]
    if x1 == x0:
        return ys[i + 1]
    t = (x - x0) / (x1 - x0)
    return ys[i] + (ys[i + 1] - ys[i]) * t


def point_at(points: Sequence[LatLon], cum_mi: Sequence[float], mile: float) -> LatLon:
    if mile <= 0:
        return points[0]
    if mile >= cum_mi[-1]:
        return points[-1]
    i = bisect_right(cum_mi, mile) - 1
    seg = cum_mi[i + 1] - cum_mi[i]
    t = 0.0 if seg == 0 else (mile - cum_mi[i]) / seg
    (la0, lo0), (la1, lo1) = points[i], points[i + 1]
    return (la0 + (la1 - la0) * t, lo0 + (lo1 - lo0) * t)


def sample_every(points: Sequence[LatLon], cum_mi: Sequence[float], step_mi: float) -> list[LatLon]:
    total = cum_mi[-1]
    n = max(1, int(total // step_mi))
    out = [point_at(points, cum_mi, k * step_mi) for k in range(n + 1)]
    if total - n * step_mi > 1e-9:
        out.append(points[-1])
    return out


def bearing_deg(a: LatLon, b: LatLon) -> float:
    lat1, lat2 = math.radians(a[0]), math.radians(b[0])
    dlon = math.radians(b[1] - a[1])
    x = math.sin(dlon) * math.cos(lat2)
    y = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(dlon)
    return (math.degrees(math.atan2(x, y)) + 360) % 360


def destination_point(origin: LatLon, bearing: float, distance_mi: float) -> LatLon:
    lat1, lon1 = math.radians(origin[0]), math.radians(origin[1])
    brng = math.radians(bearing)
    d = distance_mi / EARTH_RADIUS_MI
    lat2 = math.asin(math.sin(lat1) * math.cos(d) + math.cos(lat1) * math.sin(d) * math.cos(brng))
    lon2 = lon1 + math.atan2(
        math.sin(brng) * math.sin(d) * math.cos(lat1),
        math.cos(d) - math.sin(lat1) * math.sin(lat2),
    )
    return (math.degrees(lat2), (math.degrees(lon2) + 540) % 360 - 180)


def decode_polyline(encoded: str, precision: int = 6) -> list[LatLon]:
    factor = 10**precision
    coords: list[LatLon] = []
    index = lat = lon = 0
    length = len(encoded)
    while index < length:
        for is_lon in (False, True):
            shift = result = 0
            while True:
                b = ord(encoded[index]) - 63
                index += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            delta = ~(result >> 1) if result & 1 else result >> 1
            if is_lon:
                lon += delta
            else:
                lat += delta
        coords.append((lat / factor, lon / factor))
    return coords


def _encode_value(v: int, out: list[str]) -> None:
    v = ~(v << 1) if v < 0 else v << 1
    while v >= 0x20:
        out.append(chr((0x20 | (v & 0x1F)) + 63))
        v >>= 5
    out.append(chr(v + 63))


def encode_polyline(points: Sequence[LatLon], precision: int = 5) -> str:
    factor = 10**precision
    out: list[str] = []
    prev_lat = prev_lon = 0
    for lat, lon in points:
        ilat, ilon = round(lat * factor), round(lon * factor)
        _encode_value(ilat - prev_lat, out)
        _encode_value(ilon - prev_lon, out)
        prev_lat, prev_lon = ilat, ilon
    return "".join(out)


def simplify(points: Sequence[LatLon], tolerance_m: float = 25.0) -> list[LatLon]:
    return [points[i] for i in simplify_indices(points, tolerance_m)]


def simplify_indices(points: Sequence[LatLon], tolerance_m: float = 25.0) -> list[int]:
    if len(points) <= 2:
        return list(range(len(points)))
    tol_deg = tolerance_m / 111_320.0
    k = math.cos(math.radians(sum(p[0] for p in points) / len(points)))
    proj = [(lon * k, lat) for lat, lon in points]

    keep_idx = [0]
    tol_sq = tol_deg * tol_deg
    for i in range(1, len(proj) - 1):
        px, py = proj[i]
        qx, qy = proj[keep_idx[-1]]
        if (px - qx) ** 2 + (py - qy) ** 2 >= tol_sq:
            keep_idx.append(i)
    keep_idx.append(len(proj) - 1)
    pts = [proj[i] for i in keep_idx]

    n = len(pts)
    marked = [False] * n
    marked[0] = marked[-1] = True
    stack = [(0, n - 1)]
    while stack:
        first, last = stack.pop()
        ax, ay = pts[first]
        bx, by = pts[last]
        dx, dy = bx - ax, by - ay
        seg_sq = dx * dx + dy * dy
        max_d, idx = -1.0, -1
        for i in range(first + 1, last):
            px, py = pts[i]
            if seg_sq == 0:
                d = (px - ax) ** 2 + (py - ay) ** 2
            else:
                t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg_sq))
                cx, cy = ax + t * dx, ay + t * dy
                d = (px - cx) ** 2 + (py - cy) ** 2
            if d > max_d:
                max_d, idx = d, i
        if idx != -1 and max_d > tol_sq:
            marked[idx] = True
            stack.append((first, idx))
            stack.append((idx, last))
    return [keep_idx[i] for i in range(n) if marked[i]]


_OVERLAP_CELL_DEG = 0.03


def _cell(p: LatLon) -> tuple[int, int]:
    return (math.floor(p[0] / _OVERLAP_CELL_DEG), math.floor(p[1] / _OVERLAP_CELL_DEG))


def overlap_ratio(a: Sequence[LatLon], b: Sequence[LatLon], tol_mi: float = 1.0) -> float:
    if not a or not b:
        return 0.0
    if len(a) > len(b):
        a, b = b, a
    grid: dict[tuple[int, int], list[LatLon]] = {}
    for p in b:
        grid.setdefault(_cell(p), []).append(p)
    shared = 0
    for p in a:
        ci, cj = _cell(p)
        hit = False
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                for q in grid.get((ci + di, cj + dj), ()):
                    if haversine_mi(p, q) <= tol_mi:
                        hit = True
                        break
                if hit:
                    break
            if hit:
                break
        shared += hit
    return shared / len(a)


def segment_range(cum_mi: Sequence[float], lo_mi: float, hi_mi: float) -> range:
    i0 = max(0, bisect_right(cum_mi, lo_mi) - 1)
    i1 = min(len(cum_mi) - 1, bisect_right(cum_mi, hi_mi))
    return range(i0, max(i0, i1))


def project_to_polyline(
    points: Sequence[LatLon],
    cum_mi: Sequence[float],
    lat: float,
    lon: float,
    lo_mi: float,
    hi_mi: float,
    segments: Iterable[int] | None = None,
) -> tuple[float, float] | None:
    if len(points) < 2:
        return None
    kx = MI_PER_DEG_LAT * math.cos(math.radians(lat))
    best: tuple[float, float] | None = None
    for i in segment_range(cum_mi, lo_mi, hi_mi) if segments is None else segments:
        (alat, alon), (blat, blon) = points[i], points[i + 1]
        ax, ay = (alon - lon) * kx, (alat - lat) * MI_PER_DEG_LAT
        dx, dy = (blon - alon) * kx, (blat - alat) * MI_PER_DEG_LAT
        seg2 = dx * dx + dy * dy
        t = 0.0 if seg2 == 0 else min(1.0, max(0.0, -(ax * dx + ay * dy) / seg2))
        dist = math.hypot(ax + t * dx, ay + t * dy)
        if best is None or dist < best[1] - 1e-12:
            best = (cum_mi[i] + t * (cum_mi[i + 1] - cum_mi[i]), dist)
    return best
