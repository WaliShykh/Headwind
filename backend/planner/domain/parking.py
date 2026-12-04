from __future__ import annotations

import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass

from .geometry import MI_PER_DEG_LAT, haversine_mi, point_at, project_to_polyline, segment_range
from .models import LatLon

TILE_DEG = 0.25
BRANDS = re.compile(
    r"\b(pilot|flying j|love'?s|travelcenters of america|ta express|petro|sapp bros|roady'?s|ambest)\b",
    re.I,
)
KINDS = ("truck_stop", "services", "truck_parking", "truck_fuel", "rest_area")
PREFERRED = {"truck_stop", "services", "truck_parking"}
PREFERRED_WITHIN_MI = 25.0
MERGE_WITHIN_MI = 0.25


OSM_TYPES = frozenset({"node", "way", "relation"})
MAX_TEXT = 120


@dataclass(frozen=True)
class ParkingPlace:
    osm_type: str
    osm_id: int
    lat: float
    lon: float
    kind: str
    name: str = ""
    brand: str = ""
    fee: str = "unknown"
    capacity_hgv: int | None = None
    opening_hours: str = ""
    toilets: bool = False
    shower: bool = False
    hgv_confirmed: bool = False

    def __post_init__(self):
        if self.osm_type not in OSM_TYPES or not isinstance(self.osm_id, int):
            raise ValueError(f"not an OSM element: {self.osm_type!r} {self.osm_id!r}")

    def to_row(self) -> list:
        return list(asdict(self).values())

    @classmethod
    def from_row(cls, row: Sequence) -> ParkingPlace:
        return cls(*row)


def _yes(v: str | None) -> bool:
    return (v or "").lower() in ("yes", "designated")


def fee_of(tags: dict) -> str:
    if "fee:conditional" in tags:
        return "conditional"
    v = (tags.get("fee") or "").lower()
    return {"no": "free", "yes": "paid"}.get(v, "unknown")


def from_osm(el: dict) -> ParkingPlace | None:
    tags = el.get("tags") or {}
    if el.get("type") not in OSM_TYPES or not isinstance(el.get("id"), int):
        return None
    if tags.get("hgv") == "no" or tags.get("access") in ("no", "private"):
        return None
    if "lat" in el and "lon" in el:
        lat, lon = el["lat"], el["lon"]
    elif el.get("center"):
        lat, lon = el["center"]["lat"], el["center"]["lon"]
    else:
        return None
    amenity, highway = tags.get("amenity"), tags.get("highway")
    branded = bool(BRANDS.search(f"{tags.get('brand', '')} {tags.get('name', '')}"))
    cap_raw = tags.get("capacity:hgv", "")
    capacity = int(cap_raw) if cap_raw.isdigit() else None
    if amenity == "truck_stop" or (amenity == "fuel" and branded):
        kind = "truck_stop"
    elif highway == "services":
        kind = "services"
    elif amenity == "parking" and (_yes(tags.get("hgv")) or capacity):
        kind = "truck_parking"
    elif amenity == "fuel" and _yes(tags.get("hgv")):
        kind = "truck_fuel"
    elif highway == "rest_area":
        kind = "rest_area"
    else:
        return None
    return ParkingPlace(
        osm_type=el["type"],
        osm_id=int(el["id"]),
        lat=round(float(lat), 5),
        lon=round(float(lon), 5),
        kind=kind,
        name=tags.get("name", "")[:MAX_TEXT],
        brand=tags.get("brand", "")[:MAX_TEXT],
        fee=fee_of(tags),
        capacity_hgv=capacity,
        opening_hours=tags.get("opening_hours", "")[:MAX_TEXT],
        toilets=_yes(tags.get("toilets")),
        shower=_yes(tags.get("shower")),
        hgv_confirmed=_yes(tags.get("hgv")) or bool(capacity) or amenity == "truck_stop",
    )


def tile_of(lat: float, lon: float) -> tuple[int, int]:
    return math.floor((lat + 90) / TILE_DEG), math.floor((lon + 180) / TILE_DEG)


