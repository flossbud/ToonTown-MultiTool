"""Windows: the keyboard hook reads the window in front at the key (security
audit area 3, note 5, and its residual).

The focus the hook acted on was the window manager's poll, read every
0.1 s: a bound key pressed in the next program within that time of leaving
a game was withheld from that program and routed to the toons. 6680a50 made
the hook read the window in front (one GetForegroundWindow) before it
withholds a key; on_press still queued that key by the poll, so the toons
got it too. Now the one read decides both: another program's key is never
withheld and never routed. No window in front (between two game windows)
and another game in front keep the poll's decision: nobody would get the key
natively, and a game would get it twice."""
from __future__ import annotations

import ctypes
import queue
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from services import key_events

from services.hotkey_manager import HotkeyManager, _WM_KEYDOWN, _WM_KEYUP

GAME_A, GAME_B, BROWSER = 1001, 1002, 5555
VK_W = 0x57


class _WM:
    active_window_id = str(GAME_A)

    def should_capture_input(self):
        return True                          # the poll still says game A

    def get_active_window(self):
        return str(GAME_A)

    def get_window_ids(self):
        return [str(GAME_A), str(GAME_B)]


class _Listener:
    def __init__(self):
        self.suppressed = 0

    def suppress_event(self):
        self.suppressed += 1


class _Key:
    def __init__(self, char):
        self.char = char


@pytest.fixture
def hook(monkeypatch):
    front = {"hwnd": GAME_A}
    reads = []

    def foreground():
        reads.append(front["hwnd"])
        return front["hwnd"]

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll",
                        SimpleNamespace(user32=SimpleNamespace(GetForegroundWindow=foreground)),
                        raising=False)
    decided = {"withhold": True}
    q: queue.Queue = queue.Queue()
    wm = MagicMock()                         # HotkeyManager connects its signals
    wm.should_capture_input.return_value = True
    wm.get_active_window.return_value = str(GAME_A)
    wm.get_window_ids.return_value = [str(GAME_A), str(GAME_B)]
    wm.active_window_id = str(GAME_A)
    hk = HotkeyManager(wm, q, suppress_predicate=lambda k: decided["withhold"],
                       vk_keysym_lookup=lambda vk: "w" if vk == VK_W else None)
    hk._async_key_down = lambda vk: False
    hk.listener = _Listener()
    return SimpleNamespace(hk=hk, q=q, front=front, decided=decided, reads=reads)


def _down(r):
    """One key-down of w as pynput delivers it: the filter, then on_press
    when the filter let it through."""
    before = r.hk.listener.suppressed
    r.hk._win32_event_filter(_WM_KEYDOWN, SimpleNamespace(vkCode=VK_W))
    if r.hk.listener.suppressed == before:
        r.hk.on_global_key_press(_Key("w"))


def _queued(r):
    out = []
    while not r.q.empty():
        out.append(key_events.take(r.q))
    return out


def test_a_key_typed_in_another_program_is_neither_withheld_nor_routed(hook):
    hook.front["hwnd"] = BROWSER
    _down(hook)
    assert hook.hk.listener.suppressed == 0          # the program gets it
    assert _queued(hook) == []                       # the toons do not


def test_its_repeats_are_not_routed_either(hook):
    hook.front["hwnd"] = BROWSER
    _down(hook)
    hook.front["hwnd"] = GAME_A                      # the read is the press's
    _down(hook)
    _down(hook)
    assert hook.hk.listener.suppressed == 0
    assert _queued(hook) == []


def test_one_read_of_the_window_in_front_per_press(hook):
    _down(hook)
    assert hook.reads == [GAME_A]


def test_the_game_the_poll_saw_in_front_still_has_its_keys_withheld(hook):
    _down(hook)
    assert hook.hk.listener.suppressed == 1
    assert _queued(hook) == [("keydown", "w", True)]


@pytest.mark.parametrize("front", [GAME_B, 0], ids=["another game", "no window"])
def test_another_game_or_no_window_in_front_keeps_the_poll_s_decision(hook, front):
    hook.front["hwnd"] = front
    _down(hook)
    assert hook.hk.listener.suppressed == 1
    assert _queued(hook) == [("keydown", "w", True)]


def test_a_key_the_grabber_does_not_withhold_is_routed_with_a_native_mark(hook):
    hook.decided["withhold"] = False
    _down(hook)
    assert hook.hk.listener.suppressed == 0
    assert _queued(hook) == [("keydown", "w", False)]


def test_a_press_keeps_its_decision_when_the_window_in_front_changes(hook):
    _down(hook)                                      # game A: withheld
    hook.front["hwnd"] = BROWSER
    _down(hook)                                      # its repeat
    hook.hk._win32_event_filter(_WM_KEYUP, SimpleNamespace(vkCode=VK_W))
    assert hook.hk.listener.suppressed == 3
    assert _queued(hook) == [("keydown", "w", True), ("keyrepeat", "w", True),
                             ("keyup", "w", True)]


def test_on_press_reads_the_flag_only_on_windows(hook, monkeypatch):
    hook.hk._win_press_elsewhere = True
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(hook.hk, "_press_mark", lambda normalized: False)
    hook.hk.on_global_key_press(_Key("w"))
    assert _queued(hook) == [("keydown", "w", False)]


