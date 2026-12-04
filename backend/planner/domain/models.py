from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .levels import RiskLevel

LatLon = tuple[float, float]


@dataclass(frozen=True)
class Place:
    lat: float
    lon: float
    label: str = ""


@dataclass(frozen=True)
class TripRequest:
    origin: Place
    destination: Place
    departure_utc: datetime
    load_lb: int
    interval_mi: int
    addons: Any = None


@dataclass
class Route:
    points: list[LatLon]
    cum_mi: list[float]
    cum_s: list[float]
    synthesized: bool = False
    profile: str = "truck"
    provider: str = "valhalla"
    id: str = ""
    display: str = ""

    @property
    def distance_mi(self) -> float:
        return self.cum_mi[-1] if self.cum_mi else 0.0

    @property
    def duration_s(self) -> float:
        return self.cum_s[-1] if self.cum_s else 0.0


@dataclass(frozen=True)
class WeatherSample:
    wind_mph: float
    gust_mph: float | None
    rain_inhr: float
    snow_inhr: float


@dataclass(frozen=True)
class Driver:
    type: str
    level: RiskLevel
    value: float | None = None
    rule: str | None = None


@dataclass(frozen=True)
class Assessment:
    level: RiskLevel
    drivers: tuple[Driver, ...]
    gusty: bool


@dataclass(frozen=True)
class CheckpointPlacement:
    index: int
    mile: float
    lat: float
    lon: float
    eta_offset_s: float
    owned_mi: float
    kind: str = "interval"


@dataclass(frozen=True)
class Checkpoint:
    placement: CheckpointPlacement
    eta_utc: datetime
    weather: WeatherSample | None
    assessment: Assessment | None
    # When the truck leaves this point to drive the stretch it owns: later
    # than eta_utc only when an HOS stop is taken here. Weather is judged then.
    depart_utc: datetime | None = None

    @property
    def known(self) -> bool:
        return self.assessment is not None


@dataclass
class RouteSummary:
    miles_by_level: dict[RiskLevel, float]
    unknown_mi: float
    avg_risk: float | None
    max_risk: RiskLevel | None
    duration_s: float
    distance_mi: float
    incomplete: bool
    elapsed_s: float | None = None
    rank: int = 0
    recommended: bool = False

    def miles(self, level: RiskLevel) -> float:
        return self.miles_by_level.get(level, 0.0)


@dataclass
class Recommendation:
    order: list[int]
    reason: str
    advisory: str | None = None
    extra: dict = field(default_factory=dict)
