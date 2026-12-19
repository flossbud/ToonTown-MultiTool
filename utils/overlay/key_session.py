"""Chord-capture keyboard sessions for unfocusable overlay surfaces.

Overlay surfaces are top-level windows with Qt.WindowDoesNotAcceptFocus,
which on cocoa means canBecomeKeyWindow == NO: the window server never
delivers them a single keyboard event, so a ChordCaptureButton hosted in
the floating settings panel is deaf by construction (live 2026-07-05:
every key beeped off the still-key app; Qt's grabKeyboard only redirects
events already delivered to the app). X11 does not have this failure -
grabKeyboard there is a real active grab that seizes the keyboard
regardless of focus - and win32 panels still take keyboard focus.

begin()/end() bracket one capture: on cocoa the surface temporarily
becomes the key window via the backend's Spotlight-pattern session
(nonactivating panels may take key status without activating the app);
everywhere else, and for normally-focusable windows (the main window's
Settings tab), both calls are no-ops.

TTMT_NO_KEY_SESSION=1 disables the cocoa session (capture in the float
panel reverts to deaf) in case the key-window handoff misbehaves live.
"""
from __future__ import annotations

import os
import sys

from utils.overlay.backend import overlay_trace

_backend = None


def _get_backend():
    global _backend
    if _backend is None:
        from utils.overlay.backend import get_overlay_backend
        _backend = get_overlay_backend()
    return _backend


def _session_window(widget):
    """The widget's top-level window IF it needs a key session (an
    unfocusable overlay surface); None for normal windows."""
    try:
        from PySide6.QtCore import Qt
        w = widget.window()
        if w is None or not (w.windowFlags() & Qt.WindowDoesNotAcceptFocus):
            return None
        return w
    except Exception:
        return None


def begin(widget) -> bool:
    """Start a keyboard session for the capture widget's window. Returns
    whether a session was actually established (False also covers "not
    needed" - a focusable window receives keys on its own)."""
    if os.environ.get("TTMT_NO_KEY_SESSION"):
        overlay_trace("key-session: disabled (TTMT_NO_KEY_SESSION)")
        return False
    w = _session_window(widget)
    if w is None:
        return False
    backend = _get_backend()
    begin_fn = getattr(backend, "begin_key_session", None)
    if begin_fn is None:
        return False
    try:
        return bool(begin_fn(w))
    except Exception:
        return False


def has_keyboard(window) -> bool:
    """A session may be carried or restored only with positive focus evidence."""
    try:
        if sys.platform == "win32":
            import ctypes
            foreground = ctypes.windll.user32.GetForegroundWindow()
            return bool(foreground) and int(foreground) == int(window.winId())
        if sys.platform == "darwin":
            win = _get_backend()._nswindow(window)
            return bool(win is not None and win.isKeyWindow())
        return bool(window.isActiveWindow())
    except Exception:
        return False


def carry(widget) -> bool:
    """The widget's window was given a new native window by Qt while a
    session was open: the session goes on in the new one. The backend keeps
    what the session hands the keyboard back to at its end (Windows: the
    window that had the foreground when it began, the game). Returns whether
    the new native window has the keyboard."""
    if os.environ.get("TTMT_NO_KEY_SESSION"):
        return False
    w = _session_window(widget)
    if w is None:
        return False
    backend = _get_backend()
    carry_fn = (getattr(backend, "carry_key_session", None)
                or getattr(backend, "begin_key_session", None))
    if carry_fn is None:
        return False
    try:
        return bool(carry_fn(w))
    except Exception:
        return False


def end(widget, restore: bool = True) -> None:
    """End the session. `restore` False: do not hand the foreground back
    (the player has already clicked into another window)."""
    w = _session_window(widget)
    if w is None:
        return
    backend = _get_backend()
    end_fn = getattr(backend, "end_key_session", None)
    if end_fn is None:
        return
    try:
        if restore:
            end_fn(w)
        else:
            try:
                end_fn(w, restore=False)
            except TypeError:
                end_fn(w)
    except Exception:
        pass