def test_the_router_s_predicate_makes_no_read_of_its_own(monkeypatch):
    """The window in front is the hook's read, made before it asks the
    predicate: the predicate answers for the grabber alone."""
    from services.input_service import InputService
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll",
                        SimpleNamespace(user32=SimpleNamespace(
                            GetForegroundWindow=lambda: pytest.fail("a second read"))),
                        raising=False)
    settings = MagicMock()
    settings.get.side_effect = lambda key, default=None: default
    svc = InputService(window_manager=_WM(), get_enabled_toons=lambda: [True, True],
                       get_movement_modes=lambda: ["WASD", "WASD"],
                       get_event_queue_func=lambda: queue.Queue(), settings_manager=settings)
    svc._watchdog_stop.set()
    svc._key_grabber = SimpleNamespace(should_suppress=lambda k: True)
    assert svc._suppress_predicate("w") is True


@pytest.mark.parametrize("front", [BROWSER, GAME_A, GAME_B, 0])
def test_unbound_letter_uses_one_foreground_read_for_press_and_repeats(hook, front):
    hook.front["hwnd"] = front
    hook.hk._clock = lambda: 1.0
    for _ in range(3):
        hook.hk._win32_event_filter(_WM_KEYDOWN, SimpleNamespace(vkCode=0x48))
        hook.hk.on_global_key_press(_Key("h"))
        hook.front["hwnd"] = GAME_A if front == BROWSER else BROWSER
    assert hook.hk.listener.suppressed == 0
    assert _queued(hook) == ([] if front == BROWSER else [
        ("keydown", "h", False), ("keyrepeat", "h", False), ("keyrepeat", "h", False)])
    assert hook.reads == [front]


@pytest.fixture
def mac(monkeypatch):
    from tests.test_hotkey_manager_darwin import FakeQuartz, _event
    from tests.test_input_service_instant_action import _svc

    svc, sent, _ = _svc(monkeypatch, windows=("t1", "t2"), active="t1")
    monkeypatch.setattr(sys, "platform", "darwin")
    wm = _WM()
    wm.active_window_changed = MagicMock()
    hk = HotkeyManager(wm, queue.Queue(), suppress_predicate=lambda sym: sym == "Up",
                       fire_hotkeys=True)
    hk._darwin_game_pids = frozenset({GAME_A, GAME_B})
    q = FakeQuartz()
    hk._quartz_for_intercept = lambda: q
    k = SimpleNamespace(svc=svc, sent=sent, q=hk.key_event_queue, hk=hk)
    reads = []
    read = q.CGEventGetIntegerValueField

    def counted(event, field):
        if field == q.kCGEventTargetUnixProcessID:
            reads.append(event)
        return read(event, field)

    q.CGEventGetIntegerValueField = counted

    def feed(pid, *, key="h", repeat=False, down=True):
        kind = q.kCGEventKeyDown if down else q.kCGEventKeyUp
        code = {"Up": 0x7E, "h": 0x04}[key]
        event = _event(keycode=code, target_pid=pid, autorepeat=int(repeat))
        callback = k.hk.on_global_key_press if down else k.hk.on_global_key_release
        physical = _Key(key) if key == "h" else SimpleNamespace(name="up", char=None)
        listener = SimpleNamespace(_handle_message=lambda *_: callback(physical))
        k.hk._wrap_darwin_messages(listener)
        listener._handle_message(None, kind, event, None, False)
        return k.hk._darwin_intercept(kind, event) is None

    k.feed = feed
    k.reads = reads
    return k


@pytest.mark.parametrize("key", ["h", "Up"])
def test_darwin_a_foreign_press_during_a_stale_poll_reaches_no_toon(mac, key):
    import time

    assert not mac.feed(BROWSER, key=key)
    events = []
    while not mac.q.empty():
        kind, sym, withheld = key_events.take(mac.q)
        events.append((kind, sym, withheld))
        mac.svc._press_marks[sym] = withheld
        mac.svc._fsm_handle_keydown(sym, time.monotonic(), [True, True], [0, 0],
                                    mac.svc._movement_keys(), ["t1", "t2"])
    assert (events, mac.sent) == ([], [])
    assert not mac.hk._suppressed_down
    assert len(mac.reads) == 1


@pytest.mark.parametrize("target", [GAME_A, GAME_B, 0, None])
def test_darwin_one_read_keeps_the_game_or_unknown_target_decision(mac, target):
    assert mac.feed(target, key="Up")
    assert key_events.take(mac.q) == ("keydown", "Up", True)
    assert mac.feed(target, key="Up", down=False)
    assert key_events.take(mac.q) == ("keyup", "Up", True)
    assert len(mac.reads) == 1


def test_darwin_foreign_repeat_does_not_queue_or_lose_the_owed_release(mac):
    assert mac.feed(GAME_A, key="Up")
    assert key_events.take(mac.q) == ("keydown", "Up", True)
    assert mac.feed(BROWSER, key="Up", repeat=True)  # paired suppression
    assert mac.q.empty()
    assert mac.feed(BROWSER, key="Up", down=False)
    assert key_events.take(mac.q) == ("keyup", "Up", True)
    assert not mac.hk._suppressed_down


def test_darwin_our_own_hotkey_still_fires_without_a_router_event(mac):
    import os
    fired = []
    mac.hk._router_running = lambda: True
    mac.hk._hotkey_hook = lambda mods, keys: "test"
    mac.hk.hotkey_triggered.connect(fired.append)
    assert not mac.feed(os.getpid())
    assert fired == ["test"] and mac.q.empty()
    assert not mac.feed(BROWSER)
    assert fired == ["test"] and mac.q.empty()
