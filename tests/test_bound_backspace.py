"""A BackSpace that a keyset binds (a player's Perform Action) is that action
outside a chat line, and a chat edit inside one.

The state machine used to class every BackSpace EDIT outside a capture,
bound or not. On Windows and macOS the hook withholds every bound key, and
the EDIT branch sends the focused game nothing there: the player's Perform
Action on BackSpace reached it neither natively nor from the router.

Harness: services/chat_fsm.py alone, and InputService as in
tests/test_input_service_instant_action.py with the macOS grabber (a
non-exclusive hook; Windows' has the same shape) installed for a TTR toon.
"""

import queue
import time

import pytest

from services.chat_fsm import ChatCtx, ChatFsm, ChatFsmConfig, ChatState, KeyClass
from tests import test_input_service_instant_action as T
from tests.key_event_helpers import mark

CFG = ChatFsmConfig()
BOUND = frozenset({"w", "a", "s", "d", "space", "g", "t", "BackSpace"})


def ctx(bound=BOUND):
    return ChatCtx(bound_keys=bound, mode_b=False)


def _open(fsm, c, t=10.0):
    fsm.on_keydown("Return", t, c)
    fsm.on_keyup("Return", t + 0.05, c)
    assert fsm.state is ChatState.CAPTURE
    return t + 0.1


# ── the state machine ──────────────────────────────────────────────────────

def test_a_bound_backspace_outside_a_line_is_its_action():
    fsm, c = ChatFsm(), ctx()
    d = fsm.on_keydown("BackSpace", 10.0, c)
    assert d.kind is KeyClass.MOVEMENT and d.transitions == ()


def test_a_bound_backspace_is_no_typing_evidence():
    """Two pies within a second are no burst: the gate stays routing."""
    fsm, c = ChatFsm(), ctx()
    for t in (10.0, 10.3, 10.6):
        fsm.on_keydown("BackSpace", t, c)
        fsm.on_keyup("BackSpace", t + 0.05, c)
    assert fsm.state is ChatState.ROUTE
    # And no composition context: the next Enter opens a line, not sends one.
    assert fsm.on_keydown("Return", 11.0, c).kind is KeyClass.CHORD_OPEN


def test_after_a_letter_a_bound_backspace_is_still_its_action():
    """No second meaning during play: an unbound letter, then a pie."""
    fsm, c = ChatFsm(), ctx()
    fsm.on_keydown("k", 10.0, c)
    fsm.on_keyup("k", 10.05, c)
    assert fsm.on_keydown("BackSpace", 10.3, c).kind is KeyClass.MOVEMENT
    assert fsm.state is ChatState.ROUTE


def test_an_unbound_backspace_is_unchanged():
    fsm, c = ChatFsm(), ctx(BOUND - {"BackSpace"})
    assert fsm.on_keydown("BackSpace", 10.0, c).kind is KeyClass.EDIT


def test_in_a_line_a_bound_backspace_edits_it():
    fsm, c = ChatFsm(), ctx()
    t = _open(fsm, c)
    assert fsm.on_keydown("BackSpace", t, c).kind is KeyClass.EDIT


def test_a_bound_backspace_held_in_a_line_never_ends_it():
    """Held to delete a word: its repeats are the keyboard's, the line stays."""
    fsm, c = ChatFsm(), ctx()
    t = _open(fsm, c)
    fsm.on_keydown("BackSpace", t, c)
    for dt in (0.5, CFG.t_demote + 0.01, 2.0):
        r = fsm.on_tick(t + dt, c)
        assert not any(tr.cause.startswith("demote") for tr in r.transitions), dt
    assert fsm.state is ChatState.CAPTURE


def test_a_bound_walk_key_held_in_a_line_still_ends_it():
    """The rule BackSpace leaves is still there for the keys it is for."""
    fsm, c = ChatFsm(), ctx()
    t = _open(fsm, c)
    fsm.on_keydown("w", t, c)
    causes = [tr.cause for tr in fsm.on_tick(t + CFG.t_demote + 0.01, c).transitions]
    assert causes == ["demote_hold"]


# ── the router, a non-exclusive hook ───────────────────────────────────────

SET0 = {"forward": "w", "reverse": "s", "left": "a", "right": "d",
        "jump": "space", "gags": "g", "tasks": "t", "book": "Alt_L",
        "map": "Shift_L", "action": "BackSpace"}


