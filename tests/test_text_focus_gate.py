"""Nothing is routed, mirrored or withheld while a text field of ours has
the keyboard focus.

Case Q, S2: on Windows the router sends input while MultiTool itself is in
front. With the launchpad in front and the add-account form's password field
focused, the first two letters of each typed burst reached every toon (the
chat machine's burst rule took the rest for a capture), and landed in a chat
line open in a background toon. The gate follows QApplication.focusChanged;
the router reads it in should_send_input and in the hook's withhold
predicate.
"""
import queue
from unittest.mock import MagicMock

import pytest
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


def test_anything_inside_a_web_view_does(qapp):
    view = QWebEngineView()
    inner = QWidget(view)
    deeper = QWidget(inner)
    assert text_focus.takes_text(deeper)


# -- the watch ------------------------------------------------------------------

def test_the_watch_follows_the_focus(qapp, tf, logged):
    edit, button = QLineEdit(), QPushButton()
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
    svc = _service(qapp, active="5555", self_front=True)   # MultiTool in front (Windows)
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
