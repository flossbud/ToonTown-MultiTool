"""Initialize python-xlib before it allocates locks for any connection."""
from __future__ import annotations

import _thread
import sys

_announced = False


def enable_x11_threads() -> bool:
    """Call before tracing or probing the UI scale, including in frozen builds."""
    global _announced
    if sys.platform in ("win32", "darwin"):
        return False
    try:
        import Xlib.threaded  # changes the allocator only for future locks
    except ImportError:
        return False  # the caller's existing no-X11 path reports the reason
    if not _announced:
        _announced = True
        print("[Input] X11 threading on before first Display", flush=True)
    return True


def open_display():
    """Open an app-owned connection, including outside main.py.

    Early threading alone was DISPROVEN as a fix. Even with real locks two
    callers sharing a Display stranded a request in send_and_recv. Every
    connection still needs one owner or a whole-operation lock.
    """
    if sys.platform in ("win32", "darwin"):
        raise ImportError("X11 is unavailable on this platform")
    import Xlib.threaded
    from Xlib import display

    connection = display.Display()
    if not isinstance(connection.display.send_recv_lock, _thread.LockType):
        try:
            connection.close()
        except Exception:
            pass
        reason = "refusing X11 Display without thread locks"
        print(f"[Input] {reason}", file=sys.stderr, flush=True)
        raise RuntimeError(reason)
    return connection
