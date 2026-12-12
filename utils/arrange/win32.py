"""Arranging game windows on Windows: the screens, a window's outer
rectangle and state, and the one call that moves it.

Units: PHYSICAL pixels, desktop coordinates, everywhere. Qt 6 makes the
process per-monitor DPI aware, and a thread's awareness starts as the
process's; the backend does not rely on that: on first use in a thread it
sets that thread to per-monitor v2 itself (SetThreadDpiAwarenessContext,
which touches only the calling thread) and reports what it got in the
stamp ("dpi=per-monitor-v2"). Window, monitor and SetWindowPos coordinates
are then all physical, and DWM's frame bounds are physical by definition.

A window's rectangle is the part you SEE (DWMWA_EXTENDED_FRAME_BOUNDS):
Windows 10 and 11 put an invisible resize border around a window (about
7 px left, right and bottom at 100 %), which GetWindowRect includes. A
move asks SetWindowPos for the visible rectangle grown by exactly that
border, measured on that window just before the call.

SetWindowPos goes with SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOOWNERZORDER:
nothing is raised or activated. The game's own thread does the move (it
handles the messages the call sends), so the call returns only once the
game has taken it; a game that is not reading its messages (loading, busy)
keeps the call waiting. The call therefore runs on a thread of its own, one
per window and one move at a time (``placed`` says whether it has returned),
and the controller reads the window only after it has: what it reads then
is the game's answer, never a move still on its way. With
SWP_ASYNCWINDOWPOS instead, the call returned at once and the move landed
whenever the game's thread got to it, possibly after the controller had
already read the window, still where it was, and called it refused (a
stand-in whose thread was busy for 2.5 s took the move 2 ms after it was
free, long after the "refused" line). A game that never reads its messages
again keeps that one thread waiting.
A maximized window is restored first with ShowWindowAsync(SW_SHOWNOACTIVATE).
A minimized one is not touched: the controller places it once it is back.

A game running as administrator refuses a move from a MultiTool that is not
(UIPI). The move is still tried; the controller sees the window stay where
it was and writes its "refused" line, and ``refusal`` gives it the reason.

Read-only probe for a live check, and a one-window move:

    python -m utils.arrange.win32
    python -m utils.arrange.win32 --place HWND X,Y,W,H
"""
from __future__ import annotations

import os
import re
import sys
import threading
import time
from typing import Callable, NamedTuple, Optional, Sequence

from utils.arrange.layout import Rect, Screen
from utils.arrange.x11 import ENV_SCREENS, WindowState, parse_screens

LTRB = tuple  # (left, top, right, bottom)

SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_NOOWNERZORDER = 0x0200
SWP_ASYNCWINDOWPOS = 0x4000
PLACE_FLAGS = SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOOWNERZORDER
SW_SHOWNOACTIVATE = 4
WS_CAPTION = 0x00C00000
MONITORINFOF_PRIMARY = 1
VK_BUTTONS = (0x01, 0x02, 0x04)        # left, right, middle (physical buttons)
UNMAXIMIZE_WAIT_S = 0.5
DPI_PER_MONITOR_V2 = -4                # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
ERROR_ACCESS_DENIED = 5
GAME_TITLES = ("Toontown Rewritten", "Corporate Clash")


# ── pure parts ──────────────────────────────────────────────────────────────

def rect_of(ltrb: Sequence[int]) -> Rect:
    left, top, right, bottom = (int(v) for v in ltrb)
    return (left, top, right - left, bottom - top)


def border_of(window: Sequence[int], visible: Optional[Sequence[int]]) -> tuple:
    """The invisible border (left, top, right, bottom) between GetWindowRect
    and the visible frame, both (l, t, r, b). None visible = no border."""
    if visible is None:
        return (0, 0, 0, 0)
    wl, wt, wr, wb = (int(v) for v in window)
    vl, vt, vr, vb = (int(v) for v in visible)
    return (max(0, vl - wl), max(0, vt - wt), max(0, wr - vr), max(0, wb - vb))


