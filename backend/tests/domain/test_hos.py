import random

import pytest

from planner.domain.hos import (
    BREAK_S,
    REST_S,
    RESTART_S,
    HosState,
    build_schedule,
    validate,
)

H = 3600.0
FRESH = HosState()


def kinds(s):
    return [(st.kind, st.at_drive_s / H) for st in s.stops]


def test_exactly_8h_of_driving_needs_no_break_but_one_second_more_does():
    assert build_schedule(8 * H, FRESH).stops == []
    assert kinds(build_schedule(8 * H + 1, FRESH)) == [("break", 8.0)]


def test_exactly_11h_needs_one_break_and_no_rest_one_second_more_needs_a_rest():
    assert kinds(build_schedule(11 * H, FRESH)) == [("break", 8.0)]
    assert kinds(build_schedule(11 * H + 1, FRESH)) == [("break", 8.0), ("rest", 11.0)]


def test_the_14_hour_window_stops_driving_even_with_driving_hours_left():
    s = build_schedule(6 * H, HosState(driven_s=2 * H, window_s=10 * H, since_break_s=2 * H))
    assert [(k, round(at, 3)) for k, at in kinds(s)] == [("rest", 4.0)]
    assert s.stops[0].reason == "window_14h"


def test_breaks_count_toward_the_14_hour_window():
    s = build_schedule(2 * H, HosState(driven_s=7.75 * H, window_s=13 * H, since_break_s=7.75 * H))
    assert [st.kind for st in s.stops] == ["break", "rest"]
    assert s.stops[1].at_drive_s == pytest.approx(0.25 * H + 0.25 * H)


def test_cycle_limit_forces_a_34_hour_restart_and_exactly_at_the_limit_does_not():
    at_limit = HosState(cycle_used_s=65 * H)
    assert [st.kind for st in build_schedule(5 * H, at_limit).stops] == []
    s = build_schedule(5 * H + 1, at_limit)
    assert [(st.kind, st.duration_s) for st in s.stops] == [("restart", RESTART_S)]
    assert s.stops[0].reason == "cycle"


def test_the_60_hour_cycle_is_shorter():
    s = build_schedule(6 * H, HosState(cycle_used_s=55 * H, cycle="60_7"))
    assert s.stops[0].kind == "restart" and s.stops[0].at_drive_s == pytest.approx(5 * H)


def test_a_driver_already_at_a_limit_rests_first():
    s = build_schedule(H, HosState(driven_s=11 * H, window_s=12 * H, since_break_s=3 * H))
    assert kinds(s) == [("rest", 0.0)]
    assert s.stops[0].reason == "already_at_limit"
    assert s.wall_s(0) == 0 and s.wall_s(0, after_stop=True) == REST_S


def test_wall_clock_adds_stops_before_a_drive_second():
    s = build_schedule(20 * H, FRESH)
    assert kinds(s) == [("break", 8.0), ("rest", 11.0), ("break", 19.0)]
    assert s.wall_s(8 * H) == 8 * H
    assert s.wall_s(8 * H, after_stop=True) == 8 * H + BREAK_S
    assert s.wall_s(12 * H) == 12 * H + BREAK_S + REST_S
    assert s.elapsed_s == 20 * H + 2 * BREAK_S + REST_S


def test_a_lead_takes_the_stop_earlier_and_never_later():
    s = build_schedule(20 * H, FRESH, leads=[0, 2 * H])
    rest = s.stops[1]
    assert rest.kind == "rest" and rest.at_drive_s == pytest.approx(9 * H) and rest.lead_s == pytest.approx(2 * H)
    validate(s, FRESH)


def test_a_lead_never_leaves_less_than_15_minutes_of_driving():
    s = build_schedule(10 * H, FRESH, leads=[100 * H])
    assert s.stops[0].at_drive_s == pytest.approx(15 * 60)


@pytest.mark.parametrize("seed", range(300))
def test_random_trips_and_states_never_break_a_rule(seed):
    rng = random.Random(seed)
    driven = rng.uniform(0, 11) * H
    state = HosState(
        driven_s=driven,
        window_s=min(14 * H, driven + rng.uniform(0, 3) * H),
        since_break_s=min(driven, rng.uniform(0, 8) * H),
        cycle_used_s=rng.uniform(0, 70) * H,
        cycle=rng.choice(["70_8", "60_7"]),
    )
    if state.cycle == "60_7":
        state = HosState(state.driven_s, state.window_s, state.since_break_s, min(state.cycle_used_s, 60 * H), "60_7")
    total = rng.uniform(0.1, 80) * H
    leads = [rng.choice([0, 0.5 * H, 2 * H]) for _ in range(rng.randint(0, 6))]
    s = build_schedule(total, state, leads)
    validate(s, state)
    assert s.elapsed_s == pytest.approx(total + sum(st.duration_s for st in s.stops))
    starts = [st.start_s for st in s.stops]
    assert starts == sorted(starts)


def test_validate_catches_a_schedule_without_its_break():
    s = build_schedule(9 * H, FRESH)
    s.stops.clear()
    with pytest.raises(ValueError):
        validate(s, FRESH)


def test_rest_is_ten_hours():
    s = build_schedule(12 * H, FRESH)
    assert s.stops[-1].duration_s == REST_S