class ParkingIndex:
    def __init__(self, places: Iterable[ParkingPlace]):
        self.tiles: dict[tuple[int, int], list[ParkingPlace]] = {}
        self.count = 0
        for p in places:
            self.tiles.setdefault(tile_of(p.lat, p.lon), []).append(p)
            self.count += 1

    def in_bbox(self, south: float, west: float, north: float, east: float) -> Iterable[ParkingPlace]:
        (y0, x0), (y1, x1) = tile_of(south, west), tile_of(north, east)
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                for p in self.tiles.get((y, x), ()):
                    if south <= p.lat <= north and west <= p.lon <= east:
                        yield p


class _SegmentGrid:
    def __init__(self, points, cum_mi, seg: range, south, west, north, east, reach_mi):
        self.dy = reach_mi * 1.05 / MI_PER_DEG_LAT
        widest = max(abs(south), abs(north))
        self.dx = self.dy / max(0.05, math.cos(math.radians(widest)))
        self.y0, self.x0 = math.floor(south / self.dy), math.floor(west / self.dx)
        self.y1, self.x1 = math.floor(north / self.dy), math.floor(east / self.dx)
        self.cells: dict[tuple[int, int], list[int]] = {}
        for i in seg:
            (alat, alon), (blat, blon) = points[i], points[i + 1]
            ya, yb = sorted((math.floor(alat / self.dy), math.floor(blat / self.dy)))
            xa, xb = sorted((math.floor(alon / self.dx), math.floor(blon / self.dx)))
            for y in range(max(ya, self.y0 - 1), min(yb, self.y1 + 1) + 1):
                for x in range(max(xa, self.x0 - 1), min(xb, self.x1 + 1) + 1):
                    self.cells.setdefault((y, x), []).append(i)

    def near(self, lat: float, lon: float) -> list[int]:
        y, x = math.floor(lat / self.dy), math.floor(lon / self.dx)
        found = {i for dy in (-1, 0, 1) for dx in (-1, 0, 1) for i in self.cells.get((y + dy, x + dx), ())}
        return sorted(found)


def near_stop(
    index: ParkingIndex,
    points: Sequence[LatLon],
    cum_mi: Sequence[float],
    planned_mile: float,
    from_mile: float,
    *,
    corridor_mi: float = 3.0,
    detour_factor: float = 1.3,
    limit: int = 5,
) -> list[dict]:
    if len(points) < 2 or planned_mile <= from_mile:
        return []
    seg = segment_range(cum_mi, from_mile, planned_mile)
    window = [point_at(points, cum_mi, from_mile), point_at(points, cum_mi, planned_mile)]
    window += [points[i] for i in seg]
    lats = [p[0] for p in window]
    lons = [p[1] for p in window]
    pad_lat = (corridor_mi + 0.5) / MI_PER_DEG_LAT
    pad_lon = pad_lat / max(0.2, math.cos(math.radians(sum(lats) / len(lats))))
    box = (min(lats) - pad_lat, min(lons) - pad_lon, max(lats) + pad_lat, max(lons) + pad_lon)
    grid = _SegmentGrid(points, cum_mi, seg, *box, reach_mi=corridor_mi)
    found = []
    for place in index.in_bbox(*box):
        near = grid.near(place.lat, place.lon)
        if not near:
            continue
        proj = project_to_polyline(points, cum_mi, place.lat, place.lon, from_mile, planned_mile, near)
        if proj is None:
            continue
        mile, off = proj
        if off > corridor_mi or mile < from_mile:
            continue
        if mile + detour_factor * off > planned_mile + 0.05:
            continue
        before = planned_mile - mile
        preferred = place.kind in PREFERRED and before <= PREFERRED_WITHIN_MI
        found.append(((0 if preferred else 1, round(before, 2), round(off, 2)), place, mile, off, before))
    found.sort(key=lambda f: f[0])
    kept: list[tuple] = []
    for f in found:
        if any(haversine_mi((f[1].lat, f[1].lon), (k[1].lat, k[1].lon)) <= MERGE_WITHIN_MI for k in kept):
            continue
        kept.append(f)
        if len(kept) == limit:
            break
    return [
        {
            **asdict(place),
            "route_mile": round(mile, 1),
            "off_route_mi": round(off, 1),
            "mi_before_stop": round(before, 1),
            "osm_url": f"https://www.openstreetmap.org/{place.osm_type}/{place.osm_id}",
        }
        for _, place, mile, off, before in kept
    ]
