"""Where the game windows go: the pure layout rules."""
import pytest

from services.click_sync_logic import aspect_compatible
from utils.arrange.layout import (
    CENTRE, STRETCH, Placement, Screen, Window, arrange, assign, main_screen,
    moved, rows_for, screen_of, screen_order, tiles,
)

QHD = (0, 29, 2560, 1411)            # a 2560x1440 monitor under a top bar
FHD = (0, 0, 1920, 1040)             # a 1920x1080 monitor over a taskbar
UPRIGHT = (0, 0, 1080, 1920)
ULTRAWIDE = (0, 0, 3440, 1440)
SUPERWIDE = (0, 0, 5120, 1440)


def wins(n, **homes):
    return [Window(f"w{i}", homes.get(f"w{i}")) for i in range(1, n + 1)]


@pytest.mark.parametrize("area", [QHD, FHD])
@pytest.mark.parametrize("n, rows", [
    (1, (1,)), (2, (2,)), (3, (2, 1)), (4, (2, 2)),
    (5, (3, 2)), (6, (3, 3)), (7, (3, 3, 1)), (8, (3, 3, 2)),
])
def test_rows_on_a_desktop_monitor(area, n, rows):
    assert rows_for(n, area[2], area[3]) == rows


def test_rows_follow_the_shape_of_the_screen():
    assert rows_for(2, UPRIGHT[2], UPRIGHT[3]) == (1, 1)        # one above the other
    assert rows_for(4, UPRIGHT[2], UPRIGHT[3]) == (1, 1, 1, 1)
    assert rows_for(2, ULTRAWIDE[2], ULTRAWIDE[3]) == (2,)
    assert rows_for(3, ULTRAWIDE[2], ULTRAWIDE[3]) == (2, 1)
    assert rows_for(3, SUPERWIDE[2], SUPERWIDE[3]) == (3,)      # three columns
    assert rows_for(4, SUPERWIDE[2], SUPERWIDE[3]) == (4,)


def test_rows_for_nothing_and_for_no_room():
    assert rows_for(0, 100, 100) == ()
    assert rows_for(3, 0, 0) == (3,)


def test_one_window_fills_the_area():
    assert tiles(QHD, 1) == [QHD]


def test_two_windows_take_the_halves():
    assert tiles(QHD, 2) == [(0, 29, 1280, 1411), (1280, 29, 1280, 1411)]


def test_the_third_window_is_centred_below_at_the_same_size():
    a, b, c = tiles(QHD, 3)
    assert a == (0, 29, 1280, 705) and b == (1280, 29, 1280, 705)
    assert c == (640, 734, 1280, 706)


def test_stretch_gives_the_third_window_the_whole_bottom():
    assert tiles(QHD, 3, last_row=STRETCH)[2] == (0, 734, 2560, 706)


def test_four_windows_take_the_quarters():
    assert tiles(QHD, 4) == [(0, 29, 1280, 705), (1280, 29, 1280, 705),
                             (0, 734, 1280, 706), (1280, 734, 1280, 706)]


@pytest.mark.parametrize("area", [QHD, FHD, UPRIGHT, ULTRAWIDE, SUPERWIDE, (7, 3, 1367, 741)])
@pytest.mark.parametrize("n", range(1, 9))
def test_tiles_stay_inside_never_overlap_and_keep_click_sync(area, n):
    rects = tiles(area, n)
    assert len(rects) == n
    x, y, w, h = area
    for rx, ry, rw, rh in rects:
        assert rw > 0 and rh > 0
        assert x <= rx and rx + rw <= x + w and y <= ry and ry + rh <= y + h
    for i, a in enumerate(rects):
        for b in rects[i + 1:]:
            assert (a[0] + a[2] <= b[0] or b[0] + b[2] <= a[0]
                    or a[1] + a[3] <= b[1] or b[1] + b[3] <= a[1])
    assert max(r[2] for r in rects) - min(r[2] for r in rects) <= 1
    assert max(r[3] for r in rects) - min(r[3] for r in rects) <= 1
    assert aspect_compatible(rects)
    assert rects == sorted(rects, key=lambda r: (r[1], r[0]))      # reading order


