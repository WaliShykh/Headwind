from __future__ import annotations

from collections.abc import Sequence

from .levels import ALL_LEVELS
from .models import Checkpoint, RouteSummary


def summarize(checkpoints: Sequence[Checkpoint], distance_mi: float, duration_s: float) -> RouteSummary:
    miles = {lvl: 0.0 for lvl in ALL_LEVELS}
    unknown = 0.0
    weighted = 0.0
    known_mi = 0.0
    max_risk = None
    for cp in checkpoints:
        owned = cp.placement.owned_mi
        if cp.assessment is None:
            unknown += owned
            continue
        level = cp.assessment.level
        miles[level] += owned
        weighted += int(level) * owned
        known_mi += owned
        max_risk = level if max_risk is None else max(max_risk, level)
    has_unknown = any(cp.assessment is None for cp in checkpoints)
    return RouteSummary(
        miles_by_level=miles,
        unknown_mi=unknown,
        avg_risk=(weighted / known_mi) if known_mi > 0 else None,
        max_risk=max_risk,
        duration_s=duration_s,
        distance_mi=distance_mi,
        incomplete=has_unknown,
    )
