from __future__ import annotations

import logging
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date

from django.conf import settings
from django.core.cache import cache

from .. import quota
from ..concurrency import map_with_context
from ..domain.heatmap_grid import lattice_to_latlon
from ..domain.weather import HourlySeries
from ..errors import UpstreamError
from ..providers import openmeteo

log = logging.getLogger("planner.weather")

Cell = tuple[int, int]


@dataclass
class WeatherResult:
    series: dict[Cell, HourlySeries | None]
    cache_hits: int
    fetched: int
    failed: int
    rate_limited: bool = False

    @property
    def total_failure(self) -> bool:
        return bool(self.series) and all(v is None for v in self.series.values())


def _key(cell: Cell, start: date, end: date) -> str:
    return f"wx:v1:{cell[0]}:{cell[1]}:{start.isoformat()}:{end.isoformat()}"


def fetch_cells(cells: Iterable[Cell], start: date, end: date) -> WeatherResult:
    cfg = settings.PLANNER
    unique = list(dict.fromkeys(cells))
    keys = {c: _key(c, start, end) for c in unique}
    cached = cache.get_many(list(keys.values()))
    out: dict[Cell, HourlySeries | None] = {}
    missing: list[Cell] = []
    for c in unique:
        hit = cached.get(keys[c])
        if hit is not None:
            out[c] = HourlySeries.from_json(hit)
        else:
            missing.append(c)
    hits = len(unique) - len(missing)

    if missing and not _reserve_quota(len(missing)):
        # Spending more would only earn 429s, for this plan and everyone else's.
        out.update({c: None for c in missing})
        log.warning("weather_quota_guard", extra={"cells": len(missing), "cache_hits": hits})
        return WeatherResult(series=out, cache_hits=hits, fetched=0, failed=len(missing), rate_limited=True)

    size = cfg["WEATHER_BATCH_SIZE"]
    batches = [missing[i : i + size] for i in range(0, len(missing), size)]
    failed = 0
    rate_limited = False

    def run(batch: list[Cell]):
        try:
            return batch, openmeteo.fetch_series([lattice_to_latlon(c) for c in batch], start, end), None
        except UpstreamError as exc:
            log.warning("weather_batch_failed", extra={"reason": exc.reason, "status": exc.status, "size": len(batch)})
            return batch, None, exc.status

    if batches:
        with ThreadPoolExecutor(max_workers=min(cfg["WEATHER_CONCURRENCY"], len(batches))) as pool:
            to_store = {}
            for batch, result, status in map_with_context(pool, run, batches):
                if result is None:
                    rate_limited = rate_limited or status == 429
                    failed += len(batch)
                    out.update({c: None for c in batch})
                    continue
                for c, s in zip(batch, result):
                    out[c] = s
                    if s is not None:
                        to_store[keys[c]] = s.to_json()
            if to_store:
                cache.set_many(to_store, cfg["WEATHER_TTL_S"])

    log.info(
        "weather_ready", extra={"cells": len(unique), "cache_hits": hits, "fetched": len(missing), "failed": failed}
    )
    return WeatherResult(series=out, cache_hits=hits, fetched=len(missing), failed=failed, rate_limited=rate_limited)


def _reserve_quota(locations: int) -> bool:
    return quota.reserve("open-meteo", settings.PLANNER["OPEN_METEO_QUOTA"], locations)
