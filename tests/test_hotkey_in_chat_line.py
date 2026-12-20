"""A hotkey whose chord is typing (a printable key or space, Shift at most)
does not fire while the app believes a chat line is open: the key is a letter
and goes where typing goes. HotkeyManager hands such a chord to the router as
a "hotkey" event instead of firing it; the router fires it only when the key
meets no open line, in key order (services.chat_fsm.chord_types).

Found by the stand-in chat check (case U, part e): Shift+K bound to the
Keep-Alive toggle fired twice while 'OK Kid' was typed, and the background
lines got 'O id'.
"""
from __future__ import annotations

import queue
import sys
import time
from unittest.mock import MagicMock

import pytest

from services import key_events

from tests.key_event_helpers import HookQueue, bind, record_chat_delivery

from services.chat_fsm import chord_types
from services.hotkey_manager import HotkeyManager


# ── the predicate ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("mods,keys,types", [
    ((), {"k"}, True),
    (("shift",), {"k"}, True),
    (("shift",), {"1"}, True),
    ((), {"space"}, True),
    (("shift",), {"1", "t"}, True),          # a two-key chord of letters
    (("ctrl",), {"k"}, False),
    (("alt",), {"k"}, False),
    (("super",), {"k"}, False),
    (("shift", "ctrl"), {"k"}, False),
    ((), {"F5"}, False),
    (("shift",), {"Return"}, False),
    (("shift",), {"1", "F5"}, False),
    ((), set(), False),
])
def test_chord_types(mods, keys, types):
    assert chord_types(frozenset(mods), frozenset(keys)) is types


# ── the matcher ─────────────────────────────────────────────────────────────

def _hook(mods, keys):
    if keys == frozenset({"k"}) and mods == frozenset({"shift"}):
        return "keepalive.toggle_all"
    if keys == frozenset({"k"}) and mods == frozenset({"ctrl"}):
        return "app.refresh"
    return None


def _manager(router=True, fire=True):
    wm = MagicMock()
    wm.should_capture_input.return_value = True
    q = queue.Queue()
    hm = HotkeyManager(wm, q, hotkey_hook=_hook, fire_hotkeys=fire,
                       router_running=(lambda: router) if router is not None else None)
    fired = []
    hm.hotkey_triggered.connect(fired.append)
    return hm, q, fired


def _key(char=None, name=None):
    k = MagicMock()
    k.char = char
    k.name = name
    k.vk = None
    return k


SHIFT = _key(name="shift")


def _items(q):
    out = []
    while not q.empty():
        out.append(key_events.take(q))
    return out


def test_a_typeable_chord_goes_to_the_router_and_does_not_fire_here():
    hm, q, fired = _manager()
    hm.on_global_key_press(SHIFT)
    hm.on_global_key_press(_key(char="K"))
    items = _items(q)
    assert fired == []
    assert items[0] == ("keydown", "Shift_L", False)   # no grab here: native
    kind, (key, first, emit), withheld = items[1]
    assert (kind, key, first, withheld) == ("hotkey", "k", True, False)
    emit()
    assert fired == ["keepalive.toggle_all"]


def test_its_release_reaches_the_router():
    hm, q, _ = _manager()
    hm.on_global_key_press(SHIFT)
    hm.on_global_key_press(_key(char="K"))
    _items(q)
    hm.on_global_key_release(_key(char="K"))
    assert _items(q) == [("keyup", "k", False)]


def test_a_repeat_goes_as_a_repeat_with_nothing_to_fire():
    hm, q, _ = _manager()
    hm.on_global_key_press(SHIFT)
    hm.on_global_key_press(_key(char="K"))
    hm.on_global_key_press(_key(char="K"))
    hotkeys = [v for k, v, _w in _items(q) if k == "hotkey"]
    assert [(key, first, emit is None) for key, first, emit in hotkeys] == [
        ("k", True, False), ("k", False, True)]


def test_a_ctrl_chord_fires_here_as_before():
    hm, q, fired = _manager()
    hm.on_global_key_press(_key(name="ctrl"))
    hm.on_global_key_press(_key(char="k"))
    assert fired == ["app.refresh"]
    assert [k for k, *_ in _items(q)] == ["keydown"]      # the Control key only


def test_without_a_running_router_it_fires_here():
    hm, q, fired = _manager(router=False)
    hm.on_global_key_press(SHIFT)
    hm.on_global_key_press(_key(char="K"))
    assert fired == ["keepalive.toggle_all"]
    assert [k for k, *_ in _items(q)] == ["keydown"]


def test_where_a_provider_fires_nothing_changes():
    """Linux (and macOS for single-key chords): the X11 or Carbon provider
    fires; this listener neither fires nor enqueues the chord's key."""
    hm, q, fired = _manager(fire=False)
    hm.on_global_key_press(SHIFT)
    hm.on_global_key_press(_key(char="K"))
    assert fired == []
    assert [k for k, *_ in _items(q)] == ["keydown"]


# ── the router ──────────────────────────────────────────────────────────────

def _router(monkeypatch, q):
    monkeypatch.setattr(sys, "platform", "freebsd14")   # no platform grabber
    from tests.test_input_service_instant_action import _svc
    svc, sent, _ = _svc(monkeypatch, queue_obj=q)
    bind(svc)
    return svc, sent


def _run(svc, q, events):
    for ev in events:
        q.put(ev)
    svc.start()
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline and not q.empty():
        time.sleep(0.005)
    time.sleep(0.05)
    svc.stop(wait=True)


def test_the_router_fires_it_when_no_line_is_open(monkeypatch):
    q = HookQueue()
    svc, sent = _router(monkeypatch, q)
    fired = []
    _run(svc, q, [("keydown", "Shift_L"),
                  ("hotkey", ("k", True, lambda: fired.append(1))),
                  ("keyup", "k"), ("keyup", "Shift_L")])
    assert fired == [1]
    assert [s for s in sent if s[2] in ("k", "K")] == []


def test_the_router_types_it_into_an_open_line(monkeypatch):
    q = HookQueue()
    svc, _ = _router(monkeypatch, q)
    sent = record_chat_delivery(monkeypatch, svc)
    fired = []
    _run(svc, q, [("keydown", "Return"), ("keyup", "Return"),
                  ("keydown", "Shift_L"),
                  ("hotkey", ("k", True, lambda: fired.append(1))),
                  ("keyup", "k"), ("keyup", "Shift_L")])
    assert fired == []
    # The ledger blocks a separate Shift down in an open line. Every
    # delivered tap carries Shift itself. The release still passes.
    assert sent == [(action, win, key, mods)
                    for action, key, mods in [
                        ("key", "Return", None),
                        ("key", "k", ["shift"]),
                        ("keyup", "Shift_L", None),
                        ("key", "Escape", None)]
                    for win in ("w2", "w3")]


def test_the_cleanup_drain_still_fires_it(monkeypatch):
    """The focus left the games before the router read the event: no line
    can be open there, so the hotkey fires."""
    q = HookQueue()
    svc, _ = _router(monkeypatch, q)
    svc.window_manager.active_window = "elsewhere"
    monkeypatch.setattr(svc, "should_send_input", lambda: False)
    fired = []
    _run(svc, q, [("hotkey", ("k", True, lambda: fired.append(1)))])
    assert fired == [1]
