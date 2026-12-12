"""Whether a widget of ours that takes text has the keyboard focus.

While one does, the key router routes nothing, mirrors nothing and withholds
nothing (InputService.should_send_input, _should_consume_grabbed_key). The
router routes only while a game window is in front, so a window of ours in
front routes nothing anyway; this gate is the part of that rule that must
also hold where the game keeps the front, and it came first: on Windows the
router once sent input while MultiTool itself was in front, so letters typed
into the add-account form's password field went to every toon, and into a
chat line open in one (case Q, S2). ``app_active`` (a window of ours has the
focus) also says why nothing is routed, in the router's log line.

A widget whose key presses are ours for another reason says so with a
class attribute, ``takes_keys = True``, on it or on a widget it sits in: the
keyset editor's BindBoard ("press a key") and the hotkey chord capture. A key
pressed to bind is never sent to a toon.

The gate is on only while such a widget has the focus AND the application is
active. A gate left on is the worst fault it can have (no toon gets a key,
and nothing says why), so it rests on two signals, not one: the application
losing the focus sends focusChanged with no new widget, and
applicationStateChanged with a state that is not active; either turns it off.
Both are signals, not an event filter (an application-wide event filter in
Python crashes once a web view takes a pointer event). The answer is a plain
bool, written on the GUI thread and read from any thread.
"""
from __future__ import annotations

from PySide6.QtCore import QObject, Qt, Signal

STAMP = ("[Input] text focus gate: nothing is routed while a text field of ours "
         "has the keys and the app is active")

_WATCHES: dict[int, "TextFocus"] = {}


def takes_text(widget) -> bool:
    """A line edit (a kit Field and a key-capture field are line edits), an
    editable text box, spin box or combo box (its line edit hands the focus
    to the combo), a widget marked ``takes_keys`` or inside one, or anything
    inside a web view: its page may have a text field, and which element has
    the focus is not ours to read."""
    if widget is None:
        return False
    from PySide6.QtWidgets import (QAbstractSpinBox, QComboBox, QLineEdit,
                                   QPlainTextEdit, QTextEdit)
    if isinstance(widget, QLineEdit):
        return True
    if isinstance(widget, QComboBox):
        return widget.isEditable()
    if isinstance(widget, (QTextEdit, QPlainTextEdit, QAbstractSpinBox)):
        return not widget.isReadOnly()
    w = widget
    while w is not None:
        if getattr(type(w), "takes_keys", False) is True:
            return True
        if any(cls.__name__ == "QWebEngineView" for cls in type(w).__mro__):
            return True
        w = w.parentWidget()
    return False


class TextFocus(QObject):
    """The answer for one QApplication: active, and changed(active). On
    while a widget that takes text has the focus (focusChanged) and the
    application is active (applicationStateChanged), read from both."""

    changed = Signal(bool)

    def __init__(self, app, log=print) -> None:
        super().__init__(app)
        self.active = False
        self.widget = ""
        self._log = log
        # The two halves of the answer, each from its own signal.
        self._text = False                  # focusChanged: the new widget takes text
        self._text_name = ""
        self._app_active = False            # applicationStateChanged: active
        app.focusChanged.connect(self._focus_changed)
        app.applicationStateChanged.connect(self._state_changed)
        try:
            self._app_active = app.applicationState() == Qt.ApplicationActive
        except Exception:  # noqa: BLE001
            self._app_active = False
        self._focus_changed(None, app.focusWidget())
        log(STAMP)

    @property
    def app_active(self) -> bool:
        """The application is active: a window of ours has the focus."""
        return self._app_active

    def _focus_changed(self, _old, new) -> None:
        try:
            text = takes_text(new)
            name = type(new).__name__ if text else ""
        except RuntimeError:            # a widget being deleted
            text, name = False, ""
        self._text, self._text_name = text, name
        self._decide("")

    def _state_changed(self, state) -> None:
        self._app_active = state == Qt.ApplicationActive
        self._decide("" if self._app_active else ": the app is not active")

    def _decide(self, why: str) -> None:
        on = self._text and self._app_active
        if on == self.active:
            return
        self.active = on
        self.widget = self._text_name if on else ""
        self._log(f"[Input] text focus on: {self.widget}, nothing is routed" if on
                  else f"[Input] text focus off{why}")
        self.changed.emit(on)


def watch(log=print) -> TextFocus | None:
    """The application's watch, made on first use (on the GUI thread). None
    without a widget application (no focus to follow)."""
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    if app is None or not hasattr(app, "focusChanged"):
        return None
    tf = _WATCHES.get(id(app))
    if tf is not None:
        import shiboken6
        if not shiboken6.isValid(tf):    # an application made after one that ended
            tf = None
    if tf is None:
        tf = _WATCHES[id(app)] = TextFocus(app, log)
    return tf
