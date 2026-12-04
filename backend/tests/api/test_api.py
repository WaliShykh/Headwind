from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from rest_framework.test import APIClient

from tests.conftest import (
    OPEN_METEO,
    OSRM,
    PHOTON,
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


def east_is_windy(lat, lon):
    return 50.0 if lon > -99.6 else 10.0


@pytest.fixture
def client():
    return APIClient()


def post(client, body, **headers):
    return client.post(URL, body, format="json", **headers)


@pytest.mark.parametrize(
    "over,field",
    [
        ({"load_lb": -1}, "load_lb"),
        ({"load_lb": 80_001}, "load_lb"),
        ({"load_lb": "heavy"}, "load_lb"),
        ({"interval_mi": 15}, "interval_mi"),
        ({"origin": {"lat": 95, "lon": 0}}, "origin"),
        ({"departure": "2020-01-01T00:00:00Z"}, "departure"),
        ({"departure": (datetime.now(UTC) + timedelta(days=8)).isoformat()}, "departure"),
        ({"departure": (datetime.now(UTC) + timedelta(hours=3)).strftime("%Y-%m-%dT%H:00:00")}, "departure"),
        ({"destination": {"lat": 40.001, "lon": -100.0}}, "destination"),
        ({"destination": {"lat": 34.05, "lon": 118.24}}, "destination"),
    ],
)
def test_validation_errors_use_envelope(client, over, field):
    r = post(client, trip_body(**over))
    assert r.status_code == 422
    err = r.json()["error"]
    assert err["code"] == "VALIDATION_ERROR"
    assert field in err["details"]
    assert err["request_id"] == r["X-Request-ID"]


def test_missing_body_and_bad_json(client):
    assert post(client, {}).status_code == 422
    r = client.post(URL, "{nope", content_type="application/json")
    assert r.status_code == 400 and r.json()["error"]["code"] == "BAD_REQUEST"


def test_deeply_nested_json_is_refused_not_a_crash(client):
    r = client.post(URL, "[" * 100_000 + "]" * 100_000, content_type="application/json")
    assert r.status_code == 413


def test_parser_turns_stack_exhaustion_into_a_parse_error(monkeypatch):
    import io

    from rest_framework.exceptions import ParseError

    from planner.api import parsers

    monkeypatch.setattr(parsers, "MAX_BODY_BYTES", 10**7)
    deep = ("[" * 100_000 + "]" * 100_000).encode()
    with pytest.raises(ParseError):
        parsers.BoundedJSONParser().parse(io.BytesIO(deep), "application/json", {})


def test_bare_nan_is_still_not_json(client):
    body = '{"origin": {"lat": NaN, "lon": 1}}'
    assert client.post(URL, body, content_type="application/json").status_code == 400


def test_oversized_body_is_refused_before_parsing(client):
    body = '{"pad": "' + "x" * (64 * 1024) + '"}'
    r = client.post(URL, body, content_type="application/json")
    assert r.status_code == 413 and r.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"


def test_a_real_request_fits_well_under_the_body_cap():
    import json

    from planner.api.parsers import MAX_BODY_BYTES

    full = trip_body(
        addons={
            "hos": {
                "enabled": True,
                "driven_today_h": 10.75,
                "window_used_h": 13.75,
                "since_break_h": 7.75,
                "cycle_used_h": 69.75,
                "cycle": "70_8",
                "placement": "weather",
            },
            "parking": {"enabled": True},
            "departure_window": {"enabled": True},
            "night": {"enabled": True},
        }
    )
    assert len(json.dumps(full)) * 4 < MAX_BODY_BYTES


def test_method_not_allowed_and_unknown_api_path(client):
    assert client.get(URL).json()["error"]["code"] == "METHOD_NOT_ALLOWED"
    assert client.get("/api/nope").status_code == 404


@respx.mock
def test_plan_full_pipeline_recommends_safe_route(client):
    respx.post(VALHALLA).mock(return_value=httpx.Response(200, json=valhalla_body(*THREE)))
    respx.get(OPEN_METEO).mock(side_effect=open_meteo_responder(east_is_windy))

    r = post(client, trip_body(load_lb=35_000), HTTP_X_REQUEST_ID="test-req-1")
    assert r.status_code == 200, r.json()
    assert r["X-Request-ID"] == "test-req-1"
    d = r.json()

    assert len(d["routes"]) == 3 and d["warnings"] == []
    by_id = {rt["id"]: rt for rt in d["routes"]}
    east = next(rt for rt in d["routes"] if max(c["lon"] for c in rt["checkpoints"]) > -99.5)
    assert east["summary"]["miles_by_level"]["no_travel"] > 0
    assert any(dr.get("rule") == "wind_45_54_over_30000" for c in east["checkpoints"] for dr in c["drivers"])
    rec = by_id[d["recommended_route_id"]]
    assert rec["summary"]["rank"] == 1 and rec["summary"]["recommended"]
    assert rec["summary"]["miles_by_level"]["no_travel"] == 0
    assert d["recommended_route_id"] != east["id"]
    assert rec["distance_mi"] == min(rt["distance_mi"] for rt in d["routes"] if rt["id"] != east["id"])

    for rt in d["routes"]:
        s = rt["summary"]
        total = sum(s["miles_by_level"].values()) + s["unknown_mi"]
        assert total == pytest.approx(rt["distance_mi"], abs=0.5)
        etas = [c["eta"] for c in rt["checkpoints"]]
        assert etas == sorted(etas)
        assert rt["checkpoints"][0]["eta"] == d["departure"]

    hm = d["heatmap"]
    assert hm["hours"] == 49 and hm["coverage_hours"] == 49
    assert all(len(c[2]) == 49 for c in hm["cells"])
    assert {lvl for c in hm["cells"] for lvl in c[2]} <= {0, 4}
    for _, _, levels, wind, rain, snow in hm["cells"]:
        assert len(wind) == len(rain) == len(snow) == 49
        assert all((w == 50) == (lvl == 4) for lvl, w in zip(levels, wind))
        assert set(rain) == set(snow) == {0}
    assert d["meta"]["timings"]["total_ms"] >= 0

    again = post(client, trip_body(load_lb=35_000))
    assert again.json()["cache_hit"] is True
    assert again.json()["recommended_route_id"] == d["recommended_route_id"]


@respx.mock
def test_load_changes_outcome(client):
    respx.post(VALHALLA).mock(return_value=httpx.Response(200, json=valhalla_body(*THREE)))
    respx.get(OPEN_METEO).mock(side_effect=open_meteo_responder(east_is_windy))
    d = post(client, trip_body(load_lb=30_000)).json()
    east = next(rt for rt in d["routes"] if max(c["lon"] for c in rt["checkpoints"]) > -99.5)
    assert east["summary"]["miles_by_level"]["no_travel"] == 0
    assert east["summary"]["miles_by_level"]["severe"] > 0


@respx.mock
def test_valhalla_down_is_502_never_car_routes(client):
    respx.post(VALHALLA).mock(return_value=httpx.Response(503))
    osrm = respx.get(url__startswith=OSRM).mock(return_value=httpx.Response(200, json=osrm_body(*THREE)))
    r = post(client, trip_body())
    assert r.status_code == 502 and r.json()["error"]["code"] == "ROUTING_UNAVAILABLE"
    assert osrm.call_count == 0


@respx.mock
def test_all_routing_down_is_502(client):
    respx.post(VALHALLA).mock(side_effect=httpx.ConnectError("down"))
    respx.get(url__startswith=OSRM).mock(return_value=httpx.Response(500))
    r = post(client, trip_body())
    assert r.status_code == 502 and r.json()["error"]["code"] == "ROUTING_UNAVAILABLE"


@respx.mock
def test_no_route_is_422(client):
    respx.post(VALHALLA).mock(return_value=httpx.Response(400, json={"error_code": 442}))
    r = post(client, trip_body())
    assert r.status_code == 422 and r.json()["error"]["code"] == "ROUTE_NOT_FOUND"


@respx.mock
def test_weather_quota_exhausted_is_503_with_retry_after(client):
    respx.post(VALHALLA).mock(return_value=httpx.Response(200, json=valhalla_body(*THREE)))
    respx.get(OPEN_METEO).mock(return_value=httpx.Response(429, json={"error": True}))
    r = post(client, trip_body())
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "WEATHER_RATE_LIMITED" and r["Retry-After"] == "60"


@respx.mock
def test_partial_weather_marks_routes_incomplete(client, settings):
    settings.PLANNER = {**settings.PLANNER, "WEATHER_BATCH_SIZE": 10}
    respx.post(VALHALLA).mock(return_value=httpx.Response(200, json=valhalla_body(*THREE)))
    ok = open_meteo_responder()

    def flaky(request):
        lats = [float(x) for x in request.url.params["latitude"].split(",")]
        return httpx.Response(500) if max(lats) > 41.5 else ok(request)

    respx.get(OPEN_METEO).mock(side_effect=flaky)
    d = post(client, trip_body()).json()
    assert "WEATHER_PARTIAL" in d["warnings"]
    assert any(-1 in c[2] for c in d["heatmap"]["cells"]) and any(0 in c[2] for c in d["heatmap"]["cells"])
    unknown = [c for rt in d["routes"] for c in rt["checkpoints"] if c["data_status"] == "unknown"]
    for c in unknown:
        assert c["risk"] is None and c["weather"] is None


@respx.mock
def test_fewer_routes_when_detours_fail(client):
    calls = {"n": 0}

    def valhalla(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(200, json=valhalla_body((ROUTE_STRAIGHT, 7200)))
        return httpx.Response(400, json={"error_code": 442})

    respx.post(VALHALLA).mock(side_effect=valhalla)
    respx.get(OPEN_METEO).mock(side_effect=open_meteo_responder())
    d = post(client, trip_body()).json()
    assert len(d["routes"]) == 1 and "FEWER_ROUTES" in d["warnings"]
    assert d["recommendation"]["reason"] == "only route available"


@respx.mock
def test_detours_fill_to_three_routes(client):
    calls = {"n": 0}

    def valhalla(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(200, json=valhalla_body((ROUTE_STRAIGHT, 7200)))
        body = __import__("json").loads(request.content)
        via = body["locations"][1]
        detour = [(40.0, -100.0), (via["lat"], via["lon"]), (42.0, -100.0)]
        from tests.conftest import line

        return httpx.Response(200, json=valhalla_body((line(*detour), 8000)))

    respx.post(VALHALLA).mock(side_effect=valhalla)
    respx.get(OPEN_METEO).mock(side_effect=open_meteo_responder())
    d = post(client, trip_body()).json()
    assert len(d["routes"]) == 3 and d["warnings"] == []
    assert [rt["synthesized"] for rt in d["routes"]] == [False, True, True]


def test_throttle_returns_429(client, settings):
    settings.REST_FRAMEWORK = {
        **settings.REST_FRAMEWORK,
        "DEFAULT_THROTTLE_RATES": {"plans": "2/min", "geocode": "2/min"},
    }
    from rest_framework.throttling import ScopedRateThrottle

    original = ScopedRateThrottle.THROTTLE_RATES
    ScopedRateThrottle.THROTTLE_RATES = settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]
    try:
        codes = [post(client, {}).status_code for _ in range(3)]
        assert codes[:2] == [422, 422]
        assert codes[2] == 429
        r = post(client, {})
        assert r.json()["error"]["code"] == "RATE_LIMITED" and "Retry-After" in r
    finally:
        ScopedRateThrottle.THROTTLE_RATES = original


@respx.mock
def test_geocode_proxies_and_caches(client):
    feats = [
        {
            "geometry": {"coordinates": [-87.63, 41.88]},
            "properties": {"name": "Chicago", "state": "Illinois", "country": "United States"},
        }
    ]
    call = respx.get(PHOTON).mock(return_value=httpx.Response(200, json={"features": feats}))
    r1 = client.get("/api/geocode", {"q": "Chicago"})
    r2 = client.get("/api/geocode", {"q": "  chicago "})
    assert r1.status_code == 200 and r1.json()["results"][0]["label"] == "Chicago, Illinois, United States"
    assert r2.json() == r1.json() and call.call_count == 1


@respx.mock
def test_geocode_upstream_down(client):
    respx.get(PHOTON).mock(side_effect=httpx.ConnectError("down"))
    r = client.get("/api/geocode", {"q": "Chicago"})
    assert r.status_code == 502 and r.json()["error"]["code"] == "GEOCODER_UNAVAILABLE"


def test_geocode_validation(client):
    assert client.get("/api/geocode", {"q": "a"}).status_code == 422


def test_health_and_ready(client, settings, tmp_path):
    assert client.get("/api/health").json()["status"] == "ok"
    (tmp_path / "index.html").write_text("<!doctype html>")
    settings.WHITENOISE_ROOT = settings.FRONTEND_DIST = tmp_path
    r = client.get("/api/ready")
    assert r.status_code == 200 and r.json()["checks"] == {"cache": True, "frontend": True}


def test_not_ready_without_the_ui_build(client, settings, tmp_path):
    settings.WHITENOISE_ROOT, settings.FRONTEND_DIST = None, tmp_path / "missing"
    r = client.get("/api/ready")
    assert r.status_code == 503 and r.json()["checks"]["frontend"] is False
