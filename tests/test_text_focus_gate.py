"""Nothing is routed, mirrored or withheld while a text field of ours has
the keyboard focus.

Case Q, S2: on Windows the router sends input while MultiTool itself is in
front. With the launchpad in front and the add-account form's password field
focused, the first two letters of each typed burst reached every toon (the
chat machine's burst rule took the rest for a capture), and landed in a chat
line open in a background toon. The gate follows QApplication.focusChanged;
the router reads it in should_send_input and in the hook's withhold
predicate.

A gate left on is the worst fault it can have (no toon gets a key, nothing
says why), so it does not rest on one signal: it is on only while such a
widget has the focus AND the application is active (applicationStateChanged
as well as focusChanged). The keyset editor's BindBoard joins it by its
marker attribute (a key pressed to bind is never sent to a toon), and a
typeable hotkey chord typed while it is on does not fire.
"""
import queue
from unittest.mock import MagicMock

import pytest

from services import key_events
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QLineEdit, QPlainTextEdit, QPushButton, QSpinBox,
                               QVBoxLayout, QWidget)

from services.input_service import InputService
from utils import text_focus


class QWebEngineView(QWidget):
    """Stands in for the real view: the gate matches the class by name, so
    QtWebEngine is never imported here."""


@pytest.fixture
def logged():
    return []


@pytest.fixture
def tf(qapp, logged):
    return text_focus.TextFocus(qapp, log=logged.append)


ACTIVE, INACTIVE = Qt.ApplicationActive, Qt.ApplicationInactive


# -- what takes text ------------------------------------------------------------

def test_line_edits_take_text(qapp):
    edit = QLineEdit()
    assert text_focus.takes_text(edit)
    edit.setReadOnly(True)          # a key-capture field is a read-only line edit
    assert text_focus.takes_text(edit)


def test_kit_field_takes_text(qapp):
    from utils.toonkit.field import Field
    assert issubclass(Field, QLineEdit)


def test_read_only_text_boxes_do_not(qapp):
    log_view = QPlainTextEdit()
    log_view.setReadOnly(True)
    assert not text_focus.takes_text(log_view)
    assert text_focus.takes_text(QPlainTextEdit())
    spin = QSpinBox()
    assert text_focus.takes_text(spin)
    spin.setReadOnly(True)
    assert not text_focus.takes_text(spin)


def test_buttons_and_nothing_do_not(qapp):
    assert not text_focus.takes_text(QPushButton("Play"))
    assert not text_focus.takes_text(None)


def test_a_widget_marked_takes_keys_and_anything_in_it_does(qapp):
    class Board(QWidget):
        takes_keys = True
    board = Board()
    cap = QPushButton("W", board)
    assert text_focus.takes_text(board)
    assert text_focus.takes_text(cap)
    assert not text_focus.takes_text(QPushButton("W"))


def test_the_keyset_bind_board_joins_the_gate(qapp):
    """A key pressed to bind ("press a key") is never sent to a toon."""
    from utils.widgets.launchpad import keysets_model as model
    from utils.widgets.launchpad.keysets_toon import BindBoard
    keys = {"id": "k1", "name": "WASD", "forward": "w", "reverse": "s",
            "left": "a", "right": "d", "jump": "space"}
    view = model.SetView(id="k1", index=1, keys=keys, hidden=False, can_hide=True,
                         can_delete=True, can_drag=True, can_detect=False, locked=False)
    board = BindBoard(view, "ttr")
    cap = board.keys["forward"]
    assert text_focus.takes_text(cap)
    cap.set_listening(True)
    assert text_focus.takes_text(cap)


def test_anything_inside_a_web_view_does(qapp):
    view = QWebEngineView()
    inner = QWidget(view)
    deeper = QWidget(inner)
    assert text_focus.takes_text(deeper)


# -- the watch ------------------------------------------------------------------

def test_the_watch_follows_the_focus(qapp, tf, logged):
    edit, button = QLineEdit(), QPushButton()
    tf._state_changed(ACTIVE)
    logged.clear()
    logged.append(text_focus.STAMP)
    assert not tf.active
    tf._focus_changed(None, edit)
    assert tf.active and tf.widget == "QLineEdit"
    tf._focus_changed(edit, button)
    assert not tf.active
    tf._focus_changed(button, edit)
    tf._focus_changed(edit, None)        # the application lost the focus
    assert not tf.active
    assert logged[0] == text_focus.STAMP
    assert logged[1:] == ["[Input] text focus on: QLineEdit, nothing is routed",
                          "[Input] text focus off",
                          "[Input] text focus on: QLineEdit, nothing is routed",
                          "[Input] text focus off"]


