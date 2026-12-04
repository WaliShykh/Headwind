from __future__ import annotations

import math
from collections.abc import Iterable, Sequence

from .geometry import MI_PER_DEG_LAT
from .models import LatLon

LATTICE_DEG = 0.05
_MULTIPLIERS = (2, 3, 4, 6, 8, 10, 14, 20, 30)


def snap(lat: float, lon: float) -> tuple[int, int]:
    return (round(lat / LATTICE_DEG), round(lon / LATTICE_DEG))


def bilinear_corners(lat: float, lon: float, k: int) -> list[tuple[tuple[int, int], float]]:
    g = k * LATTICE_DEG
    fi, fj = lat / g, lon / g
    i0, j0 = math.floor(fi), math.floor(fj)
    ty, tx = fi - i0, fj - j0
    out = []
    for di, wy in ((0, 1 - ty), (1, ty)):
        for dj, wx in ((0, 1 - tx), (1, tx)):
            out.append((((i0 + di) * k, (j0 + dj) * k), wy * wx))
    return out


def lattice_to_latlon(cell: tuple[int, int]) -> LatLon:
    return (round(cell[0] * LATTICE_DEG, 4), round(cell[1] * LATTICE_DEG, 4))


def _cells_for(samples: Sequence[LatLon], k: int, min_radius_mi: float) -> set[tuple[int, int]]:
    g = k * LATTICE_DEG
    radius_mi = max(min_radius_mi, 1.0 * g * MI_PER_DEG_LAT)
    r_lat = radius_mi / MI_PER_DEG_LAT
    cells: set[tuple[int, int]] = set()
    for lat, lon in samples:
        cos_lat = max(math.cos(math.radians(lat)), 0.05)
        r_lon = r_lat / cos_lat
        i0, i1 = math.ceil((lat - r_lat) / g), math.floor((lat + r_lat) / g)
        j0, j1 = math.ceil((lon - r_lon) / g), math.floor((lon + r_lon) / g)
        for i in range(i0, i1 + 1):
            dy = (i * g - lat) * MI_PER_DEG_LAT
            for j in range(j0, j1 + 1):
                dx = (j * g - lon) * MI_PER_DEG_LAT * cos_lat
                if dx * dx + dy * dy <= radius_mi * radius_mi:
                    cells.add((i * k, j * k))
    return cells


def corridor_grid(
    samples: Iterable[LatLon], max_cells: int = 180, min_radius_mi: float = 12.0
) -> tuple[int, list[tuple[int, int]]]:
    pts = list(samples)
    if not pts:
        return (_MULTIPLIERS[0], [])
    for k in _MULTIPLIERS:
        cells = _cells_for(pts, k, min_radius_mi)
        if len(cells) <= max_cells:
            return (k, sorted(cells))
    k = _MULTIPLIERS[-1]
    return (k, sorted(_cells_for(pts, k, min_radius_mi))[:max_cells])
