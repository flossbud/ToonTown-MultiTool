"""The X11 grab taken while a key is held natively (item 1, ruled 2026-12-14).

Taking the route_all keyboard grab sends the game in front FocusOut(Grab),
and its engine releases every key it held. A press it had natively (the
hook's mark: not withheld) was never sent by the router, so nothing would
deliver it again: the toon stopped (case G "chat closes, Up held"; slice 2's
0-5 ms window between the listener and the grab).

When the grab is granted the router takes those presses over: their mark
turns withheld; the walk directions and jump (REPRESS_ACTIONS) are pressed
again in that window, recorded so the release pairs; no other key is pressed
again (a one-shot the game dropped is not fired twice), and its release
sends that window nothing.
"""
import threading
import time

import pytest

from services.chat_fsm import KeyClass, KeyDecision
from tests import test_input_service_instant_action as T
from tests.key_event_helpers import mark

WINDOWS = ["w1", "w2", "w3"]
ON = [True] * 3
SET0 = [0] * 3


class _Grabber:
    def __init__(self, takes=True):
        self.takes = takes
        self.recovery = None

    def take_recovery_epoch(self):
        epoch, self.recovery = self.recovery, None
        return epoch

    def takes_the_keyboard(self):
        return self.takes


@pytest.fixture
def svc(monkeypatch):
    s, sent, _ = T._svc(monkeypatch)
    s._sent_log = sent
    s._intended_ttr_strict = True
    monkeypatch.setattr(s, "_ttr_strict_supported", lambda: True)
    s._key_grabber = _Grabber()
    return s


def _press(svc, key, withheld):
    """A fresh key-down as the run loop takes it: the hook's mark and the
    window in front, then the chat gate's dispatch."""
    mark(svc, key, withheld)
    svc._press_focus[key] = str(svc.window_manager.get_active_window())
    svc._fsm_handle_keydown(key, time.monotonic(), ON, SET0, svc._movement_keys(), WINDOWS)


def _grant(svc):
    svc._on_grabs_changed("arrows")
    svc._run_grab_takeovers(ON, SET0, WINDOWS)


def _to(svc, win):
    return [s for s in svc._sent_log if s[1] == win]


def test_a_native_walk_key_is_pressed_again_in_the_focused_game_and_released_once(svc):
    _press(svc, "Up", False)
    assert _to(svc, "w1") == []                     # it had the key natively
    _grant(svc)
    assert _to(svc, "w1") == [("keydown", "w1", "Up")]
    assert svc._press_withheld("Up")
    svc._dispatch_keyup("Up", ON, SET0)
    assert _to(svc, "w1") == [("keydown", "w1", "Up"), ("keyup", "w1", "Up")]
    assert _to(svc, "w2") == [("keydown", "w2", "Up"), ("keyup", "w2", "Up")]


def test_a_native_one_shot_is_not_fired_again_and_its_release_sends_the_game_nothing(svc):
    _press(svc, "Delete", False)                    # Perform Action in set 0
    _grant(svc)
    assert _to(svc, "w1") == []
    assert svc._press_withheld("Delete")
    svc._dispatch_keyup("Delete", ON, SET0)
    assert _to(svc, "w1") == []


def test_a_withheld_key_is_left_as_it_is(svc):
    _press(svc, "Up", True)
    assert _to(svc, "w1") == [("keydown", "w1", "Up")]
    _grant(svc)
    assert _to(svc, "w1") == [("keydown", "w1", "Up")]   # no second key-down
    svc._dispatch_keyup("Up", ON, SET0)
    assert _to(svc, "w1") == [("keydown", "w1", "Up"), ("keyup", "w1", "Up")]


def test_no_key_held_sends_nothing(svc):
    _grant(svc)
    assert svc._sent_log == []


def test_a_key_the_window_did_not_have_at_its_press_is_not_pressed_there(svc, monkeypatch):
    """A key pressed natively in another window and held across a focus
    move: the window now in front never had it (case C), so it gets none."""
    _press(svc, "Up", False)
    monkeypatch.setattr(svc.window_manager, "get_active_window", lambda: "w2", raising=False)
    _grant(svc)
    assert [s for s in svc._sent_log if s[0] == "keydown" and s[1] == "w2"] == [
        ("keydown", "w2", "Up")]                    # only its own background send
    assert _to(svc, "w1") == []


