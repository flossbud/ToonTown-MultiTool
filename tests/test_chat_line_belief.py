"""The app's belief that a window has a chat line open (the ledger), shown
and corrected by the player: an amber dot on the strip of every window with
an open line (no block of its own, the strip keeps its size), and the
player's word through the strip's menu ("Chat line open", checked) or the
"Chat line open / closed" hotkey (unbound by default). A click on the strip
never changes it, and the player's word sends nothing to that window."""
from __future__ import annotations

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from services.chat_fsm import ChatState
from services.chat_ledger import KEYBOARD, MIRROR, SOFT, ChatLedger
from services.toon_session_fake import FakeToonSession
from tests.test_chat_ledger import _focus, _key, _open_in_all, _presses, rig  # noqa: F401
from tests.test_strips_controller import WIDS, click, model, settle  # noqa: F401
from tests.test_strips_controller import rig as strips_rig  # noqa: F401
from tests.test_strips_widget import (  # noqa: F401  (fixtures)
    FLOSSBUD, at, grab, mount, themed_app,
)
from utils.strips import layout as L
from utils.strips import tokens
from utils.strips.strip_widget import CHAT_LINE_TIP


# ── the record says when the set of open windows changes ───────────────────

class TestLedgerChange:
    def test_told_once_per_change_and_never_for_no_change(self):
        calls = []
        led = ChatLedger(on_change=lambda: calls.append(led.windows()))
        led.open("a", KEYBOARD, 1.0)
        led.open("a", MIRROR, 2.0)                    # kept as it was: no change
        led.open("b", MIRROR, 2.0, source="a")
        led.make_soft("a")                            # the same windows
        led.close_mirrors_of("a")
        led.close("x")                                # nothing there
        led.retain(["a"])                             # nothing gone
        led.retain([])
        led.clear()                                   # empty already
        assert calls == [frozenset({"a"}), frozenset({"a", "b"}),
                         frozenset({"a"}), frozenset()]

    def test_the_listener_runs_outside_the_lock(self):
        """It reads the record back (the strips do): no deadlock."""
        seen = []
        led = ChatLedger(on_change=lambda: seen.append(led.snapshot()))
        led.open("a", KEYBOARD, 1.0)
        assert seen == [{"a": (KEYBOARD, None)}]

    def test_a_failing_listener_changes_nothing(self):
        led = ChatLedger(on_change=lambda: 1 / 0)
        assert led.open("a", KEYBOARD, 1.0) is not None
        assert led.windows() == {"a"}


# ── the gate: the player's word for the focused window ─────────────────────

class TestGate:
    def test_open_is_a_soft_capture_and_closed_routes_at_once(self):
        from services.chat_fsm import ChatFsm, ChatFsmConfig
        fsm = ChatFsm(ChatFsmConfig())
        tr = fsm.set_by_player(1.0, True)
        assert [(t.new, t.cause) for t in tr] == [(ChatState.CAPTURE_SOFT, "player")]
        assert fsm.set_by_player(1.1, True) == ()
        tr = fsm.set_by_player(1.2, False)
        assert [(t.new, t.cause) for t in tr] == [(ChatState.ROUTE, "player")]
        assert fsm.set_by_player(1.3, False) == ()


# ── the service ────────────────────────────────────────────────────────────

def _running(r):
    r.svc.running = True
    return r


