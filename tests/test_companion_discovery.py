"""The clock is controlled. No request reaches an installed game."""
from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from utils import ttr_api as api


@pytest.fixture
def rig(monkeypatch):
    state = SimpleNamespace(now=0, reads=[], connects=[], pids={"a": 10, "b": 20},
                            ports={}, missing=False, failures=set(), menu=set())
    monkeypatch.setattr(api, "time", SimpleNamespace(monotonic=lambda: state.now))
    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setattr(api, "_get_window_pids_xres",
                        lambda wids: {w: state.pids[w] for w in wids})

    def scan(*args, **kw):
        state.reads.append(state.now)
        if state.missing:
            raise OSError("no ss")
        return "".join(f'LISTEN 0 5 127.0.0.1:{p} 0.0.0.0:* users:(("TTREngine",pid={pid},fd=3))\n'
                       for p, pid in state.ports.items()).encode()

    def fetch(port, timeout):
        state.connects.append((state.now, port))
        if port in state.ports and port not in state.failures:
            if port in state.menu:
                return {"toon": None}
            return {"toon": {"name": str(state.ports[port])}}

    monkeypatch.setattr("utils.host_spawn.host_check_output", scan)
    monkeypatch.setattr(api, "_fetch_toon", fetch)

    def poll(t, wids="a", **kwargs):
        state.now = t
        return api.get_toon_names_by_slot(len(wids), list(wids), **kwargs)[0]

    state.poll = poll
    api.invalidate_port_to_wid_cache()
    api.clear_stale_names([])
    api._approved_ports.clear()
    yield state
    api.invalidate_port_to_wid_cache()
    api.clear_stale_names([])
    api._approved_ports.clear()


@pytest.mark.parametrize("missing", [False, True])
def test_only_two_process_pairs_stop_searching_after_discovery(rig, missing):
    rig.missing = missing
    rig.ports = {1547: 10, 1549: 20}
    assert rig.poll(0, "ab") == ([None, None] if missing else ["10", "20"])
    rig.connects.clear()
    for t in range(5, 61, 5):
        assert rig.poll(t, "ab") == ["10", "20"]
    assert len(rig.connects) == 24
    assert {p for _, p in rig.connects} == {1547, 1549}
    assert rig.reads == ([0, 5, 15, 35] if missing else [0])


@pytest.mark.parametrize("missing", [False, True])
def test_game_is_discovered_automatically_when_companion_starts_late(rig, missing):
    rig.missing = missing
    for t in range(0, 35, 5):
        if t == 20:
            rig.ports = {1551: 10}
        assert rig.poll(t) == [None]
    assert rig.poll(35) == ["10"]
    assert rig.poll(40) == ["10"]
    assert rig.reads == [0, 5, 15, 35]


@pytest.mark.parametrize("missing", [False, True])
def test_companion_off_for_five_minutes_then_quit_has_no_retry_thread(rig, missing):
    rig.missing = missing
    rig.ports = {1547: 10}
    before = set(threading.enumerate())
    for t in range(0, 300, 5):
        assert rig.poll(t, "ab") == ([None, None] if missing and not t else ["10", None])
    assert rig.reads == [0, 5, 15, *range(35, 300, 30)]
    assert sum(p == 1547 for _, p in rig.connects) == 60
    assert sum(p != 1547 for _, p in rig.connects) == (60 if missing else 0)
    assert not api._pending
    assert not [t for t in threading.enumerate() if t not in before and not t.daemon]


def test_one_sick_port_slows_down_without_slowing_a_healthy_neighbor(rig):
    rig.ports = {1547: 10, 1549: 20}
    rig.failures.add(1547)
    for t in range(0, 70, 5):
        assert rig.poll(t, "ab") == [None, "20"]
    assert [t for t, p in rig.connects if p == 1547] == [0, 5, 15, 35, 65]
    rig.failures.clear()
    assert rig.poll(70, "ab") == [None, "20"]
    api.invalidate_port_to_wid_cache()
    assert rig.poll(71, "ab") == ["10", "20"]
    assert rig.poll(76, "ab") == ["10", "20"]


