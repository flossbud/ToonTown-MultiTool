"""Keys pressed while a window of MultiTool's has the focus move no toon
(the player's choice), on every platform: only a listed game window in
front routes. Each platform reads "ours in front" its own way: macOS reads
the focus as None (only game windows have ids there) with the frontmost
process ours, Windows reads our own window, Linux the window id saved for
the app. And the chat gate's window when a capture starts with the focus
reading None (macOS): what is typed reaches the mirrored lines, as with the
app's own window id (the audit's ledger defect)."""
from __future__ import annotations

import queue
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from services.chat_fsm import ChatState
from tests.key_event_helpers import HookQueue, bind
from tests.test_chat_ledger import FakeX, _args, _key, rig  # noqa: F401  (rig: the fixture)

OURS = "555"            # the app's own window, never listed


# ── the rule, per platform reading ───────────────────────────────────────

def _bare(active, ids=("1001", "1002"), self_active=False, saved=None):
    from services.input_service import InputService
    svc = InputService.__new__(InputService)
    svc.window_manager = SimpleNamespace(get_active_window=lambda: active,
                                         get_window_ids=lambda: list(ids),
                                         is_multitool_active=lambda: self_active)
    svc.settings_manager = SimpleNamespace(
        get=lambda k, d=None: saved if k == "multitool_window_id" else d)
    svc._text_focus = None
    return svc


@pytest.mark.parametrize("active, self_active, saved", [
    (None, True, None),         # macOS: no window id, the frontmost process is ours
    (OURS, True, None),         # Windows: our own window, the process is ours
    (OURS, False, OURS),        # Linux: the window id saved for the app
], ids=["macos", "windows", "linux"])
def test_a_window_of_ours_in_front_routes_nothing(active, self_active, saved):
    assert _bare(active, self_active=self_active, saved=saved).should_send_input() is False


def test_a_game_window_in_front_routes():
    assert _bare("1001").should_send_input() is True


@pytest.mark.parametrize("active", [None, "999"], ids=["nothing", "another-program"])
def test_anything_else_in_front_routes_nothing(active):
    assert _bare(active).should_send_input() is False


# ── the run loop ─────────────────────────────────────────────────────────

@pytest.fixture
def loop(monkeypatch, tmp_path):
    """A real InputService and its run loop over a fake backend: three game
    windows t1-t3, the focus where ``state.active`` says."""
    made = []

    def _loop(active, self_active):
        monkeypatch.setenv("TTMT_CHAT_FSM", "1")
        monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
        monkeypatch.setattr("services.input_service.InputService._start_key_grabber",
                            lambda self: None)
        monkeypatch.setattr("services.input_service.InputService._apply_backend_setting",
                            lambda self: None)
        registry = MagicMock()
        registry.get_game_for_window.side_effect = lambda w: (
            "ttr" if str(w) in ("t1", "t2", "t3") else None)
        monkeypatch.setattr("utils.game_registry.GameRegistry.instance", lambda: registry)
        from services.input_service import InputService
        from utils.keymap_manager import KeymapManager

        state = SimpleNamespace(active=active, self_active=self_active,
                                windows=["t1", "t2", "t3"])
        wm = SimpleNamespace(get_active_window=lambda: state.active,
                             get_window_ids=lambda: list(state.windows),
                             is_multitool_active=lambda: state.self_active,
                             assign_windows=lambda: None)
        store = {"multitool_window_id": OURS}
        sm = SimpleNamespace(get=lambda k, d=None: store.get(k, d),
                             set=lambda k, v: store.__setitem__(k, v),
                             on_change=lambda cb: None)
        q = HookQueue()
        svc = InputService(
            window_manager=wm,
            get_enabled_toons=lambda: [True] * 3,
            get_movement_modes=lambda: ["both"] * 3,
            get_event_queue_func=lambda: q,
            keymap_manager=KeymapManager(),
            get_keymap_assignments=lambda: [0] * 3,
            settings_manager=sm,
            get_chat_enabled=lambda: [True] * 3,
        )
        sent = []
        svc._xlib = FakeX(sent, {})
        svc._resolve_keysym = lambda k: k
        svc._text_focus = SimpleNamespace(active=False, app_active=self_active)
        bind(svc)
        made.append(svc)
        return SimpleNamespace(svc=svc, q=q, sent=sent, state=state)

    yield _loop
    for svc in made:
        if svc.running:
            svc.stop(wait=True)


