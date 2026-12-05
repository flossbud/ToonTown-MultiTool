"""The usable area of a screen (utils/usable_area.py).

The numbers are the user's GNOME 51 desktop, read live on 2026-12-05: three
monitors in one X screen (DP-5 1920x1080 at 1771,0 above DP-4, the primary,
2560x1440 at 0,1080, and DP-3 2560x1440 at 2560,1080), GNOME's top bar on
DP-4. Qt reported every monitor whole; Mutter's _GTK_WORKAREAS_D0 had DP-4
starting 29 px lower. Built with stand-in screens and a stand-in X display,
so these are construction checks.
"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QRect

from utils import usable_area as U

GNOME_D0 = [1771, 0, 1920, 1080, 0, 1109, 2560, 1411, 2560, 1080, 2560, 1440]
GNOME_AREAS = U.parse_workareas(GNOME_D0)
DP4 = (0, 1080, 2560, 1440)


class _Screen:
    """The QScreen calls the helper makes."""

    def __init__(self, geometry, available=None, ratio=1.0):
        self.geo = QRect(*geometry)
        self.avail = QRect(*(available or geometry))
        self.ratio = ratio

    def geometry(self):
        return QRect(self.geo)

    def availableGeometry(self):
        return QRect(self.avail)

    def devicePixelRatio(self):
        return self.ratio


def _rect(q):
    return (q.x(), q.y(), q.width(), q.height())


# ── Reading the property ───────────────────────────────────────────────────

def test_the_property_is_read_as_one_rectangle_per_monitor():
    assert GNOME_AREAS == [(1771, 0, 1920, 1080), (0, 1109, 2560, 1411),
                           (2560, 1080, 2560, 1440)]
    assert U.parse_workareas([1, 2, 3, 4, 5, 6]) == [(1, 2, 3, 4)]   # a cut-off tail


def test_the_work_area_inside_a_monitor_is_its_own():
    assert U.workarea_inside(DP4, GNOME_AREAS) == (0, 1109, 2560, 1411)
    assert U.workarea_inside((1771, 0, 1920, 1080), GNOME_AREAS) == (1771, 0, 1920, 1080)
    assert U.workarea_inside((9000, 0, 800, 600), GNOME_AREAS) is None
    assert U.workarea_inside(DP4, [(0, 1109, 0, 1411)]) is None      # empty rectangle


class _Prop:
    def __init__(self, value):
        self.value = value


class _XDisplay:
    """python-xlib's Display, as far as gtk_workareas uses it."""

    def __init__(self, props, atoms=None):
        names = ["_NET_SUPPORTED", "_GTK_WORKAREAS", "_NET_CURRENT_DESKTOP",
                 "_GTK_WORKAREAS_D0", "_GTK_WORKAREAS_D1", "_NET_WORKAREA"]
        self.atoms = atoms if atoms is not None else {n: i + 300 for i, n in enumerate(names)}
        self.props = {self.atoms[name]: value for name, value in props.items()}
        test = self

        class _Root:
            def get_full_property(self, atom, kind):
                value = test.props.get(atom)
                return None if value is None else _Prop(value)

        class _XScreen:
            root = _Root()

        self._screen = _XScreen()

    def screen(self):
        return self._screen

    def intern_atom(self, name, only_if_exists=False):
        assert only_if_exists, "reading must not create atoms"
        return self.atoms.get(name, 0)


def _supported(d, *names):
    return [d.atoms[n] for n in names]


def test_mutters_work_areas_are_read_for_the_current_desktop():
    d = _XDisplay({})
    d.props[d.atoms["_NET_SUPPORTED"]] = _supported(d, "_NET_WORKAREA", "_GTK_WORKAREAS")
    d.props[d.atoms["_GTK_WORKAREAS_D0"]] = GNOME_D0
    d.props[d.atoms["_GTK_WORKAREAS_D1"]] = [0, 0, 100, 100]
    # Xwayland: no _NET_CURRENT_DESKTOP at all, so desktop 0, as GTK reads it.
    assert U.gtk_workareas(d) == GNOME_AREAS
    d.props[d.atoms["_NET_CURRENT_DESKTOP"]] = [1]
    assert U.gtk_workareas(d) == [(0, 0, 100, 100)]


