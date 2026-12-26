"""Companion HTTP requests must not multiply while a game waits for consent."""

from __future__ import annotations

import http.client
import threading

import pytest

from utils import ttr_api as api


@pytest.fixture
def wire(monkeypatch):
    """Two local games. Both addresses of a port reach the same game."""
    requests = []
    replies = {1547: b'{"toon":{"name":"Alpha"}}', 1548: b'{"toon":{"name":"Bravo"}}'}
    refused = set()

    class Connection:
        def __init__(self, host, port, timeout):
            self.host, self.port, self.timeout = host, port, timeout
            self.sock = None

        def connect(self):
            if self.host in refused:
                raise ConnectionRefusedError()
            self.sock = self

        def settimeout(self, timeout):
            self.timeout = timeout

        def request(self, method, path, headers):
            if not self.sock:
                self.connect()
            assert (method, path) == ("GET", "/all.json")
            assert headers["Host"] == f"localhost:{self.port}"
            requests.append((self.port, self.host))

        def getresponse(self):
            reply = replies[self.port]
            if callable(reply):
                reply = reply(self.timeout)
            if isinstance(reply, Exception):
                raise reply
            self.status = reply if isinstance(reply, int) else 200
            self.body = reply
            return self

        def read(self):
            return self.body

        def close(self):
            self.sock = None

    monkeypatch.setattr(api.http.client, "HTTPConnection", Connection)
    monkeypatch.setattr(api, "TTR_API_PORT_END", 1548)
    monkeypatch.setattr(api, "_approved_ports", set())
    api.invalidate_port_to_wid_cache()
    monkeypatch.setattr(api, "_build_port_to_window_id", lambda w, p: {1547: "a", 1548: "b"})
    api.clear_stale_names([])
    yield requests, replies, refused
    api.clear_stale_names([])


def names(windows=("a", "b")):
    return api.get_toon_names_by_slot(len(windows), list(windows))[0]


@pytest.mark.parametrize("delay", [9.6, 69.0])
def test_first_approval_can_take_longer_than_a_poll(wire, delay):
    requests, replies, _ = wire
    body = replies[1547]
    replies[1547] = lambda timeout: body if timeout is None or timeout >= delay else TimeoutError()
    assert names() == ["Alpha", "Bravo"]
    assert requests.count((1547, "[::1]")) == 1
    assert (1547, "127.0.0.1") not in requests


@pytest.mark.parametrize("reply", [TimeoutError(), ConnectionResetError(), 403, 503,
                                   b"bad json", http.client.IncompleteRead(b"")])
def test_a_sent_request_is_never_repeated_over_ipv4(wire, reply):
    requests, replies, _ = wire
    replies[1547] = reply
    assert api._fetch_toon(1547) is None
    assert requests == [(1547, "[::1]")]


def test_ipv4_only_game_still_works(wire):
    requests, _, refused = wire
    refused.add("[::1]")
    assert names() == ["Alpha", "Bravo"]
    assert sorted(requests) == [(1547, "127.0.0.1"), (1548, "127.0.0.1")]


def test_rescan_during_approval_shares_the_request_and_pairs_by_window(wire, monkeypatch):
    requests, replies, _ = wire
    entered, release = threading.Event(), threading.Event()
    body = replies[1547]

    def pending(timeout):
        entered.set()
        release.wait(3)
        return body

    replies[1547] = pending
    first = []
    worker = threading.Thread(target=lambda: first.append(names()))
    worker.start()
    try:
        assert entered.wait(2)
        # A second scan, in a different order, while the first still waits.
        wait = api.wait

        def after_subscribing(*args, **kwargs):
            if threading.current_thread() is not worker:
                release.set()
            return wait(*args, **kwargs)

        monkeypatch.setattr(api, "wait", after_subscribing)
        assert names(("b", "a")) == ["Bravo", "Alpha"]
    finally:
        release.set()
        worker.join(3)
    assert first == [["Alpha", "Bravo"]]
    assert [p for p, _ in requests].count(1547) == 1


@pytest.mark.parametrize("already_named", [False, True])
def test_stuck_game_cannot_hold_up_other_polls_or_lose_its_place(wire, monkeypatch, already_named):
    requests, replies, _ = wire
    if already_named:
        assert names() == ["Alpha", "Bravo"]
        requests.clear()
    body = replies[1547]
    release = threading.Event()

    def pending(timeout):
        release.wait(3)
        return body

    replies[1547] = pending
    monkeypatch.setattr(api, "_SCAN_WAIT", 0.15)
    try:
        assert names() == [None, "Bravo"]
        replies[1548] = b'{"toon":{"name":"Charlie"}}'
        assert names() == [None, "Charlie"]
        assert [p for p, _ in requests].count(1547) == 1
    finally:
        release.set()
    assert names() == ["Alpha", "Charlie"]


def test_approval_between_scans_resumes_polling_without_replaying_old_reply(wire, monkeypatch):
    requests, replies, _ = wire
    release = threading.Event()

    def pending(timeout):
        release.wait(3)
        return b'{"toon":{"name":"Before"}}'

    replies[1547] = pending
    monkeypatch.setattr(api, "_SCAN_WAIT", 0.15)
    try:
        assert names() == [None, "Bravo"]
        with api._approved_ports_lock:
            response = api._pending[1547]
    finally:
        release.set()
    response.result(timeout=2)
    replies[1547] = b'{"toon":{"name":"After"}}'
    assert names() == ["After", "Bravo"]
    assert [p for p, _ in requests].count(1547) == 2


def test_a_peer_disconnect_frees_the_port_for_a_later_poll(wire, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(api, "time", SimpleNamespace(monotonic=lambda: 0))
    requests, replies, _ = wire
    assert names() == ["Alpha", "Bravo"]
    replies[1547] = http.client.RemoteDisconnected()
    assert names() == [None, "Bravo"]
    replies[1547] = b'{"toon":{"name":"New"}}'
    assert names() == [None, "Bravo"]   # no immediate retry
    monkeypatch.setattr(api.time, "monotonic", lambda: 5)
    assert names() == ["New", "Bravo"]
    assert [host for p, host in requests if p == 1547] == ["[::1]"] * 3


def test_one_bad_game_reply_cannot_drop_a_healthy_games_answer(wire):
    _, replies, _ = wire
    replies[1547] = b'{"toon":{"name":"Alpha"},"laff":null}'
    assert names()[1] == "Bravo"


def test_single_game_waiting_for_approval_does_not_repeat_the_full_scan(wire, monkeypatch):
    _, replies, _ = wire
    release = threading.Event()

    def pending(timeout):
        release.wait(3)
        return b'{"toon":{"name":"Alpha"}}'

    replies[1547] = pending
    replies[1548] = 404
    monkeypatch.setattr(api, "_SCAN_WAIT", 0.15)
    try:
        assert names(("a",)) == [None]
        assert not api._should_full_scan(["a"])
        assert api._should_full_scan(["a", "b"])
    finally:
        release.set()
        names(("a",))