def test_a_walk_key_held_through_a_chat_line_is_pressed_again_when_it_closes(svc, monkeypatch):
    """Case G, chat closes with Up held: in the line Up is a caret key (kept
    from the other toons, no hold); the game walks on it natively. The line
    closes, the app takes the keyboard back, the game drops Up: the focused
    toon gets it again and keeps walking, its release one key-up. The other
    toons get nothing (a close is not a demote)."""
    monkeypatch.setattr(svc._chat_fsm, "on_keydown",
                        lambda k, now, ctx: KeyDecision(kind=KeyClass.TYPING))
    svc.global_chat_active = True
    _press(svc, "Up", False)
    assert "Up" in svc.bg_typing_held and not svc.holds.contains("Up")
    svc.global_chat_active = False                  # the line is sent
    _grant(svc)
    assert _to(svc, "w1") == [("keydown", "w1", "Up")]
    assert "Up" not in svc.bg_typing_held
    svc._dispatch_keyup("Up", ON, SET0)
    assert _to(svc, "w1") == [("keydown", "w1", "Up"), ("keyup", "w1", "Up")]
    assert _to(svc, "w2") == [] and _to(svc, "w3") == []


def test_a_line_key_that_is_not_a_walk_key_is_not_pressed_again(svc, monkeypatch):
    monkeypatch.setattr(svc._chat_fsm, "on_keydown",
                        lambda k, now, ctx: KeyDecision(kind=KeyClass.TYPING))
    svc.global_chat_active = True
    _press(svc, "h", False)
    svc.global_chat_active = False
    _grant(svc)
    assert _to(svc, "w1") == []
    assert not svc.holds.contains("h")


def test_a_key_already_released_is_not_pressed_again(svc, monkeypatch):
    _press(svc, "Up", False)
    monkeypatch.setattr(svc, "_key_phys_state", lambda key: False)
    _grant(svc)
    assert _to(svc, "w1") == []


def test_a_grab_that_does_not_take_the_keyboard_takes_nothing_over(svc):
    svc._key_grabber = _Grabber(takes=False)        # a passive grab, or Windows / macOS
    _press(svc, "Up", False)
    _grant(svc)
    assert _to(svc, "w1") == []
    assert not svc._press_withheld("Up")


def test_nothing_is_pressed_again_while_a_chat_line_is_open(svc, monkeypatch):
    _press(svc, "Up", False)
    monkeypatch.setattr(svc, "_line_open", lambda: True)
    _grant(svc)
    assert _to(svc, "w1") == []


@pytest.mark.parametrize("read, should_repress", [(None, False), (False, False), (True, True)])
@pytest.mark.parametrize("focus_signal", [True, False])
def test_before_focus_loss_a_native_caret_key_needs_positive_evidence(
        svc, monkeypatch, read, should_repress, focus_signal):
    monkeypatch.setattr(svc._chat_fsm, "on_keydown",
                        lambda *_: KeyDecision(kind=KeyClass.TYPING))
    _press(svc, "Up", False)
    assert not svc.holds.contains("Up")
    if focus_signal:
        svc._modifier_focus("other")
        svc._modifier_focus("w1")
    else:
        svc._focus_left_the_games()
    assert svc._press_marks["Up"] is False and svc._press_focus["Up"] == "w1"
    monkeypatch.setattr(svc, "_key_phys_state", lambda _: read)
    _grant(svc)
    _grant(svc)
    assert _to(svc, "w1") == ([("keydown", "w1", "Up")] if should_repress else [])


@pytest.mark.parametrize("before_return", [True, False])
def test_a_paused_router_uses_queue_order_for_native_presses(svc, monkeypatch, before_return):
    import queue
    from tests.key_event_helpers import put

    q = queue.Queue()
    svc.get_event_queue = lambda: q
    monkeypatch.setattr(svc._chat_fsm, "on_keydown",
                        lambda *_: KeyDecision(kind=KeyClass.TYPING))
    monkeypatch.setattr(svc, "_key_phys_state", lambda _: None)
    monkeypatch.setattr(svc, "_start_key_grabber", lambda: None)
    if before_return:
        put(q, "keydown", "Up", False)
    svc._modifier_focus("other")
    svc._modifier_focus("w1")
    if not before_return:
        put(q, "keydown", "Up", False)
    T._drive(svc, q, [])
    # _drive has stopped its thread. This test drives the next router pass here.
    svc.thread = threading.current_thread()
    assert svc._press_marks["Up"] is False and not svc.holds.contains("Up")
    _grant(svc)
    assert _to(svc, "w1") == ([] if before_return else [("keydown", "w1", "Up")])