def test_a_game_moves_port_and_a_new_owner_gets_a_fresh_try(rig):
    rig.ports = {1547: 10}
    assert rig.poll(0) == ["10"]
    rig.ports = {1549: 10}
    assert rig.poll(5) == [None]
    assert rig.poll(10) == ["10"]
    rig.failures.add(1549)
    assert rig.poll(15) == [None]
    assert rig.poll(20) == [None]
    rig.failures.clear()
    rig.ports = {1549: 20}
    assert rig.poll(21, "b") == ["20"]


def test_unlisted_game_and_select_a_toon_screen(rig):
    rig.ports = {1547: 10, 1548: 30}
    rig.menu.add(1547)
    for t in range(0, 20, 5):
        assert rig.poll(t, "ab") == [None, None]
    rig.menu.clear()
    assert rig.poll(20, "ab") == ["10", None]
    assert rig.connects == [(t, 1547) for t in range(0, 21, 5)]


def test_no_api_view_one_foreign_port_stays_silent_but_does_not_count_as_a_game(
        rig, monkeypatch):
    rig.missing = True
    release = threading.Event()
    fetch = api._fetch_toon
    calls = []

    def serve(port, timeout):
        if port == 1547:
            calls.append(port)
            release.wait(3)
        return fetch(port, timeout)

    monkeypatch.setattr(api, "_fetch_toon", serve)
    monkeypatch.setattr(api, "_SCAN_WAIT", 0.05)
    try:
        assert rig.poll(0) == [None]
        rig.ports = {1548: 10}
        assert rig.poll(5) == ["10"]
        assert calls == [1547]
    finally:
        release.set()
        for pending in list(api._pending.values()):
            pending.result(timeout=2)


def test_approval_between_ticks_without_a_process_view_is_polled_next_tick(rig, monkeypatch):
    rig.missing = True
    rig.ports = {1547: 10}
    release = threading.Event()
    fetch = api._fetch_toon

    def serve(port, timeout):
        if port == 1547:
            release.wait(3)
        return fetch(port, timeout)

    monkeypatch.setattr(api, "_fetch_toon", serve)
    monkeypatch.setattr(api, "_SCAN_WAIT", 0.05)
    try:
        assert rig.poll(0) == [None]
        assert rig.poll(5) == [None]
        pending = api._pending[1547]
    finally:
        release.set()
    pending.result(timeout=2)
    assert rig.poll(10) == ["10"]


def test_counters_do_not_wait_behind_an_unanswered_game(rig, monkeypatch):
    rig.ports = {1547: 10, 1549: 20}
    assert rig.poll(0, "ab") == ["10", "20"]
    release = threading.Event()

    def serve(port, timeout):
        if port == 1547:
            release.wait(2)
        return {"toon": {"name": str(rig.ports[port])}, "laff": {"current": 68},
                "beans": {"jar": {"current": 19}}}

    seen = []

    def partial(res):
        seen.append((res[0], res[3][1], res[5][1]))
        release.set()

    monkeypatch.setattr(api, "_fetch_toon", serve)
    monkeypatch.setattr(api, "_SCAN_WAIT", 0.3)
    try:
        assert rig.poll(5, "ab", on_partial=partial) == ["10", "20"]
        assert seen[0] == (["10", "20"], 68, 19)
    finally:
        release.set()
        for pending in list(api._pending.values()):
            pending.result(timeout=2)


