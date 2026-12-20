"""A Stop all between windows must leave no synthetic key down."""
from concurrent.futures import ThreadPoolExecutor, wait
import threading
import time

import pytest

from tests import test_grab_takes_over_native_presses as R


@pytest.mark.parametrize("key,target", [
    ("Up", "w1"), ("Up", "w2"), ("Control_L", "w2"), ("Insert", "w2"), ("h", "w1")])
def test_stop_while_one_send_is_in_flight(monkeypatch, key, target):
    svc, sent, _ = R.T._svc(monkeypatch)
    monkeypatch.setattr(svc, "_window_owner", lambda _: 42)
    entered, resume, stopping = threading.Event(), threading.Event(), threading.Event()
    send = svc._send_via_backend

    def block(action, win, sym, modifiers=None):
        if action == "keydown" and win == target:
            entered.set()
            assert resume.wait(5)
        send(action, win, sym, modifiers)

    real_release = svc.release_all_keys

    def stop():
        assert svc._routing_suspended
        stopping.set()
        real_release()

    monkeypatch.setattr(svc, "_send_via_backend", block)
    monkeypatch.setattr(svc, "release_all_keys", stop)
    with ThreadPoolExecutor(2) as pool:
        router = pool.submit(R._press, svc, key, True)
        try:
            assert entered.wait(5), sent
            gui = pool.submit(svc.set_routing_suspended, True)
            assert stopping.wait(5)
            wait([gui], timeout=.1)
        finally:
            resume.set()
        router.result(5)
        gui.result(5)
    before = sent.copy()
    svc._release_key(key, time.monotonic(), R.ON, R.SET0, svc._movement_keys())
    assert sent == before
    assert not svc.holds.contains(key)
    assert not svc._focused_passthrough_sent
    for win in R.WINDOWS:
        held = [act for act, w, k in sent if w == win and act != "key"]
        assert held == (["keydown", "keyup"] if win <= target else []), sent


def test_preparation_does_not_block_stop_and_cannot_resurrect_the_key(monkeypatch):
    svc, sent, _ = R.T._svc(monkeypatch)
    entered, resume = threading.Event(), threading.Event()
    binding = svc._toon_binding

    def block(*args):
        if threading.current_thread().name.startswith("router"):
            entered.set()
            assert resume.wait(5)
        return binding(*args)

    monkeypatch.setattr(svc, "_toon_binding", block)
    with ThreadPoolExecutor(1, thread_name_prefix="router") as pool:
        router = pool.submit(R._press, svc, "Up", True)
        try:
            assert entered.wait(5)
            svc.set_routing_suspended(True)
        finally:
            resume.set()
        router.result(5)
    assert not sent and not svc.holds.contains("Up")


def test_xdotool_late_down_is_paired_even_when_stop_has_already_returned(monkeypatch):
    import sys
    monkeypatch.setattr(sys, "platform", "linux")
    svc, _, _ = R.T._svc(monkeypatch)
    monkeypatch.delattr(svc, "_send_via_backend")
    svc._xlib = None
    svc._xlib_backend_failed = False
    calls = []
    entered, resume = threading.Event(), threading.Event()

    def run(cmd):
        if cmd[1] == "keydown":
            entered.set()
            assert resume.wait(5)
        calls.append((cmd[1], cmd[3]))
        return True

    monkeypatch.setattr(svc, "_safe_run", run)
    with ThreadPoolExecutor(1) as pool:
        router = pool.submit(R._press, svc, "Up", True)
        try:
            assert entered.wait(5)
            svc.set_routing_suspended(True)
        finally:
            resume.set()
        router.result(5)
    assert calls[-2:] == [("keydown", "w1"), ("keyup", "w1")]
    assert all(w == "w1" for _, w in calls)
    assert not svc.holds.contains("Up")