def window_rect_for(outer: Rect, border: Sequence[int]) -> Rect:
    """What SetWindowPos is asked for so the visible frame lands on
    ``outer``: the rectangle grown by the invisible border."""
    left, top, right, bottom = (int(v) for v in border)
    x, y, w, h = outer
    return (x - left, y - top, w + left + right, h + top + bottom)


def covers(window: Sequence[int], monitor: Sequence[int]) -> bool:
    return (window[0] <= monitor[0] and window[1] <= monitor[1]
            and window[2] >= monitor[2] and window[3] >= monitor[3])


def is_fullscreen(style: int, window: Optional[Sequence[int]],
                  monitor: Optional[Sequence[int]]) -> bool:
    """Borderless or exclusive fullscreen: no caption and the window covers
    its whole monitor (taskbar included)."""
    if window is None or monitor is None:
        return False
    return not (int(style) & WS_CAPTION) and covers(window, monitor)


def windows_name(major: int, minor: int, build: int) -> str:
    """'Windows 11 build 26300' (Windows 11 still reports 10.0)."""
    if (major, minor) == (10, 0):
        return f"Windows {11 if build >= 22000 else 10} build {build}"
    return f"Windows {major}.{minor} build {build}"


def dpi_name(awareness: Optional[int], v2: bool = False) -> str:
    if v2:
        return "per-monitor-v2"
    return {0: "unaware", 1: "system", 2: "per-monitor"}.get(awareness, "unknown")


def display_number(device: str) -> Optional[int]:
    m = re.search(r"(\d+)\s*$", device or "")
    return int(m.group(1)) if m else None


def screen_labels(entries: Sequence[tuple]) -> dict:
    """{device: label} from (device, friendly name, built in). A label is
    the monitor's own name ("DELL U2720Q"), "Built-in display" for a laptop
    panel without one, else "Display N" from \\\\.\\DISPLAYN; two alike get
    their display number after them."""
    raw = {}
    for device, friendly, built_in in entries:
        n = display_number(device)
        name = (friendly or "").strip()
        if not name:
            name = "Built-in display" if built_in else (f"Display {n}" if n else device)
        raw[device] = name
    counts: dict = {}
    for name in raw.values():
        counts[name] = counts.get(name, 0) + 1
    out = {}
    for device, name in raw.items():
        n = display_number(device)
        out[device] = f"{name} ({n})" if counts[name] > 1 and n else name
    return out


def is_game_title(title: str) -> bool:
    return any(t in (title or "") for t in GAME_TITLES)


# ── the Win32 calls (ctypes; faked in the tests) ───────────────────────────

class Monitor(NamedTuple):
    device: str          # szDevice, "\\.\DISPLAY1"
    monitor: LTRB        # rcMonitor
    work: LTRB           # rcWork: the taskbar and docked bars are out
    primary: bool


