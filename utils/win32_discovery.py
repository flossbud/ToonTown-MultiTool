"""Win32 window discovery for click sync: client-area geometry and a
stacking-aware point hit test. Mirrors utils/x11_discovery's contracts
(geometry tuple semantics, tri-state hit test) so the service and tab
wiring stay platform-agnostic.

win32 APIs are imported lazily INSIDE functions: the module must import
cleanly on every platform (main.py --self-check sweeps all modules, and
the Linux CI unit tests patch sys.modules with fakes).
"""
from __future__ import annotations


def _get_ancestor_root(hwnd: int) -> int:
    """GetAncestor(GA_ROOT): the toplevel for any (child) hwnd. ctypes
    rather than win32gui — present in every pywin32/ctypes combination.
    Explicit prototypes: the default c_int restype SIGN-EXTENDS handles
    whose bit 31 is set, yielding negative ids that never string-match
    the window manager's pywin32 hwnds."""
    import ctypes
    from ctypes import wintypes
    fn = ctypes.windll.user32.GetAncestor
    fn.argtypes = (wintypes.HWND, wintypes.UINT)
    fn.restype = wintypes.HWND  # void-p based: returns int or None
    return int(fn(hwnd, 2) or 0)  # GA_ROOT = 2


def get_window_geometry(wid: str) -> tuple[int, int, int, int] | None:
    """(screen_x, screen_y, width, height) of the CLIENT area, physical
    pixels (the app is per-monitor DPI aware via Qt). None on any failure
    (dead hwnd, malformed wid, win32 error) — same contract as
    x11_discovery.get_window_geometry."""
    try:
        import win32gui
        hwnd = int(wid)
        left, top, right, bottom = win32gui.GetClientRect(hwnd)
        x, y = win32gui.ClientToScreen(hwnd, (0, 0))
        return (int(x), int(y), int(right - left), int(bottom - top))
    except Exception:
        return None


def is_window_minimized(wid: str) -> bool:
    """IsIconic. False when it cannot be read."""
    try:
        import win32gui
        return bool(win32gui.IsIconic(int(wid)))
    except Exception:
        return False


_GWL_STYLE = -16
_GWL_EXSTYLE = -20
_WS_MINIMIZE = 0x20000000
_WS_EX_TOOLWINDOW = 0x00000080
_SPI_GETWORKAREA = 0x0030


def _frame_insets(style: int, ex_style: int) -> tuple[int, int, int, int]:
    """(left, top, right, bottom) of the frame a window of this style draws
    around its client area (AdjustWindowRectEx on an empty rectangle).
    Zeros on failure."""
    try:
        import ctypes
        from ctypes import wintypes
        fn = ctypes.windll.user32.AdjustWindowRectEx
        fn.argtypes = (ctypes.POINTER(wintypes.RECT), wintypes.DWORD,
                       wintypes.BOOL, wintypes.DWORD)
        fn.restype = wintypes.BOOL
        r = wintypes.RECT(0, 0, 0, 0)
        if not fn(ctypes.byref(r), (style & ~_WS_MINIMIZE) & 0xFFFFFFFF, False,
                  ex_style & 0xFFFFFFFF):
            return (0, 0, 0, 0)
        return (-r.left, -r.top, r.right, r.bottom)
    except Exception:
        return (0, 0, 0, 0)


def _work_area_origin() -> tuple[int, int]:
    """Top-left of the primary monitor's work area: where GetWindowPlacement's
    workspace coordinates start. (0, 0) on failure."""
    try:
        import ctypes
        from ctypes import wintypes
        r = wintypes.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(_SPI_GETWORKAREA, 0,
                                                      ctypes.byref(r), 0):
            return (int(r.left), int(r.top))
    except Exception:
        pass
    return (0, 0)


def get_restored_window_geometry(wid: str) -> tuple[int, int, int, int] | None:
    """get_window_geometry, except for a minimized window. While it is
    minimized, its client area is empty (Windows parks it near -32000,
    -32000). For it this gives the client area it has when restored:
    GetWindowPlacement's frame less the frame its style draws.

    The window list's size test and its order read this, so a minimized game
    stays listed in its place. On X11 an iconified window keeps its geometry
    and stays listed. Dropped from the list, a minimized game lost its seat,
    its strip state and its arrange entry, and came back as a new window
    (case N, W2). Strips and click sync read get_window_geometry: a minimized
    game has nothing to show on. None on failure, as get_window_geometry."""
    g = get_window_geometry(wid)
    if g is not None and g[2] > 0 and g[3] > 0:
        return g
    try:
        import win32gui
        hwnd = int(wid)
        if not win32gui.IsIconic(hwnd):
            return g
        left, top, right, bottom = win32gui.GetWindowPlacement(hwnd)[4]
        style = int(win32gui.GetWindowLong(hwnd, _GWL_STYLE))
        ex_style = int(win32gui.GetWindowLong(hwnd, _GWL_EXSTYLE))
        if not ex_style & _WS_EX_TOOLWINDOW:   # else already screen coordinates
            ox, oy = _work_area_origin()
            left, top, right, bottom = left + ox, top + oy, right + ox, bottom + oy
        il, it, ir, ib = _frame_insets(style, ex_style)
        w, h = (right - left) - il - ir, (bottom - top) - it - ib
        if w <= 0 or h <= 0:
            return g
        return (int(left + il), int(top + it), int(w), int(h))
    except Exception:
        return g


def toplevel_at_point(root_x: int, root_y: int) -> str | None:
    """Tri-state, same contract as x11_discovery.toplevel_at_point:
    a toplevel hwnd string when a window contains the point; "" (empty)
    when the lookup SUCCEEDED but nothing is there; None only on lookup
    FAILURE. WindowFromPoint returns the deepest child under the point;
    GA_ROOT normalizes to the toplevel, which is what the window manager
    tracks (EnumWindows hwnds), so callers compare directly — no
    frame-vs-client ancestor walk exists on Windows."""
    try:
        import win32gui
        hwnd = win32gui.WindowFromPoint((int(root_x), int(root_y)))
        if not hwnd:
            return ""
        root = _get_ancestor_root(int(hwnd))
        return str(root or int(hwnd))
    except Exception:
        return None
