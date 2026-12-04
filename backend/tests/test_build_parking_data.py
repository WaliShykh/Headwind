import importlib.util
from pathlib import Path

import httpx
import pytest
import respx

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "build_parking_data.py"
URL = "https://overpass.example/api/interpreter"


@pytest.fixture
def build(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("build_parking_data", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "CACHE", tmp_path / "cache")
    return mod


@respx.mock
@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, html="<html>runtime error: open64: 0 Success</html>"),
        httpx.Response(200, json={"remark": "runtime error: Query timed out", "elements": []}),
        httpx.Response(429),
        httpx.Response(504),
    ],
)
def test_overloaded_answers_are_retried_not_saved(build, response):
    respx.post(URL).mock(return_value=response)
    with pytest.raises(build.Retry):
        build.fetch_overpass(URL)("query")


@respx.mock
def test_backs_off_then_caches_the_state_and_resumes_from_it(build):
    good = {"elements": [{"type": "node", "id": 1, "lat": 35, "lon": -100, "tags": {"amenity": "truck_stop"}}]}
    route = respx.post(URL).mock(side_effect=[httpx.Response(503), httpx.Response(200, json=good)])
    waits = []
    assert build.fetch_state("TX", build.fetch_overpass(URL), tries=3, sleep=waits.append) == good["elements"]
    assert len(waits) == 1 and route.call_count == 2
    assert build.fetch_state("TX", build.fetch_overpass(URL), tries=3, sleep=waits.append) == good["elements"]
    assert route.call_count == 2


@respx.mock
def test_gives_up_after_the_tries_without_caching(build):
    respx.post(URL).mock(return_value=httpx.Response(504))
    with pytest.raises(SystemExit):
        build.fetch_state("OK", build.fetch_overpass(URL), tries=2, sleep=lambda s: None)
    assert not (build.CACHE / "US-OK.json").exists()


def test_assemble_keeps_one_row_per_osm_element(build):
    el = {"type": "node", "id": 7, "lat": 35, "lon": -100, "tags": {"highway": "rest_area"}}
    junk = {"type": "node", "id": 8, "lat": 35, "lon": -100, "tags": {"amenity": "bench"}}
    assert [row[1] for row in build.assemble([el, el, junk])] == [7]
