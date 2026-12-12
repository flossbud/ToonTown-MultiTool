"""What an update downloads comes from the release fetched from GitHub, never
from settings.json (security audit, area 2, finding 2; S4's first rule).

settings.json is a file any program of the user can write. The checker's
cache keeps a version only, an update is never offered from it, and only a
release file of this project on github.com is ever downloaded.
"""
from __future__ import annotations

import hashlib
import json
import time
from unittest.mock import MagicMock

import pytest
import requests

from utils import update_checker, update_download as dl
from utils.settings_keys import UPDATE_LAST_CHECK_AT, UPDATE_LAST_CHECK_RESULT

PREFIX = "https://github.com/flossbud/ToonTown-MultiTool/releases/download/"
GOOD = PREFIX + "v2.4.0/ToonTownMultiTool-Setup-v2.4.0.exe"
PLANTED = "http://127.0.0.1:8000/evil.exe"
SHA = "sha256:" + "0" * 64


class Store:
    def __init__(self, **kv):
        self.d = dict(kv)

    def get(self, key, default=None):
        return self.d.get(key, default)

    def set(self, key, value):
        self.d[key] = value


class Response:
    def __init__(self, payload):
        self._payload = payload
        self.status_code = 200

    def json(self):
        return self._payload

    def raise_for_status(self):
        pass


@pytest.fixture
def packaged(monkeypatch):
    monkeypatch.setattr("utils.version.APP_VERSION", "2.3.0")
    monkeypatch.setattr("utils.build_info.build_number", lambda: 400)
    monkeypatch.setattr("utils.build_info.is_source_run", lambda: False)
    monkeypatch.setattr("utils.build_flavor.is_beta", lambda: False)


def _planted_cache(store, assets):
    """What another program of the user writes (the auditor's proof B)."""
    store.set(UPDATE_LAST_CHECK_AT, time.time())
    store.set(UPDATE_LAST_CHECK_RESULT, json.dumps({
        "stamped_app_version": "2.3.0", "stamped_build": 400, "stamped_head": None,
        "resolved_sha": None,
        "release": {"tag_name": "v99.0.0", "body": "## Planted notes", "build_number": 0,
                    "html_url": "http://127.0.0.1/", "assets": assets}}))


def test_the_cache_keeps_the_version_only():
    store = Store()
    update_checker._write_cache(store, {
        "tag_name": "v2.4.0", "build_number": 470, "body": "notes",
        "html_url": "https://github.com/x", "assets": [{"browser_download_url": GOOD}]},
        None, "2.3.0", 400, None)
    release = json.loads(store.get(UPDATE_LAST_CHECK_RESULT))["release"]
    assert release == {"tag_name": "v2.4.0", "build_number": 470}


def test_a_planted_cache_offers_nothing_when_github_cannot_be_reached(packaged, monkeypatch):
    store = Store()
    _planted_cache(store, [{"name": "Setup.exe", "browser_download_url": PLANTED, "size": 1}])
    asked = []

    def offline(url, *a, **k):
        asked.append(url)
        raise requests.ConnectionError("offline")

    monkeypatch.setattr("requests.get", offline)
    result = update_checker._perform_check(store, manual=False)
    assert result["kind"] == "failed"
    assert asked and all(u.startswith(update_checker.GITHUB_API) for u in asked)


def test_a_planted_cache_is_replaced_by_the_real_release(packaged, monkeypatch):
    store = Store()
    _planted_cache(store, [{"name": "Setup.exe", "browser_download_url": PLANTED, "size": 1}])
    real = {"tag_name": "v2.4.0", "name": "v2.4.0", "body": "Real notes", "draft": False,
            "prerelease": False, "html_url": "https://github.com/r",
            "assets": [{"name": "ToonTownMultiTool-Setup-v2.4.0.exe",
                        "browser_download_url": GOOD, "size": 10, "digest": SHA}]}
    monkeypatch.setattr("requests.get", lambda *a, **k: Response([real]))
    result = update_checker._perform_check(store, manual=False)
    assert result["kind"] == "update"
    assert result["info"]["tag_name"] == "v2.4.0"
    assert result["info"]["body"] == "Real notes"
    assert [a["browser_download_url"] for a in result["info"]["assets"]] == [GOOD]


def test_a_cached_no_update_still_needs_no_network(packaged, monkeypatch):
    store = Store()
    update_checker._write_cache(store, None, None, "2.3.0", 400, None)
    monkeypatch.setattr("requests.get", lambda *a, **k: pytest.fail("network"))
    assert update_checker._perform_check(store, manual=False) == {"kind": "none"}


