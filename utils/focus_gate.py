"""When a game window has lost the keyboard focus as its own engine sees it.

The game's engine (Panda3D) drops every key it holds when its window loses
the focus: WM_KILLFOCUS on Windows, FocusOut on X11. A key-down the app sends
to that window before the engine has read the loss is dropped with the rest,
so the app's "press it again" for a toon that keeps walking after the focus
moved away (InputService, focus moves) waits here first.

focus_left(window_id, timeout) is True once that is so, False on timeout or
where it cannot be known. macOS: Panda3D 1.10.16's Cocoa window does not drop
the keys it holds when it resigns key status (windowDidResignKey only sets
the foreground property and clears the dead-key state; no focus_lost), so
there is nothing to press again and nothing is built: False, not validated
on a Mac.
"""
from __future__ import annotations

import sys
import time

GATE_TIMEOUT_S = 1.0
_POLL_S = 0.001


def focus_left(window_id, timeout: float = GATE_TIMEOUT_S) -> bool:
    try:
        wid = int(str(window_id), 0)
    except (TypeError, ValueError):
        return False
    if sys.platform == "win32":
        return _win32_focus_left(wid, timeout)
    if sys.platform.startswith("linux"):
        return _x11_focus_left(wid, timeout)
    return False


def _win32_focus_left(hwnd: int, timeout: float) -> bool:
    """True once the thread that owns the window has neither it as its focus
    nor as its active window (GetGUIThreadInfo).

    This rests on measurement and on what win32k does, not on documentation:
    win32k sets a thread's focus and active window when it hands that thread
    the focus change, so they leave the window as the thread is told. On
    Windows 11, with stand-in windows on the game's engine (60 and 15 fps),
    both turned 0 between 0.1 and 3.3 ms after the thread read WM_ACTIVATE
    (inactive) and within 0.1 ms of WM_KILLFOCUS; a key-down posted after
    that was read after WM_KILLFOCUS in 25 of 25 trials, while one posted as
    soon as GetForegroundWindow named the other window was read before it in
    17 of 25 (lost to the engine's drop). 50 trials in all; the check's order
    case (scripts/standin_win32_check.py, C) keeps counting presses read
    before WM_KILLFOCUS, which must stay 0."""
    import ctypes
    from ctypes import wintypes as wt

    class GUITHREADINFO(ctypes.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("flags", wt.DWORD), ("hwndActive", wt.HWND),
                    ("hwndFocus", wt.HWND), ("hwndCapture", wt.HWND),
                    ("hwndMenuOwner", wt.HWND), ("hwndMoveSize", wt.HWND),
                    ("hwndCaret", wt.HWND), ("rcCaret", wt.RECT)]

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    user32.GetWindowThreadProcessId.restype = wt.DWORD
    user32.GetGUIThreadInfo.argtypes = [wt.DWORD, ctypes.POINTER(GUITHREADINFO)]
    user32.GetGUIThreadInfo.restype = wt.BOOL
    tid = user32.GetWindowThreadProcessId(wt.HWND(hwnd), None)
    if not tid:
        return False                    # the window is gone
    end = time.monotonic() + timeout
    while True:
        info = GUITHREADINFO()
        info.cbSize = ctypes.sizeof(GUITHREADINFO)
        if not user32.GetGUIThreadInfo(tid, ctypes.byref(info)):
            return False
        if (info.hwndFocus or 0) != hwnd and (info.hwndActive or 0) != hwnd:
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(_POLL_S)


def _x11_focus_left(window_id: int, timeout: float) -> bool:
    """True once the X server reports the input focus elsewhere. The server
    sent the window its FocusOut before it answered, and one server orders
    every event, so a key event sent after the answer reaches the window
    after its FocusOut."""
    try:
        from utils.x11_display import open_display
        d = open_display()
    except Exception:  # noqa: BLE001
        return False
    try:
        end = time.monotonic() + timeout
        while True:
            focus = d.get_input_focus().focus
            fid = focus if isinstance(focus, int) else getattr(focus, "id", 0)
            if fid != window_id:
                return True
            if time.monotonic() >= end:
                return False
            time.sleep(_POLL_S)
    except Exception:  # noqa: BLE001
        return False
    finally:
        try:
            d.close()
        except Exception:  # noqa: BLE001
            pass