class Win32Api:
    """The handful of user32 / dwmapi calls the backend makes. Each returns
    None (or False) on failure instead of raising."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes as wt
        self._c = ctypes
        self._wt = wt
        u = ctypes.WinDLL("user32", use_last_error=True)
        self._u = u
        try:
            self._dwm = ctypes.WinDLL("dwmapi")
        except OSError:
            self._dwm = None
        self._local = threading.local()

        class RECT(ctypes.Structure):
            _fields_ = [("left", wt.LONG), ("top", wt.LONG),
                        ("right", wt.LONG), ("bottom", wt.LONG)]

        class MONITORINFOEXW(ctypes.Structure):
            _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", RECT), ("rcWork", RECT),
                        ("dwFlags", wt.DWORD), ("szDevice", wt.WCHAR * 32)]

        self.RECT, self.MONITORINFOEXW = RECT, MONITORINFOEXW
        self.MONITORENUMPROC = ctypes.WINFUNCTYPE(
            wt.BOOL, wt.HMONITOR, wt.HDC, ctypes.POINTER(RECT), wt.LPARAM)
        self.WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        H = wt.HWND
        sig = {
            "EnumDisplayMonitors": ([wt.HDC, ctypes.c_void_p, self.MONITORENUMPROC, wt.LPARAM], wt.BOOL),
            "GetMonitorInfoW": ([wt.HMONITOR, ctypes.POINTER(MONITORINFOEXW)], wt.BOOL),
            "MonitorFromWindow": ([H, wt.DWORD], wt.HMONITOR),
            "GetWindowRect": ([H, ctypes.POINTER(RECT)], wt.BOOL),
            "GetClientRect": ([H, ctypes.POINTER(RECT)], wt.BOOL),
            "ClientToScreen": ([H, ctypes.POINTER(wt.POINT)], wt.BOOL),
            "IsWindow": ([H], wt.BOOL),
            "IsWindowVisible": ([H], wt.BOOL),
            "IsIconic": ([H], wt.BOOL),
            "IsZoomed": ([H], wt.BOOL),
            "GetWindowLongW": ([H, ctypes.c_int], wt.LONG),
            "SetWindowPos": ([H, H, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                              wt.UINT], wt.BOOL),
            "ShowWindowAsync": ([H, ctypes.c_int], wt.BOOL),
            "GetAsyncKeyState": ([ctypes.c_int], ctypes.c_short),
            "GetForegroundWindow": ([], H),
            "EnumWindows": ([self.WNDENUMPROC, wt.LPARAM], wt.BOOL),
            "GetWindowTextW": ([H, wt.LPWSTR, ctypes.c_int], ctypes.c_int),
            "GetWindowTextLengthW": ([H], ctypes.c_int),
            "GetParent": ([H], H),
            "GetWindow": ([H, wt.UINT], H),
            "GetWindowThreadProcessId": ([H, ctypes.POINTER(wt.DWORD)], wt.DWORD),
        }
        for name, (args, res) in sig.items():
            fn = getattr(u, name)
            fn.argtypes, fn.restype = args, res
        # Windows 10 1607 and later; absent = not set, reported as such.
        for name, args, res in (
                ("GetThreadDpiAwarenessContext", [], ctypes.c_void_p),
                ("SetThreadDpiAwarenessContext", [ctypes.c_void_p], ctypes.c_void_p),
                ("GetAwarenessFromDpiAwarenessContext", [ctypes.c_void_p], ctypes.c_int),
                ("AreDpiAwarenessContextsEqual", [ctypes.c_void_p, ctypes.c_void_p], wt.BOOL),
                ("GetDpiForWindow", [H], wt.UINT)):
            fn = getattr(u, name, None)
            if fn is not None:
                fn.argtypes, fn.restype = args, res
        if self._dwm is not None:
            self._dwm.DwmGetWindowAttribute.argtypes = [H, wt.DWORD, ctypes.c_void_p, wt.DWORD]
            self._dwm.DwmGetWindowAttribute.restype = ctypes.c_long

    # -- this thread's DPI awareness -----------------------------------------

    def thread_dpi(self) -> str:
        """Set the calling thread to per-monitor v2 once, and say what it is."""
        mode = getattr(self._local, "dpi", None)
        if mode is not None:
            return mode
        u = self._u
        get = getattr(u, "GetThreadDpiAwarenessContext", None)
        if get is None:
            self._local.dpi = "unknown (no DPI API)"
            return self._local.dpi
        try:
            ctx = get()
            eq = getattr(u, "AreDpiAwarenessContextsEqual")
            if not eq(ctx, DPI_PER_MONITOR_V2):
                u.SetThreadDpiAwarenessContext(DPI_PER_MONITOR_V2)
                ctx = get()
            v2 = bool(eq(ctx, DPI_PER_MONITOR_V2))
            mode = dpi_name(int(u.GetAwarenessFromDpiAwarenessContext(ctx)), v2)
        except Exception as e:  # noqa: BLE001
            mode = f"unknown ({e!r})"
        self._local.dpi = mode
        return mode

    # -- monitors ------------------------------------------------------------

    def monitors(self) -> list:
        c = self._c
        found = []

        def cb(hmon, _hdc, _rect, _lp):
            info = self.MONITORINFOEXW()
            info.cbSize = c.sizeof(self.MONITORINFOEXW)
            if self._u.GetMonitorInfoW(hmon, c.byref(info)):
                m, w = info.rcMonitor, info.rcWork
                found.append(Monitor(info.szDevice, (m.left, m.top, m.right, m.bottom),
                                     (w.left, w.top, w.right, w.bottom),
                                     bool(info.dwFlags & MONITORINFOF_PRIMARY)))
            return True

        self._u.EnumDisplayMonitors(None, None, self.MONITORENUMPROC(cb), 0)
        return found

    def monitor_of(self, hwnd) -> Optional[LTRB]:
        c = self._c
        hmon = self._u.MonitorFromWindow(hwnd, 2)            # MONITOR_DEFAULTTONEAREST
        if not hmon:
            return None
        info = self.MONITORINFOEXW()
        info.cbSize = c.sizeof(self.MONITORINFOEXW)
        if not self._u.GetMonitorInfoW(hmon, c.byref(info)):
            return None
        m = info.rcMonitor
        return (m.left, m.top, m.right, m.bottom)

    def friendly_names(self) -> list:
        """(device, friendly name, built in) per active display path."""
        from utils.arrange import win32_displayconfig
        return win32_displayconfig.friendly_names(self._c, self._wt)

    # -- windows -------------------------------------------------------------

    def is_window(self, hwnd) -> bool:
        return bool(self._u.IsWindow(hwnd))

    def window_rect(self, hwnd) -> Optional[LTRB]:
        r = self.RECT()
        if not self._u.GetWindowRect(hwnd, self._c.byref(r)):
            return None
        return (r.left, r.top, r.right, r.bottom)

    def frame_bounds(self, hwnd) -> Optional[LTRB]:
        if self._dwm is None:
            return None
        r = self.RECT()
        hr = self._dwm.DwmGetWindowAttribute(hwnd, 9, self._c.byref(r), self._c.sizeof(r))
        if hr != 0 or r.right <= r.left or r.bottom <= r.top:
            return None
        return (r.left, r.top, r.right, r.bottom)

    def client_rect(self, hwnd) -> Optional[Rect]:
        r = self.RECT()
        if not self._u.GetClientRect(hwnd, self._c.byref(r)):
            return None
        p = self._wt.POINT(0, 0)
        if not self._u.ClientToScreen(hwnd, self._c.byref(p)):
            return None
        return (p.x, p.y, r.right - r.left, r.bottom - r.top)

    def style(self, hwnd) -> int:
        return int(self._u.GetWindowLongW(hwnd, -16)) & 0xFFFFFFFF   # GWL_STYLE

    def ex_style(self, hwnd) -> int:
        return int(self._u.GetWindowLongW(hwnd, -20)) & 0xFFFFFFFF   # GWL_EXSTYLE

    def is_iconic(self, hwnd) -> bool:
        return bool(self._u.IsIconic(hwnd))

    def is_zoomed(self, hwnd) -> bool:
        return bool(self._u.IsZoomed(hwnd))

    def dpi_of(self, hwnd) -> Optional[int]:
        fn = getattr(self._u, "GetDpiForWindow", None)
        return int(fn(hwnd)) if fn is not None else None

    def set_window_pos(self, hwnd, x, y, w, h, flags) -> tuple:
        """(ok, error code)."""
        ok = bool(self._u.SetWindowPos(hwnd, None, int(x), int(y), int(w), int(h), flags))
        return ok, (0 if ok else self._c.get_last_error())

    def show_no_activate(self, hwnd) -> bool:
        return bool(self._u.ShowWindowAsync(hwnd, SW_SHOWNOACTIVATE))

    def button_down(self, vk) -> bool:
        return bool(self._u.GetAsyncKeyState(vk) & 0x8000)

    def foreground(self) -> int:
        return int(self._u.GetForegroundWindow() or 0)

    def title(self, hwnd) -> str:
        n = self._u.GetWindowTextLengthW(hwnd)
        buf = self._c.create_unicode_buffer(n + 1)
        self._u.GetWindowTextW(hwnd, buf, n + 1)
        return buf.value

    def pid_of(self, hwnd) -> int:
        pid = self._wt.DWORD(0)
        self._u.GetWindowThreadProcessId(hwnd, self._c.byref(pid))
        return int(pid.value)

    def top_level_windows(self) -> list:
        """Visible top-level windows, top of the z-order first."""
        out = []

        def cb(hwnd, _lp):
            if self._u.IsWindowVisible(hwnd):
                out.append(int(hwnd))
            return True

        self._u.EnumWindows(self.WNDENUMPROC(cb), 0)
        return out

    def is_main_window(self, hwnd) -> bool:
        """No parent, no owner, not a child or a tool window: the rule
        services/window_manager.py uses for a game window."""
        if self._u.GetParent(hwnd) or self._u.GetWindow(hwnd, 4):   # GW_OWNER
            return False
        return not (self.style(hwnd) & 0x40000000 or self.ex_style(hwnd) & 0x80)


# ── the backend ─────────────────────────────────────────────────────────────

def _default_capability(hwnd) -> str:
    """"blocked" (its process runs above ours), "ok", or "unknown"."""
    from utils.win32_integrity import Capability, window_capability
    cap = window_capability(int(hwnd))
    if cap is Capability.BLOCKED_UIPI:
        return "blocked"
    return "unknown" if cap is Capability.UNKNOWN else "ok"


class _Move:
    """One SetWindowPos call on its own thread."""

    __slots__ = ("done", "ok", "err")

    def __init__(self) -> None:
        self.done = threading.Event()
        self.ok = False
        self.err = None


def _start_daemon(target: Callable[[], None]) -> None:
    threading.Thread(target=target, name="ttmt-arrange-move", daemon=True).start()


class Win32Backend:
    """The arranging backend for Windows."""

    name = "win32"

    def __init__(self, environ=None, api=None,
                 capability: Optional[Callable[[int], str]] = None,
                 sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic,
                 version: Optional[tuple] = None,
                 start: Callable[[Callable[[], None]], None] = _start_daemon) -> None:
        self._env = os.environ if environ is None else environ
        self._api = api if api is not None else Win32Api()
        self._capability = capability or _default_capability
        self._sleep = sleep
        self._clock = clock
        self._version = version
        self._start = start
        self._labels: dict = {}
        self._errors: dict = {}
        self._blocked_last: dict = {}
        self._moves: dict = {}
        self._lock = threading.Lock()
        self._closed = False

    @staticmethod
    def _hwnd(wid) -> int:
        return int(wid)

    def close(self) -> None:
        """The arranger stopped: a call still waiting on a game finishes on
        its own thread and is no one's business any more."""
        with self._lock:
            self._closed = True
            self._moves.clear()
            self._errors.clear()

    def forget(self, wid) -> None:
        """The window is gone: so is its move."""
        with self._lock:
            self._moves.pop(str(wid), None)
            self._errors.pop(str(wid), None)
        self._blocked_last.pop(str(wid), None)

    def placed(self, wid) -> Optional[bool]:
        """Whether the window's last move returned: True, False (the call
        failed: ``refusal`` says why), None while the game has not taken it."""
        with self._lock:
            move = self._moves.get(str(wid))
        if move is None:
            return True
        if not move.done.is_set():
            return None
        return move.ok

    def wait_placed(self, wid, timeout: float) -> Optional[bool]:
        """``placed`` once the call returned or ``timeout`` passed (for the
        probe and the check scripts; the controller polls instead)."""
        with self._lock:
            move = self._moves.get(str(wid))
        if move is not None:
            move.done.wait(timeout)
        return self.placed(wid)

    # -- facts -------------------------------------------------------------

    def wm_name(self) -> str:
        if self._version is not None:
            major, minor, build = self._version
        else:
            v = sys.getwindowsversion()
            major, minor, build = v.major, v.minor, v.build
        return f"{windows_name(major, minor, build)} dpi={self._api.thread_dpi()}"

    def screens(self) -> list:
        override = self._env.get(ENV_SCREENS, "")
        if override:
            screens = parse_screens(override)
            self._labels = {s.id: s.id for s in screens}
            return screens
        self._api.thread_dpi()
        monitors = self._api.monitors()
        try:
            names = {d: (f, b) for d, f, b in self._api.friendly_names()}
        except Exception:
            names = {}
        self._labels = screen_labels([(m.device, *names.get(m.device, ("", False)))
                                      for m in monitors])
        return [Screen(m.device, rect_of(m.work), m.primary) for m in monitors]

    def screen_label(self, screen_id: str) -> str:
        """A name a person recognises for the Settings picker."""
        return self._labels.get(screen_id, screen_id)

    def outer_rect(self, wid) -> Optional[Rect]:
        hwnd = self._hwnd(wid)
        self._api.thread_dpi()
        if not self._api.is_window(hwnd):
            return None
        visible = self._api.frame_bounds(hwnd) or self._api.window_rect(hwnd)
        return rect_of(visible) if visible is not None else None

    def client_rect(self, wid) -> Optional[Rect]:
        self._api.thread_dpi()
        return self._api.client_rect(self._hwnd(wid))

    def border(self, wid) -> tuple:
        hwnd = self._hwnd(wid)
        window = self._api.window_rect(hwnd)
        if window is None:
            return (0, 0, 0, 0)
        return border_of(window, self._api.frame_bounds(hwnd))

    def state(self, wid) -> WindowState:
        hwnd = self._hwnd(wid)
        self._api.thread_dpi()
        if not self._api.is_window(hwnd):
            return WindowState()
        iconic = self._api.is_iconic(hwnd)
        full = False
        if not iconic:
            full = is_fullscreen(self._api.style(hwnd), self._api.window_rect(hwnd),
                                 self._api.monitor_of(hwnd))
        return WindowState(fullscreen=full, maximized=self._api.is_zoomed(hwnd),
                           hidden=iconic, blocked=self._blocked(wid, hwnd))

    def _blocked(self, wid, hwnd) -> bool:
        """Its process runs above ours. A read that cannot be made keeps the
        last answer, so one failed read neither takes a window out nor puts
        it back."""
        try:
            cap = self._capability(hwnd)
        except Exception:
            cap = "unknown"
        if cap != "unknown":
            self._blocked_last[str(wid)] = cap == "blocked"
        return self._blocked_last.get(str(wid), False)

    def pointer_down(self) -> bool:
        # GetAsyncKeyState reads the PHYSICAL buttons; with the buttons
        # swapped (SM_SWAPBUTTON) the primary is VK_RBUTTON. Any of the
        # three counts, so a swap changes nothing here.
        try:
            return any(self._api.button_down(vk) for vk in VK_BUTTONS)
        except Exception:
            return False

    # -- the one call ------------------------------------------------------

    def place(self, wid, outer: Rect) -> bool:
        """Ask for the window's visible frame at ``outer``: the call runs on
        its own thread (``placed`` says when it returned). Restores a
        maximized window first; leaves a minimized one alone (True: the
        controller places it once it is back). A window whose last move has
        not returned is not asked again (True). Never raises, activates or
        focuses."""
        hwnd = self._hwnd(wid)
        key = str(wid)
        with self._lock:
            move = self._moves.get(key)
            if move is not None and not move.done.is_set():
                return True
            self._moves.pop(key, None)
        try:
            self._api.thread_dpi()
            if self._api.is_iconic(hwnd):
                return True
            if self._api.is_zoomed(hwnd):
                self._api.show_no_activate(hwnd)
                # The restored window has its own border and frame: measure
                # them only once it is no longer maximized.
                end = self._clock() + UNMAXIMIZE_WAIT_S
                while self._api.is_zoomed(hwnd) and self._clock() < end:
                    self._sleep(0.02)
            window = self._api.window_rect(hwnd)
            if window is None:
                return self._failed(key, None)
            x, y, w, h = window_rect_for(outer, border_of(window, self._api.frame_bounds(hwnd)))
        except Exception as e:  # noqa: BLE001
            return self._failed(key, repr(e))
        move = _Move()
        with self._lock:
            if self._closed:
                return False
            self._moves[key] = move
            self._errors[key] = None
        try:
            self._start(lambda: self._move(hwnd, key, move, (x, y, w, h)))
        except Exception as e:  # noqa: BLE001  (no thread to be had)
            self._finish(key, move, False, repr(e))
            return False
        return True

    def _failed(self, key: str, err) -> bool:
        move = _Move()
        with self._lock:
            self._moves[key] = move
        self._finish(key, move, False, err)
        return False

    def _move(self, hwnd: int, key: str, move: _Move, rect: tuple) -> None:
        """On the move's own thread: SetWindowPos, which returns once the
        game's thread has handled it. The thread is set per-monitor aware
        first, like every thread the backend calls from."""
        try:
            self._api.thread_dpi()
            x, y, w, h = rect
            ok, err = self._api.set_window_pos(hwnd, x, y, w, h, PLACE_FLAGS)
        except Exception as e:  # noqa: BLE001
            ok, err = False, repr(e)
        self._finish(key, move, ok, err)

    def _finish(self, key: str, move: _Move, ok: bool, err) -> None:
        move.ok, move.err = bool(ok), (None if ok else err)
        with self._lock:
            if not self._closed and self._moves.get(key) is move:
                self._errors[key] = move.err
        move.done.set()

    def refusal(self, wid) -> Optional[str]:
        """Why a window stayed put, for the controller's "refused" line."""
        try:
            if self._capability(self._hwnd(wid)) == "blocked":
                return ("the game runs as administrator and MultiTool does not;"
                        " start both the same way")
        except Exception:
            pass
        err = self._errors.get(str(wid))
        if err == ERROR_ACCESS_DENIED:
            return "Windows denied the move (access denied)"
        if err:
            return f"SetWindowPos failed ({err})"
        return None

    # -- for the probe and the check ---------------------------------------

    def game_windows(self) -> list:
        """(hwnd, title) of every window titled like a game, top first.
        Read-only: the probe lists them; nothing here moves one."""
        out = []
        for hwnd in self._api.top_level_windows():
            title = self._api.title(hwnd)
            if is_game_title(title) and self._api.is_main_window(hwnd):
                out.append((hwnd, title))
        return out


