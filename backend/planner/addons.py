from __future__ import annotations

from dataclasses import dataclass

from django.conf import settings

from .domain.hos import HosState

# id -> (version, requires). Bump a version when its output changes meaning:
# it is part of the plan cache key.
ADDONS: dict[str, tuple[int, tuple[str, ...]]] = {
    "hos": (1, ()),
    "parking": (1, ("hos",)),
    "departure_window": (2, ()),
    "night": (1, ()),
}


@dataclass(frozen=True)
class HosChoice:
    state: HosState
    placement: str = "weather"


@dataclass(frozen=True)
class Addons:
    hos: HosChoice | None = None
    parking: bool = False
    departure_window: bool = False
    night: bool = False

    def enabled(self) -> list[str]:
        on = {"hos": self.hos is not None, "parking": self.parking}
        on |= {"departure_window": self.departure_window, "night": self.night}
        return [k for k, v in on.items() if v]

    def cache_key(self) -> dict:
        out: dict = {}
        for name in self.enabled():
            out[name] = ADDONS[name][0]
        if self.hos:
            s = self.hos.state
            out["hos"] = [
                ADDONS["hos"][0],
                round(s.driven_s),
                round(s.window_s),
                round(s.since_break_s),
                round(s.cycle_used_s),
                s.cycle,
                self.hos.placement,
            ]
        return out


def offered() -> list[str]:
    from .services import parking_service

    names = [n.strip() for n in settings.PLANNER["ADDONS_ENABLED"].split(",") if n.strip() in ADDONS]
    return [n for n in names if n != "parking" or parking_service.available()]


def describe() -> list[dict]:
    return [{"id": n, "version": ADDONS[n][0], "requires": list(ADDONS[n][1])} for n in offered()]