def test_only_a_deliberate_refresh_can_retire_a_stale_loopback_request(monkeypatch):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    stopped, accepted = threading.Event(), threading.Event()
    requests = []

    class Game(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            if len(requests) == 1:
                accepted.set()
                if self.connection.recv(1) == b"":
                    stopped.set()
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"toon":{"name":"Returned"}}')

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Game) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port = server.server_port
        clock = SimpleNamespace(monotonic=lambda: 0)
        monkeypatch.setattr(api, "time", clock)
        monkeypatch.setattr(api, "TTR_API_HOSTS", ["127.0.0.1"])
        monkeypatch.setattr(api, "_build_port_to_window_id", lambda w, p: {port: "a"})
        monkeypatch.setattr(api, "_SCAN_WAIT", 0.15)
        api.invalidate_port_to_wid_cache()
        try:
            api.get_toon_names_by_slot(1, ["a"])
            assert accepted.wait(1)
            pending = api._pending[port]
            clock.monotonic = lambda: 30
            api.refresh_stale_requests()
            assert not stopped.wait(0.05)
            clock.monotonic = lambda: 65
            api.invalidate_port_to_wid_cache()
            api.get_toon_names_by_slot(1, ["a"])
            assert requests == ["/all.json"] and not stopped.is_set()
            api.refresh_stale_requests()
            assert stopped.wait(2)
            assert pending.result(timeout=2) is None
            assert api.get_toon_names_by_slot(1, ["a"])[0] == ["Returned"]
            assert requests == ["/all.json"] * 2
        finally:
            server.shutdown()
            api.invalidate_port_to_wid_cache()


def test_a_port_reused_by_a_new_process_cannot_inherit_a_held_answer(rig, monkeypatch):
    rig.ports = {1547: 10}
    release = threading.Event()
    entered = threading.Event()
    attempts = []

    def serve(port, timeout):
        pid = rig.ports[port]
        attempts.append(pid)
        if pid == 10:
            entered.set()
            release.wait(2)
        return {"toon": {"name": str(pid)}}

    monkeypatch.setattr(api, "_fetch_toon", serve)
    monkeypatch.setattr(api, "_SCAN_WAIT", 0.05)
    try:
        assert rig.poll(0) == [None] and entered.wait(1)
        held = api._pending[1547]
        rig.ports[1547] = 20
        assert rig.poll(5, "b") == [None]
    finally:
        release.set()
    held.result(timeout=1)
    assert rig.poll(10, "b") == ["20"]
    assert attempts == [10, 20]


@pytest.mark.parametrize("live, expected", [(True, 24), (False, 12)])
def test_one_minute_of_two_games_shown_or_hidden(rig, live, expected):
    rig.ports = {1547: 10, 1549: 20}
    assert rig.poll(0, "ab", live=live) == ["10", "20"]
    rig.connects.clear()
    for t in range(5, 61, 5):
        assert rig.poll(t, "ab", live=live) == ["10", "20"]
    assert len(rig.connects) == expected
    assert {p for _, p in rig.connects} == {1547, 1549}
    assert rig.reads == [0]


def test_hidden_cadence_preserves_data_and_reveal_never_skips_a_healthy_port(rig, monkeypatch):
    rig.ports = {1547: 10, 1549: 20}
    rig.menu.add(1549)
    fetch = api._fetch_toon

    def serve(port, timeout):
        data = fetch(port, timeout)
        data["laff"] = {"current": int(rig.now)}
        return data

    monkeypatch.setattr(api, "_fetch_toon", serve)

    def poll(t, live=False):
        rig.now = t
        return api.get_toon_names_by_slot(2, ["a", "b"], live=live)

    assert poll(0)[3] == [0, None]
    rig.menu.clear()
    assert poll(5)[3] == [0, 5]   # keep A and discover B
    assert poll(6, True)[3] == [6, 6]
    assert poll(10)[3] == [6, 6]
    rig.menu.add(1547)
    assert poll(15)[3] == [None, 15]
    assert poll(20)[3] == [None, 15]