def test_an_offered_release_keeps_only_this_project_s_files(packaged, monkeypatch):
    real = {"tag_name": "v2.4.0", "name": "v2.4.0", "body": "", "draft": False,
            "prerelease": False, "html_url": "https://github.com/r",
            "assets": [{"name": "a.exe", "browser_download_url": GOOD, "size": 1, "digest": SHA},
                       {"name": "b.exe", "browser_download_url": PLANTED, "size": 1, "digest": SHA},
                       {"name": "c.exe", "browser_download_url":
                        "https://github.com/someone/else/releases/download/v1/c.exe", "size": 1,
                        "digest": SHA},
                       {"name": "d.exe", "digest": SHA}]}
    monkeypatch.setattr("requests.get", lambda *a, **k: Response([real]))
    info = update_checker._perform_check(Store(), manual=True)["info"]
    assert [a["name"] for a in info["assets"]] == ["a.exe"]


@pytest.mark.parametrize("url, ok", [
    (GOOD, True),
    (PREFIX.replace("https", "http") + "v1/a.exe", False),
    (PLANTED, False),
    ("https://github.com/flossbud/ToonTown-MultiTool/releases/download", False),
    ("https://github.com/flossbud/ToonTown-MultiTool-evil/releases/download/v1/a.exe", False),
    ("https://github.com.evil.example/flossbud/ToonTown-MultiTool/releases/download/v1/a", False),
    (PREFIX + "../../../other/x.exe", False),
    (PREFIX + "v1/a b.exe", False),
    # encoded dots or slashes reach the server decoded (the audit's proof C1)
    (PREFIX + "v1/%2e%2e/%2e%2e/%2e%2e/other/x.exe", False),
    (PREFIX + "v1%2f..%2fx.exe", False),
    (None, False),
    ("", False),
])
def test_only_a_release_file_of_this_project_is_downloaded(url, ok):
    assert dl.is_release_asset_url(url) is ok


def test_fetch_refuses_any_other_address_without_touching_the_network(tmp_path):
    payload = b"MZ planted" * 10
    asset = {"name": "Setup.exe", "browser_download_url": PLANTED, "size": len(payload),
             "digest": "sha256:" + hashlib.sha256(payload).hexdigest()}
    out = tmp_path / "dl"
    out.mkdir()
    session = MagicMock()
    session.get.side_effect = AssertionError("downloaded")
    assert dl.fetch(asset, out_dir=str(out), session=session) == (None, dl.REASON_VERIFY)
    assert list(out.iterdir()) == []


def test_the_classic_updater_refuses_any_other_address(monkeypatch, tmp_path):
    from utils.update_runner import UpdateRunner
    monkeypatch.setattr("requests.get", lambda *a, **k: pytest.fail("downloaded"))
    asset = {"name": "x.deb", "browser_download_url": PLANTED, "size": 1}
    assert UpdateRunner(None)._download_asset(asset, out_dir=str(tmp_path)) is None


# ── the release of a waiting update, read again at start ────────────────────

@pytest.mark.parametrize("tag", ["v1.2.3", "v0.8.0-alpha.2"])
def test_fetch_release_asks_the_fixed_host_for_that_tag_only(monkeypatch, tag):
    asked = []

    def get(url, *a, **k):
        asked.append((url, k.get("timeout")))
        return Response({"tag_name": tag, "assets": []})

    monkeypatch.setattr("requests.get", get)
    assert update_checker.fetch_release(tag)["tag_name"] == tag
    assert asked == [(f"{update_checker.GITHUB_API}/tags/{tag}",
                      update_checker.START_FETCH_TIMEOUT)]
    assert update_checker.START_FETCH_TIMEOUT <= 3.0


@pytest.mark.parametrize("tag", ["../../evil", "v1.2.3/../x", "v1.2.3?x=1", "1.2", "", None,
                                 "v1.2.3#", "v1.2.3 ", "v1.2.3\n"])
def test_fetch_release_refuses_a_tag_that_is_not_a_version(monkeypatch, tag):
    monkeypatch.setattr("requests.get", lambda *a, **k: pytest.fail("asked"))
    assert update_checker.fetch_release(tag) is None


def test_fetch_release_refuses_another_release_s_answer(monkeypatch):
    monkeypatch.setattr("requests.get", lambda *a, **k: Response({"tag_name": "v9.9.9"}))
    assert update_checker.fetch_release("v1.2.3") is None


def test_fetch_release_offline_is_none(monkeypatch):
    def offline(*a, **k):
        raise requests.ConnectionError("offline")
    monkeypatch.setattr("requests.get", offline)
    assert update_checker.fetch_release("v1.2.3") is None