def _taken(r, timeout=2.0):
    """Wait until the loop has taken every queued event, and a few passes more."""
    end = time.monotonic() + timeout
    while time.monotonic() < end and not r.q.empty():
        time.sleep(0.005)
    time.sleep(0.15)


def _press(r, key, hold=0.3):
    r.q.put(("keydown", key))
    _taken(r)
    time.sleep(hold)
    r.q.put(("keyup", key))
    _taken(r)


@pytest.mark.parametrize("active, self_active", [
    (None, True),               # macOS
    (OURS, True),               # Windows, and Linux by the saved id
], ids=["macos", "windows-linux"])
def test_a_walk_key_held_in_our_window_moves_no_toon_then_a_game_walks_all(
        loop, capsys, active, self_active):
    r = loop(active, self_active)
    r.svc.start()
    _press(r, "Up")
    assert r.sent == []
    assert len(r.svc.holds) == 0
    out = capsys.readouterr().out
    assert "[Input] keys in a window of MultiTool's move no toon" in out
    assert "[Input] a window of MultiTool's has the focus: nothing is routed" in out
    # A game focused again: Up held there reaches the two others (the
    # focused one takes it from the keyboard itself).
    r.state.active, r.state.self_active = "t1", False
    r.svc._text_focus.app_active = False
    time.sleep(0.1)
    r.q.put(("keydown", "Up"))
    _taken(r)
    downs = sorted({s[1] for s in r.sent if s[0] == "keydown" and s[2] == "Up"})
    r.q.put(("keyup", "Up"))
    _taken(r)
    assert downs == ["t2", "t3"]


def test_enter_and_letters_in_our_window_open_no_line_on_macos(loop):
    """The audit's ledger defect at its cause: with the focus reading None
    and our window in front, Enter, two letters and Enter open nothing."""
    r = loop(None, True)
    r.svc.start()
    for key in ("Return", "h", "i", "Return"):
        _press(r, key, hold=0.05)
    assert r.sent == []
    assert r.svc._ledger.snapshot() == {}
    assert r.svc._chat_fsm.state is ChatState.ROUTE


def test_a_hotkey_still_fires_with_our_window_in_front(loop):
    r = loop(OURS, True)
    fired = []
    r.svc.start()
    r.q.put(("hotkey", ("F8", True, lambda: fired.append(1))))
    _taken(r)
    assert fired == [1] and r.sent == []


# ── a capture that starts with the focus reading None (the audit's proof 1) ─

def _type(r, text, t):
    enabled, assignments, mk, wids = _args(r)
    for i, ch in enumerate(text):
        r.svc._fsm_handle_keydown(ch, t + i * 0.1, enabled, assignments, mk, wids)
        r.svc._fsm_handle_keyup(ch, t + i * 0.1 + 0.05, enabled, assignments, mk)


def _line(r, own_window):
    """Enter, "hi", Enter, straight into the gate, with the focus reading
    ``own_window``: what each window gets and what the ledger keeps."""
    r.state.active = own_window
    t = time.monotonic()
    _key(r, "Return", t)
    r.sent.clear()
    _type(r, "hi", t + 1)
    typed = [s for s in r.sent if s[2] in ("h", "i") and s[0] != "keyup"]
    r.sent.clear()
    _key(r, "Return", t + 3)
    closes = [s for s in r.sent if s[2] == "Return"]
    left = dict(r.svc._ledger.snapshot())
    r.sent.clear()
    for w in r.state.windows:
        r.svc._send_via_backend("keydown", w, "Up")
        r.svc._send_via_backend("keyup", w, "Up")
    walked = sorted({s[1] for s in r.sent if s[0] == "keydown"})
    return len(typed), len(closes), left, walked


def test_a_line_started_with_the_focus_reading_none_works_as_with_an_id(rig):
    with_id = _line(rig(active="t1"), own_window="0x999-the-apps-window")
    with_none = _line(rig(active="t1"), own_window=None)
    assert with_id == (6, 3, {}, ["t1", "t2", "t3"])
    assert with_none == with_id


def test_the_line_comes_when_qt_says_active_after_the_focus_poll(loop, capsys):
    """The focus poll can see our window before Qt says the app is active
    (Windows, case Q script 7): the line still comes, once."""
    r = loop(OURS, True)
    r.svc._text_focus.app_active = False
    r.svc.start()
    time.sleep(0.2)
    assert "has the focus: nothing is routed" not in capsys.readouterr().out
    r.svc._text_focus.app_active = True
    time.sleep(0.2)
    out = capsys.readouterr().out
    assert out.count("[Input] a window of MultiTool's has the focus: nothing is routed") == 1