@pytest.mark.parametrize("n", [1, 2, 4, 6])
def test_full_rows_cover_the_whole_area(n):
    rects = tiles(QHD, n)
    assert sum(r[2] * r[3] for r in rects) == QHD[2] * QHD[3]


# The user's desk: a 1080p monitor above, the main 1440p one, another to its right.
TOP = Screen("DP-5", (1771, 0, 1920, 1080))
MAIN = Screen("DP-4", QHD[:1] + (1109, 2560, 1411), primary=True)
RIGHT = Screen("DP-3", (2560, 1080, 2560, 1440))
DESK = [TOP, MAIN, RIGHT]


def test_the_main_screen_is_the_primary_unless_one_is_named():
    assert main_screen(DESK) is MAIN
    assert main_screen(DESK, "DP-3") is RIGHT
    assert main_screen(DESK, "unplugged") is MAIN
    assert main_screen([TOP, RIGHT]) is TOP
    assert main_screen([]) is None


def test_the_other_screens_follow_from_nearest_to_farthest():
    assert [s.id for s in screen_order(DESK)] == ["DP-4", "DP-5", "DP-3"]
    assert [s.id for s in screen_order(DESK, "DP-3")] == ["DP-3", "DP-5", "DP-4"]
    assert screen_order([]) == []


def test_one_screen_takes_every_window_up_to_the_cap():
    got = assign(wins(10), [MAIN])
    assert got == {"DP-4": [f"w{i}" for i in range(1, 9)]}


def test_with_more_screens_the_fifth_window_goes_to_the_next_one():
    got = assign(wins(6), DESK)
    assert got == {"DP-4": ["w1", "w2", "w3", "w4"], "DP-5": ["w5", "w6"], "DP-3": []}


def test_a_window_keeps_the_screen_the_player_chose():
    got = assign(wins(3, w2="DP-3"), DESK)
    assert got == {"DP-4": ["w1", "w3"], "DP-5": [], "DP-3": ["w2"]}


def test_a_home_on_an_unplugged_screen_is_forgotten():
    got = assign(wins(2, w1="HDMI-9"), DESK)
    assert got["DP-4"] == ["w1", "w2"]


def test_homes_may_fill_a_screen_past_its_share_and_the_rest_go_around():
    homes = {f"w{i}": "DP-4" for i in range(1, 6)}
    got = assign(wins(8, **homes), DESK)
    assert got["DP-4"] == ["w1", "w2", "w3", "w4", "w5"]
    assert got["DP-5"] == ["w6", "w7", "w8"] and got["DP-3"] == []


def test_when_every_screen_is_full_the_emptiest_takes_the_window():
    two = [MAIN, RIGHT]
    homes = {f"w{i}": "DP-3" for i in range(1, 5)}
    got = assign(wins(8, **homes), two, per_screen=2)
    assert got["DP-3"] == ["w1", "w2", "w3", "w4"]
    assert got["DP-4"] == ["w5", "w6", "w7", "w8"]


def test_arrange_gives_each_window_its_screen_and_rectangle():
    got = arrange(wins(5), DESK)
    assert got["w1"] == Placement("DP-4", (0, 1109, 1280, 705))
    assert got["w4"] == Placement("DP-4", (1280, 1814, 1280, 706))
    assert got["w5"] == Placement("DP-5", TOP.area)
    assert arrange(wins(2), []) == {}
    assert set(arrange(wins(9), [MAIN])) == {f"w{i}" for i in range(1, 9)}


def test_the_screen_a_window_is_on():
    assert screen_of((100, 1200, 800, 600), DESK) == "DP-4"
    assert screen_of((2400, 1200, 800, 600), DESK) == "DP-3"       # centre past the edge
    assert screen_of((-700, 1200, 800, 600), DESK) == "DP-4"       # mostly off, still touching
    assert screen_of((0, 0, 400, 300), DESK) is None               # the dead corner
    assert screen_of((0, 0, 10, 10), []) is None


def test_moved_allows_a_few_pixels():
    assert not moved((0, 0, 100, 100), (3, -6, 100, 104))
    assert moved((0, 0, 100, 100), (7, 0, 100, 100))
    assert moved((0, 0, 100, 100), (0, 0, 100, 120))