@pytest.fixture
def mac(monkeypatch):
    """Three TTR toons on the Default set (Perform Action on BackSpace), the
    first focused, strict separation on, the macOS grabber installed."""
    from utils.macos_movement_grabber import MacOSMovementKeyGrabber

    def make(instant):
        monkeypatch.setattr(T, "SETS", {"cc": T.SETS["cc"], "ttr": [SET0]})
        svc, sent, _ = T._svc(monkeypatch, instant=instant, queue_obj=queue.Queue())
        svc.settings_manager.get = lambda k, d=None: d
        g = MacOSMovementKeyGrabber()
        g._should_consume = svc._should_consume_grabbed_key
        g._on_grabs_changed = svc._on_grabs_changed
        svc._key_grabber = g
        svc._redecide("test")
        assert svc._strict_ttr_active()
        assert svc._suppress_predicate("BackSpace")       # the hook withholds it
        return svc, sent

    return make


def _press(svc, key="BackSpace", repeats=0, t=None):
    """A press the hook withheld (it is bound, strict separation is on)."""
    t = time.monotonic() if t is None else t
    mark(svc, key, svc._suppress_predicate(key))
    args = ([True] * 3, [0] * 3, svc._movement_keys(), ["w1", "w2", "w3"])
    dec = svc._fsm_handle_keydown(key, t, *args)
    for i in range(repeats):            # the keyboard's auto-repeat
        svc._fsm_handle_keydown(key, t + 0.5 + 0.033 * i, *args)
    return dec


def _release(svc, key="BackSpace", t=None):
    t = time.monotonic() if t is None else t
    svc._release_key(key, t, [True] * 3, [0] * 3, svc._movement_keys())


def test_instant_action_on_every_toon_gets_one_tap_the_focused_one_too(mac):
    svc, sent = mac([True, True, True])
    dec = _press(svc, repeats=12)
    assert dec.kind is KeyClass.MOVEMENT
    assert sorted(sent) == [("key", "w1", "BackSpace"), ("key", "w2", "BackSpace"),
                            ("key", "w3", "BackSpace")]
    sent.clear()
    _release(svc)
    assert sent == []                       # nothing at the release


def test_instant_action_off_the_key_is_held_from_the_press_to_the_release(mac):
    """A pie charges while the key is held: down at the press, up at the
    release, no repeats sent; the background toons alike in Focused-only."""
    svc, sent = mac([False, False, False])
    _press(svc, repeats=12)
    assert sorted(sent) == [("keydown", "w1", "BackSpace"), ("keydown", "w2", "BackSpace"),
                            ("keydown", "w3", "BackSpace")]
    sent.clear()
    _release(svc)
    assert sorted(sent) == [("keyup", "w1", "BackSpace"), ("keyup", "w2", "BackSpace"),
                            ("keyup", "w3", "BackSpace")]


def test_each_toon_follows_its_own_instant_flag(mac):
    svc, sent = mac([False, True, False])
    _press(svc, repeats=3)
    assert sorted(sent) == [("key", "w2", "BackSpace"), ("keydown", "w1", "BackSpace"),
                            ("keydown", "w3", "BackSpace")]


def test_a_backspace_held_in_a_line_sends_no_key_up_after_it(mac):
    """In a line it edits; the line closing while it is held does not turn
    its release into a key-up for every toon that binds it."""
    svc, sent = mac([False, False, False])
    svc.global_chat_active = True
    assert _press(svc).kind is KeyClass.EDIT
    svc.global_chat_active = False
    sent.clear()
    _release(svc)
    assert [s for s in sent if s[0] == "keyup"] == []


def test_the_run_loop_names_the_rule(monkeypatch):
    from PySide6.QtCore import Qt

    from services.input_service import BOUND_BACKSPACE_STAMP, InputService
    monkeypatch.setenv("TTMT_CHAT_FSM", "1")
    svc = InputService(
        window_manager=T._FakeWindowManager(window_ids=["w1"], active_window="w1"),
        get_enabled_toons=lambda: [True],
        get_movement_modes=lambda: ["both"],
        get_event_queue_func=lambda: queue.Queue(),
        settings_manager=None,
    )
    logs = []
    svc.input_log.connect(logs.append, Qt.ConnectionType.DirectConnection)
    try:
        svc.start()
        end = time.monotonic() + 3
        while BOUND_BACKSPACE_STAMP not in logs and time.monotonic() < end:
            time.sleep(0.01)
    finally:
        svc.stop(wait=True)
    assert BOUND_BACKSPACE_STAMP == "[Input] a bound BackSpace is its action outside a chat line"
    assert BOUND_BACKSPACE_STAMP in logs
