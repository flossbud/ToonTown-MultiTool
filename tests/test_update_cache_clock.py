"""A cached check result is used only while its time is a real past time.

settings.json is a file any program of the user can write. A last-check
time in the future (or not a number) never ran out under the old rule
(``now - last_at > TTL``), so one planted line kept the automatic checks
quiet for good. Now such a time is no cache, and the next check writes a
real one.
"""
from __future__ import annotations

import json
import time

import pytest

from utils import update_checker
from utils.settings_keys import UPDATE_LAST_CHECK_AT, UPDATE_LAST_CHECK_RESULT


class Store:
    def __init__(self):
        self.d = {}

    def get(self, key, default=None):
        return self.d.get(key, default)

    def set(self, key, value):
        self.d[key] = value


class Response:
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload

    def raise_for_status(self):
        pass


REAL = {"tag_name": "v2.4.0", "name": "v2.4.0", "body": "", "draft": False,
        "prerelease": False, "html_url": "https://github.com/r", "assets": []}


@pytest.fixture
def packaged(monkeypatch):
    monkeypatch.setattr("utils.version.APP_VERSION", "2.3.0")
    monkeypatch.setattr("utils.build_info.build_number", lambda: 400)
    monkeypatch.setattr("utils.build_info.is_source_run", lambda: False)


def _no_update_at(store, when):
    update_checker._write_cache(store, None, None, "2.3.0", 400, None)
    store.set(UPDATE_LAST_CHECK_AT, when)


@pytest.mark.parametrize("when", [
    lambda now: now + 10 * 365 * 24 * 3600,     # years ahead: never ran out before
    lambda now: now + 3600,
    lambda now: float("inf"),
    lambda now: float("nan"),
    lambda now: "nan",
])
def test_a_planted_no_update_in_the_future_does_not_keep_the_check_quiet(packaged, monkeypatch, when):
    store = Store()
    _no_update_at(store, when(time.time()))
    asked = []
    monkeypatch.setattr("requests.get", lambda url, *a, **k: asked.append(url) or Response([REAL]))
    result = update_checker._perform_check(store, manual=False)
    assert asked, "the cache was used"
    assert result["kind"] == "update"
    assert abs(float(store.get(UPDATE_LAST_CHECK_AT)) - time.time()) < 60   # a real time again


def test_a_real_recent_no_update_is_still_used(packaged, monkeypatch):
    store = Store()
    _no_update_at(store, time.time() - 60)
    monkeypatch.setattr("requests.get", lambda *a, **k: pytest.fail("network"))
    assert update_checker._perform_check(store, manual=False) == {"kind": "none"}


def test_a_clock_a_little_behind_is_not_a_planted_time(packaged, monkeypatch):
    # Written a moment ago on a clock since set back a few seconds.
    store = Store()
    _no_update_at(store, time.time() + 30)
    monkeypatch.setattr("requests.get", lambda *a, **k: pytest.fail("network"))
    assert update_checker._perform_check(store, manual=False) == {"kind": "none"}


def test_an_old_no_update_runs_out_as_before(packaged, monkeypatch):
    store = Store()
    _no_update_at(store, time.time() - update_checker.CACHE_TTL_SECONDS - 5)
    asked = []
    monkeypatch.setattr("requests.get", lambda url, *a, **k: asked.append(url) or Response([REAL]))
    update_checker._perform_check(store, manual=False)
    assert asked
    assert json.loads(store.get(UPDATE_LAST_CHECK_RESULT))["release"]["tag_name"] == "v2.4.0"
