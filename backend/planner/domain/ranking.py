from __future__ import annotations

from collections.abc import Sequence

from .levels import RiskLevel
from .models import Recommendation, RouteSummary

# Risk per mile with no forecast: a route with no forecast at all ranks after any route with one.
NO_FORECAST_AVG = 4.0
FLOAT_NOISE_DP = 6


# PDF rule 3 averages over the trip, not each route: per-route averages let a longer
# route dilute the same bad weather with extra safe miles and win on length alone.
def risk_miles(s: RouteSummary) -> float:
    return sum(int(lvl) * mi for lvl, mi in s.miles_by_level.items()) + NO_FORECAST_AVG * s.unknown_mi


def trip_miles(summaries: Sequence[RouteSummary]) -> float:
    return min(s.distance_mi for s in summaries)


def trip_avg_risk(s: RouteSummary, trip_mi: float) -> float:
    return risk_miles(s) / trip_mi if trip_mi > 0 else NO_FORECAST_AVG


def route_key(s: RouteSummary, trip_mi: float) -> tuple:
    return (
        round(s.miles(RiskLevel.NO_TRAVEL), FLOAT_NOISE_DP),
        round(s.miles(RiskLevel.SEVERE), FLOAT_NOISE_DP),
        round(s.miles(RiskLevel.HIGH) + s.unknown_mi, FLOAT_NOISE_DP),
        round(trip_avg_risk(s, trip_mi), FLOAT_NOISE_DP),
        round(s.elapsed_s if s.elapsed_s is not None else s.duration_s),
    )


def _fmt_duration(seconds: float) -> str:
    minutes = int(round(seconds / 60))
    h, m = divmod(minutes, 60)
    return f"{h}h {m:02d}m" if h else f"{m}m"


def _pair(a: float, b: float, places: int, trim: bool) -> tuple[str, str]:
    for dp in range(places, FLOAT_NOISE_DP + 1):
        x, y = f"{a:.{dp}f}", f"{b:.{dp}f}"
        if x != y and (float(x) or not a) and (float(y) or not b):
            break
    if trim:
        x, y = (v.rstrip("0").rstrip(".") if "." in v else v for v in (x, y))
    return x, y


def _miles(a: float, b: float) -> str:
    x, y = _pair(a, b, 1, True)
    return f"{x} vs {y}"


def _reason(best: RouteSummary, runner: RouteSummary, trip_mi: float) -> str:
    kb, kr = route_key(best, trip_mi), route_key(runner, trip_mi)
    if kb[0] != kr[0]:
        return f"fewer No Travel miles ({_miles(kb[0], kr[0])})"
    if kb[1] != kr[1]:
        return f"fewer Severe miles ({_miles(kb[1], kr[1])})"
    if kb[2] != kr[2]:
        label = "High or unforecast" if best.unknown_mi or runner.unknown_mi else "High"
        return f"fewer {label} miles ({_miles(kb[2], kr[2])})"
    if kb[3] != kr[3]:
        x, y = _pair(kb[3], kr[3], 2, False)
        return f"lower average risk ({x} vs {y})"
    if kb[4] != kr[4] and best.elapsed_s is not None and runner.elapsed_s is not None:
        return f"earlier arrival ({_fmt_duration(best.elapsed_s)} vs {_fmt_duration(runner.elapsed_s)} door to door)"
    if kb[4] != kr[4]:
        return f"shorter travel time ({_fmt_duration(best.duration_s)} vs {_fmt_duration(runner.duration_s)})"
    return "equal on every criterion; first listed"


def recommend(summaries: Sequence[RouteSummary]) -> Recommendation:
    if not summaries:
        raise ValueError("no routes to rank")
    trip_mi = trip_miles(summaries)
    order = sorted(range(len(summaries)), key=lambda i: (route_key(summaries[i], trip_mi), i))
    for rank, idx in enumerate(order, start=1):
        summaries[idx].rank = rank
        summaries[idx].recommended = rank == 1

    best = summaries[order[0]]
    reason = "only route available" if len(order) == 1 else _reason(best, summaries[order[1]], trip_mi)

    advisory = None
    if all(s.miles(RiskLevel.NO_TRAVEL) > 0 for s in summaries):
        advisory = "ALL_ROUTES_NO_TRAVEL"
    elif all(s.incomplete for s in summaries):
        advisory = "INCOMPLETE_WEATHER"
    return Recommendation(order=order, reason=reason, advisory=advisory)
