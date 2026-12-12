"""The key router says when a pass took long: evidence from real machines.

The watch reports the router down when no pass has finished for
ROUTER_STALL_S (2 s). That bound was measured on stand-ins only (the longest
gap 40.5 ms on X11, 203 ms on Windows). A pass that took longer than 0.5 s
writes "[Input] a pass of the key router took N ms" to the log: at most one
line per 10 s, with the longest since the last line. Nothing else changes.

A pass here is what the watch measures: from one finished pass to the next.

Run: TTMT_NO_VENV_REEXEC=1 pytest tests/test_router_slow_pass.py -v
"""
from __future__ import annotations

import queue
from unittest.mock import MagicMock

from services import input_service as input_mod
from services.input_service import InputService


class _Clock:
    def __init__(self):
        self.t = 1000.0


def _service(monkeypatch):
    clock = _Clock()
    wm = MagicMock()
    wm.get_active_window.return_value = "1001"
    wm.get_window_ids.return_value = ["1001"]
    settings = MagicMock()
    settings.get.side_effect = lambda key, default=None: default
    q = queue.Queue()
    svc = InputService(window_manager=wm, get_enabled_toons=lambda: [True],
                       get_movement_modes=lambda: ["WASD"],
                       get_event_queue_func=lambda: q, settings_manager=settings)
    said = []
    svc.input_log.connect(said.append)
    printed = []
    monkeypatch.setattr(input_mod, "print",
                        lambda *a, **k: printed.append(" ".join(map(str, a))),
                        raising=False)
    svc._loop_turned_at = clock.t
    return svc, clock, said, printed


def _pass(svc, clock, seconds):
    clock.t += seconds
    svc._pass_finished(clock.t)


def _slow(lines):
    return [l for l in lines if "a pass of the key router took" in l]


def test_a_quick_pass_says_nothing(monkeypatch):
    svc, clock, said, printed = _service(monkeypatch)
    for _ in range(100):
        _pass(svc, clock, 0.006)
    _pass(svc, clock, 0.499)                # not longer than 0.5 s
    assert _slow(printed) == [] and _slow(said) == []


def test_a_slow_pass_is_said_at_once(monkeypatch):
    svc, clock, said, printed = _service(monkeypatch)
    _pass(svc, clock, 0.006)
    _pass(svc, clock, 0.731)
    assert _slow(printed) == ["[Input] a pass of the key router took 731 ms"]
    assert _slow(said) == _slow(printed)


def test_at_most_one_line_per_10_s_with_the_longest_since_the_last(monkeypatch):
    svc, clock, said, printed = _service(monkeypatch)
    _pass(svc, clock, 0.6)                  # said
    _pass(svc, clock, 0.9)                  # held: within 10 s of the line
    _pass(svc, clock, 1.4)
    _pass(svc, clock, 0.7)
    assert len(_slow(printed)) == 1
    while clock.t < 1000.0 + 0.6 + 10.0:
        _pass(svc, clock, 0.006)            # quick passes until 10 s have gone
    assert _slow(printed) == ["[Input] a pass of the key router took 600 ms",
                              "[Input] a pass of the key router took 1400 ms"]
    for _ in range(3000):
        _pass(svc, clock, 0.006)            # 18 s of quick passes: nothing new
    assert len(_slow(printed)) == 2


def test_the_mark_the_watch_reads_still_moves(monkeypatch):
    svc, clock, _said, _printed = _service(monkeypatch)
    _pass(svc, clock, 1.2)
    assert svc._loop_turned_at == clock.t


def test_the_run_loop_marks_its_passes_through_it(monkeypatch):
    """Both places a pass ends (routing, and the cleanup branch while no
    game has the focus) go through _pass_finished."""
    import inspect
    src = inspect.getsource(InputService.run)
    assert src.count("self._pass_finished()") == 2
    assert "self._loop_turned_at = time.monotonic()" not in src