def test_a_window_manager_that_does_not_publish_them_gets_nothing():
    # KWin: _NET_WORKAREA only, and no _GTK_WORKAREAS in _NET_SUPPORTED.
    d = _XDisplay({})
    d.props[d.atoms["_NET_SUPPORTED"]] = _supported(d, "_NET_WORKAREA")
    d.props[d.atoms["_GTK_WORKAREAS_D0"]] = GNOME_D0          # a stale leftover
    assert U.gtk_workareas(d) == []
    # The atoms were never even made.
    assert U.gtk_workareas(_XDisplay({}, atoms={})) == []
    # Supported, but nothing published for this desktop.
    d = _XDisplay({})
    d.props[d.atoms["_NET_SUPPORTED"]] = _supported(d, "_GTK_WORKAREAS")
    assert U.gtk_workareas(d) == []


# ── Converting to Qt's units ───────────────────────────────────────────────

def test_on_gnome_the_top_bar_is_taken_off_the_monitor_it_is_on():
    for geometry in (DP4, (2560, 1080, 2560, 1440), (1771, 0, 1920, 1080)):
        expected = U.workarea_inside(geometry, GNOME_AREAS)
        assert U.usable_rect(geometry, geometry, 1.0, GNOME_AREAS) == expected
    assert U.usable_rect(DP4, DP4, 1.0, GNOME_AREAS) == (0, 1109, 2560, 1411)


@pytest.mark.parametrize("ratio, geometry, expected", [
    # What Qt reported live on that desktop with QT_SCALE_FACTOR 0.8 and 2:
    # a screen keeps its top-left in device pixels, distances from it scale.
    (0.8, (0, 1080, 3200, 1800), (0, 1117, 3200, 1763)),
    (2.0, (0, 1080, 1280, 720), (0, 1095, 1280, 705)),
])
def test_a_scaled_screen_converts_about_its_corner_and_rounds_inwards(ratio, geometry, expected):
    area = U.usable_rect(geometry, geometry, ratio, GNOME_AREAS)
    assert area == expected
    # Back in device pixels, every edge is inside the work area.
    x, y, w, h = area
    gx, gy = geometry[:2]
    top = gy + (y - gy) * ratio
    bottom = gy + (y + h - gy) * ratio
    assert 1109 <= top and bottom <= 1109 + 1411


def test_the_answer_never_reaches_past_what_qt_reports():
    smaller = (0, 1080, 2000, 1000)
    assert U.usable_rect(DP4, smaller, 1.0, GNOME_AREAS) == (0, 1109, 2000, 971)


def test_a_monitor_with_no_published_area_keeps_qts_answer():
    elsewhere = (5120, 0, 1920, 1080)
    assert U.usable_rect(elsewhere, elsewhere, 1.0, GNOME_AREAS) == elsewhere


# ── The QScreen entry point ────────────────────────────────────────────────

def test_on_xcb_with_mutters_areas_the_screen_loses_its_top_bar():
    screen = _Screen(DP4)
    got = U.usable_geometry(screen, platform="xcb", read_workareas=lambda: GNOME_AREAS)
    assert _rect(got) == (0, 1109, 2560, 1411)


@pytest.mark.parametrize("platform", ["offscreen", "wayland", "windows", "cocoa"])
def test_every_other_platform_keeps_qts_answer_without_looking(platform):
    screen = _Screen(DP4)

    def never():
        raise AssertionError("read on " + platform)

    assert _rect(U.usable_geometry(screen, platform=platform, read_workareas=never)) == DP4


def test_xcb_without_the_property_or_without_x_keeps_qts_answer():
    screen = _Screen(DP4, available=(0, 1080, 2560, 1400))
    # KWin, or any window manager that does not publish it.
    assert _rect(U.usable_geometry(screen, platform="xcb", read_workareas=lambda: [])) == \
        (0, 1080, 2560, 1400)

    def broken():
        raise OSError("no display")

    assert _rect(U.usable_geometry(screen, platform="xcb", read_workareas=broken)) == \
        (0, 1080, 2560, 1400)


def test_the_platform_is_qts_own_when_not_given(monkeypatch):
    monkeypatch.setattr(U, "_platform_name", lambda: "xcb")
    monkeypatch.setattr(U, "_read_from_x", lambda: GNOME_AREAS)
    assert _rect(U.usable_geometry(_Screen(DP4))) == (0, 1109, 2560, 1411)
