"""Arranging game windows on X11 and Xwayland: the screens, a window's
outer rectangle and state, and the one request that moves it.

Every rectangle is in X device pixels, root coordinates, and a window's
rectangle is its OUTER one (frame and title bar included), as in
utils/arrange/layout.py.

The X connection is the calling thread's own (one per thread, opened on
first use, never shared): X round trips can stall under Wayland, so the
controller calls this from its worker thread, never from the GUI thread.

Moving a window is one _NET_MOVERESIZE_WINDOW client message to the root
(gravity NorthWest, source indication 2 = a pager), after taking the
maximized state off when it has one. Nothing here raises, activates or
focuses a window.

A dev and test override replaces the screen list (Xvfb cannot fake
monitors for RandR clients):

    TTMT_ARRANGE_SCREENS="A:0,0,1280,720;B*:1280,0,1280,720"   (* = primary)

Read-only probe for a live check, and a one-window move:

    python -m utils.arrange.x11
    python -m utils.arrange.x11 --place WID X,Y,W,H
"""
from __future__ import annotations

import os
import sys
import threading
import time
from typing import Iterable, NamedTuple, Optional, Sequence

from utils.arrange.layout import Rect, Screen

ENV_SCREENS = "TTMT_ARRANGE_SCREENS"

# _NET_MOVERESIZE_WINDOW data.l[0]: gravity in bits 0-7, which of x, y, w, h
# are given in bits 8-11, the source indication in bits 12-13.
GRAVITY_NORTHWEST = 1
SOURCE_PAGER = 2
MOVERESIZE_FLAGS = (GRAVITY_NORTHWEST | (1 << 8) | (1 << 9) | (1 << 10) | (1 << 11)
                    | (SOURCE_PAGER << 12))
_NET_WM_STATE_REMOVE = 0
UNMAXIMIZE_WAIT_S = 0.5
BUTTON_MASKS = (1 << 8) | (1 << 9) | (1 << 10) | (1 << 11) | (1 << 12)   # Button1..5


class WindowState(NamedTuple):
    fullscreen: bool = False
    maximized: bool = False      # either direction
    hidden: bool = False         # minimized
    # Windows: its process runs above ours (UIPI), so a move is refused.
    blocked: bool = False


# ── pure parts ──────────────────────────────────────────────────────────────

def parse_screens(text: str) -> list[Screen]:
    """The TTMT_ARRANGE_SCREENS list: "NAME[*]:x,y,w,h;..." (* = primary).
    Malformed entries are skipped."""
    out: list[Screen] = []
    for part in (text or "").split(";"):
        name, sep, geo = part.strip().partition(":")
        if not sep:
            continue
        primary = name.endswith("*")
        name = name.rstrip("*").strip()
        try:
            x, y, w, h = (int(v) for v in geo.split(","))
        except ValueError:
            continue
        if name and w > 0 and h > 0:
            out.append(Screen(name, (x, y, w, h), primary))
    return out


def outer_from_client(client: Rect, extents: Sequence[int]) -> Rect:
    """A client rectangle grown by _NET_FRAME_EXTENTS (left, right, top,
    bottom)."""
    left, right, top, bottom = (int(v) for v in extents)
    x, y, w, h = client
    return (x - left, y - top, w + left + right, h + top + bottom)


def client_size(outer: Rect, extents: Sequence[int]) -> tuple[int, int]:
    """The client size that fills ``outer`` inside the frame."""
    left, right, top, bottom = (int(v) for v in extents)
    return (max(1, outer[2] - left - right), max(1, outer[3] - top - bottom))


def _intersect(a: Rect, b: Rect) -> Optional[Rect]:
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    return (x1, y1, x2 - x1, y2 - y1) if x2 > x1 and y2 > y1 else None


def net_workarea(values: Sequence[int], desktop: int = 0) -> Optional[Rect]:
    """The current desktop's rectangle from a _NET_WORKAREA value (x, y,
    w, h per desktop)."""
    v = [int(x) for x in values or ()]
    i = 4 * max(0, int(desktop))
    if len(v) < i + 4:
        i = 0
    if len(v) < 4:
        return None
    rect = (v[i], v[i + 1], v[i + 2], v[i + 3])
    return rect if rect[2] > 0 and rect[3] > 0 else None


def screen_area(monitor: Rect, gtk_areas: Iterable[Rect],
                workarea: Optional[Rect]) -> Rect:
    """What a window may cover on a monitor: the window manager's own work
    area for it (Mutter's _GTK_WORKAREAS_D<n>), else the monitor cut by
    _NET_WORKAREA (one rectangle for the whole X screen: right with one
    monitor, too big with several), else the monitor."""
    from utils.usable_area import workarea_inside
    found = workarea_inside(monitor, gtk_areas)
    if found is not None:
        return found
    if workarea is not None:
        cut = _intersect(monitor, workarea)
        if cut is not None:
            return cut
    return monitor


