"""utils/ttr_api.get_toon_names_by_slot's partial fallback: the ports the
PID join could not place, paired with the windows it could not place.

A port and a window whose processes are both known are two processes (the
join pairs one process's own), so they are never paired: a game past the
session's windows must not lend its toon to a window whose own API does not
answer (the stand-in checks' case A "fifth"). A pair with an unknown side
is kept, in order, as before; and when the join paired nothing at all (its
PID lists may not be comparable) the order fallback stands as it was.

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
    monkeypatch.setattr(api, "_should_full_scan", lambda wids: True)
    monkeypatch.setattr(api, "_mark_full_scan_done", lambda wids: None)
    monkeypatch.setattr(api, "TTR_API_PORT_END", 1549)
    api._approved_ports.clear()
    for cache in (api._wid_to_name, api._wid_to_style, api._wid_to_color, api._wid_to_laff,
                  api._wid_to_max_laff, api._wid_to_beans, api._wid_to_bank,
                  api._wid_to_tokens, api._wid_to_timestamp):
        cache.clear()

    def run(windows, pairs, port_pids, window_pids):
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


def test_a_window_with_no_known_process_still_takes_a_left_over_port(scan):
    names = scan(["w1", "w2"], {1547: "w2"},
                 {1547: 10, 1548: 11},
                 {"w2": 10})                    # w1: its process unknown
    assert names == ["Bravo", "Alpha"]


def test_a_port_with_no_known_process_still_goes_to_a_left_over_window(scan):
    names = scan(["w1", "w2", "w3"], {1547: "w3"},
                 {1547: 10},                    # 1548's and 1549's unknown
                 {"w1": 20, "w2": 21, "w3": 10})
    assert names == ["Bravo", "Echo", "Alpha"]


def test_when_the_join_paired_nothing_the_order_fallback_stands(scan):
    """Both PID lists known but no pair: they may be two namespaces (a
    sandbox), so the join's misses prove nothing; in order, as before."""
    names = scan(["w1", "w2", "w3"], {},
                 {1547: 1000, 1548: 1001, 1549: 1002},
                 {"w1": 5, "w2": 6, "w3": 7})
    assert names == ["Alpha", "Bravo", "Echo"]


def test_a_failed_probe_keeps_the_order_fallback(scan):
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
