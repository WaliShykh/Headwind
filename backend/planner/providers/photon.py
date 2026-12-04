from __future__ import annotations

from django.conf import settings

from .. import quota
from ..errors import UpstreamError
from .base import parsing, request_json

NAME = "photon"
_LABEL_KEYS = ("city", "county", "state", "country")


def _label(props: dict) -> tuple[str, str]:
    name = props.get("name") or props.get("street") or ""
    if props.get("housenumber") and props.get("street"):
        name = f"{props['street']} {props['housenumber']}"
    context = []
    for key in _LABEL_KEYS:
        v = props.get(key)
        if v and v != name and v not in context:
            context.append(v)
    return name, ", ".join(context)


def _reserve() -> None:
    if not quota.reserve("photon", settings.PLANNER["PHOTON_QUOTA"]):
        raise UpstreamError(NAME, "quota")


def search(q: str, limit: int = 6, bias: tuple[float, float] | None = None) -> list[dict]:
    _reserve()
    cfg = settings.PLANNER
    params: dict = {"q": q, "limit": limit, "lang": "en"}
    if bias:
        params["lat"], params["lon"] = f"{bias[0]:.3f}", f"{bias[1]:.3f}"
    data = request_json(
        NAME, "GET", f"{cfg['PHOTON_URL']}/api/", params=params, timeout=cfg["GEOCODE_TIMEOUT_S"], retries=0
    )
    with parsing(NAME):
        return _results(data)


def _results(data: dict) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    for f in data.get("features", []):
        coords = (f.get("geometry") or {}).get("coordinates")
        if not coords or len(coords) < 2:
            continue
        name, context = _label(f.get("properties") or {})
        if not name:
            continue
        label = f"{name}, {context}" if context else name
        if label in seen:
            continue
        seen.add(label)
        out.append(
            {
                "label": label,
                "name": name,
                "context": context,
                "lat": round(float(coords[1]), 6),
                "lon": round(float(coords[0]), 6),
                "kind": (f.get("properties") or {}).get("osm_value", ""),
            }
        )
    return out


def reverse(lat: float, lon: float) -> str | None:
    _reserve()
    cfg = settings.PLANNER
    data = request_json(
        NAME,
        "GET",
        f"{cfg['PHOTON_URL']}/reverse",
        params={"lat": f"{lat:.4f}", "lon": f"{lon:.4f}", "lang": "en", "limit": 1},
        timeout=cfg["GEOCODE_TIMEOUT_S"],
        retries=0,
    )
    with parsing(NAME):
        for f in data.get("features", []):
            p = f.get("properties") or {}
            town = p.get("city") or p.get("town") or p.get("village") or p.get("county") or p.get("name")
            if town:
                state = p.get("state")
                return f"{town}, {state}" if state and state != town else str(town)
    return None