def state_from_names(names: Iterable[str]) -> WindowState:
    """A window's state from its _NET_WM_STATE atom names."""
    names = set(names)
    return WindowState(
        fullscreen="_NET_WM_STATE_FULLSCREEN" in names,
        maximized=bool(names & {"_NET_WM_STATE_MAXIMIZED_VERT",
                                "_NET_WM_STATE_MAXIMIZED_HORZ"}),
        hidden="_NET_WM_STATE_HIDDEN" in names,
    )


def describe_screens(screens: Sequence[Screen]) -> str:
    """'DP-4*(0,1109 2560x1411) DP-5(1771,0 1920x1080)' for the stamp."""
    return " ".join(f"{s.id}{'*' if s.primary else ''}"
                    f"({s.area[0]},{s.area[1]} {s.area[2]}x{s.area[3]})"
                    for s in screens)


# ── the backend ─────────────────────────────────────────────────────────────

class X11Backend:
    """The arranging backend for X11 and Xwayland (python-xlib)."""

    name = "x11"

    def __init__(self, environ=None) -> None:
        self._env = os.environ if environ is None else environ
        self._local = threading.local()

    # -- connection --------------------------------------------------------

    def _display(self):
        d = getattr(self._local, "display", None)
        if d is None:
            from utils.x11_display import open_display
            d = open_display()
            # A window can go between our query and our request; python-xlib
            # would print every such BadWindow. A gone window is a None.
            d.set_error_handler(lambda *_a, **_k: None)
            self._local.display = d
            self._local.atoms = {}
        return d

    def _atom(self, name: str) -> int:
        d = self._display()
        atoms = self._local.atoms
        if name not in atoms:
            atoms[name] = d.intern_atom(name)
        return atoms[name]

    def _root(self):
        return self._display().screen().root

    def _window(self, wid):
        return self._display().create_resource_object("window", int(wid))

    def close(self) -> None:
        """Close the calling thread's connection."""
        d = getattr(self._local, "display", None)
        self._local.display = None
        if d is not None:
            try:
                d.close()
            except Exception:
                pass

    # -- facts -------------------------------------------------------------

    def wm_name(self) -> str:
        from utils.x11_frameless_bootstrap import detect_wm_name
        try:
            return detect_wm_name(self._display()) or "unknown"
        except Exception:
            return "unknown"

    def _monitors(self) -> list[tuple[str, Rect, bool]]:
        """(name, rect, primary) per active RandR monitor; the whole X
        screen when RandR cannot say."""
        d = self._display()
        root = self._root()
        try:
            reply = root.xrandr_get_monitors(is_active=True)
            out = []
            for m in reply.monitors:
                if m.width_in_pixels <= 0 or m.height_in_pixels <= 0:
                    continue
                try:
                    name = d.get_atom_name(m.name)
                except Exception:
                    name = f"monitor-{len(out)}"
                out.append((name, (int(m.x), int(m.y), int(m.width_in_pixels),
                                   int(m.height_in_pixels)), bool(m.primary)))
            if out:
                return out
        except Exception:
            pass
        try:
            res = root.xrandr_get_screen_resources()
            primary = root.xrandr_get_output_primary().output
            out = []
            for output in res.outputs:
                info = d.xrandr_get_output_info(output, res.config_timestamp)
                if not info.crtc:
                    continue
                crtc = d.xrandr_get_crtc_info(info.crtc, res.config_timestamp)
                if crtc.width and crtc.height:
                    out.append((info.name, (crtc.x, crtc.y, crtc.width, crtc.height),
                                output == primary))
            if out:
                return out
        except Exception:
            pass
        s = d.screen()
        return [("screen", (0, 0, s.width_in_pixels, s.height_in_pixels), True)]

    def screens(self) -> list[Screen]:
        override = self._env.get(ENV_SCREENS, "")
        if override:
            return parse_screens(override)
        from Xlib import Xatom
        d = self._display()
        monitors = self._monitors()
        try:
            from utils.usable_area import gtk_workareas
            gtk_areas = gtk_workareas(d)
        except Exception:
            gtk_areas = []
        workarea = None
        try:
            root = self._root()
            desktop = 0
            cur = root.get_full_property(self._atom("_NET_CURRENT_DESKTOP"), Xatom.CARDINAL)
            if cur is not None and len(cur.value):
                desktop = int(cur.value[0])
            prop = root.get_full_property(self._atom("_NET_WORKAREA"), Xatom.CARDINAL)
            if prop is not None:
                workarea = net_workarea(prop.value, desktop)
        except Exception:
            workarea = None
        return [Screen(name, screen_area(rect, gtk_areas, workarea), primary)
                for name, rect, primary in monitors]

    def client_rect(self, wid) -> Optional[Rect]:
        try:
            win = self._window(wid)
            pos = self._root().translate_coords(win, 0, 0)
            geo = win.get_geometry()
            return (int(pos.x), int(pos.y), int(geo.width), int(geo.height))
        except Exception:
            return None

    def frame_extents(self, wid) -> tuple[int, int, int, int]:
        from Xlib import Xatom
        try:
            prop = self._window(wid).get_full_property(
                self._atom("_NET_FRAME_EXTENTS"), Xatom.CARDINAL)
            if prop is not None and len(prop.value) >= 4:
                return tuple(int(v) for v in prop.value[:4])
        except Exception:
            pass
        return (0, 0, 0, 0)

    def outer_rect(self, wid) -> Optional[Rect]:
        client = self.client_rect(wid)
        if client is None:
            return None
        return outer_from_client(client, self.frame_extents(wid))

    def state(self, wid) -> WindowState:
        from Xlib import Xatom
        d = self._display()
        try:
            prop = self._window(wid).get_full_property(
                self._atom("_NET_WM_STATE"), Xatom.ATOM)
        except Exception:
            prop = None
        names = []
        for a in (prop.value if prop is not None else ()):
            try:
                names.append(d.get_atom_name(int(a)))
            except Exception:
                pass
        st = state_from_names(names)
        if not st.hidden:
            try:                                 # ICCCM: IconicState
                ws = self._window(wid).get_full_property(
                    self._atom("WM_STATE"), self._atom("WM_STATE"))
                if ws is not None and len(ws.value) and int(ws.value[0]) == 3:
                    st = st._replace(hidden=True)
            except Exception:
                pass
        return st

    def pointer_down(self) -> bool:
        try:
            return bool(self._root().query_pointer().mask & BUTTON_MASKS)
        except Exception:
            return False

    # -- the one request ---------------------------------------------------

    def _client_message(self, wid, atom_name: str, data: Sequence[int]) -> None:
        from Xlib import X
        from Xlib.protocol import event
        data = list(data) + [0] * (5 - len(data))
        ev = event.ClientMessage(window=self._window(wid),
                                 client_type=self._atom(atom_name),
                                 data=(32, data[:5]))
        self._root().send_event(
            ev, event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask)

    def place(self, wid, outer: Rect) -> bool:
        """Ask the window manager to put the window's outer rectangle at
        ``outer``. Takes the maximized state off first. Never raises,
        activates or focuses. False when the request could not be sent."""
        try:
            if self.state(wid).maximized:
                self._client_message(wid, "_NET_WM_STATE", [
                    _NET_WM_STATE_REMOVE, self._atom("_NET_WM_STATE_MAXIMIZED_VERT"),
                    self._atom("_NET_WM_STATE_MAXIMIZED_HORZ"), SOURCE_PAGER])
                self._display().flush()
                # A maximized window has a thinner frame: its extents are
                # only right once the window manager has taken the state off.
                end = time.monotonic() + UNMAXIMIZE_WAIT_S
                while self.state(wid).maximized and time.monotonic() < end:
                    time.sleep(0.02)
            w, h = client_size(outer, self.frame_extents(wid))
            self._client_message(wid, "_NET_MOVERESIZE_WINDOW",
                                 [MOVERESIZE_FLAGS, int(outer[0]), int(outer[1]), w, h])
            self._display().flush()
            return True
        except Exception:
            return False


