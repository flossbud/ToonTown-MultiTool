"""The start waits at most START_FETCH_TIMEOUT in all for a waiting
update's release.

requests' timeout bounds the connect and each read separately, so a slow
server (or one that sends a byte every 2 s) held the start for 6 s and
more. The read now runs on its own thread, and the start goes on when the
deadline passes: the waiting update is then not installed, and the
normal check offers it again.
"""
from __future__ import annotations

import threading
import time

from utils import update_checker, update_flow


class Response:
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload

    def raise_for_status(self):
        pass


def test_a_slow_server_holds_the_read_no_longer_than_its_deadline(monkeypatch, capsys):
    release = threading.Event()

    def slow(url, *a, **k):
        # Each read within requests' own timeout, the whole well past it.
        release.wait(10)
        return Response({"tag_name": "v2.4.0", "assets": []})

    monkeypatch.setattr("requests.get", slow)
    t = time.monotonic()
    try:
        assert update_checker.fetch_release("v2.4.0", timeout=0.3) is None
        took = time.monotonic() - t
    finally:
        release.set()
    assert took < 1.5
    assert "[update] the release v2.4.0 was not read within 0.3 s" in capsys.readouterr().out


def test_a_quick_answer_is_used(monkeypatch):
    monkeypatch.setattr("requests.get", lambda *a, **k: Response({"tag_name": "v2.4.0"}))
    assert update_checker.fetch_release("v2.4.0", timeout=0.3)["tag_name"] == "v2.4.0"


def test_the_start_goes_on_when_the_read_is_slow(monkeypatch, capsys):
    class Store:
        def __init__(self):
            self.d = {update_flow.UPDATE_PENDING_INSTALL: '{"tag": "v2.4.0"}'}

        def get(self, key, default=None):
            return self.d.get(key, default)

        def set(self, key, value):
            self.d[key] = value

    release = threading.Event()

    def slow(url, *a, **k):
        release.wait(10)
        return Response({"tag_name": "v2.4.0", "assets": []})

    monkeypatch.setattr("requests.get", slow)
    monkeypatch.setattr(update_checker, "START_FETCH_TIMEOUT", 0.3)
    started = []
    t = time.monotonic()
    try:
        assert update_flow.install_pending_at_startup(
            Store(), local_tag="v2.3.0", running_elevated=lambda: False,
            start_update_window=lambda *a, **k: started.append(a) or True) is False
        took = time.monotonic() - t
    finally:
        release.set()
    assert took < 1.5 and not started
    out = capsys.readouterr().out
    assert "waiting update v2.4.0 not installed: its release could not be read" in out
