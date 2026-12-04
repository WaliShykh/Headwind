import gzip
import json
import math
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from rest_framework.test import APIClient

from planner.domain.geometry import point_at
from planner.domain.routes import build_route
from planner.services.cache import stable_hash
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
REVERSE = "https://photon.komoot.io/reverse"
THREE = ((ROUTE_STRAIGHT, 7200), (ROUTE_EAST, 8400), (ROUTE_WEST, 8600))
NEAR_LIMIT = {"enabled": True, "driven_today_h": 10.5, "window_used_h": 11, "since_break_h": 2}


@pytest.fixture
def client():
    return APIClient()


def post(client, body):
    return client.post(URL, body, format="json")


def mock_upstreams(responder=None, town="Lexington, Nebraska"):
    respx.post(VALHALLA).mock(return_value=httpx.Response(200, json=valhalla_body(*THREE)))
    respx.get(OPEN_METEO).mock(side_effect=responder or open_meteo_responder())
    feature = {"properties": {"city": town.split(", ")[0], "state": town.split(", ")[1]}}
    return respx.get(REVERSE).mock(return_value=httpx.Response(200, json={"features": [feature]}))


@respx.mock
def test_with_add_ons_off_the_plan_and_its_cache_key_are_unchanged(client):
    mock_upstreams()
    body = trip_body()
    plain = post(client, body).json()
    off = post(client, {**body, "addons": {"hos": {"enabled": False}, "night": {"enabled": False}}}).json()
    dep = datetime.fromisoformat(body["departure"].replace("Z", "+00:00")).astimezone(UTC)
    legacy = "plan:v3:" + stable_hash(
        {"o": [40.0, -100.0], "d": [42.0, -100.0], "t": dep.isoformat(), "w": 35_000, "i": 25}
    )
    assert plain["meta"]["plan_key"] == legacy == off["meta"]["plan_key"]
    assert off["cache_hit"] is True
    assert "addons" not in plain
    route = plain["routes"][0]
    assert not {"hos", "night"} & set(route)
    assert all(set(cp) == set(plain["routes"][0]["checkpoints"][0]) for r in plain["routes"] for cp in r["checkpoints"])
    assert not {"depart", "kind", "dark"} & set(route["checkpoints"][0])
    assert plain["heatmap"]["hours"] == 49


@respx.mock
def test_hos_inserts_the_rest_and_shifts_every_later_eta(client):
    reverse = mock_upstreams()
    body = trip_body(addons={"hos": {**NEAR_LIMIT, "placement": "latest"}})
    data = post(client, body).json()
    straight = next(r for r in data["routes"] if r["distance_mi"] < 140)
    hos = straight["hos"]
    assert [(s["kind"], s["reason"]) for s in hos["stops"]] == [("rest", "limit_11h")]
    rest = hos["stops"][0]
    assert rest["mile"] == pytest.approx(straight["distance_mi"] / 4, abs=0.5)
    assert "place" not in rest and not reverse.called
    assert hos["elapsed_s"] == hos["driving_s"] + 10 * 3600

    cps = straight["checkpoints"]
    stop_cp = [c for c in cps if c["kind"] == "stop"]
    assert len(stop_cp) == 1 and stop_cp[0]["mile"] == rest["mile"]
    t = lambda s: datetime.fromisoformat(s.replace("Z", "+00:00"))  # noqa: E731
    assert t(stop_cp[0]["depart"]) - t(stop_cp[0]["eta"]) == timedelta(hours=10)
    assert t(cps[-1]["eta"]) == t(data["departure"]) + timedelta(seconds=hos["elapsed_s"])
    for a, b in zip(cps, cps[1:]):
        assert t(a["eta"]) <= t(a["depart"]) <= t(b["eta"])
    assert sum(c["owned_mi"] for c in cps) == pytest.approx(straight["distance_mi"], abs=0.2)
    assert data["addons"]["enabled"] == ["hos"]


@respx.mock
def test_weather_is_judged_when_the_truck_drives_after_its_rest(client):
    dep = (datetime.now(UTC) + timedelta(hours=2)).replace(minute=0, second=0, microsecond=0)
    gale = lambda t: 60.0 if dep - timedelta(hours=1) <= t < dep + timedelta(hours=9, minutes=30) else 5.0  # noqa: E731
    mock_upstreams(open_meteo_responder(wind_at=gale))
    at_limit = {"enabled": True, "driven_today_h": 11, "window_used_h": 11, "since_break_h": 2, "placement": "latest"}
    base = trip_body(departure=dep.isoformat().replace("+00:00", "Z"))
    off = post(client, base).json()
    on = post(client, {**base, "addons": {"hos": at_limit}}).json()
    assert off["routes"][0]["summary"]["max_risk"] in ("severe", "no_travel")
    for r in on["routes"]:
        assert r["hos"]["stops"][0]["reason"] == "already_at_limit"
        assert r["summary"]["max_risk"] == "low"


