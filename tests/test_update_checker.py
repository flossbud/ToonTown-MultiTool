import json
import time
from unittest.mock import MagicMock

import pytest

from utils import update_checker
from utils.update_checker import (
    UpdateChecker,
    select_release,
    parse_build_from_body,
    CACHE_TTL_SECONDS,
)


def _release(tag, body="", prerelease=False, draft=False, assets=None):
    return {
        "tag_name": tag,
        "name": tag,
        "body": body,
        "prerelease": prerelease,
        "draft": draft,
        "assets": assets or [],
        "html_url": f"https://github.com/flossbud/ToonTownMultiTool-v2/releases/tag/{tag}",
    }


def test_parse_build_from_body_extracts_int():
    assert parse_build_from_body("Build: 458\n\nNotes here.") == 458


def test_parse_build_from_body_returns_none_when_missing():
    assert parse_build_from_body("Just some release notes.") is None


def test_select_release_picks_alpha_with_prerelease_false():
    """Post-rebrand: alpha-tagged release with prerelease=false (the new
    'latest' shape per the release-flow-restructure spec) must be
    selectable by select_release. Prior behavior skipped it via the
    tag_is_beta != bool(prerelease) cross-check."""
    releases = [
        _release("v0.6.0-alpha.3", body="Build: 1234", prerelease=False),
        _release("v0.6.0-alpha.2", body="Build: 1200", prerelease=True),
    ]
    chosen = select_release(releases)
    assert chosen is not None
    assert chosen["tag_name"] == "v0.6.0-alpha.3"


def test_select_release_picks_newest_by_tuple_compare():
    """Without channel filtering: highest (major, minor, patch) wins, then
    suffix ordering (stable beats pre-release), then build number."""
    releases = [
        _release("v0.5.0-alpha.2", body="Build: 100", prerelease=True),
        _release("v0.6.0-alpha.3", body="Build: 200", prerelease=False),
        _release("v0.6.0-alpha.4", body="Build: 300", prerelease=True),
    ]
    chosen = select_release(releases)
    assert chosen["tag_name"] == "v0.6.0-alpha.4"


def test_select_release_picks_highest_by_tuple_regardless_of_prerelease():
    """Replacement for the prior 'in_channel_beta' test: post-rebrand,
    channel filtering is dropped. A stable v2.3.0 wins over v2.3.0-b
    by suffix ordering, regardless of any beta-vs-stable concept."""
    releases = [
        _release("v2.3.0-a", body="Build: 458", prerelease=True),
        _release("v2.3.0-b", body="Build: 470", prerelease=True),
        _release("v2.3.0", body="Build: 500", prerelease=False),
    ]
    chosen = select_release(releases)
    assert chosen["tag_name"] == "v2.3.0"


def test_select_release_alpha_tag_visible_to_any_install():
    """Replacement for the prior 'in_channel_stable' test: every install
    sees the same feed. A v2.4.0-a release is higher by tuple compare
    than v2.3.0, so it wins."""
    releases = [
        _release("v2.2.0", body="Build: 400", prerelease=False),
        _release("v2.3.0", body="Build: 500", prerelease=False),
        _release("v2.4.0-a", body="Build: 600", prerelease=True),
    ]
    chosen = select_release(releases)
    assert chosen["tag_name"] == "v2.4.0-a"


def test_select_release_drops_drafts():
    releases = [
        _release("v2.3.0", body="Build: 500", prerelease=False, draft=True),
    ]
    assert select_release(releases) is None


def test_select_release_skips_malformed_tags():
    releases = [
        _release("not-a-tag", body="Build: 999", prerelease=False),
        _release("v2.3.0", body="Build: 500", prerelease=False),
    ]
    chosen = select_release(releases)
    assert chosen["tag_name"] == "v2.3.0"


def test_select_release_returns_none_for_empty():
    assert select_release([]) is None


# Integration via UpdateChecker
class FakeResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload
    def json(self):
        return self._payload
    def raise_for_status(self):
        if self.status_code >= 400:
            from requests import HTTPError
            raise HTTPError(f"{self.status_code}")


def test_check_emits_update_available(monkeypatch):
    sm = MagicMock()
    sm.get.return_value = None  # no cache, no skip
    payload = [
        _release("v2.4.0-a", body="Build: 470", prerelease=True),
    ]
    monkeypatch.setattr("requests.get", lambda *a, **k: FakeResponse(200, payload))
    monkeypatch.setattr("utils.build_flavor.is_beta", lambda: True)
    monkeypatch.setattr("utils.version.APP_VERSION", "2.3.0-a")
    monkeypatch.setattr("utils.build_info.build_number", lambda: 458)

    checker = UpdateChecker(sm)
    fired = []
    checker.update_available.connect(lambda info: fired.append(info))
    checker.check_sync(manual=True)
    assert len(fired) == 1
    assert fired[0]["tag_name"] == "v2.4.0-a"


