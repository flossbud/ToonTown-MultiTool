"""A press that is not queued is not withheld (I1 follow-up).

On macOS on_press decides a key-down (withheld from the game or not) and the
intercept that follows applies that decision to the same event. A press
withheld and then never queued is lost: the game does not get it and the
router never hears of it. So the decision stands only once the press is
queued, or eaten on purpose by a hotkey:

- a press whose key has no name (normalize_key gives None) is never queued,
  so it is not decided at all;
- a press dropped by a full queue or by an error between the decision and
  the put has its decision undone before the intercept runs, and leaves no
  pairing entry, so its key-up passes too;
- a repeat keeps its press's decision (alone it would be a second press of a
  key the router holds).
"""
from __future__ import annotations

import queue
import sys
import types

import pytest

from services import key_events
from tests.test_hotkey_manager_darwin import KC_W, FakeQuartz, _event, _make_hk


class _WM:
    active_window_id = "1"

    def should_capture_input(self):
        return True


@pytest.fixture
def darwin(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")


def _hk(q, *, normalized="w", maxsize=0):
    hk = _make_hk(q, suppress_predicate=lambda ks: True)
    hk.key_event_queue = queue.Queue(maxsize=maxsize)
    hk.window_manager = _WM()
    hk.pressed_keys = set()
    hk._hotkey_hook = None
    hk._win_native_repeat = False
    hk.normalize_key = lambda key: normalized
    return hk


def _press(hk, q, ev):
    """One key-down the way the listener hands it over: on_press with the
    event named (the wrap), then the intercept with the same event."""
    hk._darwin_event = (q.kCGEventKeyDown, ev)
    hk._darwin_decision = None
    hk._darwin_repeat = False
    try:
        hk.on_global_key_press(types.SimpleNamespace(char="w", name=None))
    finally:
        hk._darwin_event = None
    return hk._darwin_intercept(q.kCGEventKeyDown, ev)


def _up(hk, q):
    ev = _event(keycode=KC_W, target_pid=101)
    hk._darwin_event = (q.kCGEventKeyUp, ev)
    try:
        return hk._darwin_intercept(q.kCGEventKeyUp, ev) is ev
    finally:
        hk._darwin_event = None


def test_a_queued_press_is_withheld(darwin):
    q = FakeQuartz()
    hk = _hk(q)
    ev = _event(keycode=KC_W, target_pid=101)
    assert _press(hk, q, ev) is None                     # withheld
    assert key_events.read(key_events.take(hk.key_event_queue)) == ("keydown", "w", True)
    assert not _up(hk, q)                                # its key-up is the router's too


def test_a_press_with_no_key_name_is_not_decided(darwin):
    q = FakeQuartz()
    hk = _hk(q, normalized=None)
    ev = _event(keycode=KC_W, target_pid=101)
    assert _press(hk, q, ev) is ev                       # the game gets it
    assert hk.key_event_queue.empty()
    assert hk._suppressed_down == set()
    assert _up(hk, q)


def test_a_press_the_full_queue_dropped_is_not_withheld(darwin):
    q = FakeQuartz()
    hk = _hk(q, maxsize=1)
    hk.key_event_queue.put_nowait(("keydown", "x", False))
    ev = _event(keycode=KC_W, target_pid=101)
    assert _press(hk, q, ev) is ev
    assert hk._suppressed_down == set()
    assert _up(hk, q)                                    # no stray pairing entry eats it


def test_a_press_an_error_dropped_before_the_put_is_not_withheld(darwin, monkeypatch):
    q = FakeQuartz()
    hk = _hk(q)

    def boom(*args, **kwargs):
        raise RuntimeError("between the decision and the put")
    monkeypatch.setattr(key_events, "put_key", boom)
    ev = _event(keycode=KC_W, target_pid=101)
    assert _press(hk, q, ev) is ev
    assert hk._suppressed_down == set()
    assert _up(hk, q)


def test_a_dropped_repeat_keeps_its_presss_decision(darwin):
    q = FakeQuartz()
    hk = _hk(q, maxsize=1)
    assert _press(hk, q, _event(keycode=KC_W, target_pid=101)) is None
    # The queue is now full: the repeat cannot be queued.
    rep = _event(keycode=KC_W, target_pid=101, autorepeat=1)
    hk._darwin_event = (q.kCGEventKeyDown, rep)
    hk._darwin_decision = None
    hk._darwin_repeat = False
    try:
        hk.on_global_key_press(types.SimpleNamespace(char="w", name=None))
    finally:
        hk._darwin_event = None
    assert hk._darwin_intercept(q.kCGEventKeyDown, rep) is None
    assert "w" in hk._suppressed_down


def test_the_router_names_only_the_kind_of_an_unmarked_event(capsys):
    from services.input_service import InputService
    svc = InputService.__new__(InputService)
    svc._unmarked_said = set()
    svc._refuse_unmarked(("keydown", "secretkey"))
    out = capsys.readouterr().out
    assert "(keydown)" in out and "secretkey" not in out
