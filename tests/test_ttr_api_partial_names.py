"""utils/ttr_api.get_toon_names_by_slot's partial answers (on_partial): a
name is delivered when its own port answers, while the scan still waits for
the ports nobody listens on. On Windows a connect to a closed loopback port
is refused only after about 2 s per address, so a scan that answered only
once every port was done kept every name back about 4 s at a start.

A partial answer pairs only what the process join pairs (never the in-order
guess, which needs every port's answer), drops no name the cache has, comes
only when a name changed, reuses the cached join, and never comes after the
scan's whole answer.

Run: TTMT_NO_VENV_REEXEC=1 pytest tests/test_ttr_api_partial_names.py -v
"""
from __future__ import annotations

import threading
import time

import pytest

import utils.ttr_api as api

NAMES = {1547: "Alpha", 1548: "Bravo"}
PAIRS = {1547: "w1", 1548: "w2"}


def _answer(name):
    return {"toon": {"name": name, "style": "dna", "headColor": "#abc"},
            "laff": {"current": 10, "max": 15}}


@pytest.fixture
def ports(monkeypatch):
    """Ports 1547-1549: each waits for its own gate, then answers with
    NAMES (1549 never answers: nobody listens there). The join pairs
    PAIRS and counts its calls."""
    gates = {p: threading.Event() for p in (1547, 1548, 1549)}
    joins = []

    def fetch(port, timeout=5.0):
        gates[port].wait(10)
        return _answer(NAMES[port]) if port in NAMES else None

    def join(current_window_ids, active_ports=None):
        joins.append(set(active_ports or ()))
        api._port_to_wid_pids = ({}, {})
        return dict(PAIRS)

    monkeypatch.setattr(api, "_fetch_toon", fetch)
    monkeypatch.setattr(api, "_build_port_to_window_id", join)
    monkeypatch.setattr(api, "_should_full_scan", lambda wids: True)
    monkeypatch.setattr(api, "_mark_full_scan_done", lambda wids: None)
    monkeypatch.setattr(api, "TTR_API_PORT_END", 1549)
    api._approved_ports.clear()
    for cache in (api._wid_to_name, api._wid_to_style, api._wid_to_color, api._wid_to_laff,
                  api._wid_to_max_laff, api._wid_to_beans, api._wid_to_bank,
                  api._wid_to_tokens, api._wid_to_timestamp):
        cache.clear()
    yield gates, joins
    for g in gates.values():
        g.set()
    api._port_to_wid_pids = ({}, {})


def _scan(windows, partials, result):
    def on_partial(res):
        partials.append((time.monotonic(), list(res[0])))
    t = threading.Thread(target=lambda: result.append(
        (api.get_toon_names_by_slot(len(windows), list(windows), on_partial=on_partial),
         time.monotonic())), daemon=True)
    t.start()
    return t


def _until(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


def test_a_name_comes_when_its_own_port_answers_not_when_the_closed_one_is_refused(ports):
    gates, _ = ports
    partials, result = [], []
    t = _scan(["w1", "w2"], partials, result)
    gates[1547].set()
    assert _until(lambda: partials), "Alpha's answer was held for the other ports"
    assert partials[0][1] == ["Alpha", None]
    gates[1548].set()
    assert _until(lambda: len(partials) == 2)
    assert partials[1][1] == ["Alpha", "Bravo"]
    assert not result, "the scan ended before the closed port was refused"
    gates[1549].set()                     # the closed port is refused at last
    t.join(5)
    (names, *_), ended = result[0]
    assert names == ["Alpha", "Bravo"]
    assert all(at <= ended for at, _ in partials)


def test_without_on_partial_the_scan_answers_once_as_before(ports):
    gates, _ = ports
    for g in gates.values():
        g.set()
    names = api.get_toon_names_by_slot(2, ["w1", "w2"])[0]
    assert names == ["Alpha", "Bravo"]


def test_no_partial_when_no_name_changed(ports):
    """A poll whose names are the ones the slots have says nothing until
    its whole answer (the 5 s polls of a session already named)."""
    gates, _ = ports
    for g in gates.values():
        g.set()
    api.get_toon_names_by_slot(2, ["w1", "w2"])
    partials, result = [], []
    _scan(["w1", "w2"], partials, result).join(5)
    assert result and partials == []


def test_a_partial_keeps_the_name_of_a_window_whose_port_has_not_answered(ports):
    gates, _ = ports
    for g in gates.values():
        g.set()
    api.get_toon_names_by_slot(2, ["w1", "w2"])          # both named
    for g in gates.values():
        g.clear()
    NAMES[1547] = "Alpha Two"                            # Alpha's toon renamed
    try:
        partials, result = [], []
        t = _scan(["w1", "w2"], partials, result)
        gates[1547].set()
        assert _until(lambda: partials)
        assert partials[0][1] == ["Alpha Two", "Bravo"]  # Bravo kept, not dropped
        gates[1548].set()
        gates[1549].set()
        t.join(5)
    finally:
        NAMES[1547] = "Alpha"


def test_a_partial_never_guesses_a_pair_in_order(ports, monkeypatch):
    """The join paired nothing (two namespaces): the whole answer pairs in
    order, as before, but a partial says nothing (its guess could pair a
    window with the wrong port while the others have not answered)."""
    gates, joins = ports
    monkeypatch.setattr(api, "_build_port_to_window_id",
                        lambda wids, active_ports=None: {})
    partials, result = [], []
    t = _scan(["w1", "w2"], partials, result)
    gates[1547].set()
    time.sleep(0.3)
    assert partials == []
    gates[1548].set()
    gates[1549].set()
    t.join(5)
    assert result[0][0][0] == ["Alpha", "Bravo"]
    assert partials == []


def test_a_partial_reuses_the_cached_join(ports, monkeypatch):
    """A join cached for these windows that pairs the ports that answered
    is used as it is: a port answering costs no probe of the system's
    sockets (ss, psutil)."""
    gates, joins = ports
    monkeypatch.setattr(api, "_port_to_wid", dict(PAIRS))
    monkeypatch.setattr(api, "_port_to_wid_fingerprint",
                        (frozenset(["w1", "w2"]), frozenset(), frozenset()))
    partials, result = [], []
    t = _scan(["w1", "w2"], partials, result)
    gates[1547].set()
    assert _until(lambda: partials)
    gates[1548].set()
    assert _until(lambda: len(partials) == 2)
    assert joins == [], "a partial probed though the cached join covered its port"
    gates[1549].set()
    t.join(5)
    assert len(joins) == 1                 # the whole answer's own, as before


def test_no_partial_lands_after_the_whole_answer(ports):
    """A partial slower than the scan's own end (a slow join) is dropped,
    never delivered after the whole answer it would undo."""
    gates, _ = ports
    partials, result = [], []
    slow = threading.Event()

    def on_partial(res):
        slow.wait(3)
        partials.append((time.monotonic(), list(res[0])))

    def run():
        res = api.get_toon_names_by_slot(2, ["w1", "w2"], on_partial=on_partial)
        result.append((res, time.monotonic()))

    t = threading.Thread(target=run, daemon=True)
    t.start()
    gates[1547].set()
    time.sleep(0.2)
    gates[1548].set()
    gates[1549].set()
    time.sleep(0.2)
    slow.set()
    t.join(10)
    assert result
    ended = result[0][1]
    assert all(at <= ended for at, _ in partials)
