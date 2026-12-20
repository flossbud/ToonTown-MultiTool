"""Left clicks for the chat gate (TTMT_CHAT_CLICK; services/chat_fsm.py).

A click in the focused game window is the gate's evidence that a chat line
may have opened (a whisper clicked, the chat button) where no key opened
it. The clicks come from the platform's own mouse capture, the class Click
Sync uses, run for the gate alone, whether or not Click Sync has members:

  Windows  utils/win32_mouse_capture.Win32MouseCapture (a WH_MOUSE_LL hook,
           pynput), with no motion callback
  X11      utils/xrecord_capture.XRecordCapture(motion=False): the server
           records the buttons only
  macOS    utils/macos_mouse_capture.MacOSMouseCapture (a listen-only event
           tap): wired, not validated on a Mac

The capture's thread does the least it can: a press is remembered, a
release becomes one queue item (the press's point, the release's point,
time.monotonic()), motion returns at once. Nothing there takes a lock of
this module's or waits on the input service; a SimpleQueue put never
blocks. The input service drains the queue on its own thread and decides
there whether the click was a click (not a drag) in the focused game
window, after the focus change it caused (InputService._fsm_drain_clicks).

Click Sync's own mirrored clicks never come back here: it posts them
(Windows PostMessage, X11 XSendEvent, macOS marked events), and none of
the captures reports a posted event.
"""
from __future__ import annotations

import queue
import sys
import time

DRAG_PX = 8          # press and release further apart than this: a drag


class _ClickStream:
    """The callbacks keep this one run's state even if stop races a put."""

    def __init__(self, out=None):
        self.queue = out if out is not None else queue.SimpleQueue()
        self._press = None
        self.died = False

    def on_event(self, kind, x, y, _state, _t):
        if kind == "press":
            self._press = (int(x), int(y))
        elif kind == "release":
            press, self._press = self._press, None
            self.queue.put((press, (int(x), int(y)), time.monotonic()))

    def on_died(self):
        self.died = True


class ChatClickSource:
    def __init__(self, capture_factory=None, out: queue.SimpleQueue | None = None):
        self._factory = capture_factory or platform_capture_factory()
        self._capture = None
        self._stream = _ClickStream(out)

    @property
    def queue(self):
        """The current run's queue. An injected queue serves the first run."""
        return self._stream.queue

    @property
    def died(self):
        return self._stream.died

    # ── the owner's thread ──────────────────────────────────────────────
    def start(self) -> bool:
        if self._factory is None:
            return False
        if self._capture is None:
            self._capture = self._factory(self._stream.on_event, self._stream.on_died)
        try:
            return bool(self._capture.start())
        except Exception as e:  # noqa: BLE001
            print(f"[ChatClick] capture start failed: {e}")
            return False

    def stop(self) -> None:
        cap, self._capture = self._capture, None
        if cap is not None:
            # Retire queued clicks and half-clicks together before stop.
            # Even an in-flight callback can reach only the old stream.
            self._stream = _ClickStream()
            try:
                cap.stop()
            except Exception:  # noqa: BLE001
                pass

    def running(self) -> bool:
        cap = self._capture
        try:
            return bool(cap is not None and cap.is_running())
        except Exception:  # noqa: BLE001
            return False


def is_click(press, release) -> bool:
    """A press and release close together: a click, not a drag."""
    if press is None:
        return False
    return (abs(press[0] - release[0]) <= DRAG_PX
            and abs(press[1] - release[1]) <= DRAG_PX)


def platform_capture_factory():
    """factory(on_event, on_died) -> a capture for this platform, or None."""
    if sys.platform == "win32":
        def win(on_event, on_died):
            from utils.win32_mouse_capture import Win32MouseCapture

            def clicks_only(_on_move, on_click):
                # No motion callback: pynput still runs its hook procedure
                # for every mouse event, but calls nothing of ours for one.
                # Measured on Windows 10, Python 3.12 (2026-12-11): idle, no
                # CPU; the procedure 0.035 ms median, 0.3 ms at most; it
                # waits only for the GIL and the capture's own lock (never
                # for the input service, Qt or I/O). Behind a CPU-bound
                # Python thread the GIL wait is 16 ms median, 114 ms at
                # worst, and every mouse event in the system waits with it
                # (the pointer stalls). That is the number to weigh before
                # this switch is ever on by default.
                from pynput import mouse
                return mouse.Listener(on_click=on_click)
            return Win32MouseCapture(on_event, on_died=on_died, listener_factory=clicks_only)
        return win
    if sys.platform.startswith("linux"):
        def x11(on_event, on_died):
            from utils.xrecord_capture import XRecordCapture
            return XRecordCapture(on_event, on_died=on_died, motion=False, owner="chat click")
        return x11
    if sys.platform == "darwin":
        def mac(on_event, on_died):
            from utils.macos_mouse_capture import MacOSMouseCapture
            return MacOSMouseCapture(on_event, on_died=on_died)
        return mac
    return None


def window_hit(window_id, x, y, geometry=None) -> bool | None:
    """Is the point (screen pixels) in window_id, with no other toplevel
    over it there (a strip, another window)? True / False, None when the
    platform lookup failed and no geometry decides it."""
    wid = str(window_id)
    try:
        if sys.platform == "win32":
            from utils import win32_discovery as d
            top = d.toplevel_at_point(x, y)
            if top is not None:
                return top == wid
        elif sys.platform.startswith("linux"):
            from utils import x11_discovery as d
            top = d.toplevel_at_point(x, y)
            if top == "":
                return False
            if top:
                anc = d.toplevel_ancestor(wid)
                if anc is not None:
                    return top == anc
        elif sys.platform == "darwin":
            from utils import macos_discovery as d
            return d.active_source_window(x, y, [wid]) is not None
    except Exception:  # noqa: BLE001
        pass
    g = geometry(wid) if geometry is not None else None
    if g:
        return g[0] <= x < g[0] + g[2] and g[1] <= y < g[1] + g[3]
    return None
