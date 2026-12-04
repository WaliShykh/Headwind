import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as WaitTimeout
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
import respx
from rest_framework.test import APIClient

from planner import deadline
from planner.errors import UpstreamError
from planner.providers import base
from planner.services import plan_service
from planner.services.cache import SingleFlight
from tests.conftest import (
    OPEN_METEO,
    OSRM,
    ROUTE_EAST,
    ROUTE_STRAIGHT,
    ROUTE_WEST,
    VALHALLA,
    open_meteo_responder,
    osrm_body,
    trip_body,
    valhalla_body,
)

URL = "/api/trip-plans"
THREE = ((ROUTE_STRAIGHT, 7200), (ROUTE_EAST, 8400), (ROUTE_WEST, 8600))


@pytest.fixture
def client():
    return APIClient()


def post(client, body, **headers):
    return client.post(URL, body, format="json", **headers)


def test_single_flight_runs_once_for_concurrent_callers():
    sf, calls, gate = SingleFlight(), [], threading.Event()

    def slow():
        calls.append(1)
        gate.wait(2)
        return "result"

    with ThreadPoolExecutor(4) as pool:
        futures = [pool.submit(sf.do, "k", slow) for _ in range(4)]
        time.sleep(0.1)
        gate.set()
        results = [f.result() for f in futures]
    assert len(calls) == 1
    assert sorted(shared for _, shared in results) == [False, True, True, True]
    assert {value for value, _ in results} == {"result"}


def test_single_flight_shares_the_leaders_exception_and_releases_the_key():
    sf, gate = SingleFlight(), threading.Event()

    def boom():
        gate.wait(2)
        raise ValueError("upstream down")

    with ThreadPoolExecutor(2) as pool:
        leader = pool.submit(sf.do, "k", boom)
        time.sleep(0.05)
        follower = pool.submit(sf.do, "k", lambda: "unused")
        time.sleep(0.05)
        gate.set()
        for f in (leader, follower):
            with pytest.raises(ValueError):
                f.result()
    assert sf.do("k", lambda: "fresh") == ("fresh", False)


def test_single_flight_follower_gives_up_after_its_timeout():
    sf, gate = SingleFlight(), threading.Event()
    with ThreadPoolExecutor(1) as pool:
        pool.submit(sf.do, "k", lambda: gate.wait(2))
        time.sleep(0.05)
        with pytest.raises(WaitTimeout):
            sf.do("k", lambda: None, timeout=0.05)
        gate.set()


def test_nested_budget_only_tightens():
    with deadline.budget(10):
        with deadline.budget(60):
            assert deadline.remaining() <= 10
        with deadline.budget(1):
            assert deadline.remaining() <= 1
    assert deadline.remaining() is None


@respx.mock
def test_upstream_call_is_skipped_when_the_budget_is_spent():
    call = respx.get("https://example.test/x").mock(return_value=httpx.Response(200, json={}))
    with deadline.budget(0.5), pytest.raises(UpstreamError) as e:
        base.request_json("t", "GET", "https://example.test/x", timeout=10)
    assert e.value.reason == "deadline" and not call.called


@respx.mock
def test_detours_are_skipped_when_routing_budget_is_short(client, settings):
    settings.PLANNER = {**settings.PLANNER, "PLAN_BUDGET_S": 11, "WEATHER_RESERVE_S": 8}
    route = respx.post(VALHALLA).mock(return_value=httpx.Response(200, json=valhalla_body((ROUTE_STRAIGHT, 7200))))
    respx.get(OPEN_METEO).mock(side_effect=open_meteo_responder())
    d = post(client, trip_body()).json()
    assert route.call_count == 1
    assert len(d["routes"]) == 1 and "FEWER_ROUTES" in d["warnings"]


def test_busy_planner_answers_503_immediately(client, monkeypatch):
    monkeypatch.setattr(plan_service, "_compute_slots", threading.BoundedSemaphore(1))
    plan_service._compute_slots.acquire()
    r = post(client, trip_body())
    assert r.status_code == 503 and r.json()["error"]["code"] == "BUSY" and r["Retry-After"] == "5"


@respx.mock
def test_repeat_request_is_served_from_cache(client):
    respx.post(VALHALLA).mock(return_value=httpx.Response(200, json=valhalla_body(*THREE)))
    weather = respx.get(OPEN_METEO).mock(side_effect=open_meteo_responder())
    body = trip_body()
    first = post(client, body).json()
    calls_for_first = weather.call_count
    second = post(client, body).json()
    assert (first["cache_hit"], second["cache_hit"]) == (False, True)
    assert weather.call_count == calls_for_first and second["routes"] == first["routes"]


@respx.mock
def test_unreadable_valhalla_reply_is_502_not_car_routes(client):
    respx.post(VALHALLA).mock(return_value=httpx.Response(200, json={"unexpected": True}))
    osrm = respx.get(url__startswith=OSRM).mock(return_value=httpx.Response(200, json=osrm_body(*THREE)))
    r = post(client, trip_body())
    assert r.status_code == 502 and r.json()["error"]["code"] == "ROUTING_UNAVAILABLE"
    assert osrm.call_count == 0