def create_backend(platform: str | None = None, environ=None):
    """The Windows backend, or None off Windows."""
    platform = sys.platform if platform is None else platform
    if platform != "win32":
        return None
    try:
        return Win32Backend(environ=environ)
    except Exception:
        return None


# ── read-only probe ─────────────────────────────────────────────────────────

def _probe(argv: Sequence[str]) -> int:
    import argparse
    parser = argparse.ArgumentParser(prog="python -m utils.arrange.win32")
    parser.add_argument("--place", nargs=2, metavar=("HWND", "X,Y,W,H"),
                        help="move one window's visible frame there")
    args = parser.parse_args(argv)
    b = Win32Backend()
    api = b._api
    if args.place:
        hwnd, geo = args.place
        x, y, w, h = (int(v) for v in geo.split(","))
        print(f"before  {b.outer_rect(hwnd)}  state={tuple(b.state(hwnd))}")
        print(f"place   {b.place(hwnd, (x, y, w, h))} -> {(x, y, w, h)}"
              f"  returned={b.wait_placed(hwnd, 5.0)} error={b._errors.get(str(hwnd))}")
        last, end = None, time.monotonic() + 1.5
        while time.monotonic() < end:
            time.sleep(0.1)
            now = b.outer_rect(hwnd)
            if now == last:
                break
            last = now
        print(f"after   {last}  window={api.window_rect(int(hwnd))}"
              f"  border={b.border(hwnd)}  refusal={b.refusal(hwnd)}")
        return 0
    print(f"wm      {b.wm_name()}")
    print(f"pointer button down: {b.pointer_down()}")
    for m, s in zip(api.monitors(), b.screens()):
        print(f"screen  {s.id} \"{b.screen_label(s.id)}\"{' (primary)' if s.primary else ''}"
              f"  monitor={rect_of(m.monitor)}  area={s.area}")
    for hwnd, title in b.game_windows():
        print(f"window  {hwnd} {title!r} pid={api.pid_of(hwnd)}"
              f"  window={api.window_rect(hwnd)}  visible={api.frame_bounds(hwnd)}"
              f"  border={b.border(hwnd)}  outer={b.outer_rect(hwnd)}"
              f"  client={b.client_rect(hwnd)}  dpi={api.dpi_of(hwnd)}"
              f"  state={dict(b.state(hwnd)._asdict())}"
              f"  elevated-from-here={b._capability(hwnd) == 'blocked'}")
    return 0


if __name__ == "__main__":
    sys.exit(_probe(sys.argv[1:]))
