from planner import quota


def test_a_refused_reservation_takes_nothing_from_any_window():
    limits = {60: 10, 3600: 5}
    assert quota.reserve("t", limits, 4)
    assert not quota.reserve("t", limits, 4)
    assert quota.reserve("t", limits, 1)
    assert not quota.reserve("t", limits, 1)


def test_refusals_in_a_full_minute_do_not_eat_the_hour(monkeypatch):
    now = [1_000_020.0]
    monkeypatch.setattr(quota.time, "time", lambda: now[0])
    limits = {60: 3, 3600: 100}
    assert quota.reserve("u", limits, 3)
    for _ in range(50):
        assert not quota.reserve("u", limits, 1)
    now[0] += 60
    assert quota.reserve("u", limits, 3)
    assert quota.reserve("u", {3600: 100}, 94)
    assert not quota.reserve("u", {3600: 100}, 1)
