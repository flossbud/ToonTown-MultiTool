"""Arranging game windows on macOS: the screens, a window's outer rectangle
and state, and the request that moves it.

Every rectangle is in points, in the global space the window server and the
Accessibility API share: the origin is the top left of the primary screen,
y grows downward. A window's rectangle is its OUTER one (its frame, title
bar included), as in utils/arrange/layout.py. A window id is the window
server's number for it (kCGWindowNumber), as everywhere else on macOS.

Reading goes through the window list (no permission needed). Moving and
the window's state go through the Accessibility API, which another app's
window only answers once the player has allowed MultiTool under System
Settings > Privacy & Security > Accessibility. Until then nothing moves and
refusal() says why. Nothing here raises, activates or focuses a window.

A screen's area is its visible frame: the screen less the menu bar and the
Dock. Its id is made of what the monitor says about itself (vendor, model,
serial), which stays the same across restarts and re-plugging;
screen_label() gives the name a person knows it by.

A game that is not answering (loading, busy) answers the Accessibility set
with an error after AX_TIMEOUT_S, and the controller calls it refused. The
request may still be applied when the game gets to it, as on Windows, where
that showed as a false "refused" (see utils/arrange/win32.py; there the
call now runs on a thread of its own and the controller waits, see
"pending" in utils/arrange/controller.py). Not validated on a Mac: nothing
here does that yet.

Read-only probe for a live check, and a one-window move:

    python -m utils.arrange.macos
    python -m utils.arrange.macos --place WID X,Y,W,H
"""
from __future__ import annotations

import sys
import threading
import time
from typing import Optional, Sequence

from utils.arrange.layout import Rect, Screen
from utils.arrange.x11 import WindowState, describe_screens  # noqa: F401 (same shapes)

AX_TIMEOUT_S = 0.5            # a game that does not answer must not stall a pass
FRAME_TOLERANCE = 2           # points: an AX frame and a window-list frame agree within this
NEEDS_PERMISSION = ("MultiTool is not allowed to move windows yet: turn it on under"
                    " System Settings > Privacy & Security > Accessibility")


# ── pure parts ───────────────────────────────────────────────────────────

def flip_rect(rect: Sequence[float], primary_height: float) -> Rect:
    """An AppKit rectangle (origin bottom left of the primary screen, y up)
    as (x, y, w, h) from the top left of the primary screen, y down."""
    x, y, w, h = (float(v) for v in rect)
    return (int(round(x)), int(round(primary_height - (y + h))),
            int(round(w)), int(round(h)))


def same_frame(a: Sequence[float], b: Sequence[float],
               tolerance: float = FRAME_TOLERANCE) -> bool:
    return all(abs(float(p) - float(q)) <= tolerance for p, q in zip(a, b))


def display_id(vendor: int, model: int, serial: int, number: int) -> str:
    """A screen's id from what the monitor says about itself, which stays
    the same across restarts and re-plugging; the window server's number
    for it when the monitor says nothing."""
    vendor, model, serial = int(vendor or 0), int(model or 0), int(serial or 0)
    if not (vendor or model or serial):
        return f"display-{int(number)}"
    return f"display-{vendor:x}-{model:x}-{serial:x}"


def unique_ids(ids: Sequence[str]) -> list[str]:
    """Two monitors of one make that give no serial get a number after
    their id, in the order the system lists them."""
    count: dict = {}
    for sid in ids:
        count[sid] = count.get(sid, 0) + 1
    seen: dict = {}
    out = []
    for sid in ids:
        if count[sid] == 1:
            out.append(sid)
        else:
            seen[sid] = seen.get(sid, 0) + 1
            out.append(f"{sid}#{seen[sid]}")
    return out