@respx.mock
def test_hos_ranks_by_arrival_and_the_heatmap_covers_the_trip(client):
    mock_upstreams()
    data = post(client, trip_body(addons={"hos": NEAR_LIMIT})).json()
    best = next(r for r in data["routes"] if r["summary"]["recommended"])
    assert best["hos"]["elapsed_s"] == min(r["hos"]["elapsed_s"] for r in data["routes"])
    assert data["recommendation"]["reason"].startswith("earlier arrival")
    assert data["heatmap"]["hours"] == 49


@respx.mock
def test_town_name_for_a_stop_is_cached_and_failures_are_502(client):
    reverse = mock_upstreams()
    for _ in range(2):
        res = client.get("/api/places/town", {"lat": 40.4311, "lon": -99.7}).json()
        assert res == {"name": "Lexington, Nebraska"}
    assert reverse.call_count == 1
    respx.get(REVERSE).mock(return_value=httpx.Response(503))
    assert client.get("/api/places/town", {"lat": 41.0, "lon": -99.0}).status_code == 502
    assert client.get("/api/places/town", {"lat": "nan", "lon": 1}).status_code == 422


@pytest.mark.parametrize(
    "addons,field",
    [
        ({"tolls": {"enabled": True}}, "tolls"),
        ({"hos": {"enabled": True, "driven_today_h": 12}}, "driven_today_h"),
        ({"hos": {"enabled": True, "driven_today_h": 5, "window_used_h": 4}}, "window_used_h"),
        ({"hos": {"enabled": True, "driven_today_h": 2, "since_break_h": 3}}, "since_break_h"),
        ({"hos": {"enabled": True, "cycle": "60_7", "cycle_used_h": 65}}, "cycle_used_h"),
        ({"hos": {"enabled": True, "placement": "random"}}, "placement"),
        ({"hos": {"enabled": True, "driven_today_h": "NaN"}}, "driven_today_h"),
        ({"parking": {"enabled": True}}, "parking"),
    ],
)
def test_add_on_validation_is_422_with_the_field(client, addons, field):
    res = post(client, trip_body(addons=addons))
    assert res.status_code == 422
    err = res.json()["error"]
    assert err["code"] == "VALIDATION_ERROR"
    assert field in json.dumps(err["details"])


def test_an_add_on_switched_off_in_settings_is_rejected(client, settings):
    settings.PLANNER = {**settings.PLANNER, "ADDONS_ENABLED": "night"}
    assert post(client, trip_body(addons={"hos": {"enabled": True}})).status_code == 422
    assert [a["id"] for a in client.get("/api/addons").json()["addons"]] == ["night"]


@pytest.fixture
def parking_data(tmp_path, settings):
    r = build_route(ROUTE_STRAIGHT, [7200 / (len(ROUTE_STRAIGHT) - 1)] * (len(ROUTE_STRAIGHT) - 1))
    rest_mile = r.distance_mi / 4
    lat1, lon1 = point_at(r.points, r.cum_mi, rest_mile - 4)
    lat2, lon2 = point_at(r.points, r.cum_mi, rest_mile + 2)
    places = [
        [
            "node",
            1,
            lat1,
            lon1 + 0.3 / (69 * math.cos(math.radians(lat1))),
            "truck_stop",
            "Big Rig Plaza",
            "",
            "free",
            60,
            "24/7",
            True,
            True,
            True,
        ],
        ["node", 2, lat2, lon2, "truck_stop", "Too Far", "", "paid", None, "", False, False, True],
        ["way", 3, 30.0, -90.0, "rest_area", "Elsewhere", "", "unknown", None, "", False, False, False],
    ]
    path = tmp_path / "parking.json.gz"
    with gzip.open(path, "wt") as f:
        json.dump({"built": "2026-12-01T00:00:00Z", "license": "ODbL", "places": places}, f)
    settings.PLANNER = {**settings.PLANNER, "PARKING_DATA_PATH": str(path)}
    return path


@respx.mock
def test_parking_lists_only_legal_places_before_each_stop(client, parking_data):
    mock_upstreams()
    assert "parking" in [a["id"] for a in client.get("/api/addons").json()["addons"]]
    data = post(client, trip_body(addons={"hos": {**NEAR_LIMIT, "placement": "latest"}, "parking": {"enabled": True}}))
    data = data.json()
    straight = next(r for r in data["routes"] if r["distance_mi"] < 140)
    places = straight["hos"]["stops"][0]["parking"]
    assert [(p["name"], p["fee"]) for p in places] == [("Big Rig Plaza", "free")]
    assert places[0]["mi_before_stop"] == pytest.approx(4, abs=0.3)
    assert places[0]["off_route_mi"] == pytest.approx(0.3, abs=0.1)
    assert "OpenStreetMap" in data["addons"]["attribution"]


def test_parking_needs_hos(client, parking_data):
    res = post(client, trip_body(addons={"parking": {"enabled": True}}))
    assert res.status_code == 422 and "hos" in json.dumps(res.json()["error"]["details"])


