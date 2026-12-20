"""Portal-safe global mouse observation via the X RECORD extension.

Two dedicated Display connections (control + data), one capture thread.
Records core device ButtonPress/ButtonRelease/MotionNotify ONLY; synthetic
XSendEvent traffic is not a device event so our own injected clicks never
appear here (the click-sync echo-loop guarantee). The send_event bit is
checked anyway as a defensive layer.

NEVER replace this with XTEST or pynput-with-XTEST: XTEST triggers the
Wayland RemoteDesktop portal this app deliberately avoids.
"""
from __future__ import annotations

import threading
from contextlib import contextmanager

from Xlib import X
from Xlib.ext import record
from Xlib.protocol import rq

from utils.x11_display import open_display

_EVENT_FIELD = rq.EventField(None)  # hoisted: allocated once, not per event


class XRecordCapture:
    """on_event(kind, root_x, root_y, state, time) with kind in
    'press' | 'release' | 'motion' (button 1 / pointer only). motion=False
    records the buttons alone: the server sends no motion at all."""

    def __init__(self, on_event, on_died=None, motion=True, *, owner="mouse"):
        self._owner = owner
        self._on_event = on_event
        self._on_died = on_died  # called once if the capture thread dies unexpectedly
        self._motion = motion
        self._lifecycle = threading.RLock()  # serializes start()/stop()
        self._ctl = None
        self._data = None
        self._ctx = None
        self._thread = None
        self._stopping = False
        self._awaiting_enable = self._stop_warned = False
        self._enabled = False
        self._running = False

    def is_running(self) -> bool:
        return self._running

    @contextmanager
    def _transition(self):
        """Decide under the lifecycle lock, then write any diagnostics."""
        lines = []
        try:
            with self._lifecycle:
                yield lines.append
        finally:
            for line in lines:
                print(f"[XRecordCapture] {line}")

    def start(self) -> bool:
        with self._lifecycle:
            if self._running:
                return True
            previous = self._thread
        # Only a restart may wait, and never with the worker locked out of
        # cleanup. Never replace either connection under a previous reader.
        if previous is not None and previous is not threading.current_thread():
            previous.join(timeout=0.25)
        with self._transition() as report:
            if self._thread is not None:
                if not self._running:
                    report("previous capture still stopping, start refused")
                return self._running
            try:
                self._ctl = open_display()
                self._data = open_display()
                if not self._ctl.has_extension("RECORD"):
                    self._cleanup()
                    return False
                self._ctx = self._ctl.record_create_context(
                    0, [record.AllClients], [{
                        "core_requests": (0, 0), "core_replies": (0, 0),
                        "ext_requests": (0, 0, 0, 0), "ext_replies": (0, 0, 0, 0),
                        "delivered_events": (0, 0),
                        # 4..6 = ButtonPress, ButtonRelease, MotionNotify
                        "device_events": (X.ButtonPress, X.MotionNotify
                                          if self._motion else X.ButtonRelease),
                        "errors": (0, 0),
                        "client_started": False, "client_died": False,
                    }])
                self._ctl.sync()
            except Exception as e:
                report(f"start failed: {e}")
                self._cleanup()
                return False
            self._thread = threading.Thread(
                target=self._run, name="click-sync-xrecord", daemon=True)
            self._stopping = self._stop_warned = False
            self._awaiting_enable = True
            # Set BEFORE start(): _run's finally clears it on instant
            # failure; setting it after would overwrite that back to True.
            self._running = True
            self._thread.start()
            return True

    def stop(self):
        """Request shutdown without joining or closing a reader's socket."""
        with self._transition() as report:
            check_start = self._running and self._awaiting_enable
            self._stopping = True
            self._running = False
            if self._enabled:
                self._disable(report)
            elif check_start:
                # A stop just after start is normal. Give StartOfData the
                # restart grace without blocking this caller. The timer
                # observes only this worker and never touches a Display.
                timer = threading.Timer(.25, self._check_start, (self._thread,))
                timer.daemon = True
                timer.start()

    def _check_start(self, worker):
        with self._transition() as report:
            if self._thread is worker and self._awaiting_enable and self._stopping:
                self._warn_stop(report, "no start acknowledgement after stop")

    def _warn_stop(self, report, reason):
        if not self._stop_warned:
            self._stop_warned = True
            report(f"{reason}, {self._owner} capture left to its worker")

    def _disable(self, report):
        # Only after StartOfData. Sending Disable earlier on the other
        # connection can overtake Enable and leave the reader blocked.
        self._enabled = False
        try:
            self._ctl.record_disable_context(self._ctx)
            self._ctl.flush()
        except Exception as e:
            self._warn_stop(report, f"disable failed: {type(e).__name__}")

    def _cleanup(self):
        for attr in ("_ctl", "_data"):
            d = getattr(self, attr)
            if d is not None:
                try:
                    d.close()
                except Exception:
                    pass
                setattr(self, attr, None)
        self._ctx = None

    def _run(self):
        me = threading.current_thread()
        died = False
        try:
            self._data.record_enable_context(self._ctx, self._reply_callback)
            # A clean return without stop() means the server ended the
            # stream — still an unexpected death for consumers.
            died = not self._stopping
        except Exception as e:
            if not self._stopping:
                died = True
                print(f"[XRecordCapture] capture thread died: {type(e).__name__}")
        finally:
            # Once disabled here, no caller can use the control socket
            # again. Keep the generation published through close and on_died.
            with self._lifecycle:
                current = self._thread is me
                if current:
                    self._running = self._enabled = self._awaiting_enable = False
                    died = died and not self._stopping
            if current:
                try:
                    if self._ctl is not None and self._ctx is not None:
                        self._ctl.record_free_context(self._ctx)
                except Exception as e:
                    print(f"[XRecordCapture] free failed: {type(e).__name__}")
                self._cleanup()
                try:
                    if died and self._on_died is not None:
                        self._on_died()
                except Exception:
                    pass
                finally:
                    with self._lifecycle:
                        self._thread = None

    def _reply_callback(self, reply):
        if self._thread is not threading.current_thread():
            return
        if reply.category == record.StartOfData:
            with self._transition() as report:
                self._awaiting_enable = False
                if self._stopping:
                    self._disable(report)
                else:
                    self._enabled = True
            return
        if self._stopping:
            return
        if reply.category != record.FromServer or reply.client_swapped:
            return
        if not reply.data or reply.data[0] < 2:
            return  # not a core event
        buf = reply.data
        while len(buf) >= 32:
            try:
                ev, buf = _EVENT_FIELD.parse_binary_value(
                    buf, self._data.display, None, None)
            except Exception:
                # Malformed chunk: core events are fixed 32 bytes, so skip
                # just this chunk instead of dropping the rest of the
                # reply (a dropped trailing release could wedge a gesture).
                buf = buf[32:]
                continue
            try:
                self._dispatch(ev)
            except Exception:
                # A consumer exception must not kill the capture stream:
                # the enable request re-inserts itself only after this
                # callback returns normally.
                pass

    def _dispatch(self, ev):
        if getattr(ev, "send_event", 0):
            return  # defensive: never act on synthetic events
        if ev.type == X.MotionNotify:
            self._on_event("motion", ev.root_x, ev.root_y, ev.state, ev.time)
        elif ev.type == X.ButtonPress and ev.detail == 1:
            self._on_event("press", ev.root_x, ev.root_y, ev.state, ev.time)
        elif ev.type == X.ButtonRelease and ev.detail == 1:
            self._on_event("release", ev.root_x, ev.root_y, ev.state, ev.time)