def test_the_gate_is_on_only_while_the_app_is_active(qapp, tf, logged):
    edit = QLineEdit()
    tf._state_changed(INACTIVE)
    tf._focus_changed(None, edit)
    assert not tf.active                 # the field has the focus, the app is not active
    tf._state_changed(ACTIVE)
    assert tf.active and tf.widget == "QLineEdit"


def test_the_app_going_inactive_turns_it_off_with_no_focus_change(qapp, tf, logged):
    """focusChanged(old, None) is not the only way out: the state alone does it."""
    edit = QLineEdit()
    tf._state_changed(ACTIVE)
    tf._focus_changed(None, edit)
    assert tf.active
    logged.clear()
    tf._state_changed(INACTIVE)          # no focusChanged comes
    assert not tf.active
    assert logged == ["[Input] text focus off: the app is not active"]
    tf._state_changed(ACTIVE)            # back, the field still focused
    assert tf.active
    assert logged[-1] == "[Input] text focus on: QLineEdit, nothing is routed"


@pytest.mark.parametrize("state", [Qt.ApplicationHidden, Qt.ApplicationSuspended])
def test_any_state_but_active_turns_it_off(qapp, tf, state):
    tf._state_changed(ACTIVE)
    tf._focus_changed(None, QLineEdit())
    tf._state_changed(state)
    assert not tf.active


def test_a_watch_made_while_the_app_is_active_reads_its_state(qapp, monkeypatch):
    monkeypatch.setattr(qapp, "applicationState", lambda: ACTIVE)
    edit = QLineEdit()
    monkeypatch.setattr(qapp, "focusWidget", lambda: edit)
    tf = text_focus.TextFocus(qapp, log=lambda _l: None)
    assert tf.active


def test_the_watch_hears_real_focus_changes(qapp, tf):
    w = QWidget()
    lay = QVBoxLayout(w)
    edit, button = QLineEdit(), QPushButton("x")
    lay.addWidget(edit)
    lay.addWidget(button)
    w.show()
    w.activateWindow()
    qapp.processEvents()
    if not w.isActiveWindow():
        pytest.skip("this platform plugin gives no window the focus")
    edit.setFocus()
    qapp.processEvents()
    assert tf.active
    button.setFocus()
    qapp.processEvents()
    assert not tf.active
    w.close()


def test_one_watch_per_application(qapp):
    assert text_focus.watch() is text_focus.watch()


# -- the router -----------------------------------------------------------------

class _WM:
    def __init__(self, active, self_front):
        self.active, self.self_front = active, self_front

    def get_active_window(self):
        return self.active

    def get_window_ids(self):
        return ["1001", "1002"]

    def is_multitool_active(self):
        return self.self_front

    def assign_windows(self):
        pass


def _service(qapp, active, self_front):
    q = queue.Queue()
    settings = MagicMock()
    settings.get.side_effect = lambda key, default=None: default
    svc = InputService(window_manager=_WM(active, self_front),
                       get_enabled_toons=lambda: [True, True],
                       get_movement_modes=lambda: ["both", "both"],
                       get_event_queue_func=lambda: q,
                       settings_manager=settings)
    return svc


def test_the_router_sends_nothing_while_a_text_field_has_the_keys(qapp):
    """With a game in front (a text field of a strip or docked panel: the game
    keeps the front). MultiTool's own window in front routes nothing anyway
    (tests/test_own_window_routes_nothing.py)."""
    svc = _service(qapp, active="1001", self_front=False)
    assert svc._text_focus is text_focus.watch()
    svc._text_focus = MagicMock(active=False)
    assert svc.should_send_input()
    svc._text_focus.active = True
    assert not svc.should_send_input()


def test_a_game_in_front_is_untouched_by_the_gate(qapp):
    svc = _service(qapp, active="1001", self_front=False)
    svc._text_focus = MagicMock(active=False)
    assert svc.should_send_input()


def test_nothing_is_withheld_while_a_text_field_has_the_keys(qapp, monkeypatch):
    svc = _service(qapp, active="1001", self_front=False)
    svc._text_focus = MagicMock(active=True)
    seen = []
    monkeypatch.setattr(svc, "_passthru_window",
                        lambda w: seen.append(w) or False)
    assert svc._should_consume_grabbed_key("Up") is False
    assert seen == []                    # decided before anything else is read


def test_without_a_widget_application_there_is_no_gate(monkeypatch):
    class _Core:
        pass
    monkeypatch.setattr("PySide6.QtWidgets.QApplication.instance", lambda: _Core())
    assert text_focus.watch() is None


# -- hotkeys ----------------------------------------------------------------------