@pytest.mark.parametrize("opened_during_wait", [True, False])
def test_recheck_the_background_line_if_the_gui_changed_it(monkeypatch, opened_during_wait):
    svc, sent, _ = R.T._svc(monkeypatch)
    svc.running = True
    if not opened_during_wait:
        assert svc.set_chat_line("w2", True)
    decided, resume = threading.Event(), threading.Event()
    check = svc._line_blocks

    def pause(action, win):
        blocked = check(action, win)
        if win == "w2" and not decided.is_set():
            decided.set()
            assert resume.wait(5)
        return blocked

    monkeypatch.setattr(svc, "_line_blocks", pause)
    with ThreadPoolExecutor(1) as pool:
        router = pool.submit(R._press, svc, "Up", True)
        try:
            assert decided.wait(5)
            assert svc.set_chat_line("w2", opened_during_wait)
        finally:
            resume.set()
        router.result(5)
    assert (("keydown", "w2", "Up") in sent) == (not opened_during_wait)
    assert ("keydown", "w3", "Up") in sent
    svc._dispatch_keyup("Up", R.ON, R.SET0)
    assert sent.count(("keyup", "w2", "Up")) == 1


def test_three_line_changes_abandon_only_that_window_once(monkeypatch):
    from services import input_service
    svc, sent, _ = R.T._svc(monkeypatch)
    svc.running = True
    check = svc._line_blocks
    checks, trace = [], []

    def toggle(action, win):
        blocked = check(action, win)
        if win == "w2" and len(checks) < 6:
            checks.append(blocked)
            svc.set_chat_line("w2", not blocked)
        return blocked

    monkeypatch.setattr(svc, "_line_blocks", toggle)
    monkeypatch.setattr(input_service, "_ITRACE", True)
    monkeypatch.setattr(input_service, "_itrace", lambda tag, line: trace.append(line))
    R._press(svc, "Up", True)
    assert checks == [False, True, False]
    assert len([t for t in trace if "chat lines changed three times" in t]) == 1
    assert sent == [("keydown", "w1", "Up"), ("keydown", "w3", "Up")]


def test_xdotool_drain_of_typed_keys_leaves_a_walk_alone(monkeypatch):
    import sys
    monkeypatch.setattr(sys, "platform", "linux")
    svc, _, _ = R.T._svc(monkeypatch)
    monkeypatch.delattr(svc, "_send_via_backend")
    svc._xlib = None
    svc._xlib_backend_failed = False
    calls = []

    def run(cmd):
        assert not svc._hold_lock._is_owned()
        calls.append((cmd[1], cmd[3]))
        if cmd[1] == "keydown":
            svc._drain_focused_passthrough()
        return True

    monkeypatch.setattr(svc, "_safe_run", run)
    R._press(svc, "Up", True)
    assert calls == [("keydown", w) for w in R.WINDOWS]
    svc.set_routing_suspended(True)
    assert calls[3:] == [("keyup", w) for w in R.WINDOWS]


def test_only_the_prepared_wine_send_holds_the_lock(monkeypatch):
    import sys
    from utils import wine_input_bridge
    monkeypatch.setattr(sys, "platform", "linux")
    svc, _, _ = R.T._svc(monkeypatch, games={w: "cc" for w in R.WINDOWS})
    monkeypatch.delattr(svc, "_send_via_backend")
    calls = []

    class Bridge:
        def send_prepared(self, op, index, keysym, active):
            calls.append((op, index, svc._hold_lock._is_owned()))
            return True

    def prepare(win, wins):
        calls.append(("prepare", wins.index(win), svc._hold_lock._is_owned()))
        return Bridge(), wins.index(win), 0

    monkeypatch.setattr(wine_input_bridge, "prepare_window", prepare)
    from utils.held_key_registry import HoldKind
    press = svc._begin_hold("Up", HoldKind.MOVEMENT, time.monotonic())
    svc._press_window(press, "w2", "Up")
    svc.set_routing_suspended(True)
    assert calls == [("prepare", 1, False), ("down", 1, True),
                     ("prepare", 1, False), ("up", 1, True)]