def test_check_emits_no_update_when_local_is_latest(monkeypatch):
    sm = MagicMock()
    sm.get.return_value = None
    payload = [_release("v2.3.0-a", body="Build: 458", prerelease=True)]
    monkeypatch.setattr("requests.get", lambda *a, **k: FakeResponse(200, payload))
    monkeypatch.setattr("utils.build_flavor.is_beta", lambda: True)
    monkeypatch.setattr("utils.version.APP_VERSION", "2.3.0-a")
    monkeypatch.setattr("utils.build_info.build_number", lambda: 458)

    checker = UpdateChecker(sm)
    no_update_fired = []
    checker.no_update.connect(lambda: no_update_fired.append(True))
    checker.check_sync(manual=True)
    assert no_update_fired == [True]


def test_check_emits_failed_on_network_error(monkeypatch):
    sm = MagicMock()
    sm.get.return_value = None
    import requests
    def boom(*a, **k):
        raise requests.ConnectionError("dns failure")
    monkeypatch.setattr("requests.get", boom)
    monkeypatch.setattr("utils.build_flavor.is_beta", lambda: False)

    checker = UpdateChecker(sm)
    failures = []
    checker.check_failed.connect(lambda msg: failures.append(msg))
    checker.check_sync(manual=True)
    assert len(failures) == 1
    assert "dns failure" in failures[0] or "ConnectionError" in failures[0]


def test_check_respects_skipped_version_on_auto(monkeypatch):
    sm = MagicMock()
    sm.get.side_effect = lambda key, default=None: {
        "update_skipped_version": "v2.4.0-a",
        "update_last_check_at": None,
        "update_last_check_result": None,
    }.get(key, default)
    payload = [_release("v2.4.0-a", body="Build: 470", prerelease=True)]
    monkeypatch.setattr("requests.get", lambda *a, **k: FakeResponse(200, payload))
    monkeypatch.setattr("utils.build_flavor.is_beta", lambda: True)
    monkeypatch.setattr("utils.version.APP_VERSION", "2.3.0-a")
    monkeypatch.setattr("utils.build_info.build_number", lambda: 458)

    checker = UpdateChecker(sm)
    fired_update = []
    fired_no = []
    checker.update_available.connect(lambda i: fired_update.append(i))
    checker.no_update.connect(lambda: fired_no.append(True))
    checker.check_sync(manual=False)
    assert fired_update == []
    assert fired_no == [True]


def test_manual_bypasses_skip_list(monkeypatch):
    sm = MagicMock()
    sm.get.side_effect = lambda key, default=None: {
        "update_skipped_version": "v2.4.0-a",
        "update_last_check_at": None,
        "update_last_check_result": None,
    }.get(key, default)
    payload = [_release("v2.4.0-a", body="Build: 470", prerelease=True)]
    monkeypatch.setattr("requests.get", lambda *a, **k: FakeResponse(200, payload))
    monkeypatch.setattr("utils.build_flavor.is_beta", lambda: True)
    monkeypatch.setattr("utils.version.APP_VERSION", "2.3.0-a")
    monkeypatch.setattr("utils.build_info.build_number", lambda: 458)

    checker = UpdateChecker(sm)
    fired_update = []
    checker.update_available.connect(lambda i: fired_update.append(i))
    checker.check_sync(manual=True)
    assert len(fired_update) == 1


def test_a_cached_update_is_fetched_again_before_it_is_offered(monkeypatch):
    """The cache may say a version; what is offered (and later run) comes
    from the release fetched again (security audit, area 2, finding 2)."""
    cached_release = {
        "tag_name": "v2.4.0-a",
        "body": "Build: 470\nNotes",
        "html_url": "https://example.com",
        "build_number": 470,
    }
    store = {"update_skipped_version": None}
    sm = MagicMock()
    sm.get.side_effect = lambda key, default=None: store.get(key, default)
    sm.set.side_effect = lambda key, value: store.__setitem__(key, value)

    network_called = []
    payload = [_release("v2.4.0-a", body="Build: 470\nFresh notes", prerelease=True)]
    def fake_get(*a, **k):
        network_called.append(True)
        return FakeResponse(200, payload)
    monkeypatch.setattr("requests.get", fake_get)
    monkeypatch.setattr("utils.build_flavor.is_beta", lambda: True)
    monkeypatch.setattr("utils.version.APP_VERSION", "2.3.0-a")
    monkeypatch.setattr("utils.build_info.build_number", lambda: 458)
    # Packaged build: head stamp is None and the source-run resolver never runs.
    monkeypatch.setattr("utils.build_info.is_source_run", lambda: False)

    # Seed the cache through the real writer (stamps live at the payload top level).
    update_checker._write_cache(sm, cached_release, None, "2.3.0-a", 458, None)

    checker = UpdateChecker(sm)
    fired = []
    checker.update_available.connect(lambda info: fired.append(info))
    checker.check_sync(manual=False)

    assert network_called == [True]
    assert len(fired) == 1
    assert fired[0]["tag_name"] == "v2.4.0-a"
    assert "Fresh notes" in fired[0]["body"]


