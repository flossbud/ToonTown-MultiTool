"""A minimized game stays in the Windows window list, in its place.

Windows parks a minimized window near (-32000, -32000) with an empty client
area. The list's size test read that empty area and dropped the game, which
took its seat, its strip state and its arrange entry; it came back as a new
window, last in the order (case N, W2). The list now reads the size and the
place the window has when restored (GetWindowPlacement), as an iconified
window keeps its geometry on X11. Runs on every platform: the win32 APIs are
faked in sys.modules."""
import sys
import types

import pytest

from services import window_manager as wm_mod
from services.window_manager import WindowManager
from utils import win32_discovery

# Four games in a 2x2, each 640x360 client area under a 8/31/8/8 frame.
INSETS = (8, 31, 8, 8)
SHOWN = {
    101: (8, 31, 640, 360),            # TL
    102: (664, 31, 640, 360),          # TR
    103: (8, 430, 640, 360),           # BL
    104: (664, 430, 640, 360),         # BR
}


def _frame(geom):
    x, y, w, h = geom
    il, it, ir, ib = INSETS
    return (x - il, y - it, x + w + ir, y + h + ib)


class _Win32:
    """The parts of win32gui the list and win32_discovery use."""

    def __init__(self):
        self.iconic: set[int] = set()
        self.ex_style: dict[int, int] = {}
        self.titles = {h: "Toontown Rewritten" for h in SHOWN}

    # discovery
    def IsIconic(self, h):
        return h in self.iconic

    def GetClientRect(self, h):
        if h in self.iconic:
            return (0, 0, 0, 0)
        _x, _y, w, ht = SHOWN[h]
        return (0, 0, w, ht)

    def ClientToScreen(self, h, pt):
        if h in self.iconic:
            return (-32000 + INSETS[0], -32000 + INSETS[1])
        return SHOWN[h][:2]

    def GetWindowPlacement(self, h):
        l, t, r, b = _frame(SHOWN[h])
        # workspace coordinates: the work area starts at (0, 40) in these tests
        return (0, 2, (-1, -1), (-1, -1), (l, t - 40, r, b - 40))

    def GetWindowLong(self, h, which):
        if which == -20:
            return self.ex_style.get(h, 0)
        return 0x14CF0000 | (0x20000000 if h in self.iconic else 0)

    # the list
    def IsWindowVisible(self, h):
        return True                     # a minimized window is still visible

    def GetWindowText(self, h):
        return self.titles.get(h, "")

    def GetParent(self, h):
        return 0

    def GetWindow(self, h, k):
        return 0

    def EnumWindows(self, proc, arg):
        for h in sorted(self.titles):
            proc(h, arg)


class _Registry:
    def classify_window_for_filtering(self, wid):
        return "ttr", True


@pytest.fixture
def win(monkeypatch):
    fake = _Win32()
    monkeypatch.setitem(sys.modules, "win32gui", fake)
    monkeypatch.setitem(sys.modules, "win32con", types.SimpleNamespace(
        GW_OWNER=4, GWL_STYLE=-16, GWL_EXSTYLE=-20, WS_CHILD=0x40000000,
        WS_EX_TOOLWINDOW=0x80))
    monkeypatch.setattr(win32_discovery, "_frame_insets", lambda s, e: INSETS)
    monkeypatch.setattr(win32_discovery, "_work_area_origin", lambda: (0, 40))
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr("utils.game_registry.GameRegistry.instance", lambda: _Registry())
    return fake


def _scan(wm):
    wm.assign_windows()
    return list(wm.ttr_window_ids)


# -- the reader ---------------------------------------------------------------

def test_a_shown_window_reads_as_before(win):
    assert win32_discovery.get_restored_window_geometry("102") == SHOWN[102]


def test_a_minimized_window_reads_its_restored_client_area(win):
    win.iconic.add(104)
    assert win32_discovery.get_window_geometry("104") == (-32000 + 8, -32000 + 31, 0, 0)
    assert win32_discovery.get_restored_window_geometry("104") == SHOWN[104]


def test_a_minimized_tool_window_is_in_screen_coordinates(win):
    # GetWindowPlacement gives a WS_EX_TOOLWINDOW's place in screen
    # coordinates: no work-area offset (its rectangle reads 40 px higher).
    win.iconic.add(101)
    win.ex_style[101] = 0x80
    x, y, w, h = SHOWN[101]
    assert win32_discovery.get_restored_window_geometry("101") == (x, y - 40, w, h)


def test_an_empty_window_that_is_not_minimized_stays_empty(win, monkeypatch):
    monkeypatch.setattr(win, "GetClientRect", lambda h: (0, 0, 0, 0))
    assert win32_discovery.get_restored_window_geometry("101")[2:] == (0, 0)


def test_a_failing_placement_gives_the_live_reading(win, monkeypatch):
    win.iconic.add(103)

    def boom(h):
        raise OSError("gone")
    monkeypatch.setattr(win, "GetWindowPlacement", boom)
    assert win32_discovery.get_restored_window_geometry("103") == \
        win32_discovery.get_window_geometry("103")


# -- the list -----------------------------------------------------------------

def test_a_minimized_game_stays_listed_in_its_place(win):
    wm = WindowManager(None)
    wm._detection_enabled = True
    before = _scan(wm)
    assert before == ["101", "102", "103", "104"]
    assert wm.slot_cells == [0, 1, 2, 3]
    for h in (101, 104):
        win.iconic.add(h)
        assert _scan(wm) == before, f"minimizing {h} changed the list"
        assert wm.slot_cells == [0, 1, 2, 3]
    win.iconic.clear()
    assert _scan(wm) == before


def test_a_minimized_game_keeps_its_place_in_launch_order(win):
    wm = WindowManager(None)
    wm._detection_enabled = True
    _scan(wm)
    wm.set_launch_order(True)
    before = _scan(wm)
    win.iconic.add(102)
    assert _scan(wm) == before
    assert wm.slot_cells == [0, 1, 2, 3]


def test_a_small_window_is_still_left_out(win, monkeypatch):
    """The size test still drops a small window that is not minimized, and a
    minimized one that is small when restored."""
    SMALL = dict(SHOWN)
    SMALL[105] = (100, 100, 280, 150)
    monkeypatch.setattr(sys.modules[__name__], "SHOWN", SMALL)
    win.titles[105] = "Toontown Rewritten"
    wm = WindowManager(None)
    wm._detection_enabled = True
    assert "105" not in _scan(wm)
    win.iconic.add(105)
    assert "105" not in _scan(wm)


def test_the_order_reads_the_restored_place(win, monkeypatch):
    """Elsewhere the order reads get_window_geometry (a hidden X11 window
    keeps its geometry); on Windows, the restored geometry."""
    seen = []
    monkeypatch.setattr(wm_mod, "_geometry_backend", lambda: types.SimpleNamespace(
        get_window_geometry=lambda w: seen.append(("live", w)) or (0, 0, 10, 10)))
    wm_mod._order_geometry_reader()("1")
    monkeypatch.setattr(wm_mod, "_geometry_backend", lambda: types.SimpleNamespace(
        get_window_geometry=lambda w: seen.append(("live", w)),
        get_restored_window_geometry=lambda w: seen.append(("restored", w))))
    wm_mod._order_geometry_reader()("2")
    assert seen == [("live", "1"), ("restored", "2")]