def test_hidden_cadence_never_delays_retry_or_approval(rig):
    rig.ports = {1547: 10, 1549: 20}
    rig.failures.add(1547)
    for t in range(0, 40, 5):
        assert rig.poll(t, "ab", live=False) == [None, "20"]
    assert [t for t, p in rig.connects if p == 1547] == [0, 5, 15, 35]
    assert [t for t, p in rig.connects if p == 1549] == [0, 10, 20, 30]


@pytest.mark.parametrize("loss", ["once", "permanent", "first", "window"])
def test_failed_process_reads_never_give_a_window_another_toons_controls(
        loss, rig, monkeypatch, tmp_path, qapp):
    from tests.toon_session_harness import Rig

    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path / "settings"))
    session = Rig(tmp_path, windows=["a", "b"])
    session.prefs.update("ttr::20", keyset_id="t1", passthru=True)
    rig.ports = {1547: 20}  # A has Companion off, B has a remembered keyset
    if loss == "first":
        rig.ports[1549] = 10  # both on, but windows and ports in reverse order
    real = api._get_window_pids_xres
    monkeypatch.setattr(api, "_get_window_pids_nspid", lambda *args: {})
    monkeypatch.setattr(api, "_get_window_pids_xres",
                        lambda w: {} if loss == "window" and rig.now == 5 else real(w))
    service = session.session

    def deliver(result, final):
        service._apply_ttr_data((service._refresh_gen, ["a", "b"], result, final))
        a, b = service.toon("a"), service.toon("b")
        assert a.name in (None, "10") and (a.keyset_id, a.passthru) == ("t0", False)
        assert b.name in (None, "20")
        if b.name:
            assert (b.keyset_id, b.passthru) == ("t1", True)

    try:
        for t in range(0, 301, 5):
            rig.now = t
            rig.missing = (loss == "once" and t == 5 or loss == "permanent" and t > 0
                           or loss == "first" and t == 0)
            service._refresh_gen += 1
            partials = []
            result = api.get_toon_names_by_slot(2, ["a", "b"], on_partial=partials.append)
            for partial in partials:
                deliver(partial, False)
            deliver(result, True)
            if loss == "first":
                assert result[0] == ([None, None] if not t else ["10", "20"])
            else:
                assert result[0] == [None, "20"]
    finally:
        session.close()


@pytest.mark.parametrize("another", [True, False])
def test_a_disappeared_unidentified_port_does_not_force_a_read_every_tick(rig, another):
    rig.missing = True
    rig.ports = {1547: 10}
    assert rig.poll(0) == ["10"]
    rig.failures.add(1547)
    assert rig.poll(5) == [None]
    rig.missing = False
    rig.ports = {1549: 20} if another else {}
    for t in range(10, 311, 5):
        assert rig.poll(t) == [None]
    assert 1547 not in api._poll.failures
    assert len(rig.reads) <= 14


@pytest.mark.parametrize("silent_too", [False, True])
def test_one_empty_listener_read_keeps_polling_the_known_window(rig, monkeypatch, silent_too):
    from utils import host_spawn
    scan = host_spawn.host_check_output
    rig.ports = {1547: 20}  # A has Companion off. Only B can answer.

    def empty_once(*args, **kwargs):
        real = scan(*args, **kwargs)
        return b"" if rig.now == 65 else real

    monkeypatch.setattr(host_spawn, "host_check_output", empty_once)
    for t in range(0, 101, 5):
        # A missed reply may blank this tick. Its retry is due in 5 s,
        # independent of the 30 s wait to discover unknown ports.
        missed = silent_too and t == 65
        rig.failures = {1547} if missed else set()
        assert rig.poll(t, "ab") == [None, None if missed else "20"]
    assert rig.reads == [0, 5, 15, 35, 65, 70, 95]
    assert rig.connects == [(t, 1547) for t in range(0, 101, 5)]


