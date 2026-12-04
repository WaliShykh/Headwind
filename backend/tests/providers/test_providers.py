from datetime import date

import httpx
import pytest
import respx

from planner.domain.models import Place
from planner.errors import UpstreamError
from planner.providers import base, openmeteo, osrm, photon, valhalla
from tests.conftest import (
    OPEN_METEO,
    OSRM,
    PHOTON,
    ROUTE_EAST,
    ROUTE_STRAIGHT,
    VALHALLA,
    encode_polyline,
    open_meteo_responder,
    osrm_body,
    valhalla_body,
)

O, D = Place(40.0, -100.0), Place(42.0, -100.0)


@respx.mock
def test_valhalla_parses_trips_and_sends_truck_weight():
    route = respx.post(VALHALLA).mock(
        return_value=httpx.Response(200, json=valhalla_body((ROUTE_STRAIGHT, 7200), (ROUTE_EAST, 9000)))
    )
    routes = valhalla.fetch_routes(O, D, 44_092)
    sent = __import__("json").loads(route.calls[0].request.content)
    assert sent["costing"] == "truck"
    assert sent["costing_options"]["truck"]["weight"] == pytest.approx(35.88, abs=0.01)
    assert sent["alternates"] == 2
    assert len(routes) == 2
    assert routes[0].duration_s == pytest.approx(7200)
    assert routes[0].profile == "truck"


@respx.mock
def test_valhalla_multi_leg_concatenation():
    leg1, leg2 = ROUTE_STRAIGHT[:21], ROUTE_STRAIGHT[20:]
    trip = {
        "legs": [
            {
                "shape": encode_polyline(leg1, 6),
                "maneuvers": [{"begin_shape_index": 0, "end_shape_index": 20, "time": 100}],
            },
            {
                "shape": encode_polyline(leg2, 6),
                "maneuvers": [{"begin_shape_index": 0, "end_shape_index": 20, "time": 300}],
            },
        ]
    }
    respx.post(VALHALLA).mock(return_value=httpx.Response(200, json={"trip": trip}))
    r = valhalla.fetch_routes(O, D, 1000, via=(41.0, -100.0))[0]
    assert len(r.points) == len(ROUTE_STRAIGHT)
    assert r.duration_s == pytest.approx(400)
    mid = r.cum_s[20]
    assert mid == pytest.approx(100)


@pytest.mark.parametrize("code,reason", [(442, "no_route"), (171, "no_route"), (154, "distance_limit")])
@respx.mock
def test_valhalla_error_codes(code, reason):
    respx.post(VALHALLA).mock(return_value=httpx.Response(400, json={"error_code": code, "error": "x"}))
    with pytest.raises(UpstreamError) as e:
        valhalla.fetch_routes(O, D, 1000)
    assert e.value.reason == reason


@respx.mock
def test_valhalla_skips_call_beyond_server_limit():
    call = respx.post(VALHALLA)
    with pytest.raises(UpstreamError) as e:
        valhalla.fetch_routes(Place(40.7, -74.0), Place(34.0, -118.2), 1000)
    assert e.value.reason == "distance_limit" and call.call_count == 0


@respx.mock
def test_valhalla_splits_long_detour_into_two_legs():
    o, d = Place(41.88, -87.63), Place(39.74, -104.99)
    via = (43.0, -96.0)
    first = [(41.88, -87.63), (43.0, -96.0)]
    second = [(43.0, -96.0), (39.74, -104.99)]
    call = respx.post(VALHALLA).mock(
        side_effect=[
            httpx.Response(200, json=valhalla_body((first, 1000))),
            httpx.Response(200, json=valhalla_body((second, 2000))),
        ]
    )
    r = valhalla.fetch_routes(o, d, 1000, via=via)[0]
    assert call.call_count == 2
    assert r.points == first + second[1:]
    assert r.duration_s == pytest.approx(3000)


@respx.mock
def test_osrm_parses_annotations_and_marks_car_profile():
    respx.get(url__startswith=OSRM).mock(return_value=httpx.Response(200, json=osrm_body((ROUTE_STRAIGHT, 8000))))
    r = osrm.fetch_routes(O, D, 1000)[0]
    assert r.profile == "car" and r.duration_s == pytest.approx(8000)


@respx.mock
def test_osrm_no_route():
    respx.get(url__startswith=OSRM).mock(return_value=httpx.Response(400, json={"code": "NoRoute"}))
    with pytest.raises(UpstreamError) as e:
        osrm.fetch_routes(O, D, 1000)
    assert e.value.reason == "no_route"


