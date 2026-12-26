"""utils/ttr_api.get_toon_names_by_slot's partial fallback: the ports the
PID join could not place, paired with the windows it could not place.

Once the probe sees processes on both sides the join is the whole answer:
a game past the session's windows must not lend its toon to a window whose
own API does not answer (the stand-in checks' case A "fifth"), nor a game
started or closed while the scan ran (case A "names" and "approval" on
Windows: the scan's window list lacks the window of a game that answered,
or the game's process is gone by the probe). The in-order guess stays only
for a probe that saw no process on one side (it failed, or a sandbox cannot
see the game's sockets).

Run: TTMT_NO_VENV_REEXEC=1 pytest tests/test_ttr_api_port_fallback.py -v
"""
from __future__ import annotations

import pytest

import utils.ttr_api as api

NAMES = {1547: "Alpha", 1548: "Bravo", 1549: "Echo"}


@pytest.fixture
def scan(monkeypatch):
    """Ports 1547-1549 answer with NAMES; the join is replaced by `join`,
    which returns its pairs and leaves the PIDs it saw where the real one
    does."""
    def fetch(port, timeout=5.0):
        if port in NAMES:
            return {"toon": {"name": NAMES[port], "style": "dna", "headColor": "#abc"},
                    "laff": {"current": 10, "max": 15}}
        return None

    monkeypatch.setattr(api, "_fetch_toon", fetch)
    api.invalidate_port_to_wid_cache()
    monkeypatch.setattr(api, "TTR_API_PORT_END", 1549)
    api._approved_ports.clear()
    for cache in (api._wid_to_name, api._wid_to_style, api._wid_to_color, api._wid_to_laff,
                  api._wid_to_max_laff, api._wid_to_beans, api._wid_to_bank,
                  api._wid_to_tokens, api._wid_to_timestamp):
        cache.clear()

    from types import SimpleNamespace
    clock = SimpleNamespace(now=0)
    monkeypatch.setattr(api, "time", SimpleNamespace(monotonic=lambda: clock.now))

    def run(windows, pairs, port_pids, window_pids):
        clock.now += 5
        def join(current_window_ids, active_ports=None):
            api._port_to_wid_pids = (dict(port_pids), dict(window_pids))
            return dict(pairs)
        monkeypatch.setattr(api, "_build_port_to_window_id", join)
        return api.get_toon_names_by_slot(len(windows), list(windows))[0]

    yield run
    api._port_to_wid_pids = ({}, {})


def test_a_game_past_the_windows_lends_its_toon_to_no_window(scan):
    """Four windows: w1 and w2 are games whose API does not answer, w3 is
    Bravo's, w4 Alpha's. Echo's game has no window in the list. Before,
    Echo's port went to w1 in order."""
    names = scan(["w1", "w2", "w3", "w4"], {1547: "w4", 1548: "w3"},
                 {1547: 10, 1548: 11, 1549: 12},
                 {"w1": 20, "w2": 21, "w3": 11, "w4": 10})
    assert names == [None, None, "Bravo", "Alpha"]


def test_a_window_with_no_known_process_takes_no_left_over_port(scan):
    """Before, Bravo went to w1 in order."""
    names = scan(["w1", "w2"], {1547: "w2"},
                 {1547: 10, 1548: 11},
                 {"w2": 10})                    # w1: its process unknown
    assert names == [None, "Alpha"]


def test_a_port_with_no_known_process_goes_to_no_left_over_window(scan):
    """A game that answered and closed before the probe. Before, Bravo
    went to w1 and Echo to w2 in order."""
    names = scan(["w1", "w2", "w3"], {1547: "w3"},
                 {1547: 10},                    # 1548's and 1549's unknown
                 {"w1": 20, "w2": 21, "w3": 10})
    assert names == [None, None, "Alpha"]


def test_ports_the_probe_could_not_see_go_in_order(scan):
    """No port's process known (a sandbox that cannot see the game's
    sockets): the order is the only guess, as before."""
    assert scan(["w1", "w2"], {}, {}, {"w1": 20, "w2": 21}) == [None, None]
    names = scan(["w1", "w2"], {}, {}, {"w1": 20, "w2": 21})
    assert names == ["Alpha", "Bravo"]


def test_windows_the_probe_could_not_see_go_in_order(scan):
    assert scan(["w1", "w2"], {}, {1547: 10, 1548: 11, 1549: 12}, {}) == [None, None]
    names = scan(["w1", "w2"], {}, {1547: 10, 1548: 11, 1549: 12}, {})
    assert names == ["Alpha", "Bravo"]


def test_when_the_join_paired_nothing_no_port_goes_to_another_known_process(scan):
    """Both PID lists known but no pair: each answering game's window is
    not in this scan's list. Before, Alpha went to w1, Bravo to w2, Echo to
    w3 in order."""
    names = scan(["w1", "w2", "w3"], {},
                 {1547: 1000, 1548: 1001, 1549: 1002},
                 {"w1": 5, "w2": 6, "w3": 7})
    assert names == [None, None, None]


def test_a_game_started_during_the_scan_lends_its_toon_to_no_window(scan):
    """Case A "names" on Windows: the scan began with w1 alone (its game's
    API does not answer); Alpha's game started and answered during it, its
    window not yet in the list. Before, Alpha went to w1."""
    names = scan(["w1"], {}, {1547: 2188, 1548: 10500, 1549: 2836}, {"w1": 8260})
    assert names == [None]


def test_games_closed_during_the_scan_lend_nothing(scan):
    """Case A "approval" on Windows: the scan's list holds w1 and w2 (no
    API) and two windows closed during it (a dead window reads some PID);
    Alpha's and Echo's games answered before they closed, Bravo's window is
    past the session's four. Before: Alpha on w1, Bravo on w2, Echo on w3."""
    names = scan(["w1", "w2", "w3", "w4"], {},
                 {1548: 10500},
                 {"w1": 8260, "w2": 6420, "w3": 1754798480, "w4": 1754798480})
    assert names == [None, None, None, None]


def test_a_failed_probe_keeps_the_order_fallback(scan):
    assert scan(["w1", "w2"], {}, {}, {}) == [None, None]
    names = scan(["w1", "w2"], {}, {}, {})
    assert names == ["Alpha", "Bravo"]


def test_the_join_s_pids_are_kept_and_cleared(monkeypatch):
    """The real join leaves the PIDs it saw for the fallback, and a cache
    invalidation clears them."""
    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setattr("utils.host_spawn.host_check_output", lambda *a, **k: (
        b'LISTEN 0 5 127.0.0.1:1547 0.0.0.0:* users:(("TTREngine",pid=10,fd=3))\n'))
    monkeypatch.setattr(api, "_get_window_pids_xres", lambda wids: {"w1": 10, "w2": 20})
    api.invalidate_port_to_wid_cache()
    assert api._build_port_to_window_id(["w1", "w2"], {1547}) == {1547: "w1"}
    assert api._port_to_wid_pids == ({1547: 10}, {"w1": 10, "w2": 20})
    api.invalidate_port_to_wid_cache()
    assert api._port_to_wid_pids == ({}, {})
