"""The poll can publish another game before the GUI's focus slot runs."""
from concurrent.futures import ThreadPoolExecutor
import threading
import time
from types import SimpleNamespace

import pytest

from services.chat_ledger import KEYBOARD
from services.window_manager import WindowManager
from tests import test_grab_takes_over_native_presses as R
from tests.key_event_helpers import mark
from utils.held_key_registry import HoldKind


def publish(wm, window):
    wm._read_active = lambda: (window, False)
    wm._poll_active(time.monotonic())


@pytest.fixture
def rig(monkeypatch):
    svc, sent, _ = R.T._svc(monkeypatch)
    wm = svc.window_manager = WindowManager()
    wm.ttr_window_ids = R.WINDOWS.copy()
    publish(wm, "w1")
    svc._key_grabber = R._Grabber()
    svc._intended_ttr_strict = True
    svc._ttr_strict_supported = lambda: True
    svc._window_owner = lambda _: 42
    svc._key_phys_state = lambda _: True
    svc.running = True
    # Record only actual backend calls, after both ledger rules.
    monkeypatch.delattr(svc, "_send_via_backend")
    svc._xlib = SimpleNamespace(
        send_keydown=lambda w, k, **kw: sent.append(("down", w, k)) or True,
        send_keyup=lambda w, k, **kw: sent.append(("up", w, k)) or True)
    return svc, wm, sent


def interrupt(monkeypatch, target, method, dispatch, change):
    """Pause the router during a read while a second thread changes focus."""
    entered, resume = threading.Event(), threading.Event()
    read = getattr(target, method)

    def pause(*args):
        result = read(*args)
        if not entered.is_set():
            entered.set()
            assert resume.wait(5)
        return result

    with monkeypatch.context() as patch, ThreadPoolExecutor(2) as pool:
        patch.setattr(target, method, pause)
        router = pool.submit(dispatch)
        try:
            assert entered.wait(5)
            pool.submit(change).result(5)
        finally:
            resume.set()
        router.result(5)


@pytest.mark.parametrize("move", ["owner", "repeat", "slot", "away-and-back"])
def test_typed_letter_cannot_reach_the_old_line_after_focus_moved(monkeypatch, rig, move):
    svc, wm, sent = rig
    svc._ledger.open("w1", KEYBOARD, time.monotonic())
    mark(svc, "h", True)
    if move == "owner":
        interrupt(monkeypatch, svc, "_window_owner", lambda: svc._send_passthrough_to_focused("h"),
                  lambda: publish(wm, "w2"))
        assert not svc._focused_passthrough_sent
    else:
        svc._send_passthrough_to_focused("h")
        publish(wm, "w2")
        if move == "slot":
            svc._drain_focused_passthrough()
        elif move == "away-and-back":
            publish(wm, "w1")
        svc._fsm_repeat("h", R.ON, R.SET0, svc._movement_keys())
    svc._drain_focused_passthrough()
    assert sent == ([] if move == "owner" else [("down", "w1", "h"), ("up", "w1", "h")])


@pytest.mark.parametrize("path", ["native", "no hold", "restore"])
@pytest.mark.parametrize("change", ["focus", "focus and line", "line only"])
def test_takeover_drops_a_stale_grant_after_the_last_read(monkeypatch, rig, path, change):
    svc, wm, sent = rig
    R._press(svc, "Up", path == "restore")
    if path == "restore":
        R._recover(svc, monkeypatch)
        target, method = svc, "_owner_changed"
    elif path == "no hold":
        svc.release_all_keys()
        target, method = svc.holds, "acquire"
    else:
        target, method = svc, "_key_phys_state"
    previous = svc.holds.get("Up")
    sent.clear()

    def switch():
        if change == "line only":
            svc._ledger.open("w1", KEYBOARD, time.monotonic())
            return
        publish(wm, "w2")
        if change == "focus and line":
            assert svc.set_chat_line("w1", True)

    interrupt(monkeypatch, target, method, lambda: R._grant(svc), switch)
    assert not sent
    assert svc.holds.get("Up") == previous
    assert svc._press_marks["Up"] is (path == "restore")
    svc._dispatch_keyup("Up", R.ON, R.SET0)
    assert [s for s in sent if s[1] == "w1"] == (
        [("up", "w1", "Up")] if path == "restore" else [])


@pytest.mark.parametrize("change", ["focus", "ledger"])
def test_focus_repress_rechecks_a_line_after_preparation(monkeypatch, rig, change):
    svc, wm, sent = rig
    hold = svc._begin_hold("Up", HoldKind.MOVEMENT, time.monotonic())
    svc._repress_ready.put(("w1", [("Up", hold.pressed_at, "Up")]))
    if change == "focus":
        svc._ledger.open("w1", KEYBOARD, time.monotonic())
    else:
        publish(wm, "w2")

    def switch():
        if change == "focus":
            publish(wm, "w2")
        else:
            assert svc.set_chat_line("w1", True)

    interrupt(monkeypatch, svc, "_window_owner",
              lambda: svc._run_focus_moves(R.ON, R.SET0, R.WINDOWS), switch)
    assert sent == []


def test_focus_token_changes_only_on_a_move_or_stop(rig):
    _, wm, _ = rig
    first = wm.focus_token
    publish(wm, "w1")
    assert wm.focus_token is first
    publish(wm, "w2")
    second = wm.focus_token
    assert second is not first
    publish(wm, "w1")
    assert wm.focus_token is not first and wm.focus_token is not second
    last = wm.focus_token
    wm.stop()
    assert wm.focus_token is not last


