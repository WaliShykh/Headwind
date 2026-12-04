from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from dataclasses import dataclass, field

H = 3600.0
BREAK_AFTER_S = 8 * H
BREAK_S = 0.5 * H
MAX_DRIVE_S = 11 * H
WINDOW_S = 14 * H
REST_S = 10 * H
RESTART_S = 34 * H
CYCLES = {"70_8": 70 * H, "60_7": 60 * H}
MIN_RUN_S = 15 * 60


@dataclass(frozen=True)
class HosState:
    driven_s: float = 0.0
    window_s: float = 0.0
    since_break_s: float = 0.0
    cycle_used_s: float = 0.0
    cycle: str = "70_8"


@dataclass(frozen=True)
class Stop:
    kind: str
    at_drive_s: float
    start_s: float
    duration_s: float
    reason: str
    lead_s: float = 0.0

    @property
    def end_s(self) -> float:
        return self.start_s + self.duration_s


@dataclass
class Schedule:
    total_drive_s: float
    stops: list[Stop] = field(default_factory=list)

    @property
    def elapsed_s(self) -> float:
        return self.total_drive_s + sum(s.duration_s for s in self.stops)

    def wall_s(self, drive_s: float, after_stop: bool = False) -> float:
        pos = [s.at_drive_s for s in self.stops]
        n = bisect_right(pos, drive_s) if after_stop else bisect_left(pos, drive_s)
        return drive_s + sum(s.duration_s for s in self.stops[:n])

    def stop_positions(self) -> list[float]:
        return [s.at_drive_s for s in self.stops]


def _stop_for(limit: str) -> tuple[str, float]:
    if limit == "cycle":
        return "restart", RESTART_S
    if limit == "break_8h":
        return "break", BREAK_S
    return "rest", REST_S


def build_schedule(total_drive_s: float, state: HosState, leads: Sequence[float] = ()) -> Schedule:
    cycle_limit = CYCLES[state.cycle]
    driven, window, since_break, cycle = state.driven_s, state.window_s, state.since_break_s, state.cycle_used_s
    d = 0.0
    t = 0.0
    stops: list[Stop] = []
    while True:
        to_limit = {
            "cycle": cycle_limit - cycle,
            "limit_11h": MAX_DRIVE_S - driven,
            "window_14h": WINDOW_S - window,
            "break_8h": BREAK_AFTER_S - since_break,
        }
        # Most binding limit; on a tie the longer stop wins (a rest also
        # satisfies the break, a restart also satisfies the rest).
        limit = min(to_limit, key=lambda k: (to_limit[k], list(to_limit).index(k)))
        run = max(0.0, to_limit[limit])
        remaining = total_drive_s - d
        if remaining <= run + 1e-6:
            break
        lead = leads[len(stops)] if len(stops) < len(leads) else 0.0
        if lead > 0 and run > MIN_RUN_S:
            run = max(MIN_RUN_S, run - lead)
            lead = to_limit[limit] - run
        else:
            lead = 0.0
        d += run
        t += run
        driven += run
        window += run
        since_break += run
        cycle += run
        kind, dur = _stop_for(limit)
        reason = "already_at_limit" if d == 0 and run == 0 else limit
        stops.append(Stop(kind, d, t, dur, reason, lead))
        t += dur
        if kind == "break":
            since_break = 0.0
            window += dur
        else:
            driven = window = since_break = 0.0
            if kind == "restart":
                cycle = 0.0
        if len(stops) > 200:
            raise ValueError("schedule did not converge")
    return Schedule(total_drive_s, stops)


def validate(schedule: Schedule, state: HosState) -> None:
    cycle_limit = CYCLES[state.cycle]
    driven, window, since_break, cycle = state.driven_s, state.window_s, state.since_break_s, state.cycle_used_s
    d = 0.0
    eps = 1e-6
    for s in schedule.stops + [Stop("end", schedule.total_drive_s, math.inf, 0.0, "end")]:
        run = s.at_drive_s - d
        if run < -eps:
            raise ValueError("stops out of order")
        driven += run
        window += run
        since_break += run
        cycle += run
        if driven > MAX_DRIVE_S + eps or window > WINDOW_S + eps or since_break > BREAK_AFTER_S + eps:
            raise ValueError(f"limit exceeded before drive second {s.at_drive_s:.0f}")
        if cycle > cycle_limit + eps:
            raise ValueError("cycle exceeded")
        d = s.at_drive_s
        if s.kind == "break":
            if s.duration_s < BREAK_S:
                raise ValueError("break too short")
            since_break = 0.0
            window += s.duration_s
        elif s.kind in ("rest", "restart"):
            if s.duration_s < (RESTART_S if s.kind == "restart" else REST_S):
                raise ValueError("rest too short")
            driven = window = since_break = 0.0
            if s.kind == "restart":
                cycle = 0.0
    if any(s.at_drive_s >= schedule.total_drive_s for s in schedule.stops):
        raise ValueError("stop at or after the end of the trip")