def screen_labels(entries: Sequence[tuple]) -> dict:
    """{id: label} from (id, name, built in). Two screens of one name get
    a number after it."""
    names = {}
    for sid, name, built_in in entries:
        names[sid] = (name or "").strip() or ("Built-in display" if built_in else "Display")
    seen: dict = {}
    for sid in names:
        seen.setdefault(names[sid], []).append(sid)
    out = {}
    for name, sids in seen.items():
        for n, sid in enumerate(sids, 1):
            out[sid] = name if len(sids) == 1 else f"{name} ({n})"
    return out


# ── the system, behind one small object a test replaces ──────────────────

class _Native:
    """Every call into macOS. Imports are inside so the module loads on any
    host."""

    def trusted(self) -> bool:
        try:
            from ApplicationServices import AXIsProcessTrusted
            return bool(AXIsProcessTrusted())
        except Exception:
            return False

    def window_info(self, wid) -> Optional[tuple]:
        """(pid, (x, y, w, h), on screen) from the window list, or None."""
        try:
            import Quartz
            found = Quartz.CGWindowListCopyWindowInfo(
                Quartz.kCGWindowListOptionIncludingWindow, int(wid))
            for entry in found or ():
                if int(entry.get("kCGWindowNumber", -1)) != int(wid):
                    continue
                b = entry.get("kCGWindowBounds") or {}
                rect = (int(b.get("X", 0)), int(b.get("Y", 0)),
                        int(b.get("Width", 0)), int(b.get("Height", 0)))
                if rect[2] <= 0 or rect[3] <= 0:
                    return None
                return (int(entry.get("kCGWindowOwnerPID")), rect,
                        bool(entry.get("kCGWindowIsOnscreen", False)))
        except Exception:
            pass
        return None

    def screens(self) -> list[tuple]:
        """(id, name, built in, visible rect top-left, primary) per screen."""
        import AppKit
        import Quartz
        screens = list(AppKit.NSScreen.screens())
        if not screens:
            return []
        primary_height = screens[0].frame().size.height
        out = []
        for index, screen in enumerate(screens):
            v = screen.visibleFrame()
            rect = flip_rect((v.origin.x, v.origin.y, v.size.width, v.size.height),
                             primary_height)
            number = screen.deviceDescription().get("NSScreenNumber")
            sid, built_in = f"display-{index}", False
            try:
                number = int(number)
                built_in = bool(Quartz.CGDisplayIsBuiltin(number))
                sid = display_id(Quartz.CGDisplayVendorNumber(number),
                                 Quartz.CGDisplayModelNumber(number),
                                 Quartz.CGDisplaySerialNumber(number), number)
            except Exception:
                pass
            try:
                name = str(screen.localizedName())
            except Exception:
                name = ""
            out.append((sid, name, built_in, rect, index == 0))
        ids = unique_ids([entry[0] for entry in out])
        return [(sid,) + entry[1:] for sid, entry in zip(ids, out)]

    def pointer_down(self) -> bool:
        try:
            import Quartz
            state = Quartz.kCGEventSourceStateCombinedSessionState
            return any(Quartz.CGEventSourceButtonState(state, button)
                       for button in (Quartz.kCGMouseButtonLeft, Quartz.kCGMouseButtonRight,
                                      Quartz.kCGMouseButtonCenter))
        except Exception:
            return False

    # -- the Accessibility API ---------------------------------------------

    def ax_window(self, pid: int, frame: Rect):
        """The app's window whose frame is ``frame``, or None."""
        from ApplicationServices import (
            AXUIElementCopyAttributeValue, AXUIElementCreateApplication,
            AXUIElementSetMessagingTimeout)
        app = AXUIElementCreateApplication(int(pid))
        AXUIElementSetMessagingTimeout(app, AX_TIMEOUT_S)
        err, windows = AXUIElementCopyAttributeValue(app, "AXWindows", None)
        if err != 0 or not windows:
            return None
        for win in windows:
            got = self.ax_frame(win)
            if got is not None and same_frame(got, frame):
                return win
        return None

    def ax_frame(self, win) -> Optional[tuple]:
        from ApplicationServices import (
            AXUIElementCopyAttributeValue, AXValueGetValue,
            kAXValueCGPointType, kAXValueCGSizeType)
        err_p, pos = AXUIElementCopyAttributeValue(win, "AXPosition", None)
        err_s, size = AXUIElementCopyAttributeValue(win, "AXSize", None)
        if err_p != 0 or err_s != 0:
            return None
        ok_p, point = AXValueGetValue(pos, kAXValueCGPointType, None)
        ok_s, extent = AXValueGetValue(size, kAXValueCGSizeType, None)
        if not ok_p or not ok_s:
            return None
        return (point.x, point.y, extent.width, extent.height)

    def ax_flag(self, win, name: str) -> bool:
        from ApplicationServices import AXUIElementCopyAttributeValue
        err, value = AXUIElementCopyAttributeValue(win, name, None)
        return err == 0 and bool(value)

    def ax_settable(self, win, name: str) -> bool:
        from ApplicationServices import AXUIElementIsAttributeSettable
        err, settable = AXUIElementIsAttributeSettable(win, name, None)
        return err == 0 and bool(settable)

    def ax_set_position(self, win, x: float, y: float) -> int:
        import Quartz
        from ApplicationServices import (
            AXUIElementSetAttributeValue, AXValueCreate, kAXValueCGPointType)
        value = AXValueCreate(kAXValueCGPointType, Quartz.CGPoint(float(x), float(y)))
        return int(AXUIElementSetAttributeValue(win, "AXPosition", value))

    def ax_set_size(self, win, w: float, h: float) -> int:
        import Quartz
        from ApplicationServices import (
            AXUIElementSetAttributeValue, AXValueCreate, kAXValueCGSizeType)
        value = AXValueCreate(kAXValueCGSizeType, Quartz.CGSize(float(w), float(h)))
        return int(AXUIElementSetAttributeValue(win, "AXSize", value))


