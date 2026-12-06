"""utils/arrange/x11.py: the parts that need no X server."""
from utils.arrange import x11
from utils.arrange.layout import Screen


def test_screens_override_parses_names_rects_and_the_primary():
    screens = x11.parse_screens("A:0,0,1280,720;B*:1280,0,1280,720")
    assert screens == [Screen("A", (0, 0, 1280, 720), False),
                       Screen("B", (1280, 0, 1280, 720), True)]


def test_screens_override_skips_what_it_cannot_read():
    assert x11.parse_screens("") == []
    assert x11.parse_screens("A:0,0,1280;B:1,2,3,4;C;D:0,0,0,10") == [
        Screen("B", (1, 2, 3, 4), False)]


def test_outer_rect_is_the_client_grown_by_the_frame():
    # _NET_FRAME_EXTENTS is left, right, top, bottom.
    assert x11.outer_from_client((101, 120, 1278, 675), (1, 1, 20, 5)) == (100, 100, 1280, 700)
    assert x11.client_size((100, 100, 1280, 700), (1, 1, 20, 5)) == (1278, 675)
    assert x11.outer_from_client((5, 6, 7, 8), (0, 0, 0, 0)) == (5, 6, 7, 8)


def test_net_workarea_takes_the_current_desktop():
    values = [0, 0, 1920, 1050, 0, 30, 1920, 1050]
    assert x11.net_workarea(values, 0) == (0, 0, 1920, 1050)
    assert x11.net_workarea(values, 1) == (0, 30, 1920, 1050)
    assert x11.net_workarea(values, 5) == (0, 0, 1920, 1050)     # no such desktop
    assert x11.net_workarea([], 0) is None


def test_area_prefers_the_monitors_own_work_area():
    monitor = (0, 1080, 2560, 1440)
    gtk = [(1771, 0, 1920, 1080), (0, 1109, 2560, 1411), (2560, 1080, 2560, 1440)]
    whole = (0, 0, 5120, 2520)
    assert x11.screen_area(monitor, gtk, whole) == (0, 1109, 2560, 1411)


def test_area_falls_back_to_the_workarea_cut_and_then_the_monitor():
    monitor = (1920, 0, 1920, 1080)
    assert x11.screen_area(monitor, [], (0, 0, 3840, 1040)) == (1920, 0, 1920, 1040)
    assert x11.screen_area(monitor, [], None) == monitor
    assert x11.screen_area(monitor, [], (0, 0, 1000, 1000)) == monitor   # no overlap


def test_state_from_wm_state_names():
    st = x11.state_from_names(["_NET_WM_STATE_MAXIMIZED_VERT", "_NET_WM_STATE_FOCUSED"])
    assert st == x11.WindowState(fullscreen=False, maximized=True, hidden=False)
    assert x11.state_from_names(["_NET_WM_STATE_FULLSCREEN"]).fullscreen
    assert x11.state_from_names(["_NET_WM_STATE_HIDDEN"]).hidden
    assert x11.state_from_names([]) == x11.WindowState()


def test_moveresize_flags_are_northwest_xywh_from_a_pager():
    f = x11.MOVERESIZE_FLAGS
    assert f & 0xFF == 1                       # NorthWest
    assert (f >> 8) & 0xF == 0xF               # x, y, width, height
    assert (f >> 12) & 0x3 == 2                # source: pager


def test_stamp_lists_each_screen():
    screens = [Screen("DP-4", (0, 1109, 2560, 1411), True),
               Screen("DP-5", (1771, 0, 1920, 1080))]
    assert x11.describe_screens(screens) == "DP-4*(0,1109 2560x1411) DP-5(1771,0 1920x1080)"


def test_a_backend_only_on_linux_with_a_display():
    assert x11.create_backend("win32", {"DISPLAY": ":0"}) is None
    assert x11.create_backend("darwin", {"DISPLAY": ":0"}) is None
    assert x11.create_backend("linux", {}) is None
    assert isinstance(x11.create_backend("linux", {"DISPLAY": ":0"}), x11.X11Backend)
    override = {x11.ENV_SCREENS: "A:0,0,10,10"}
    b = x11.create_backend("linux", override)
    assert b.screens() == [Screen("A", (0, 0, 10, 10), False)]