class TestService:
    def test_a_background_window_said_open_gets_no_routed_keys_and_nothing_else(self, rig):
        r = _running(rig())
        _focus(r, "t1")
        assert r.svc.set_chat_line("t2", True) is True
        assert r.sent == []                                  # nothing sent at the word
        assert r.svc._ledger.snapshot() == {"t2": (SOFT, None)}
        assert r.svc._chat_fsm.state is ChatState.ROUTE      # t1 still routes
        _key(r, "Up", time.monotonic())
        assert _presses(r, "t2") == [] and _presses(r, "t3") != []

    def test_the_focused_window_said_open_captures_and_mirrors_nothing(self, rig):
        r = _running(rig())
        _focus(r, "t1")
        assert r.svc.set_chat_line("t1", True) is True
        assert r.svc._chat_fsm.state is ChatState.CAPTURE_SOFT
        assert r.svc._gate_window == "t1"
        assert r.svc._ledger.snapshot() == {"t1": (SOFT, None)}
        assert [s for s in r.sent if s[0] != "keyup"] == []

    def test_the_focused_line_said_closed_closes_its_mirrors_with_escape(self, rig):
        r = _running(rig())
        _open_in_all(r)                                      # Enter in t1, mirrored
        assert r.svc.set_chat_line("t1", False) is True
        assert r.svc._chat_fsm.state is ChatState.ROUTE and r.svc._gate_window is None
        assert r.svc._ledger.snapshot() == {}
        assert sorted(s for s in r.sent if s[0] == "key") == [
            ("key", "t2", "Escape"), ("key", "t3", "Escape")]
        assert _presses(r, "t1") == []                       # nothing to its own window

    def test_a_background_line_said_closed_sends_it_nothing(self, rig):
        r = _running(rig())
        _open_in_all(r)
        assert r.svc.set_chat_line("t2", False) is True
        assert r.sent == []
        assert sorted(r.svc._ledger.snapshot()) == ["t1", "t3"]

    def test_the_hotkey_is_the_focused_window_s(self, rig):
        r = _running(rig())
        _focus(r, "t2")
        assert r.svc.toggle_chat_line() is True
        assert r.svc._ledger.snapshot() == {"t2": (SOFT, None)}
        assert r.svc.toggle_chat_line() is True
        assert r.svc._ledger.snapshot() == {}
        r.state.active = "launchpad"                         # not a game window
        assert r.svc.toggle_chat_line() is False and r.svc._ledger.snapshot() == {}

    def test_no_word_while_the_router_is_stopped_or_for_an_unlisted_window(self, rig):
        r = rig()
        assert r.svc.chat_line_available() is False
        assert r.svc.set_chat_line("t1", True) is False
        _running(r)
        assert r.svc.set_chat_line("gone", True) is False
        assert r.svc.set_chat_line("t1", False) is False      # closed already
        assert r.svc._ledger.snapshot() == {}

    def test_every_change_is_signalled(self, rig):
        r = _running(rig())
        seen = []
        r.svc.chat_lines_changed.connect(lambda: seen.append(r.svc.chat_line_windows()))
        _focus(r, "t1")
        r.svc.set_chat_line("t2", True)
        r.svc.set_chat_line("t2", False)
        assert seen == [frozenset({"t2"}), frozenset()]


# ── the dot on the strip ───────────────────────────────────────────────────

AMBER = tokens.WARNING


def _amber(colour) -> bool:
    from PySide6.QtGui import QColor
    want = QColor(AMBER)
    return (abs(colour.red() - want.red()) < 24 and abs(colour.green() - want.green()) < 24
            and abs(colour.blue() - want.blue()) < 40)


def _dot_pixel(host, strip, kind):
    """The centre of the 6 px dot, 2 px in from the block's top right."""
    rect = strip.block_rect(kind)
    return at(grab(host), strip, rect, rect.width() - 5, 5)


@pytest.mark.parametrize("style", ["neon", "flat"])
def test_the_dot_sits_on_the_name_plate_and_the_strip_keeps_its_size(mount, style):
    host, strip = mount(FLOSSBUD, style)
    before = strip.strip_layout().blocks
    assert not _amber(_dot_pixel(host, strip, L.NAME))
    host, strip = mount(FLOSSBUD.with_(chat_line=True), style)
    assert strip.strip_layout().blocks == before
    assert _amber(_dot_pixel(host, strip, L.NAME))


@pytest.mark.parametrize("style", ["neon", "flat"])
def test_in_per_toon_mode_it_sits_on_the_chat_block(mount, style):
    m = FLOSSBUD.with_(instant_action=False, chat=True)
    host, strip = mount(m.with_(chat_line=True), style)
    assert _amber(_dot_pixel(host, strip, L.CHAT))
    assert not _amber(_dot_pixel(host, strip, L.NAME))
    host, strip = mount(m.with_(chat_line=True, passthru=True), style)
    assert _amber(_dot_pixel(host, strip, L.CHAT))           # on a disabled block too


def test_a_strip_without_its_name_plate_shows_it_on_the_home_block(mount):
    """A narrow window collapses the strip to its portrait (L.NO_NAME)."""
    _host, strip = mount(FLOSSBUD.with_(chat_line=True, home=True))
    assert strip._line_dot_kind() == L.NAME
    strip._layout = L.layout_strip(strip.model(), strip._style, lambda t: 7.0 * len(t),
                                   collapse=L.NO_NAME)
    assert strip._layout.find(L.NAME) is None
    assert strip._line_dot_kind() == L.HOME


def test_the_words(mount):
    _host, strip = mount(FLOSSBUD.with_(chat_line=True, home=True))
    lay = strip.strip_layout()
    assert strip.tooltip_for(lay.find(L.NAME)) == CHAT_LINE_TIP == "Chat line open"
    assert strip.tooltip_for(lay.find(L.HOME)) == "MultiTool"
    assert strip.accessibleDescription().endswith(", chat line open")
    _host, strip = mount(FLOSSBUD.with_(instant_action=False, chat=True, chat_line=True))
    assert strip.tooltip_for(strip.strip_layout().find(L.CHAT)) == "Chat on\nChat line open"
    _host, strip = mount(FLOSSBUD)
    assert strip.tooltip_for(strip.strip_layout().find(L.NAME)) == ""