@pytest.mark.parametrize("take_over", [False, True])
def test_drain_releases_only_the_other_toons_for_a_native_walk_key(svc, take_over):
    _press(svc, "Up", False)
    assert svc.holds.contains("Up")
    svc._drain_all_held(ON, SET0)
    assert not svc.holds.contains("Up")
    assert svc._press_marks == {"Up": False}
    assert svc._press_focus == {"Up": "w1"}
    assert not _to(svc, "w1")
    if take_over:
        _grant(svc)
        assert svc._press_withheld("Up")
        assert svc.holds.contains("Up")
    svc._release_key("Up", time.monotonic(), ON, SET0, svc._movement_keys())
    assert not svc._press_marks and not svc._press_focus and not svc.holds.contains("Up")
    for win in WINDOWS:
        pair = [("keydown", win, "Up"), ("keyup", win, "Up")]
        assert _to(svc, win) == (pair if take_over or win != "w1" else [])


@pytest.mark.parametrize("read", [None, False, True])
def test_grab_after_routing_suspension_requires_a_positive_read(svc, monkeypatch, read):
    _press(svc, "Up", False)
    svc.set_routing_suspended(True)
    assert not svc.holds.contains("Up") and svc._press_marks["Up"] is False
    svc.set_routing_suspended(False)
    monkeypatch.setattr(svc, "_key_phys_state", lambda _: read)
    _grant(svc)
    assert _to(svc, "w1") == ([("keydown", "w1", "Up")] if read else [])


def _recover(svc, monkeypatch):
    svc._key_grabber.authorized_epoch = 1.
    svc._on_grabs_changed(None)
    monkeypatch.setattr(svc.window_manager, "focus_read_since", lambda epoch: True, raising=False)
    monkeypatch.setattr(svc, "_routing_decision", lambda wid: None)
    monkeypatch.setattr(svc, "_apply_routing", lambda *args: None)
    svc._on_x11_heartbeat(time.monotonic())
    svc._key_grabber.recovery = svc._key_grabber.authorized_epoch
    # A refusal must not consume the pending recovery.
    svc._on_grabs_changed(None)


@pytest.mark.parametrize("native_repeat", [False, True])
def test_recovery_restores_a_withheld_walk_only_in_front_and_pairs_once(svc, monkeypatch, native_repeat):
    _press(svc, "Up", True)
    _recover(svc, monkeypatch)
    if native_repeat:
        svc._press_marks["Up"] = False
    monkeypatch.setattr(svc, "_key_phys_state", lambda key: True)
    _grant(svc)
    _grant(svc)  # another notification for the same grant
    svc._dispatch_keyup("Up", ON, SET0)
    assert _to(svc, "w1") == [("keydown", "w1", "Up")] * 2 + [("keyup", "w1", "Up")]
    for win in WINDOWS[1:]:
        assert _to(svc, win) == [("keydown", win, "Up"), ("keyup", win, "Up")]


@pytest.mark.parametrize("skip", ["up", "unknown", "gone", "reused", "chat", "disabled",
                                  "action", "new", "unlisted", "moved", "no send"])
def test_recovery_cannot_replay_other_keys_or_windows(svc, monkeypatch, skip):
    monkeypatch.setattr(svc, "_window_owner", lambda win: 42)
    key = "Delete" if skip == "action" else "Up"
    if skip == "new":
        _recover(svc, monkeypatch)
    _press(svc, key, True)
    if skip != "new":
        _recover(svc, monkeypatch)
    if skip == "no send":
        svc.holds.remove_send(key, ("w1", key))
    if skip == "moved":
        monkeypatch.setattr(svc.window_manager, "get_active_window", lambda: "w2")
    if skip in ("gone", "reused"):
        monkeypatch.setattr(svc, "_window_owner", lambda win: None if skip == "gone" else 43)
    monkeypatch.setattr(svc, "_key_phys_state", lambda k: {"up": False, "unknown": None}.get(skip, True))
    svc.global_chat_active = skip == "chat"
    svc._sent_log.clear()
    svc._on_grabs_changed("arrows")
    svc._run_grab_takeovers([skip != "disabled", True, True], SET0,
                            WINDOWS[1:] if skip == "unlisted" else WINDOWS)
    assert svc._sent_log == []


@pytest.mark.parametrize("path", ["restore", "native", "native with hold"])
def test_stop_during_takeover_leaves_no_unpaired_down(svc, monkeypatch, path):
    """The GUI arrives while the router is about to send to the front."""
    from concurrent.futures import ThreadPoolExecutor, wait
    monkeypatch.setattr(svc, "_window_owner", lambda w: 42)
    monkeypatch.setattr(svc, "_key_phys_state", lambda k: True)
    _press(svc, "Up", path == "restore")
    if path == "restore":
        _recover(svc, monkeypatch)
    elif path == "native":
        svc.release_all_keys()
    entered, resume, stopping = threading.Event(), threading.Event(), threading.Event()
    send = svc._send_via_backend

    def pause(action, win, key):
        if action == "keydown" and win == "w1":
            entered.set()
            assert resume.wait(5)
        send(action, win, key)

    def stop():
        stopping.set()
        svc.set_routing_suspended(True)

    monkeypatch.setattr(svc, "_send_via_backend", pause)
    with ThreadPoolExecutor(2) as pool:
        router = pool.submit(_grant, svc)
        try:
            assert entered.wait(5)
            gui = pool.submit(stop)
            assert stopping.wait(5)
            wait([gui], timeout=.1)
        finally:
            resume.set()
        router.result(5)
        gui.result(5)
    assert not svc.holds.contains("Up")
    assert _to(svc, "w1")[-1] == ("keyup", "w1", "Up")
    assert _to(svc, "w1").count(("keyup", "w1", "Up")) == 1
    sent = svc._sent_log.copy()
    svc._dispatch_keyup("Up", ON, SET0)
    assert svc._sent_log == sent


