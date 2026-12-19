"""Liveness of the Qt loop, shared by the X11 keyboard workers.

A worker can release the keyboard if only the GUI stops. This cannot
rescue a process-wide freeze, a frozen X server or a worker itself stuck
in an unbounded X call.
"""
from __future__ import annotations

import time

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Qt, Signal


class Heartbeat(QObject):
    tick = Signal(float)
    STALE_S = 2.0

    def __init__(self, parent=None, *, clock=time.monotonic):
        super().__init__(parent)
        self._clock = clock
        self._stamp = None

    @property
    def epoch(self) -> float | None:
        """Start of this uninterrupted run of beats, read on any thread."""
        stamp = self._stamp
        if stamp is not None and self._clock() - stamp[1] < self.STALE_S:
            return stamp[0]
        return None

    def pulse(self):
        # One immutable snapshot. Even if a worker missed the entire gap
        # the next beat invalidates every command from the previous run.
        now = self._clock()
        old = self._stamp
        epoch = now if old is None or now - old[1] >= self.STALE_S else old[0]
        self._stamp = (epoch, now)
        self.tick.emit(epoch)


def gui_heartbeat() -> Heartbeat:
    """Called on the GUI thread at worker startup. Qt timers also run in
    nested event loops (menus and modal dialogs). A process without a GUI
    event loop gets no keyboard grabs by design, including standalone probes."""
    app = QCoreApplication.instance()
    if app is None:
        return Heartbeat()
    if not hasattr(app, "_x11_heartbeat"):
        beat = app._x11_heartbeat = Heartbeat(app)
        timer = QTimer(beat)
        timer.setTimerType(Qt.PreciseTimer)
        timer.timeout.connect(beat.pulse)
        timer.start(250)
    return app._x11_heartbeat
