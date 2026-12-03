"""A throttled Overpass answers 200 with an html page: fetch_raw must retry, not crash."""
import json
import time
from unittest import mock

import pytest

from isoworld import osm

HTML = b"<html>bandwidth limit exceeded</html>"
GOOD = json.dumps({"elements": [{"type": "way", "id": 1,
                                 "geometry": [{"lat": 50.45, "lon": 30.51}]}],
                   "isoworld_bbox": [50.4, 30.4, 50.5, 30.6]}).encode()
BBOX = (50.40, 30.40, 50.50, 30.60)


@pytest.fixture
def fast_sleep(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)


class FakeResp:
    def __init__(self, body): self.body = body
    def read(self): return self.body
    def __enter__(self): return self
    def __exit__(self, *a): return False


def _responder(bodies):
    calls = []
    def fake_urlopen(req, timeout=240):
        calls.append(req.full_url)
        return FakeResp(bodies[min(len(calls), len(bodies)) - 1])
    return fake_urlopen, calls


def test_retries_when_overpass_answers_html(fast_sleep, monkeypatch, tmp_path):
    urlopen, calls = _responder([HTML, GOOD])
    with mock.patch.object(osm.urllib.request, "urlopen", urlopen):
        out = osm.fetch_raw(BBOX, str(tmp_path / "cache.json"))
    assert len(calls) == 2 and out["elements"][0]["id"] == 1


def test_raises_after_the_full_ladder(fast_sleep, monkeypatch, tmp_path):
    urlopen, calls = _responder([HTML, HTML])
    with mock.patch.object(osm.urllib.request, "urlopen", urlopen), \
         pytest.raises(RuntimeError, match="Overpass failed after"):
        osm.fetch_raw(BBOX, str(tmp_path / "cache.json"))


def test_happy_path_single_call(fast_sleep, monkeypatch, tmp_path):
    urlopen, calls = _responder([GOOD])
    with mock.patch.object(osm.urllib.request, "urlopen", urlopen):
        out = osm.fetch_raw(BBOX, str(tmp_path / "cache.json"))
    assert len(calls) == 1 and out["elements"][0]["id"] == 1


def test_cache_serves_without_network(fast_sleep, monkeypatch, tmp_path):
    urlopen, calls = _responder([GOOD])
    cache = tmp_path / "cache.json"
    with mock.patch.object(osm.urllib.request, "urlopen", urlopen):
        osm.fetch_raw(BBOX, str(cache))
    assert len(calls) == 1
    with mock.patch.object(osm.urllib.request, "urlopen", urlopen):
        out = osm.fetch_raw(BBOX, str(cache))
    assert out["elements"][0]["id"] == 1
