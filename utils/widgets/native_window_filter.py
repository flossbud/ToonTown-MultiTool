"""Event filters on a widget's native window, never on the application.

A Python event filter on the QApplication crashes this process as soon as a
QtWebEngine page gets a pointer event (PySide6 6.8 to 6.12; see
tests/test_no_app_event_filters.py). The native window (the QWidgetWindow
behind a top-level widget) is the next best place: it gets every press,
release, double-click and key of that window before Qt hands it to the
child widget under the pointer or with the focus.

Qt makes that native window when the widget is first shown (or winId() is
called) and makes a new one if the widget is destroyed and created again,
so the filter is put back each time the widget's window id changes.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject


class _Follow(QObject):
    def __init__(self, widget, receiver, owner=None):
        super().__init__(owner if owner is not None else widget)
        self._widget = widget
        self._receiver = receiver
        widget.installEventFilter(self)
        self.attach()

    def attach(self) -> None:
        # Installing twice is harmless: Qt keeps one entry per filter. No
        # reference to the QWindow is kept; Qt deletes it on its own.
        handle = self._widget.windowHandle()
        if handle is not None:
            handle.installEventFilter(self._receiver)

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.WinIdChange and obj is self._widget:
            self.attach()
        return False


def filter_native_window(widget, receiver, owner=None) -> QObject:
    """Install `receiver` as an event filter on `widget`'s native window,
    now if it exists and again whenever Qt makes a new one. The returned
    object belongs to `widget`, or to `owner` when given: a receiver that
    may go before the window (a child of it) passes itself, so nothing is
    left following the window after it."""
    return _Follow(widget, receiver, owner)