@pytest.mark.parametrize("next_tick", [69.5, 69.75, 70, 70.25])
def test_recheck_an_answer_that_contradicts_the_empty_list_on_the_next_tick(
        rig, monkeypatch, next_tick):
    from utils import host_spawn
    scan = host_spawn.host_check_output
    rig.ports = {1547: 10}
    for t in range(0, 65, 5):
        assert rig.poll(t, "ab") == ["10", None]

    def empty_once(*args, **kwargs):
        real = scan(*args, **kwargs)
        return b"" if rig.now == 65 else real

    # B has taken over A's port during the one bad snapshot.
    monkeypatch.setattr(host_spawn, "host_check_output", empty_once)
    rig.ports = {1547: 20}
    rig.poll(65, "ab")
    assert rig.poll(next_tick, "ab") == [None, "20"]
    assert rig.reads == [0, 5, 15, 35, 65, next_tick]
    assert rig.connects == [(t, 1547) for t in (*range(0, 66, 5), next_tick)]


def test_confirm_the_listener_even_when_every_window_already_has_a_pair(rig, monkeypatch):
    from utils import host_spawn
    scan = host_spawn.host_check_output
    rig.ports = {1547: 10}
    assert rig.poll(0) == ["10"]
    rig.failures.add(1547)
    assert rig.poll(5) == [None]
    rig.failures.clear()

    def empty_once(*args, **kwargs):
        real = scan(*args, **kwargs)
        return b"" if rig.now == 10 else real

    monkeypatch.setattr(host_spawn, "host_check_output", empty_once)
    for t in range(10, 61, 5):
        assert rig.poll(t) == ["10"]
    assert rig.reads == [0, 10, 15]


def test_a_failed_window_read_keeps_only_ports_in_a_nonempty_listener_list(rig, monkeypatch):
    rig.pids["c"] = 30
    rig.ports = {1547: 10, 1548: 20}
    assert rig.poll(0, "abc") == ["10", "20", None]
    monkeypatch.setattr(api, "_get_window_pids_xres", lambda *_: {})
    monkeypatch.setattr(api, "_get_window_pids_nspid", lambda *_: {})
    rig.connects.clear()
    del rig.ports[1547]
    assert rig.poll(5, "abc") == [None, "20", None]
    assert api._poll.pairs == {1548: "b"}
    assert rig.connects == [(5, 1548)]


def test_a_change_of_windows_does_not_wait_for_or_reuse_a_slow_os_read(rig, monkeypatch):
    from utils import host_spawn
    entered, resume, cleared = threading.Event(), threading.Event(), threading.Event()
    scan = host_spawn.host_check_output
    rig.ports = {1547: 10}
    assert rig.poll(0) == ["10"]
    rig.connects.clear()
    api.invalidate_port_to_wid_cache()
    results = []

    def slow(*args, **kwargs):
        entered.set()
        resume.wait(4)
        return scan(*args, **kwargs)

    def change():
        api.invalidate_port_to_wid_cache()
        cleared.set()

    monkeypatch.setattr(host_spawn, "host_check_output", slow)
    worker = threading.Thread(target=lambda: results.append(rig.poll(5)))
    worker.start()
    assert entered.wait(2)
    gui = threading.Thread(target=change)
    gui.start()
    try:
        assert cleared.wait(1), "the GUI waited for the socket table"
    finally:
        resume.set()
        worker.join(3)
        gui.join(3)
    # Retiring a scan must not publish a blank name over the last good answer.
    assert results == [["10"]]
    assert not api._port_to_wid and not api._poll.windows and not rig.connects


def test_a_returning_process_view_corrects_guesses_even_on_a_hidden_skip_tick(rig):
    rig.missing = True
    rig.ports = {1547: 20, 1549: 10}
    assert rig.poll(0, "ab") == [None, None]
    assert rig.poll(5, "ab") == ["20", "10"]  # no process view twice
    assert rig.poll(10, "ab") == ["20", "10"]
    rig.missing = False
    assert rig.poll(15, "ab", live=False) == ["10", "20"]
    assert rig.reads == [0, 5, 15]