# ── the strips, the session, the menu ──────────────────────────────────────

def _menu(controller, wid):
    controller._on_context(wid, L.NAME, 0)
    assert controller.popovers.open_tag(wid) == "toon"
    return controller.popovers.open_content(wid)


def test_every_strip_with_a_line_open_shows_the_dot(strips_rig):
    session, controller, _rects = strips_rig()
    assert not any(model(controller, w).chat_line for w in WIDS)
    session.set_chat_line(WIDS[1], True)
    session.set_chat_line(WIDS[2], True)
    settle()
    assert [model(controller, w).chat_line for w in WIDS] == [False, True, True, False]


def test_the_menu_item_is_checked_and_says_the_player_s_word(strips_rig):
    session, controller, _rects = strips_rig()
    menu = _menu(controller, WIDS[1])
    line = [i for i in menu.items() if i.key == "line"]
    assert [(i.label, i.checked) for i in line] == [("Chat line open", False)]
    menu.chosen.emit("line")
    settle()
    assert session.chat_line_open(WIDS[1]) and model(controller, WIDS[1]).chat_line
    menu = _menu(controller, WIDS[1])
    assert [i.checked for i in menu.items() if i.key == "line"] == [True]
    menu.chosen.emit("line")
    settle()
    assert not session.chat_line_open(WIDS[1])


def test_no_item_while_the_broadcast_is_stopped(strips_rig):
    session, controller, _rects = strips_rig()
    session.stop()
    settle()
    assert [i.key for i in _menu(controller, WIDS[0]).items()] == ["stop"]


def test_a_click_on_the_strip_never_changes_it(strips_rig):
    session = FakeToonSession.demo(window_ids=WIDS)
    session.set_features(chat_switch_shown=True)
    session, controller, _rects = strips_rig(session=session)
    for kind in (L.CHAT, L.NAME, L.PORTRAIT):
        controller._on_click(WIDS[0], kind, 0)
    settle()
    assert not session.chat_line_open(WIDS[0])


# ── the hotkey ─────────────────────────────────────────────────────────────

def test_the_hotkey_is_listed_unbound_and_reaches_the_session():
    from utils import hotkey_actions
    from utils.hotkey_dispatch import build_dispatch
    from utils.widgets.launchpad import hotkeys

    action = hotkey_actions.action_by_id("chat.line_toggle")
    assert (action.label, action.default_chord) == ("Chat line open / closed", None)
    assert "chat.line_toggle" in [a.id for a in hotkeys.actions()]

    class _SM:
        def get(self, key, default=None):
            return default

    assert "chat.line_toggle" not in hotkey_actions.effective_bindings(_SM())

    calls = []

    class _Session:
        toggle_running = toggle_keep_alive_all = refresh = staticmethod(lambda: None)

        def toggle_chat_line(self):
            calls.append("toggle")

    d = build_dispatch(mode_controller=None, launch_tab=None, settings_manager=_SM(),
                       load_profile=lambda i: None, session=_Session())
    d["chat.line_toggle"]()
    assert calls == ["toggle"]


# ── the real session ───────────────────────────────────────────────────────

def test_the_session_passes_a_change_on_queued_and_asks_the_service(qapp, tmp_path):
    """The service emits under its gate lock (on the GUI thread too, for
    the player's word): the strips must refresh after it, never inside."""
    from PySide6.QtCore import QCoreApplication, Signal
    from services.toon_prefs import ToonPrefs
    from services.toon_session import ToonSession
    from tests.toon_session_harness import (
        FakeCustomizations, FakeInhibitor, FakeWindowManager, StubInputService)

    calls = []

    class _Service(StubInputService):
        chat_lines_changed = Signal()

        def chat_line_windows(self):
            return frozenset({"a"})

        def chat_line_available(self):
            return True

        def set_chat_line(self, window, open_):
            calls.append((window, open_))
            return True

        def toggle_chat_line(self):
            calls.append("toggle")
            return True

    session = ToonSession(
        FakeWindowManager(), customizations=FakeCustomizations(),
        prefs=ToonPrefs(str(tmp_path / "p.json")), sleep_inhibitor=FakeInhibitor(),
        input_service_factory=_Service, click_sync_builder=lambda s: None, activate=False)
    try:
        seen = []
        session.chat_lines_changed.connect(lambda: seen.append(1))
        session.input_service.chat_lines_changed.emit()
        assert seen == []                                 # not inside the emit
        QCoreApplication.processEvents()
        assert seen == [1]
        assert session.chat_line_open("a") and not session.chat_line_open("b")
        assert session.chat_line_available()
        session.toggle_chat_line()
        session.set_chat_line("nobody", True)             # not a toon: not asked
        assert calls == ["toggle"]
    finally:
        session.shutdown()