@respx.mock
def test_unreadable_weather_reply_is_502_not_500(client):
    respx.post(VALHALLA).mock(return_value=httpx.Response(200, json=valhalla_body(*THREE)))
    respx.get(OPEN_METEO).mock(return_value=httpx.Response(200, json={"hourly": "nonsense"}))
    r = post(client, trip_body())
    assert r.status_code == 502 and r.json()["error"]["code"] == "WEATHER_UNAVAILABLE"


def test_weather_window_is_shared_by_plans_departing_the_same_day():
    today = date(2026, 12, 3)
    morning = datetime(2026, 12, 3, 8, tzinfo=UTC)
    evening = datetime(2026, 12, 3, 20, tzinfo=UTC)
    short = plan_service.weather_window(morning, 4 * 3600, today)
    long = plan_service.weather_window(evening, 40 * 3600, today)
    assert short == long == (date(2026, 12, 3), date(2026, 12, 9))


def test_weather_window_widens_for_very_long_trips_and_respects_forecast_range():
    today = date(2026, 12, 3)
    dep = datetime(2026, 12, 3, 23, tzinfo=UTC)
    assert plan_service.weather_window(dep, 100 * 3600, today)[1] == date(2026, 12, 10)
    late = datetime(2026, 12, 10, 8, tzinfo=UTC)
    assert plan_service.weather_window(late, 200 * 3600, today)[1] == date(2026, 12, 18)


def test_rate_limit_keys_on_the_proxy_appended_ip_not_the_spoofed_one(client, settings):
    from rest_framework.throttling import ScopedRateThrottle

    original = ScopedRateThrottle.THROTTLE_RATES
    settings.REST_FRAMEWORK = {
        **settings.REST_FRAMEWORK,
        "NUM_PROXIES": 1,
        "DEFAULT_THROTTLE_RATES": {"plans": "2/min", "geocode": "2/min"},
    }
    ScopedRateThrottle.THROTTLE_RATES = settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]
    try:
        codes = [post(client, {}, HTTP_X_FORWARDED_FOR=f"10.0.0.{i}, 203.0.113.7").status_code for i in range(3)]
        assert codes == [422, 422, 429]
    finally:
        ScopedRateThrottle.THROTTLE_RATES = original


@pytest.mark.parametrize("value", ["nan", "NaN", "inf", "-Infinity"])
def test_non_finite_coordinates_are_rejected(client, value):
    body = trip_body()
    body["origin"] = {**body["origin"], "lat": value}
    r = post(client, body)
    assert r.status_code == 422 and "origin" in r.json()["error"]["details"]


@respx.mock
def test_quota_guard_refuses_before_calling_open_meteo(client, settings):
    settings.PLANNER = {**settings.PLANNER, "OPEN_METEO_QUOTA": {60: 5}}
    respx.post(VALHALLA).mock(return_value=httpx.Response(200, json=valhalla_body(*THREE)))
    weather = respx.get(OPEN_METEO).mock(side_effect=open_meteo_responder())
    r = post(client, trip_body())
    assert r.status_code == 503 and r.json()["error"]["code"] == "WEATHER_RATE_LIMITED"
    assert not weather.called


@respx.mock
def test_quota_is_spent_only_on_uncached_cells(client, settings):
    respx.post(VALHALLA).mock(return_value=httpx.Response(200, json=valhalla_body(*THREE)))
    weather = respx.get(OPEN_METEO).mock(side_effect=open_meteo_responder())
    body = trip_body()
    first = post(client, body).json()
    cells, calls = first["meta"]["weather_cells"], weather.call_count
    settings.PLANNER = {**settings.PLANNER, "OPEN_METEO_QUOTA": {60: cells + 1}}

    again = post(client, trip_body(load_lb=20_000))
    assert again.status_code == 200 and weather.call_count == calls
    assert again.json()["meta"]["weather_cache_hits"] == cells

    later = datetime.fromisoformat(body["departure"].replace("Z", "+00:00")) + timedelta(days=1)
    r = post(client, trip_body(departure=later.isoformat().replace("+00:00", "Z")))
    assert r.status_code == 503 and weather.call_count == calls


def test_without_proxy_config_a_forged_forwarded_for_is_ignored(client, settings):
    from rest_framework.throttling import ScopedRateThrottle

    assert "TRUSTED_PROXIES" not in __import__("os").environ
    original = ScopedRateThrottle.THROTTLE_RATES
    settings.REST_FRAMEWORK = {
        **settings.REST_FRAMEWORK,
        "DEFAULT_THROTTLE_RATES": {"plans": "2/min", "geocode": "2/min"},
    }
    ScopedRateThrottle.THROTTLE_RATES = settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]
    try:
        codes = [post(client, {}, HTTP_X_FORWARDED_FOR=f"198.51.100.{i}").status_code for i in range(3)]
        assert codes == [422, 422, 429]
    finally:
        ScopedRateThrottle.THROTTLE_RATES = original


def test_pages_refuse_to_be_framed(client):
    assert client.get("/api/health")["X-Frame-Options"] == "DENY"