def test_an_unreadable_dataset_means_no_parking_add_on(client, settings, tmp_path):
    bad = tmp_path / "bad.json.gz"
    bad.write_bytes(b"not gzip")
    settings.PLANNER = {**settings.PLANNER, "PARKING_DATA_PATH": str(bad)}
    assert "parking" not in [a["id"] for a in client.get("/api/addons").json()["addons"]]


@respx.mock
def test_departure_window_hour_zero_agrees_with_the_plan(client):
    mock_upstreams(open_meteo_responder(lambda lat, lon: 50.0 if lon > -99.6 else 10.0))
    data = post(client, trip_body(addons={"departure_window": {"enabled": True}})).json()
    window = data["addons"]["departure_window"]
    assert [e["offset_h"] for e in window] == list(range(24))
    first, best = window[0], next(r for r in data["routes"] if r["summary"]["recommended"])
    assert first["route_id"] == data["recommended_route_id"]
    assert first["high_or_unknown_mi"] == pytest.approx(
        best["summary"]["miles_by_level"]["high"] + best["summary"]["unknown_mi"], abs=0.11
    )
    assert first["departure"] == data["departure"]
    for e in window:
        assert [b["route_id"] for b in e["by_route"]] == [r["id"] for r in data["routes"]]
        top = next(b for b in e["by_route"] if b["route_id"] == e["route_id"])
        assert {k: e[k] for k in top} == top
    plan_by_id = {r["id"]: r for r in data["routes"]}
    for b in first["by_route"]:
        summary = plan_by_id[b["route_id"]]["summary"]
        high_or_unknown = summary["miles_by_level"]["high"] + summary["unknown_mi"]
        assert b["high_or_unknown_mi"] == pytest.approx(high_or_unknown, abs=0.11)


@respx.mock
def test_night_marks_each_stretch_and_totals_its_miles(client):
    mock_upstreams()
    data = post(client, trip_body(addons={"night": {"enabled": True}})).json()
    for r in data["routes"]:
        assert all(isinstance(c["dark"], bool) for c in r["checkpoints"])
        dark = sum(c["owned_mi"] for c in r["checkpoints"] if c["dark"])
        assert r["night"]["dark_mi"] == pytest.approx(dark, abs=0.2)


@respx.mock
def test_departure_window_hour_zero_matches_a_latest_stop_plan(client):
    mock_upstreams(open_meteo_responder(lambda lat, lon: 50.0 if lon > -99.6 else 10.0))
    body = trip_body(addons={"hos": {**NEAR_LIMIT, "placement": "latest"}, "departure_window": {"enabled": True}})
    data = post(client, body).json()
    first = data["addons"]["departure_window"][0]
    best = next(r for r in data["routes"] if r["summary"]["recommended"])
    assert first["route_id"] == best["id"]
    assert first["elapsed_s"] == best["hos"]["elapsed_s"]


@respx.mock
def test_a_stop_search_out_of_time_keeps_latest_stops_and_says_so(client, settings):
    settings.PLANNER = {**settings.PLANNER, "ADDON_BUDGET_MS": 0}
    mock_upstreams(open_meteo_responder(lambda lat, lon: 50.0))
    data = post(client, trip_body(addons={"hos": NEAR_LIMIT})).json()
    assert "HOS_PLACEMENT_SKIPPED" in data["warnings"]
    assert all(s["early_min"] == 0 for r in data["routes"] for s in r["hos"]["stops"])


@respx.mock
def test_running_out_of_weekly_hours_adds_a_restart_and_warns(client):
    mock_upstreams()
    tired = {"enabled": True, "driven_today_h": 1, "window_used_h": 1, "since_break_h": 1, "cycle_used_h": 69.5}
    data = post(client, trip_body(addons={"hos": tired})).json()
    assert "HOS_CYCLE_RESTART" in data["warnings"]
    stops = data["routes"][0]["hos"]["stops"]
    assert [s["kind"] for s in stops] == ["restart"] and stops[0]["reason"] == "cycle"


@respx.mock
def test_photon_is_capped_for_the_whole_app(client, settings):
    settings.PLANNER = {**settings.PLANNER, "PHOTON_QUOTA": {60: 2}}
    reverse = mock_upstreams()
    codes = [client.get("/api/places/town", {"lat": 40 + i / 10, "lon": -99.0}).status_code for i in range(3)]
    assert codes == [200, 200, 502]
    assert reverse.call_count == 2


def test_a_tampered_dataset_with_a_bad_element_type_is_not_offered(client, tmp_path, settings):
    import gzip
    import json

    path = tmp_path / "tampered.json.gz"
    row = ["javascript:alert(1)//", 1, 35.0, -100.0, "truck_stop", "", "", "unknown", None, "", False, False, False]
    with gzip.open(path, "wt") as f:
        json.dump({"built": "x", "source": "x", "license": "x", "regions": [], "places": [row]}, f)
    settings.PLANNER = {**settings.PLANNER, "PARKING_DATA_PATH": str(path)}
    assert "parking" not in [a["id"] for a in client.get("/api/addons").json()["addons"]]
