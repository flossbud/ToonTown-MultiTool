"""The part of a screen a window may use: the screen minus its panels.

Qt's QScreen.availableGeometry() is right on Windows, macOS, Wayland and an
X11 desktop with one monitor. With more than one monitor, Qt's xcb plugin
ignores _NET_WORKAREA (one rectangle for the whole X screen, which cannot
say which monitor a panel is on) and reports each monitor whole: on GNOME a
window kept inside it opened with its top under the top bar.

Mutter publishes each monitor's own work area on the root window as
_GTK_WORKAREAS_D<desktop>: x, y, w, h per monitor, in device pixels, and
lists _GTK_WORKAREAS in _NET_SUPPORTED. GTK reads it the same way: the
current desktop's list (desktop 0 when _NET_CURRENT_DESKTOP is not set,
which is the case under Xwayland), the rectangle that lies inside the
monitor. KWin does not publish it (no _GTK_ atom in its source, 2026-12-05),
so there, as on every other platform and on offscreen, the answer is Qt's
own, unchanged.
"""
from __future__ import annotations

import math
from typing import Callable, Iterable

Rect = tuple[int, int, int, int]       # x, y, w, h

GTK_WORKAREAS = "_GTK_WORKAREAS"


def parse_workareas(values: Iterable[int]) -> list[Rect]:
    """A _GTK_WORKAREAS_D<n> value: x, y, w, h per monitor."""
    v = [int(x) for x in values]
    return [(v[i], v[i + 1], v[i + 2], v[i + 3]) for i in range(0, len(v) - 3, 4)]


def workarea_inside(monitor: Rect, areas: Iterable[Rect], slack: int = 1) -> Rect | None:
    """The work area that lies inside ``monitor`` (both in device pixels),
    or None. ``slack`` absorbs the rounding of a scaled monitor size."""
    mx, my, mw, mh = monitor
    for x, y, w, h in areas:
        if w <= 0 or h <= 0:
            continue
        if (x >= mx - slack and y >= my - slack
                and x + w <= mx + mw + slack and y + h <= my + mh + slack):
            return (x, y, w, h)
    return None


def gtk_workareas(xdisplay) -> list[Rect]:
    """The window manager's per-monitor work areas for the current desktop,
    in device pixels; [] when it does not publish them. ``xdisplay`` is a
    python-xlib Display."""
    from Xlib import X, Xatom
    root = xdisplay.screen().root

    def atom(name: str) -> int:
        return xdisplay.intern_atom(name, only_if_exists=True)

    want = atom(GTK_WORKAREAS)
    supported_atom = atom("_NET_SUPPORTED")
    if want == X.NONE or supported_atom == X.NONE:
        return []
    supported = root.get_full_property(supported_atom, Xatom.ATOM)
    if supported is None or want not in list(supported.value):
        return []
    desktop = 0
    current_atom = atom("_NET_CURRENT_DESKTOP")
    if current_atom != X.NONE:
        current = root.get_full_property(current_atom, Xatom.CARDINAL)
        if current is not None and len(current.value):
            desktop = int(current.value[0])
    areas_atom = atom(f"{GTK_WORKAREAS}_D{desktop}")
    if areas_atom == X.NONE:
        return []
    prop = root.get_full_property(areas_atom, Xatom.CARDINAL)
    return parse_workareas(prop.value) if prop is not None else []


def _platform_name() -> str:
    from PySide6.QtGui import QGuiApplication
    return QGuiApplication.platformName()


def _read_from_x() -> list[Rect]:
    from utils.x11_display import open_display
    d = open_display()
    try:
        return gtk_workareas(d)
    finally:
        d.close()


def _intersect(a: Rect, b: Rect) -> Rect | None:
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    return (x1, y1, x2 - x1, y2 - y1) if x2 > x1 and y2 > y1 else None


def usable_rect(geometry: Rect, available: Rect, factor: float,
                areas: Iterable[Rect]) -> Rect:
    """A screen's usable area in Qt's logical units, from its logical
    ``geometry``, Qt's ``available`` area, its device pixel ratio and the
    window manager's work areas in device pixels.

    Qt keeps a screen's top-left in device pixels and scales distances from
    there (its geometry is that corner plus the device size divided by the
    ratio), so a device rectangle on the screen converts about that corner.
    Its edges round inwards, so no logical pixel of it lies under a panel,
    and it never reaches past what Qt reports: it can only take panels
    away."""
    f = factor if factor and factor > 0 else 1.0
    gx, gy, gw, gh = geometry
    found = workarea_inside((gx, gy, round(gw * f), round(gh * f)), areas)
    if found is None:
        return available
    x, y, w, h = found
    left = gx + math.ceil((x - gx) / f - 1e-9)
    top = gy + math.ceil((y - gy) / f - 1e-9)
    right = gx + math.floor((x + w - gx) / f + 1e-9)
    bottom = gy + math.floor((y + h - gy) / f + 1e-9)
    if right <= left or bottom <= top:
        return available
    return _intersect((left, top, right - left, bottom - top), available) or available


def usable_geometry(screen, *, platform: str | None = None,
                    read_workareas: Callable[[], list[Rect]] | None = None):
    """The usable area of a QScreen as a QRect in logical units: on xcb,
    the window manager's own work area for that monitor when it publishes
    one; Qt's availableGeometry() otherwise, and whenever reading it fails."""
    from PySide6.QtCore import QRect
    available = screen.availableGeometry()
    if platform is None:
        platform = _platform_name()
    if platform != "xcb":
        return available
    try:
        areas = (read_workareas or _read_from_x)()
    except Exception:  # noqa: BLE001 (no python-xlib, no display: Qt's answer)
        return available
    if not areas:
        return available
    g, a = screen.geometry(), available
    x, y, w, h = usable_rect((g.x(), g.y(), g.width(), g.height()),
                             (a.x(), a.y(), a.width(), a.height()),
                             screen.devicePixelRatio(), areas)
    return QRect(x, y, w, h)
