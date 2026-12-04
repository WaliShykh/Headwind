#!/usr/bin/env python3

from __future__ import annotations

import argparse
import gzip
import json
import os
import random
import sys
import time
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from planner.domain.parking import from_osm  # noqa: E402

STATES = (
    "AL AZ AR CA CO CT DE DC FL GA ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR "
    "PA RI SC SD TN TX UT VT VA WA WV WI WY"
).split()
OUT = ROOT / "backend" / "planner" / "data" / "truck_parking.json.gz"
CACHE = ROOT / "scripts" / ".parking_cache"
USER_AGENT = "headwind-parking-build/1.0 (offline dataset build)"
BRAND_RE = "Pilot|Flying J|Love's|TravelCenters|Petro|Sapp Bros|Roady's|AMBEST"


def query(state: str) -> str:
    a = "(area.a)"
    return f"""[out:json][timeout:300];
area["ISO3166-2"="US-{state}"][admin_level=4]->.a;
(
  nwr["amenity"="truck_stop"]{a};
  nwr["highway"="services"]{a};
  nwr["highway"="rest_area"]{a};
  nwr["amenity"="parking"]["hgv"~"^(yes|designated)$"]{a};
  nwr["amenity"="parking"]["capacity:hgv"]{a};
  nwr["amenity"="fuel"]["hgv"~"^(yes|designated)$"]{a};
  nwr["amenity"="fuel"]["brand"~"{BRAND_RE}",i]{a};
  nwr["amenity"="fuel"]["name"~"{BRAND_RE}",i]{a};
);
out center tags;"""


class Retry(Exception):
    pass


def fetch_overpass(url: str, timeout: float = 330.0) -> Callable[[str], dict]:
    import httpx

    client = httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=timeout)

    def fetch(q: str) -> dict:
        try:
            r = client.post(url, data={"data": q})
        except httpx.HTTPError as exc:
            raise Retry(f"network: {exc}") from exc
        if r.status_code in (429, 502, 503, 504):
            raise Retry(f"HTTP {r.status_code}")
        r.raise_for_status()
        try:
            body = r.json()
        except ValueError as exc:
            raise Retry("not JSON (server error page)") from exc
        if not isinstance(body.get("elements"), list) or "runtime error" in str(body.get("remark", "")):
            raise Retry(f"incomplete answer: {str(body.get('remark', ''))[:120]}")
        return body

    return fetch


def fetch_state(state: str, fetch: Callable[[str], dict], tries: int, sleep=time.sleep) -> list[dict]:
    cached = CACHE / f"US-{state}.json"
    if cached.exists():
        return json.loads(cached.read_text())["elements"]
    delay = 30.0
    for attempt in range(1, tries + 1):
        try:
            body = fetch(query(state))
            break
        except Retry as exc:
            if attempt == tries:
                raise SystemExit(f"US-{state}: giving up after {tries} tries ({exc}). Re-run to resume.") from exc
            wait = delay * (0.75 + random.random() / 2)
            print(f"  US-{state}: {exc}; retrying in {wait:.0f}s", file=sys.stderr)
            sleep(wait)
            delay = min(delay * 2, 600)
    CACHE.mkdir(parents=True, exist_ok=True)
    cached.write_text(json.dumps({"elements": body["elements"]}))
    return body["elements"]


def assemble(elements: Iterable[dict]) -> list[list]:
    seen: dict[tuple[str, int], list] = {}
    for el in elements:
        place = from_osm(el)
        if place is not None:
            seen.setdefault((place.osm_type, place.osm_id), place.to_row())
    return sorted(seen.values(), key=lambda row: (row[0], row[1]))


def main() -> None:
    ap = argparse.ArgumentParser(description="Build the truck-parking dataset from OpenStreetMap.")
    ap.add_argument("--states", help="comma-separated state codes (default: all 48 + DC)")
    ap.add_argument("--url", default=os.environ.get("OVERPASS_URL", "https://overpass-api.de/api/interpreter"))
    ap.add_argument("--pause", type=float, default=20.0, help="seconds between states (default 20)")
    ap.add_argument("--tries", type=int, default=6)
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args()
    states = [s.strip().upper() for s in args.states.split(",")] if args.states else list(STATES)
    unknown = set(states) - set(STATES)
    if unknown:
        ap.error(f"unknown state codes: {', '.join(sorted(unknown))}")

    fetch = fetch_overpass(args.url)
    elements: list[dict] = []
    for i, state in enumerate(states):
        was_cached = (CACHE / f"US-{state}.json").exists()
        got = fetch_state(state, fetch, args.tries)
        elements += got
        print(f"US-{state}: {len(got)} elements{' (cached)' if was_cached else ''}")
        if not was_cached and i + 1 < len(states):
            time.sleep(args.pause)

    rows = assemble(elements)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    tmp = args.out.with_suffix(".tmp")
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        json.dump(
            {
                "built": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "source": "OpenStreetMap via Overpass API",
                "license": "ODbL 1.0, © OpenStreetMap contributors",
                "regions": [f"US-{s}" for s in states],
                "places": rows,
            },
            f,
            separators=(",", ":"),
        )
    tmp.replace(args.out)
    kinds: dict[str, int] = {}
    for row in rows:
        kinds[row[4]] = kinds.get(row[4], 0) + 1
    print(f"Wrote {len(rows)} places to {args.out}: {kinds}")


if __name__ == "__main__":
    main()
