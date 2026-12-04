import json

import httpx
import pytest
import respx
from rest_framework.test import APIClient

from planner.domain.geometry import haversine_mi
from tests.conftest import (
    DEST,
    OPEN_METEO,
    ORIGIN,
    OSRM,
    ROUTE_EAST,
    ROUTE_STRAIGHT,
    ROUTE_WEST,
    VALHALLA,
    line,
    open_meteo_responder,
    osrm_body,
    trip_body,
    valhalla_body,
)

URL = "/api/trip-plans"
THREE = ((ROUTE_STRAIGHT, 7200), (ROUTE_EAST, 8400), (ROUTE_WEST, 8600))
LIMIT_KM = 160


@pytest.fixture
def client():
    return APIClient()


@pytest.fixture(autouse=True)
def short_valhalla_limit(settings):
    settings.PLANNER = {**settings.PLANNER, "VALHALLA_MAX_DISTANCE_KM": LIMIT_KM}


def post(client, body):
    return client.post(URL, body, format="json")


def truck_legs(fail_if=lambda locs: False):
    seen = []

    def handler(request: httpx.Request):
        body = json.loads(request.content)
        locs = body["locations"]
        seen.append(locs)
        if fail_if(locs):
            return httpx.Response(503)
        a, b = (locs[0]["lat"], locs[0]["lon"]), (locs[-1]["lat"], locs[-1]["lon"])
        secs = haversine_mi(a, b) / 50 * 3600
        return httpx.Response(200, json=valhalla_body((line(a, b, steps=20), secs)))

    return handler, seen


@respx.mock
def test_long_trip_is_truck_routed_leg_by_leg(client):
    handler, seen = truck_legs()
    respx.post(VALHALLA).mock(side_effect=handler)
    respx.get(url__startswith=OSRM).mock(return_value=httpx.Response(200, json=osrm_body(*THREE)))
    respx.get(OPEN_METEO).mock(side_effect=open_meteo_responder())
    d = post(client, trip_body()).json()

    assert d["meta"]["routing_provider"] == "valhalla" and len(d["routes"]) == 3
    limit_mi = LIMIT_KM / 1.609344
    for locs in seen:
        a, b = (locs[0]["lat"], locs[0]["lon"]), (locs[1]["lat"], locs[1]["lon"])
        assert len(locs) == 2 and haversine_mi(a, b) <= limit_mi
        assert all("heading" in loc for loc in locs)
    assert len(seen) >= 6
    for r in d["routes"]:
        first, last = r["checkpoints"][0], r["checkpoints"][-1]
        assert haversine_mi((first["lat"], first["lon"]), ORIGIN) < 0.1
        assert haversine_mi((last["lat"], last["lon"]), DEST) < 0.1
    straight = min(d["routes"], key=lambda r: r["distance_mi"])
    assert straight["duration_s"] == pytest.approx(straight["distance_mi"] / 50 * 3600, rel=0.02)


@respx.mock
def test_if_no_corridor_can_be_truck_routed_it_is_502_not_car_roads(client):
    handler, _ = truck_legs(fail_if=lambda locs: True)
    respx.post(VALHALLA).mock(side_effect=handler)
    respx.get(url__startswith=OSRM).mock(return_value=httpx.Response(200, json=osrm_body(*THREE)))
    r = post(client, trip_body())
    assert r.status_code == 502 and r.json()["error"]["code"] == "ROUTING_UNAVAILABLE"


@respx.mock
def test_long_trip_with_corridors_down_is_502(client):
    handler, _ = truck_legs()
    respx.post(VALHALLA).mock(side_effect=handler)
    respx.get(url__startswith=OSRM).mock(return_value=httpx.Response(500))
    r = post(client, trip_body())
    assert r.status_code == 502 and r.json()["error"]["code"] == "ROUTING_UNAVAILABLE"


@respx.mock
def test_truck_and_car_routes_are_never_mixed(client):
    handler, _ = truck_legs(fail_if=lambda locs: any(loc["lon"] > -99.6 for loc in locs))
    respx.post(VALHALLA).mock(side_effect=handler)
    respx.get(url__startswith=OSRM).mock(return_value=httpx.Response(200, json=osrm_body(*THREE)))
    respx.get(OPEN_METEO).mock(side_effect=open_meteo_responder())
    d = post(client, trip_body()).json()
    assert len(d["routes"]) == 2 and "FEWER_ROUTES" in d["warnings"]


@respx.mock
def test_short_trips_still_use_one_request_with_alternates(client, settings):
    settings.PLANNER = {**settings.PLANNER, "VALHALLA_MAX_DISTANCE_KM": 1490}
    route = respx.post(VALHALLA).mock(return_value=httpx.Response(200, json=valhalla_body(*THREE)))
    osrm = respx.get(url__startswith=OSRM).mock(return_value=httpx.Response(200, json=osrm_body(*THREE)))
    respx.get(OPEN_METEO).mock(side_effect=open_meteo_responder())
    d = post(client, trip_body()).json()
    assert route.call_count == 1 and osrm.call_count == 0
    assert "heading" not in json.loads(route.calls[0].request.content)["locations"][0]
    assert len(d["routes"]) == 3