def test_focus_churn_abandons_only_that_target_after_three_reads(rig, monkeypatch):
    from services import input_service
    svc, wm, sent = rig
    hold = svc._begin_hold("Up", HoldKind.MOVEMENT, time.monotonic())
    flips, trace = [], []
    check = svc._line_blocks

    def move(action, win):
        blocked = check(action, win)
        if win == "w1" and len(flips) < 5:
            flips.append(win)
            publish(wm, "w2" if len(flips) % 2 else "w1")
        return blocked

    monkeypatch.setattr(input_service.input_trace, "ENABLED", True)
    monkeypatch.setattr(input_service, "_itrace", lambda tag, line: trace.append(line))
    monkeypatch.setattr(svc, "_line_blocks", move)
    assert not svc._press_window(hold, "w1", "Up")
    assert len(flips) == 3
    assert len([s for s in trace if "changed three times" in s]) == 1
    assert svc._press_window(hold, "w3", "Up")
    svc._dispatch_keyup("Up", R.ON, R.SET0)
    assert sent == [("down", "w3", "Up"), ("up", "w3", "Up")]


@pytest.mark.parametrize("repeat", [False, True])
def test_other_line_does_not_swallow_focused_typing(monkeypatch, rig, repeat):
    svc, wm, sent = rig
    mark(svc, "h", True)
    if repeat:
        svc._send_passthrough_to_focused("h")
    method = "_line_blocks" if repeat else "_window_owner"

    def dispatch():
        if repeat:
            svc._fsm_repeat("h", R.ON, R.SET0, svc._movement_keys())
        else:
            svc._send_passthrough_to_focused("h")

    interrupt(monkeypatch, svc, method, dispatch,
              lambda: svc._ledger.open("w3", KEYBOARD, time.monotonic()))
    svc._release_focused_passthrough("h")
    svc._drain_focused_passthrough()
    assert sent == [("down", "w1", "h")] * (2 if repeat else 1) + [("up", "w1", "h")]


@pytest.mark.parametrize("path", ["native", "no hold", "restore"])
def test_other_line_does_not_cancel_the_grab(monkeypatch, rig, path):
    svc, wm, sent = rig
    R._press(svc, "Up", path == "restore")
    if path == "restore":
        R._recover(svc, monkeypatch)
        target, method = svc, "_owner_changed"
    elif path == "no hold":
        svc.release_all_keys()
        target, method = svc.holds, "acquire"
    else:
        target, method = svc, "_key_phys_state"
    sent.clear()
    interrupt(monkeypatch, target, method, lambda: R._grant(svc),
              lambda: svc._ledger.open("w3", KEYBOARD, time.monotonic()))
    assert svc._press_marks["Up"]
    svc._dispatch_keyup("Up", R.ON, R.SET0)
    assert [s for s in sent if s[1] == "w1"] == [("down", "w1", "Up"), ("up", "w1", "Up")]


def test_retry_does_not_replay_an_already_restored_press(monkeypatch, rig):
    svc, wm, sent = rig
    for key in ("Up", "Left"):
        R._press(svc, key, True)
    R._recover(svc, monkeypatch)
    sent.clear()
    check = svc._owner_changed

    def open_other_line(*args):
        if sent:
            svc._ledger.open("w3", KEYBOARD, time.monotonic())
        return check(*args)

    monkeypatch.setattr(svc, "_owner_changed", open_other_line)
    R._grant(svc)
    assert sorted(sent) == [("down", "w1", "Left"), ("down", "w1", "Up")]


@pytest.mark.parametrize("typed", [False, True])
def test_three_ledger_changes_stop_the_retry_without_naming_the_key(monkeypatch, rig, typed):
    from services import input_service
    svc, wm, sent = rig
    changes, logs = [], []
    if typed:
        mark(svc, "h", True)
        method = "_line_blocks"
    else:
        R._press(svc, "Up", False)
        method = "_key_phys_state"
    read = getattr(svc, method)

    def change(*args):
        result = read(*args)
        changes.append(1)
        if len(changes) < 6:
            if svc._ledger.is_open("w3"):
                svc._ledger.close("w3")
            else:
                svc._ledger.open("w3", KEYBOARD, time.monotonic())
        return result

    sent.clear()
    monkeypatch.setattr(input_service.input_trace, "ENABLED", True)
    monkeypatch.setattr(input_service, "_itrace", lambda tag, line: logs.append(line))
    monkeypatch.setattr(svc, method, change)
    if typed:
        svc._send_passthrough_to_focused("h")
    else:
        R._grant(svc)
    assert len(changes) == 3 and not sent
    assert logs.count("delivery skipped: chat lines changed three times") == 1


@pytest.mark.parametrize("action", [False, True])
def test_delivery_cannot_create_a_hold_for_a_missing_press(rig, action):
    svc, _, sent = rig
    with pytest.raises(AssertionError, match="requires a press"):
        if action:
            svc._send_action_keydown_to_bg("Up", R.ON, R.SET0)
        else:
            svc._send_logical_action_km("keydown", "Up", R.ON, R.SET0)
    assert not svc.holds.contains("Up") and not sent
    R._press(svc, "Up", True)
    assert ("down", "w1", "Up") in sent