def test_cache_invalidated_when_local_version_changed(monkeypatch):
    cached_release = {
        "tag_name": "v2.4.0-a",
        "body": "Build: 470",
        "html_url": "https://example.com",
        "build_number": 470,
    }
    store = {"update_skipped_version": None}
    sm = MagicMock()
    sm.get.side_effect = lambda key, default=None: store.get(key, default)
    sm.set.side_effect = lambda key, value: store.__setitem__(key, value)
    payload = [_release("v2.4.0-a", body="Build: 470", prerelease=True)]
    network_called = []
    def fake_get(*a, **k):
        network_called.append(True)
        return FakeResponse(200, payload)
    monkeypatch.setattr("requests.get", fake_get)
    monkeypatch.setattr("utils.build_flavor.is_beta", lambda: True)
    monkeypatch.setattr("utils.version.APP_VERSION", "2.3.0-a")
    monkeypatch.setattr("utils.build_info.build_number", lambda: 458)
    # Packaged build: the source-run resolver never runs, so the network
    # counter below sees exactly the one releases refetch.
    monkeypatch.setattr("utils.build_info.is_source_run", lambda: False)

    # Seed a cache stamped against a DIFFERENT local version/build.
    update_checker._write_cache(sm, cached_release, None, "2.2.0-a", 400, None)

    checker = UpdateChecker(sm)
    fired = []
    checker.update_available.connect(lambda info: fired.append(info))
    checker.check_sync(manual=False)

    # Cache was stamped against a different APP_VERSION → invalidated → network called.
    assert network_called == [True]
    assert len(fired) == 1


def _wait_for(predicate):
    from PySide6.QtTest import QTest
    deadline = time.monotonic() + 5
    while not predicate() and time.monotonic() < deadline:
        QTest.qWait(10)
    assert predicate()


def test_quit_during_check_never_waits_or_dispatches_late(qapp, monkeypatch):
    import threading
    from PySide6.QtCore import QThread
    started, answer, returned = threading.Event(), threading.Event(), threading.Event()
    results = []

    def check(sm, *, manual):
        started.set()
        answer.wait(8)
        sm.set(update_checker.UPDATE_LAST_CHECK_AT, 17)
        returned.set()
        return {"kind": "none"}

    monkeypatch.setattr(update_checker, "_perform_check", check)
    store = MagicMock()
    store.get.return_value = None
    checker = UpdateChecker(store)
    checker.no_update.connect(lambda: results.append("none"))
    assert checker.check_async(manual=False)
    try:
        assert started.wait(3)
        assert not checker.check_async(manual=True)
        start = time.monotonic()
        checker.shutdown()
        elapsed = time.monotonic() - start
    finally:
        answer.set()
        assert returned.wait(3)
        _wait_for(lambda: not any(t.isRunning() for t in checker.findChildren(QThread)))
    assert elapsed < 1
    assert not checker.check_async(manual=True)
    assert not results
    store.set.assert_not_called()


def test_async_cache_and_callbacks_stay_on_gui_even_after_error(qapp, monkeypatch):
    import threading
    gui = threading.current_thread()
    workers, owners, results = [], [], []

    def check(sm, *, manual):
        workers.append(threading.current_thread())
        if not manual:
            raise ValueError("offline")
        return original(sm, manual=True)

    original = update_checker._perform_check
    monkeypatch.setattr(update_checker, "_perform_check", check)
    monkeypatch.setattr("requests.get", lambda *a, **k: FakeResponse(200, []))
    monkeypatch.setattr("utils.build_info.is_source_run", lambda: False)
    store = MagicMock()
    store.get.side_effect = lambda key: owners.append(threading.current_thread())
    store.set.side_effect = lambda *a: owners.append(threading.current_thread())
    checker = UpdateChecker(store)
    checker.check_failed.connect(lambda error: results.append(("failed", threading.current_thread())))
    checker.no_update.connect(lambda: results.append(("none", threading.current_thread())))
    assert checker.check_async(manual=False)
    _wait_for(lambda: len(results) == 1)
    assert checker.check_async(manual=True)
    _wait_for(lambda: len(results) == 2)
    assert results == [("failed", gui), ("none", gui)]
    assert {call.args[0] for call in store.set.call_args_list} == {
        update_checker.UPDATE_LAST_CHECK_AT, update_checker.UPDATE_LAST_CHECK_RESULT}
    assert all(t is gui for t in owners)
    assert all(t is not gui and t.daemon for t in workers)


def test_background_check_respects_skip_chosen_during_request(qapp, monkeypatch):
    store = {}
    checker = UpdateChecker(store)
    results = []
    checker.no_update.connect(lambda: results.append("none"))
    checker.update_available.connect(lambda info: results.append("offered"))
    monkeypatch.setattr(update_checker, "_perform_check",
                        lambda *a, **k: {"kind": "update", "info": {"tag_name": "v1.2.3"}})
    assert checker.check_async(manual=False)
    store[update_checker.UPDATE_SKIPPED_VERSION] = "v1.2.3"
    _wait_for(lambda: bool(results))
    assert results == ["none"]