# ── the backend ──────────────────────────────────────────────────────────

class MacOSBackend:
    """The arranging backend for macOS (window list + Accessibility API)."""

    name = "macos"

    def __init__(self, native=None) -> None:
        self._native = native if native is not None else _Native()
        self._labels: dict = {}
        self._why: dict = {}          # window id -> why the last move did nothing
        self._lock = threading.Lock()

    def close(self) -> None:
        pass

    # -- facts -------------------------------------------------------------

    def wm_name(self) -> str:
        return "quartz" if self._native.trusted() else "quartz (no Accessibility permission)"

    def screens(self) -> list[Screen]:
        found = self._native.screens()
        labels = screen_labels([(sid, name, built_in) for sid, name, built_in, _r, _p in found])
        with self._lock:
            self._labels = labels
        return [Screen(sid, rect, primary) for sid, _n, _b, rect, primary in found
                if rect[2] > 0 and rect[3] > 0]

    def screen_label(self, screen_id: str) -> str:
        """A name a person recognises for the Settings picker."""
        with self._lock:
            return self._labels.get(screen_id, screen_id)

    def outer_rect(self, wid) -> Optional[Rect]:
        info = self._native.window_info(wid)
        return info[1] if info is not None else None

    def _ax(self, wid):
        """(the window's Accessibility element or None, why not)."""
        if not self._native.trusted():
            return None, NEEDS_PERMISSION
        info = self._native.window_info(wid)
        if info is None:
            return None, "the window is gone"
        try:
            win = self._native.ax_window(info[0], info[1])
        except Exception as e:
            return None, f"the Accessibility API failed ({e!r})"
        if win is None:
            return None, "the game did not answer the Accessibility API"
        return win, ""

    def state(self, wid) -> WindowState:
        win, _why = self._ax(wid)
        if win is None:
            return WindowState()
        try:
            return WindowState(fullscreen=self._native.ax_flag(win, "AXFullScreen"),
                               maximized=False,
                               hidden=self._native.ax_flag(win, "AXMinimized"))
        except Exception:
            return WindowState()

    def pointer_down(self) -> bool:
        return self._native.pointer_down()

    # -- moving ------------------------------------------------------------

    def place(self, wid, outer: Rect) -> bool:
        """Ask the window to put its frame at ``outer``. Never raises,
        activates or focuses. False when the request could not be made."""
        key = str(wid)
        win, why = self._ax(wid)
        if win is None:
            self._why[key] = why
            return False
        x, y, w, h = (int(v) for v in outer)
        try:
            if not self._native.ax_settable(win, "AXPosition"):
                self._why[key] = "the game window cannot be moved"
                return False
            resizable = self._native.ax_settable(win, "AXSize")
            # Position, size, position: macOS keeps a window on its screen,
            # so a size asked for at the old place can be cut short, and a
            # size change can shift the origin.
            errors = [self._native.ax_set_position(win, x, y)]
            if resizable:
                errors.append(self._native.ax_set_size(win, w, h))
                errors.append(self._native.ax_set_position(win, x, y))
            bad = [e for e in errors if e != 0]
            if bad:
                self._why[key] = f"the Accessibility API refused the move (error {bad[0]})"
                return False
            self._why[key] = "" if resizable else "the game window cannot be resized"
            return True
        except Exception as e:
            self._why[key] = f"the Accessibility API failed ({e!r})"
            return False

    def refusal(self, wid) -> Optional[str]:
        """Why a window stayed put, for the controller's "refused" line."""
        if not self._native.trusted():
            return NEEDS_PERMISSION
        return self._why.get(str(wid)) or None


