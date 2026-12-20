"""Keep automatic cyclic GC from running QObject destructors on workers.

A Qt signal mutex can be held across a Python callback from ~QObject while
another thread holds the GIL registering a signal connection. Explicit
third-party collections and plain last-reference drops remain separate risks.
"""
from __future__ import annotations

import gc
import sys
import threading


_warned_threads: set[str] = set()
_refused = False


def _report(message, *, file=None):
    # A closed terminal or full log disk cannot suspend the collector.
    try:
        print(message, file=file, flush=True)
    except (OSError, ValueError):
        pass


def _on_gui() -> bool:
    # The process main thread constructs QApplication, including in the tests.
    return threading.get_ident() == threading.main_thread().ident


def _observe(phase, info):
    if phase == "start" and not _on_gui():
        name = threading.current_thread().name
        if name not in _warned_threads:
            _warned_threads.add(name)
            _report(f"[GC] off-GUI collection on {name}", file=sys.stderr)


def collect(generation=2):
    """Collect at a GUI timer tick or between tests, never on a worker."""
    global _refused
    if not _on_gui():
        if not _refused:
            _refused = True
            _report("[GC] refused a collection outside the GUI thread", file=sys.stderr)
        return None
    return gc.collect(generation)


def install(app=None, *, freeze=False, label=""):
    """Call before starting threads, then with the app once the window exists.

    Only the normal, long-lived window freezes its startup graph. A cycle
    in that set can survive until exit. Repeated test windows must stay
    collectable, and the suite supplies its own collection points.
    """
    if not _on_gui():
        raise RuntimeError("Install the GC policy on the GUI thread")
    gc.disable()
    if _observe not in gc.callbacks:
        gc.callbacks.append(_observe)
    if app is None:
        return None
    if hasattr(app, "_ttmt_gc_timer"):
        return app._ttmt_gc_timer

    from PySide6.QtCore import QTimer, Qt

    timer = app._ttmt_gc_timer = QTimer(app)
    timer.setTimerType(Qt.PreciseTimer)
    ticks = 0
    prefix = f"{label} " if label else ""
    stamp = f"[GC] {prefix}collector on the GUI thread: 1/10/300 s"

    def tick():
        nonlocal ticks, freeze
        # Repair an external gc.enable() at the next GUI turn.
        gc.disable()
        if freeze:
            # Stop first in case a finalizer enters a nested event loop.
            timer.stop()
            freeze = False
            try:
                found = collect()
                if found is None:
                    return
                _report(f"[GC] prime collected {found}, gc.garbage={len(gc.garbage)}")
                gc.freeze()
                _report(f"{stamp}, frozen {gc.get_freeze_count()} objects")
            finally:
                timer.start(1000)
            return
        ticks += 1
        collect(2 if ticks % 300 == 0 else 1 if ticks % 10 == 0 else 0)

    timer.timeout.connect(tick)
    if not freeze:
        _report(f"{stamp}, no freeze")
    timer.start(0 if freeze else 1000)
    return timer
