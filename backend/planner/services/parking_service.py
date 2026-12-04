from __future__ import annotations

import gzip
import json
import logging
import threading
from pathlib import Path

from django.conf import settings

from ..domain.parking import ParkingIndex, ParkingPlace

log = logging.getLogger("planner.parking")

_lock = threading.Lock()
_index: ParkingIndex | None = None
_meta: dict = {}
_loaded_from: str | None = None


def _path() -> Path:
    return Path(settings.PLANNER["PARKING_DATA_PATH"])


def available() -> bool:
    return index() is not None


def meta() -> dict:
    index()
    return dict(_meta)


def index() -> ParkingIndex | None:
    global _index, _meta, _loaded_from
    path = _path()
    if _loaded_from == str(path):
        return _index
    with _lock:
        if _loaded_from == str(path):
            return _index
        _index, _meta = None, {}
        if path.exists():
            try:
                with gzip.open(path, "rt", encoding="utf-8") as f:
                    data = json.load(f)
                _index = ParkingIndex(ParkingPlace.from_row(r) for r in data["places"])
                _meta = {k: data.get(k) for k in ("built", "source", "license", "regions")}
                log.info("parking_data_loaded", extra={"places": _index.count, "built": data.get("built")})
            except (OSError, ValueError, KeyError, TypeError) as exc:
                log.error("parking_data_unreadable", extra={"path": str(path), "error": str(exc)})
                _index = None
        _loaded_from = str(path)
        return _index
