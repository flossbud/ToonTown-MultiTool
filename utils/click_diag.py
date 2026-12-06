"""Click and activation delivery diagnostics, opt-in with TTMT_CLICK_DIAG.

Earned its keep in the 2026-07-04 eaten-clicks investigation: it shows
window-level delivery against widget dispatch, which widget owns each half
of a click, and whether that widget is still down and enabled at release.

It watches each MultiTool window's own native window (the QWidgetWindow of
every top-level widget, looked for again every second), never the
application: a QtWebEngine page crashes the process under an application
event filter. It never touches QtWebEngine's internal windows either (they
are not widget windows). Application activation comes from Qt's signal.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtWidgets import QApplication, QWidget

_KINDS = {
    QEvent.MouseButtonPress: "press",
    QEvent.MouseButtonRelease: "release",
    QEvent.FocusIn: "win-activate",
    QEvent.FocusOut: "win-deactivate",
}


def _alive(obj) -> bool:
    try:
        import shiboken6
        return obj is not None and shiboken6.isValid(obj)
    except Exception:  # noqa: BLE001
        return False


class ClickDiag(QObject):
    SWEEP_MS = 1000

    def __init__(self, app, trace):
        super().__init__(app)
        self._trace = trace
        self._pressed = None        # the widget the last press went to
        app.applicationStateChanged.connect(self._app_state)
        self._sweeper = QTimer(self)
        self._sweeper.setInterval(self.SWEEP_MS)
        self._sweeper.timeout.connect(self.sweep)
        self._sweeper.start()
        self.sweep()

    def sweep(self) -> None:
        for top in QApplication.topLevelWidgets():
            handle = top.windowHandle()
            if handle is not None:
                handle.installEventFilter(self)     # once per window

    def _app_state(self, state) -> None:
        if state == Qt.ApplicationActive:
            self._trace("clickdiag APP-ACTIVATE")
        elif state == Qt.ApplicationInactive:
            self._trace("clickdiag APP-DEACTIVATE")

    @staticmethod
    def _under(handle, event):
        """The widget Qt hands a press to: the mouse grabber if any, else
        the widget under the pointer in the window the press came to."""
        grabber = QWidget.mouseGrabber()
        if grabber is not None:
            return grabber
        for top in QApplication.topLevelWidgets():
            if top.windowHandle() is handle:
                return top.childAt(event.position().toPoint()) or top
        return None

    def eventFilter(self, obj, ev) -> bool:
        kind = _KINDS.get(ev.type())
        if kind is None:
            return False
        name = obj.objectName() or type(obj).__name__
        if kind in ("win-activate", "win-deactivate"):
            self._trace(f"clickdiag {kind} win={name}")
            return False
        popup = QApplication.activePopupWidget()
        grabber = QWidget.mouseGrabber()
        self._trace(f"clickdiag {kind} win={name} "
                    f"active={obj.isActive()} btn={ev.button()} "
                    f"popup={type(popup).__name__ if popup else None} "
                    f"grabber={type(grabber).__name__ if grabber else None}")
        if kind == "press":
            self._pressed = self._under(obj, ev)
        # A release goes to the widget the press went to (Qt's implicit grab).
        widget = self._pressed if _alive(self._pressed) else None
        if widget is not None:
            down = getattr(widget, "isDown", lambda: "?")()
            self._trace(f"clickdiag {kind}@widget {type(widget).__name__} "
                        f"down={down} enabled={widget.isEnabled()}")
        if kind == "release":
            self._pressed = None
        return False
