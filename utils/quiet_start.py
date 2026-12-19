"""A start with game windows already open: the window comes up behind them.

The player who starts MultiTool while playing keeps the keyboard in the
game, and no strip is covered: the window is shown without being activated
and stacked just below the lowest game window. A start with no game window
open is as before, in front and active. Only the first show of a start is
quiet: a second copy's request and the tray's Open bring the window in
front and activate it, as always (LaunchpadWindow.show_window).

The window list is filled by a poll thread that has not passed yet when
the window first shows, so the start reads the game windows itself: a
probe on a thread of its own, started before the window is built, runs the
list's own scan (services.window_manager.find_game_window_candidates), and
the show waits for it at most WAIT_S. No answer in time counts as no game
open: the window is shown in front, as before.

Stacking, per platform:
- Windows: SetWindowPos with the lowest listed game as the window to
  follow, so the window goes right below it; HWND_BOTTOM if that fails.
- X11: _NET_RESTACK_WINDOW (source pager, detail Below, sibling the lowest
  game in _NET_CLIENT_LIST_STACKING), the request utils/x11_transient.py
  sends with Above for the ghost cursors.
- Anything else (macOS, Wayland): QWindow lower(). Neither keeps the game
  active: macOS makes a started app the active one, and on Wayland the
  compositor decides and a client cannot restack.
The restack is sent again at RESTACK_MS (on X11 a request on a connection
of our own can reach the window manager before Qt's map), unless the
player has activated the window by then.
"""
from __future__ import annotations

import threading
from typing import Callable, Optional

WAIT_S = 1.0
RESTACK_MS = (0, 200, 800)

STAMP_BEHIND = ("[Start] {n} game window(s) open: the window is shown behind them, "
                "without the keyboard ({how})")
STAMP_FRONT = "[Start] no game window open: the window is shown in front"
STAMP_UNKNOWN = ("[Start] the game windows could not be read in {s:.1f} s: "
                 "the window is shown in front")


class GameWindowProbe:
    """The game windows open at the start, read on a thread of its own."""

    def __init__(self, find: Optional[Callable] = None) -> None:
        real = find is None
        if real:
            from services.window_manager import find_game_window_candidates as find
        self._find, self._real = find, real
        self._done = threading.Event()
        self._wids: Optional[list[str]] = None
        threading.Thread(target=self._run, name="ttmt-start-probe", daemon=True).start()

    def _run(self) -> None:
        try:
            wids, _games = self._find()
            self._wids = [str(w) for w in wids]
        except Exception as error:  # noqa: BLE001
            print(f"[Start] the game windows could not be read: {error!r}")
        finally:
            if self._real:
                # The X11 scan opened a display for this thread.
                try:
                    from utils import x11_discovery
                    x11_discovery.close_thread_display()
                except Exception:  # noqa: BLE001
                    pass
            self._done.set()

    def result(self, wait: float = WAIT_S) -> Optional[list[str]]:
        """The game window ids, [] when none is open, None when they were
        not read in time or could not be read."""
        if not self._done.wait(wait):
            return None
        return self._wids


def show_at_start(window, show: Callable[[], None], games: Optional[list[str]],
                  *, stack: Optional[Callable] = None) -> str:
    """Show the window for the start, behind ``games`` when any is open,
    else as ``show`` does. Returns the stamp to log."""
    if not games:
        show()
        return STAMP_FRONT if games == [] else STAMP_UNKNOWN.format(s=WAIT_S)
    from PySide6.QtCore import Qt, QTimer
    stack = stack or stack_below
    window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
    try:
        show()
    finally:
        # Every later show is the player's: in front and active, as before.
        QTimer.singleShot(0, window, lambda: window.setAttribute(
            Qt.WidgetAttribute.WA_ShowWithoutActivating, False))
    said = []

    def restack() -> None:
        if not window.isVisible() or window.isActiveWindow():
            return                       # the player brought it in front
        try:
            done = stack(window, games)
        except Exception as error:  # noqa: BLE001
            done = f"failed: {error!r}"
        if done != (said[-1] if said else None) and done.startswith(("failed", "not ")):
            print(f"[Start] the window could not be put behind the games: {done}")
        said.append(done)

    for ms in RESTACK_MS:
        QTimer.singleShot(ms, window, restack)
    return STAMP_BEHIND.format(n=len(games), how=method())