@respx.mock
def test_open_meteo_multi_and_single_location():
    respx.get(OPEN_METEO).mock(side_effect=open_meteo_responder(lambda lat, lon: 30.0))
    many = openmeteo.fetch_series([(40.0, -100.0), (41.0, -100.0)], date(2026, 1, 1), date(2026, 1, 2))
    one = openmeteo.fetch_series([(40.0, -100.0)], date(2026, 1, 1), date(2026, 1, 2))
    assert len(many) == 2 and len(one) == 1
    assert many[0].wind[0] == 30.0 and len(many[0].wind) == 48
    q = respx.calls[0].request.url.params
    assert q["wind_speed_unit"] == "mph" and q["precipitation_unit"] == "inch" and q["timezone"] == "UTC"


@respx.mock
def test_open_meteo_429_is_not_retried():
    call = respx.get(OPEN_METEO).mock(return_value=httpx.Response(429, json={"error": True}))
    with pytest.raises(UpstreamError) as e:
        openmeteo.fetch_series([(40.0, -100.0)], date(2026, 1, 1), date(2026, 1, 2))
    assert e.value.status == 429 and call.call_count == 1


@respx.mock
def test_base_retries_once_on_5xx_then_succeeds():
    call = respx.get("https://example.test/x").mock(
        side_effect=[httpx.Response(503), httpx.Response(200, json={"ok": True})]
    )
    assert base.request_json("t", "GET", "https://example.test/x", timeout=1) == {"ok": True}
    assert call.call_count == 2


@respx.mock
def test_base_does_not_retry_a_timeout():
    call = respx.get("https://example.test/x").mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(UpstreamError) as e:
        base.request_json("t", "GET", "https://example.test/x", timeout=1)
    assert e.value.reason == "timeout" and call.call_count == 1


@respx.mock
def test_base_retries_a_network_error_once():
    call = respx.get("https://example.test/x").mock(
        side_effect=[httpx.ConnectError("reset"), httpx.Response(200, json={"ok": True})]
    )
    assert base.request_json("t", "GET", "https://example.test/x", timeout=1) == {"ok": True}
    assert call.call_count == 2


@respx.mock
def test_base_does_not_retry_4xx():
    call = respx.get("https://example.test/x").mock(return_value=httpx.Response(400, json={}))
    with pytest.raises(UpstreamError):
        base.request_json("t", "GET", "https://example.test/x", timeout=1)
    assert call.call_count == 1


@respx.mock
def test_photon_labels_and_dedupes():
    feats = [
        {
            "geometry": {"coordinates": [-104.98, 39.74]},
            "properties": {"name": "Denver", "state": "Colorado", "country": "United States"},
        },
        {
            "geometry": {"coordinates": [-104.98, 39.74]},
            "properties": {"name": "Denver", "state": "Colorado", "country": "United States"},
        },
        {
            "geometry": {"coordinates": [-92.3, 42.6]},
            "properties": {"name": "Denver", "county": "Bremer", "state": "Iowa", "country": "United States"},
        },
        {"geometry": {"coordinates": [0, 0]}, "properties": {}},
    ]
    respx.get(PHOTON).mock(return_value=httpx.Response(200, json={"features": feats}))
    out = photon.search("denver")
    assert [r["label"] for r in out] == [
        "Denver, Colorado, United States",
        "Denver, Bremer, Iowa, United States",
    ]
    assert out[0]["lat"] == 39.74 and out[0]["lon"] == -104.98


@respx.mock
def test_open_meteo_sums_showers_into_rain_and_checks_units():
    from datetime import date

    from planner.providers import openmeteo

    body = {
        "hourly_units": {"rain": "inch", "showers": "inch", "snowfall": "inch"},
        "hourly": {
            "time": ["2026-12-03T00:00", "2026-12-03T01:00"],
            "wind_speed_10m": [10.0, 12.0],
            "wind_gusts_10m": [15.0, 18.0],
            "rain": [0.1, 0.0],
            "showers": [0.4, 0.2],
            "snowfall": [0.0, 0.0],
        },
    }
    route = respx.get(url__startswith="https://api.open-meteo.com").mock(return_value=httpx.Response(200, json=body))
    [s] = openmeteo.fetch_series([(40.0, -100.0)], date(2026, 12, 3), date(2026, 12, 3))
    assert s.rain == (0.5, 0.2)
    assert "showers" in route.calls[0].request.url.params["hourly"]

    route.mock(return_value=httpx.Response(200, json={**body, "hourly_units": {"snowfall": "cm"}}))
    with pytest.raises(UpstreamError):
        openmeteo.fetch_series([(40.0, -100.0)], date(2026, 12, 3), date(2026, 12, 3))