def _hook(mods, keys):
    if keys == frozenset({"k"}) and mods == frozenset({"shift"}):
        return "keepalive.toggle_all"
    if keys == frozenset({"g"}) and mods == frozenset():
        return "app.plain"
    if keys == frozenset({"k"}) and mods == frozenset({"ctrl"}):
        return "app.refresh"
    if keys == frozenset({"F5"}) and mods == frozenset():
        return "app.f5"
    return None


def _manager(gate_on, router=True):
    from services.hotkey_manager import HotkeyManager
    wm = MagicMock()
    wm.should_capture_input.return_value = True
    q = queue.Queue()
    hm = HotkeyManager(wm, q, hotkey_hook=_hook, fire_hotkeys=True,
                       router_running=lambda: router)
    hm._text_focus = MagicMock(active=gate_on)
    fired = []
    hm.hotkey_triggered.connect(fired.append)
    return hm, q, fired


def _key(char=None, name=None):
    k = MagicMock()
    k.char = char
    k.name = name
    k.vk = None
    return k


def _hotkeys(q):
    out = []
    while not q.empty():
        kind, item, _withheld = key_events.take(q)
        if kind == "hotkey":
            out.append(item)
    return out


def test_a_typeable_chord_queued_while_the_gate_is_on_never_fires(qapp):
    hm, q, fired = _manager(gate_on=True)
    hm.on_global_key_press(_key(name="shift"))
    hm.on_global_key_press(_key(char="K"))
    hm.on_global_key_release(_key(char="K"))
    hm.on_global_key_release(_key(name="shift"))
    hm.on_global_key_press(_key(char="g"))
    queued = _hotkeys(q)
    assert [(key, emit) for key, _first, emit in queued] == [("k", None), ("g", None)]
    hm._text_focus.active = False        # the gate goes off before the router takes them
    assert fired == []


def test_a_typeable_chord_fires_when_the_gate_is_off(qapp):
    hm, q, fired = _manager(gate_on=False)
    hm.on_global_key_press(_key(char="g"))
    (key, first, emit), = _hotkeys(q)
    emit()
    assert fired == ["app.plain"]


def test_without_the_router_a_typeable_chord_does_not_fire_into_our_field(qapp):
    hm, q, fired = _manager(gate_on=True, router=False)
    hm.on_global_key_press(_key(char="g"))
    assert fired == []
    hm._text_focus.active = False
    hm.on_global_key_release(_key(char="g"))
    hm.on_global_key_press(_key(char="g"))
    assert fired == ["app.plain"]


def test_ctrl_and_untypeable_chords_still_fire_from_our_field(qapp):
    """What the hook hands over directly keeps working as today."""
    hm, q, fired = _manager(gate_on=True)
    hm.on_global_key_press(_key(name="ctrl"))
    hm.on_global_key_press(_key(char="k"))
    hm.on_global_key_release(_key(char="k"))
    hm.on_global_key_release(_key(name="ctrl"))
    hm.on_global_key_press(_key(name="f5"))
    assert fired == ["app.refresh", "app.f5"]


@pytest.mark.parametrize("gate_at_key_down,router_branch,expect", [
    (True, "cleanup", []),               # taken while the gate is still on
    (True, "routing", []),               # taken after it went off, in key order
    (False, "routing", ["app.plain"]),   # the control: typed into a game, it fires
])
def test_end_to_end_the_router_fires_nothing_typed_into_our_field(
        qapp, monkeypatch, gate_at_key_down, router_branch, expect):
    from tests.test_hotkey_in_chat_line import _router, _run
    hm, q, fired = _manager(gate_on=gate_at_key_down)
    hm.on_global_key_press(_key(char="g"))
    hm.on_global_key_release(_key(char="g"))
    events = []
    while not q.empty():
        events.append(key_events.take(q))
    assert [e[0] for e in events] == ["hotkey", "keyup"]
    rq = queue.Queue()
    svc, _sent = _router(monkeypatch, rq)
    if router_branch == "cleanup":
        svc.window_manager.active_window = "elsewhere"
        monkeypatch.setattr(svc, "should_send_input", lambda: False)
    _run(svc, rq, events)
    qapp.processEvents()                 # the router fires from its thread: a queued emit
    assert fired == expect


def test_an_editable_combo_box_takes_text_and_a_plain_one_does_not(qapp):
    # The auditor's proof 7: the combo's line edit hands the focus to the
    # combo, so the gate never saw a field typed into (none in the app yet).
    from PySide6.QtWidgets import QComboBox
    combo = QComboBox()
    assert text_focus.takes_text(combo) is False
    combo.setEditable(True)
    assert combo.lineEdit().focusProxy() is combo
    assert text_focus.takes_text(combo) is True