def create_backend(platform: str | None = None, environ=None):
    """The backend on macOS, or None elsewhere or when the system's Python
    bridges are missing."""
    platform = sys.platform if platform is None else platform
    if platform != "darwin":
        return None
    try:
        import AppKit  # noqa: F401
        import ApplicationServices  # noqa: F401
        import Quartz  # noqa: F401
    except Exception:
        return None
    return MacOSBackend()


# ── read-only probe ──────────────────────────────────────────────────────

def _probe(argv: Sequence[str]) -> int:
    import argparse
    parser = argparse.ArgumentParser(prog="python -m utils.arrange.macos")
    parser.add_argument("--place", nargs=2, metavar=("WID", "X,Y,W,H"),
                        help="move one window's outer rectangle there")
    args = parser.parse_args(argv)
    b = MacOSBackend()
    if args.place:
        wid, geo = args.place
        x, y, w, h = (int(v) for v in geo.split(","))
        print(f"before  {b.outer_rect(wid)}  state={tuple(b.state(wid))}")
        print(f"place   {b.place(wid, (x, y, w, h))} -> {(x, y, w, h)}  why={b.refusal(wid)!r}")
        last, end = None, time.monotonic() + 1.5
        while time.monotonic() < end:
            time.sleep(0.1)
            now = b.outer_rect(wid)
            if now == last:
                break
            last = now
        print(f"after   {last}")
        return 0
    print(f"wm      {b.wm_name()}")
    print(f"pointer button down: {b.pointer_down()}")
    for s in b.screens():
        print(f"screen  {s.id}{' (primary)' if s.primary else ''}  area={s.area}"
              f"  label={b.screen_label(s.id)!r}")
    from utils import macos_discovery
    for record in macos_discovery._enumerate_game_windows_uncached():
        wid = record.window_id
        win, why = b._ax(wid)
        can = ("" if win is None else
               f"  movable={b._native.ax_settable(win, 'AXPosition')}"
               f" resizable={b._native.ax_settable(win, 'AXSize')}")
        print(f"window  {wid} {record.game}  outer={b.outer_rect(wid)}"
              f"  state={dict(b.state(wid)._asdict())}{can}{'  ' + why if why else ''}")
    return 0


if __name__ == "__main__":
    sys.exit(_probe(sys.argv[1:]))
