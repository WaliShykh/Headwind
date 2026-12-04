import json
from datetime import datetime, timedelta

import httpx
import pytest
import respx
from django.core.cache import caches
from rest_framework.test import APIClient

from tests.conftest import (
    OPEN_METEO,
    ROUTE_EAST,
    ROUTE_STRAIGHT,
    ROUTE_WEST,
    VALHALLA,
    open_meteo_responder,
    trip_body,
    valhalla_body,
)

URL = "/api/trip-plans"
THREE = ((ROUTE_STRAIGHT, 7200), (ROUTE_EAST, 8400), (ROUTE_WEST, 8600))


@pytest.fixture
def client():
    return APIClient()


def post(client, body):
    return client.post(URL, body, format="json")


def departure(body) -> datetime:
    return datetime.fromisoformat(body["departure"].replace("Z", "+00:00"))


@respx.mock
def test_each_checkpoint_gets_the_weather_at_its_own_eta(client):
    body = trip_body(interval_mi=10)
    storm = departure(body) + timedelta(hours=1)
    respx.post(VALHALLA).mock(return_value=httpx.Response(200, json=valhalla_body(*THREE)))
    respx.get(OPEN_METEO).mock(side_effect=open_meteo_responder(wind_at=lambda t: 60.0 if t >= storm else 10.0))
    route = next(r for r in post(client, body).json()["routes"] if r["id"] == "r1")
    first, last = route["checkpoints"][0], route["checkpoints"][-1]
    assert (first["risk"], first["weather"]["wind_mph"]) == ("low", 10.0)
    assert (last["risk"], last["weather"]["wind_mph"]) == ("no_travel", 60.0)
    assert last["eta"] > first["eta"]


@respx.mock
def test_changing_only_the_load_is_a_new_plan(client):
    respx.post(VALHALLA).mock(return_value=httpx.Response(200, json=valhalla_body(*THREE)))
    respx.get(OPEN_METEO).mock(side_effect=open_meteo_responder(lambda lat, lon: 50.0 if lon > -99.6 else 10.0))
    light = post(client, trip_body(load_lb=30_000)).json()
    heavy = post(client, trip_body(load_lb=30_001)).json()
    nt = lambda plan: max(r["summary"]["miles_by_level"]["no_travel"] for r in plan["routes"])  # noqa: E731
    assert heavy["cache_hit"] is False
    assert nt(light) == 0 and nt(heavy) > 0


@respx.mock
@pytest.mark.parametrize("change", [{"interval_mi": 10}, {"departure_shift_h": 1}])
def test_changing_interval_or_departure_is_a_new_plan(client, change):
    respx.post(VALHALLA).mock(return_value=httpx.Response(200, json=valhalla_body(*THREE)))
    respx.get(OPEN_METEO).mock(side_effect=open_meteo_responder())
    body = trip_body()
    post(client, body)
    if "departure_shift_h" in change:
        later = departure(body) + timedelta(hours=change["departure_shift_h"])
        other = {**body, "departure": later.isoformat().replace("+00:00", "Z")}
    else:
        other = {**body, **change}
    assert post(client, other).json()["cache_hit"] is False


@respx.mock
def test_trip_past_the_forecast_horizon_is_flagged_and_cached_briefly(client, monkeypatch):
    body = trip_body()
    horizon = departure(body) + timedelta(hours=1)
    respx.post(VALHALLA).mock(return_value=httpx.Response(200, json=valhalla_body(*THREE)))
    respx.get(OPEN_METEO).mock(side_effect=open_meteo_responder(until=horizon))
    ttls = []
    plans = caches["plans"]
    real_set = plans.set
    monkeypatch.setattr(plans, "set", lambda k, v, t=None: (ttls.append(t), real_set(k, v, t)))

    d = post(client, body).json()
    assert "BEYOND_FORECAST" in d["warnings"]
    assert all(r["summary"]["incomplete"] and r["summary"]["unknown_mi"] > 0 for r in d["routes"])
    assert d["recommendation"]["advisory"] == "INCOMPLETE_WEATHER"
    assert ttls == [60]


def _single_route_then(detour_seconds=None, detour_points=None):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(200, json=valhalla_body((ROUTE_STRAIGHT, 7200)))
        via = json.loads(request.content)["locations"][1]
        assert via["type"] == "through"
        from tests.conftest import line

        pts = detour_points or line((40.0, -100.0), (via["lat"], via["lon"]), (42.0, -100.0))
        return httpx.Response(200, json=valhalla_body((pts, detour_seconds)))

    return handler


@respx.mock
def test_detours_much_slower_than_the_fastest_route_are_rejected(client):
    respx.post(VALHALLA).mock(side_effect=_single_route_then(detour_seconds=7200 * 1.6))
    respx.get(OPEN_METEO).mock(side_effect=open_meteo_responder())
    d = post(client, trip_body()).json()
    assert len(d["routes"]) == 1 and "FEWER_ROUTES" in d["warnings"]


@respx.mock
def test_detours_that_rejoin_the_same_road_are_rejected(client):
    respx.post(VALHALLA).mock(side_effect=_single_route_then(detour_seconds=7300, detour_points=ROUTE_STRAIGHT))
    respx.get(OPEN_METEO).mock(side_effect=open_meteo_responder())
    d = post(client, trip_body()).json()
    assert len(d["routes"]) == 1 and "FEWER_ROUTES" in d["warnings"]


@respx.mock
def test_an_empty_truck_plans_and_no_load_rule_applies(client):
    respx.post(VALHALLA).mock(return_value=httpx.Response(200, json=valhalla_body(*THREE)))
    respx.get(OPEN_METEO).mock(side_effect=open_meteo_responder(lambda lat, lon: 50.0))
    d = post(client, trip_body(load_lb=0)).json()
    cps = [c for r in d["routes"] for c in r["checkpoints"]]
    assert {c["risk"] for c in cps} == {"severe"}
    assert not any(dr["type"] == "load_rule" for c in cps for dr in c["drivers"])


@respx.mock
def test_heatmap_wind_never_shows_a_higher_band_than_the_checkpoints(client):
    respx.post(VALHALLA).mock(return_value=httpx.Response(200, json=valhalla_body(*THREE)))
    respx.get(OPEN_METEO).mock(side_effect=open_meteo_responder(lambda lat, lon: 54.6))
    d = post(client, trip_body(load_lb=0)).json()
    assert {c["risk"] for r in d["routes"] for c in r["checkpoints"]} == {"severe"}
    winds = {w for cell in d["heatmap"]["cells"] for w in cell[3] if w >= 0}
    assert winds == {54}


@respx.mock
def test_weather_grid_spacing_is_in_meta_without_a_warning(client, settings):
    respx.post(VALHALLA).mock(return_value=httpx.Response(200, json=valhalla_body(*THREE)))
    respx.get(OPEN_METEO).mock(side_effect=open_meteo_responder())
    fine = post(client, trip_body(interval_mi=10)).json()
    assert fine["meta"]["weather_grid_mi"] <= 10 and fine["warnings"] == []

    settings.PLANNER = {**settings.PLANNER, "HEATMAP_MAX_CELLS": 12}
    coarse = post(client, trip_body(interval_mi=10, load_lb=20_000)).json()
    assert coarse["meta"]["weather_grid_mi"] > 10 and coarse["warnings"] == []