@pytest.mark.parametrize("path", ["restore", "native"])
def test_reentrant_drain_invalidates_a_takeover_in_progress(svc, monkeypatch, path):
    monkeypatch.setattr(svc, "_window_owner", lambda w: 42)
    monkeypatch.setattr(svc, "_key_phys_state", lambda k: True)
    _press(svc, "Up", path == "restore")
    if path == "restore":
        _recover(svc, monkeypatch)
        target, name = svc, "_owner_changed"
    else:
        svc.release_all_keys()
        target, name = svc.holds, "acquire"
    call = getattr(target, name)

    def drain(*args):
        result = call(*args)
        svc.release_all_keys()
        return result

    monkeypatch.setattr(target, name, drain)
    _grant(svc)
    assert not svc.holds.contains("Up")
    assert not _to(svc, "w1") or _to(svc, "w1")[-1][0] == "keyup"


@pytest.mark.parametrize("cause", ["stop", "lost", "failed"])
def test_queued_grant_is_rechecked_before_converting_the_native_mark(svc, monkeypatch, cause):
    monkeypatch.setattr(svc, "_key_phys_state", lambda k: True)
    _press(svc, "Up", False)
    svc._on_grabs_changed("arrows")
    if cause == "stop":
        svc.set_routing_suspended(True)
    elif cause == "failed":
        svc._router_failure = "stuck"
    else:
        svc._on_grabs_changed(None)
    svc._run_grab_takeovers(ON, SET0, WINDOWS)
    assert not _to(svc, "w1")
    assert svc._press_marks["Up"] is False


def test_no_session_read_or_reporting_under_hold_lock(svc, monkeypatch):
    """A GUI drain may wait for delivery but never for a logger or session."""
    pytest.importorskip("Xlib")
    from utils import xlib_backend
    from utils.game_registry import GameRegistry
    from unittest.mock import MagicMock

    def outside():
        assert not svc._hold_lock._is_owned()
        return True

    def send(*_):
        assert svc._hold_lock._is_owned()
        xlib_backend._report("test error")
        return False

    def read():
        outside()
        return {"ttr": {0}}

    reports = []
    svc.get_sets_in_use = read
    svc._xlib = MagicMock()
    svc._xlib.send_keydown.side_effect = svc._xlib.send_keyup.side_effect = send
    svc._xlib.window_owner.return_value = 42
    svc._xlib.key_physically_down.return_value = True
    registry = GameRegistry.instance()
    monkeypatch.setattr(GameRegistry, "instance", lambda: registry)
    monkeypatch.setattr(registry, "get_game_for_window", lambda _: outside() and "ttr")
    monkeypatch.setattr(xlib_backend, "print",
                        lambda *a, **kw: reports.append(("log", outside())), raising=False)
    monkeypatch.setattr(svc.window_manager, "assign_windows",
                        lambda: reports.append(("rescan", outside())))
    monkeypatch.delattr(svc, "_send_via_backend")
    mark(svc, "Up", False)
    svc._press_focus["Up"] = "w1"
    _grant(svc)
    svc.release_all_keys()
    assert reports == [("log", True), ("rescan", True)] * 2


def test_stop_wins_while_the_takeover_checks_the_binding(svc, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    _press(svc, "Up", False)
    entered, resume = threading.Event(), threading.Event()
    binding = svc._toon_binding

    def delayed(*args):
        assert not svc._hold_lock._is_owned()
        entered.set()
        assert resume.wait(5)
        return binding(*args)

    monkeypatch.setattr(svc, "_toon_binding", delayed)
    with ThreadPoolExecutor(1) as pool:
        router = pool.submit(_grant, svc)
        try:
            assert entered.wait(5)
            svc.set_routing_suspended(True)
        finally:
            resume.set()
        router.result(5)
    assert not _to(svc, "w1") and not svc.holds.contains("Up")
    assert svc._press_marks["Up"] is False
