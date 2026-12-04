from __future__ import annotations

from collections.abc import Sequence

from .levels import RiskLevel
from .models import Recommendation, RouteSummary

NO_FORECAST_AVG = 4.0


def route_key(s: RouteSummary) -> tuple:
    return (
        round(s.miles(RiskLevel.NO_TRAVEL), 1),
        round(s.miles(RiskLevel.SEVERE), 1),
        round(s.miles(RiskLevel.HIGH) + s.unknown_mi, 1),
        round(s.avg_risk if s.avg_risk is not None else NO_FORECAST_AVG, 3),
        round((s.elapsed_s if s.elapsed_s is not None else s.duration_s) / 60),
    )


_key = route_key


def _fmt_duration(seconds: float) -> str:
    minutes = int(round(seconds / 60))
    h, m = divmod(minutes, 60)
    return f"{h}h {m:02d}m" if h else f"{m}m"


def _reason(best: RouteSummary, runner: RouteSummary) -> str:
    kb, kr = _key(best), _key(runner)
    if kb[0] != kr[0]:
        return f"fewer No Travel miles ({kb[0]:g} vs {kr[0]:g})"
    if kb[1] != kr[1]:
        return f"fewer Severe miles ({kb[1]:g} vs {kr[1]:g})"
    if kb[2] != kr[2]:
        label = "High or unforecast" if best.unknown_mi or runner.unknown_mi else "High"
        return f"fewer {label} miles ({kb[2]:g} vs {kr[2]:g})"
    if kb[3] != kr[3]:
        return f"lower average risk ({kb[3]:.2f} vs {kr[3]:.2f})"
    if kb[4] != kr[4] and best.elapsed_s is not None and runner.elapsed_s is not None:
        return f"earlier arrival ({_fmt_duration(best.elapsed_s)} vs {_fmt_duration(runner.elapsed_s)} door to door)"
    if kb[4] != kr[4]:
        return f"shorter travel time ({_fmt_duration(best.duration_s)} vs {_fmt_duration(runner.duration_s)})"
    return "equal on every criterion; first listed"


def recommend(summaries: Sequence[RouteSummary]) -> Recommendation:
    if not summaries:
        raise ValueError("no routes to rank")
    order = sorted(range(len(summaries)), key=lambda i: (_key(summaries[i]), i))
    for rank, idx in enumerate(order, start=1):
        summaries[idx].rank = rank
        summaries[idx].recommended = rank == 1

    best = summaries[order[0]]
    reason = "only route available" if len(order) == 1 else _reason(best, summaries[order[1]])

    advisory = None
    if all(s.miles(RiskLevel.NO_TRAVEL) > 0 for s in summaries):
        advisory = "ALL_ROUTES_NO_TRAVEL"
    elif all(s.incomplete for s in summaries):
        advisory = "INCOMPLETE_WEATHER"
    return Recommendation(order=order, reason=reason, advisory=advisory)
