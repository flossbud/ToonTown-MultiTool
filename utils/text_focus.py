"""Whether a widget of ours that takes text has the keyboard focus.

While one does, the key router routes nothing, mirrors nothing and withholds
nothing (InputService.should_send_input, _should_consume_grabbed_key). On
Windows the router sends input while MultiTool itself is in front (the
frontmost process is ours), so letters typed into the add-account form's
password field went to every toon, and into a chat line open in one, until
the chat machine's burst rule took the typing for a capture at the second
letter (case Q, S2: the first two letters of each burst reached the games).

Read from QApplication.focusChanged: a signal, not an event filter (an
application-wide event filter in Python crashes once a web view takes a
pointer event). The application losing the focus sends focusChanged with no
new widget, so the answer follows the app's activation too. The answer is a
plain bool, written on the GUI thread and read from any thread.
"""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal

STAMP = "[Input] text focus gate: nothing is routed while a text field of ours has the keys"

_WATCHES: dict[int, "TextFocus"] = {}


def takes_text(widget) -> bool:
    """A line edit (a kit Field and a key-capture field are line edits), an
    editable text box or spin box, or anything inside a web view: its page
    may have a text field, and which element has the focus is not ours to
    read."""
    if widget is None:
        return False
    from PySide6.QtWidgets import (QAbstractSpinBox, QLineEdit, QPlainTextEdit,
                                   QTextEdit)
    if isinstance(widget, QLineEdit):
        return True
    if isinstance(widget, (QTextEdit, QPlainTextEdit, QAbstractSpinBox)):
        return not widget.isReadOnly()
    w = widget
    while w is not None:
        if any(cls.__name__ == "QWebEngineView" for cls in type(w).__mro__):
            return True
        w = w.parentWidget()
    return False


class TextFocus(QObject):
    """The answer for one QApplication: active, and changed(active)."""

    changed = Signal(bool)

    def __init__(self, app, log=print) -> None:
        super().__init__(app)
        self.active = False
        self.widget = ""
        self._log = log
        app.focusChanged.connect(self._focus_changed)
        self._focus_changed(None, app.focusWidget())
        log(STAMP)

    def _focus_changed(self, _old, new) -> None:
        try:
            on = takes_text(new)
        except RuntimeError:            # a widget being deleted
            on = False
        if on == self.active:
            return
        self.active = on
        self.widget = type(new).__name__ if on else ""
        self._log(f"[Input] text focus {'on' if on else 'off'}"
                  f"{': ' + self.widget + ', nothing is routed' if on else ''}")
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