def method() -> str:
    """How the window is put behind the games here, for the stamp."""
    name = _platform_name()
    if name == "windows":
        return "SetWindowPos below the lowest game"
    if name == "xcb":
        return "_NET_RESTACK_WINDOW below the lowest game"
    if name == "cocoa":
        return "lowered; macOS makes a started app the active one"
    return f"lowered; {name or 'this platform'} cannot restack"


def stack_below(window, games: list[str]) -> str:
    """Put the window right below the lowest of ``games``. Says what was
    done ("below <id>", "at the bottom", "lowered") or why not."""
    name = _platform_name()
    own = int(window.winId())
    if name == "windows":
        return _stack_win32(own, games)
    if name == "xcb":
        return _stack_x11(own, games)
    window.lower()
    return "lowered"


def _platform_name() -> str:
    try:
        from PySide6.QtGui import QGuiApplication
        return (QGuiApplication.platformName() or "").lower()
    except Exception:  # noqa: BLE001
        return ""


# -- Windows --------------------------------------------------------------------

SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x0001, 0x0002, 0x0010
HWND_BOTTOM = 1
GW_HWNDNEXT = 2


def lowest_of(top_first: list[int], games: list[str]) -> Optional[int]:
    """The last of ``games`` in a top-first z-order."""
    want = {int(g) for g in games}
    lowest = None
    for h in top_first:
        if h in want:
            lowest = h
    return lowest


def _win32_zorder() -> list[int]:
    import ctypes
    from ctypes import wintypes as wt
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.GetTopWindow.argtypes, u.GetTopWindow.restype = [wt.HWND], wt.HWND
    u.GetWindow.argtypes, u.GetWindow.restype = [wt.HWND, wt.UINT], wt.HWND
    out = []
    h = u.GetTopWindow(None)
    while h and len(out) < 20000:
        out.append(int(ctypes.cast(h, ctypes.c_void_p).value or 0))
        h = u.GetWindow(h, GW_HWNDNEXT)
    return out


def _stack_win32(own: int, games: list[str], *, zorder=None, set_pos=None) -> str:
    import ctypes
    if set_pos is None:
        from ctypes import wintypes as wt
        u = ctypes.WinDLL("user32", use_last_error=True)
        u.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, wt.UINT]
        u.SetWindowPos.restype = wt.BOOL

        def set_pos(after):
            if u.SetWindowPos(own, after, 0, 0, 0, 0,
                              SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE):
                return 0
            return ctypes.get_last_error() or -1
    lowest = lowest_of((zorder or _win32_zorder)(), games)
    error = None
    if lowest is not None:
        error = set_pos(lowest)
        if not error:
            return f"below {lowest}"
    bottom = set_pos(HWND_BOTTOM)
    if not bottom:
        return ("at the bottom" if lowest is None
                else f"at the bottom (below {lowest} refused, error {error})")
    return f"not restacked (error {bottom})"


# -- X11 ------------------------------------------------------------------------

def _stack_x11(own: int, games: list[str]) -> str:
    from Xlib import X
    from utils.x11_display import open_display
    from Xlib.protocol import event as xevent
    d = open_display()
    try:
        root = d.screen().root
        prop = root.get_full_property(d.intern_atom("_NET_CLIENT_LIST_STACKING"), 0)
        order = [int(v) for v in prop.value] if prop else []
        if own not in order:
            return "not managed yet"
        want = {int(g) for g in games}
        lowest = next((w for w in order if w in want), None)    # bottom to top
        if lowest is not None and order.index(own) < order.index(lowest):
            return f"below {lowest}"                            # already there
        # data.l = [source (2 = pager/user), sibling, detail, 0, 0]; with no
        # sibling the window goes to the bottom of its layer.
        ev = xevent.ClientMessage(
            window=d.create_resource_object("window", own),
            client_type=d.intern_atom("_NET_RESTACK_WINDOW"),
            data=(32, [2, lowest or 0, X.Below, 0, 0]))
        root.send_event(ev, event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask)
        d.sync()
        return f"below {lowest}" if lowest is not None else "at the bottom"
    finally:
        d.close()