def create_backend(platform: str | None = None, environ=None):
    """The backend for this platform, or None where windows cannot be
    arranged yet (Windows and macOS come later)."""
    platform = sys.platform if platform is None else platform
    if not platform.startswith("linux"):
        return None
    env = os.environ if environ is None else environ
    if not env.get(ENV_SCREENS) and not env.get("DISPLAY"):
        return None
    try:
        import Xlib  # noqa: F401
    except Exception:
        return None
    return X11Backend(environ=env)


# ── read-only probe ─────────────────────────────────────────────────────────

def _probe(argv: Sequence[str]) -> int:
    import argparse
    from utils import x11_discovery
    parser = argparse.ArgumentParser(prog="python -m utils.arrange.x11")
    parser.add_argument("--place", nargs=2, metavar=("WID", "X,Y,W,H"),
                        help="move one window's outer rectangle there")
    args = parser.parse_args(argv)
    b = X11Backend()
    if args.place:
        wid, geo = args.place
        x, y, w, h = (int(v) for v in geo.split(","))
        print(f"before  {b.outer_rect(wid)}  state={tuple(b.state(wid))}")
        print(f"place   {b.place(wid, (x, y, w, h))} -> {(x, y, w, h)}")
        last, end = None, time.monotonic() + 1.5
        while time.monotonic() < end:
            time.sleep(0.1)
            now = b.outer_rect(wid)
            if now == last:
                break
            last = now
        print(f"after   {last}  client={b.client_rect(wid)}  extents={b.frame_extents(wid)}")
        return 0
    print(f"wm      {b.wm_name()}")
    print(f"pointer button down: {b.pointer_down()}")
    for s in b.screens():
        print(f"screen  {s.id}{' (primary)' if s.primary else ''}  area={s.area}")
    for wid, game in x11_discovery.find_game_windows():
        print(f"window  {wid} {game}  client={b.client_rect(wid)}"
              f"  extents={b.frame_extents(wid)}  outer={b.outer_rect(wid)}"
              f"  state={dict(b.state(wid)._asdict())}")
    return 0


if __name__ == "__main__":
    sys.exit(_probe(sys.argv[1:]))
