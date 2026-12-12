"""The arranging rules (utils/arrange/controller.py ArrangeCore) against a
fake window manager and a fake clock."""
from __future__ import annotations

import pytest

from utils.arrange import controller as C
from utils.arrange import layout
from utils.arrange.controller import ArrangeCore
from utils.arrange.layout import Screen
from utils.arrange.x11 import WindowState

WIDE = Screen("A", (0, 0, 2560, 1400), True)
SIDE = Screen("B", (2560, 0, 1920, 1080), False)


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += s


class FakeWM:
    """A window manager: windows have outer rects and states; place()
    moves them unless told to refuse or clamp."""

    name = "fake"

    def __init__(self, screens) -> None:
        self._screens = list(screens)
        self.rects: dict[str, tuple] = {}
        self.states: dict[str, WindowState] = {}
        self.placed: list[tuple] = []
        self.refuse: set[str] = set()
        self.clamp: dict[str, tuple] = {}     # wid -> max (w, h)
        self.pointer = False

    def screens(self):
        return list(self._screens)

    def wm_name(self) -> str:
        return "FakeWM"

    def add(self, wid, rect=(10, 10, 800, 600), **state):
        self.rects[wid] = rect
        self.states[wid] = WindowState(**state)

    def outer_rect(self, wid):
        return self.rects.get(wid)

    def state(self, wid):
        return self.states.get(wid, WindowState())

    def pointer_down(self) -> bool:
        return self.pointer

    def place(self, wid, rect) -> bool:
        self.placed.append((wid, rect))
        if wid in self.refuse or wid not in self.rects:
            return True
        x, y, w, h = rect
        if wid in self.clamp:
            w, h = min(w, self.clamp[wid][0]), min(h, self.clamp[wid][1])
        self.rects[wid] = (x, y, w, h)
        self.states[wid] = self.states[wid]._replace(maximized=False)
        return True


@pytest.fixture
def rig():
    clock = Clock()
    wm = FakeWM([WIDE])
    lines: list[str] = []
    core = ArrangeCore(wm, clock=clock, sleep=clock.sleep, log=lines.append)
    return core, wm, clock, lines


def run(core, clock, seconds: float) -> None:
    """Let the core's own timers run for ``seconds`` of fake time."""
    end = clock.t + seconds
    while True:
        core.step()
        wait = core.wake_in()
        if wait is None or clock.t + wait > end:
            clock.t = end
            core.step()
            return
        clock.t += max(wait, 0.001)


def plan_for(wids, screens=(WIDE,), main=None):
    return layout.arrange([layout.Window(w) for w in wids], list(screens), main=main)


def at_plan(wm, wids, screens=(WIDE,)):
    plan = plan_for(wids, screens)
    return all(wm.rects[w] == plan[w].rect for w in wids)


def start(core, wm, wids=()):
    for w in wids:
        if w not in wm.rects:
            wm.add(w)
    core.set_windows(list(wids))
    core.set_enabled(True)


# ── stamp and switch ────────────────────────────────────────────────────

def test_switching_on_stamps_backend_wm_main_and_screens(rig):
    core, wm, clock, lines = rig
    core.set_enabled(True)
    assert lines[0] == "[Arrange] on backend=fake wm=FakeWM main=A screens=A*(0,0 2560x1400)"


def test_off_at_start_says_so_and_never_moves(rig):
    core, wm, clock, lines = rig
    wm.add("1")
    core.set_windows(["1"])
    core.set_enabled(False)
    run(core, clock, 5)
    assert lines == ["[Arrange] off (switch)"] and wm.placed == []
    assert core.wake_in() is None


# ── placing ─────────────────────────────────────────────────────────────

def test_one_window_fills_the_screen_after_the_debounce(rig):
    core, wm, clock, lines = rig
    start(core, wm, ["1"])
    run(core, clock, C.DEBOUNCE_S - 0.05)
    assert wm.placed == []
    run(core, clock, 0.1)
    assert wm.rects["1"] == (0, 0, 2560, 1400)
    assert core.wins["1"].expected == (0, 0, 2560, 1400)
    assert any(line.startswith("[Arrange] 1 window: A 1 moved=1") for line in lines)


def test_windows_appearing_and_going_retile_in_launch_order(rig):
    core, wm, clock, lines = rig
    start(core, wm, ["1"])
    run(core, clock, 1)
    for n, ids in enumerate((["1", "2"], ["1", "2", "3"], ["1", "2", "3", "4"]), start=2):
        wm.add(ids[-1])
        core.set_windows(ids)
        run(core, clock, 1)
        assert at_plan(wm, ids), (n, wm.rects)
    rects = [wm.rects[w] for w in ("1", "2", "3")]
    assert rects[0][0] < rects[1][0]                # the first launched is left
    core.set_windows(["1", "3", "4"])
    run(core, clock, 1)
    assert at_plan(wm, ["1", "3", "4"])
    assert "[Arrange] 3 windows: A 2+1" in lines[-1] and "window gone" in lines[-1]


def test_events_close_together_make_one_pass(rig):
    core, wm, clock, lines = rig
    start(core, wm, ["1"])
    for ids in (["1", "2"], ["1", "2", "3"]):
        wm.add(ids[-1])
        clock.t += 0.1
        core.set_windows(ids)
    run(core, clock, 2)
    assert core.passes == 1 and at_plan(wm, ["1", "2", "3"])


def test_a_window_already_in_place_is_not_asked_again(rig):
    core, wm, clock, lines = rig
    start(core, wm, ["1"])
    run(core, clock, 1)
    count = len(wm.placed)
    core.arrange_now()
    run(core, clock, 1)
    assert len(wm.placed) == count and lines[-1].endswith("moved=0 on arrange now")


def test_a_pass_waits_while_a_button_is_down_but_not_forever(rig):
    core, wm, clock, lines = rig
    wm.pointer = True
    start(core, wm, ["1"])
    run(core, clock, 5)
    assert wm.placed == []
    wm.pointer = False
    run(core, clock, 0.5)
    assert wm.rects["1"] == (0, 0, 2560, 1400)
    # ...and a button held for good does not stop arranging.
    wm.add("2")
    wm.pointer = True
    core.set_windows(["1", "2"])
    run(core, clock, C.POINTER_WAIT_S - 1)
    assert at_plan(wm, ["1"]) and ("2", plan_for(["1", "2"])["2"].rect) not in wm.placed
    run(core, clock, 2)
    assert at_plan(wm, ["1", "2"])


def test_the_main_screen_setting_moves_the_first_window(rig):
    core, wm, clock, lines = rig
    wm._screens = [WIDE, SIDE]
    start(core, wm, ["1", "2"])
    run(core, clock, 1)
    assert wm.rects["1"] == (0, 0, 1280, 1400)
    core.set_main("B")
    run(core, clock, 1)
    assert wm.rects["1"] == (2560, 0, 960, 1080) and wm.rects["2"] == (3520, 0, 960, 1080)
    assert any("main=B" in line for line in lines)
    core.set_main("")
    run(core, clock, 1)
    assert wm.rects["1"] == (0, 0, 1280, 1400)


def test_screens_changing_restamp_and_retile(rig):
    core, wm, clock, lines = rig
    start(core, wm, ["1", "2", "3", "4", "5"])
    run(core, clock, 1)
    assert all(wm.rects[w][0] < 2560 for w in "12345")        # one screen takes all
    wm._screens = [WIDE, SIDE]
    run(core, clock, C.SCREENS_EVERY_S + 1)
    assert any(line.startswith("[Arrange] on ") and "B(2560,0 1920x1080)" in line for line in lines)
    assert wm.rects["5"][0] >= 2560                            # the fifth goes to B
    assert "screens changed" in lines[-1]


# ── what the window manager does ───────────────────────────────────────

def test_a_clamped_size_is_kept_as_where_it_settled(rig):
    core, wm, clock, lines = rig
    wm.add("1")
    wm.clamp["1"] = (2000, 1200)
    start(core, wm, ["1"])
    run(core, clock, 3)
    assert wm.rects["1"] == (0, 0, 2000, 1200)
    assert core.wins["1"].expected == (0, 0, 2000, 1200)
    assert sum(1 for w, _r in wm.placed if w == "1") == 2      # once more, then accepted
    assert any("settled at (0, 0, 2000, 1200)" in line for line in lines)
    count = len(wm.placed)
    core.arrange_now()
    run(core, clock, 1)
    assert len(wm.placed) == count                             # not fought


def test_a_window_that_does_not_move_is_asked_twice_then_left(rig):
    core, wm, clock, lines = rig
    wm.add("1", (5, 5, 640, 480))
    wm.refuse.add("1")
    start(core, wm, ["1"])
    run(core, clock, 5)
    assert [w for w, _r in wm.placed] == ["1", "1"]
    assert core.wins["1"].refused and core.wins["1"].expected is None
    assert any("toon 1 (0x1) refused" in line for line in lines)
    run(core, clock, 5)
    assert len(wm.placed) == 2                                 # until the next pass
    core.arrange_now()
    run(core, clock, 5)
    assert len(wm.placed) == 4


def test_settling_waits_for_two_equal_reads(rig):
    core, wm, clock, lines = rig
    wm.add("1")
    start(core, wm, ["1"])
    frames: list = []
    real_place, real_read = wm.place, wm.outer_rect

    def place(wid, rect):
        real_place(wid, rect)
        frames[:] = [(0, 0, 1000, 700), (0, 0, 2000, 1100)]     # an animation
        return True

    wm.place = place
    wm.outer_rect = lambda wid: frames.pop(0) if frames else real_read(wid)
    run(core, clock, 4)
    assert core.wins["1"].expected == (0, 0, 2560, 1400)
    assert len(wm.placed) == 1


def test_fullscreen_windows_are_never_touched(rig):
    core, wm, clock, lines = rig
    wm.add("1")
    wm.add("2", (0, 0, 2560, 1400), fullscreen=True)
    wm.add("3")
    start(core, wm, ["1", "2", "3"])
    run(core, clock, 2)
    assert all(w != "2" for w, _r in wm.placed)
    assert at_plan(wm, ["1", "3"])
    assert "(1 fullscreen)" in lines[-1]


def test_a_maximized_window_is_placed_and_a_minimized_one_unchecked(rig):
    core, wm, clock, lines = rig
    wm.add("1", (0, 0, 2560, 1400), maximized=True)
    wm.add("2", hidden=True)
    start(core, wm, ["1", "2"])
    run(core, clock, 2)
    assert at_plan(wm, ["1", "2"]) and not wm.states["1"].maximized
    assert core.wins["1"].expected == wm.rects["1"]
    assert core.wins["2"].expected is None and core.wins["2"].target == wm.rects["2"]


def test_windows_past_the_cap_are_left_alone(rig):
    core, wm, clock, lines = rig
    ids = [str(i) for i in range(1, 11)]
    start(core, wm, ids)
    run(core, clock, 3)
    placed = {w for w, _r in wm.placed}
    assert placed == set(ids[:layout.MAX_WINDOWS])
    assert "(2 past the cap)" in lines[-1]


def test_switching_off_stops_and_on_arranges_again(rig):
    core, wm, clock, lines = rig
    start(core, wm, ["1"])
    run(core, clock, 1)
    core.set_enabled(False)
    wm.add("2")
    core.set_windows(["1", "2"])
    run(core, clock, 3)
    assert ("2", plan_for(["1", "2"])["2"].rect) not in wm.placed
    assert lines[-1] == "[Arrange] off (switch)"
    core.set_enabled(True)
    run(core, clock, 1)
    assert at_plan(wm, ["1", "2"])


# ── the Qt side ─────────────────────────────────────────────────────────

class Settings:
    def __init__(self, **values) -> None:
        self.values = dict(values)
        self.callbacks = []

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value) -> None:
        self.values[key] = value
        for cb in self.callbacks:
            cb(key, value)

    def on_change(self, cb) -> None:
        self.callbacks.append(cb)


def test_no_backend_off_linux_or_off_x(qapp):
    out = []
    for platform, qt in (("win32", "windows"), ("darwin", "cocoa"), ("linux", "offscreen")):
        arr = C.create_arranger(Settings(), platform=platform, qt_platform=qt,
                                environ={"DISPLAY": ":0"})
        arr._log = out.append
        assert not arr.available()
        arr.start()
        arr.shutdown()
    assert out == ["[Arrange] off (no backend on win32)",
                   "[Arrange] off (no backend on darwin)",
                   "[Arrange] off (no backend on linux (Qt offscreen))"]


def test_the_qt_side_feeds_the_core_and_drives_launch_order(qapp):
    import time as _time
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtWidgets import QApplication

    class WM(QObject):
        window_ids_updated = Signal(list)

        def __init__(self):
            super().__init__()
            self.launch = None

        def get_window_ids(self):
            return ["1"]

        def set_launch_order(self, on):
            self.launch = on

    fake = FakeWM([WIDE])
    fake.add("1")
    fake.add("2")
    settings = Settings()
    wm = WM()
    lines = []
    arr = C.WindowArranger(fake, settings, wm, log=lines.append)
    arr.start()
    try:
        assert wm.launch is True

        def wait(cond, timeout=5.0):
            end = _time.monotonic() + timeout
            while _time.monotonic() < end and not cond():
                QApplication.processEvents()
                _time.sleep(0.02)
            return cond()

        assert wait(lambda: fake.rects["1"] == (0, 0, 2560, 1400))
        assert wait(lambda: arr.screens() == [WIDE])
        wm.window_ids_updated.emit(["1", "2"])
        assert wait(lambda: fake.rects["2"] == (1280, 0, 1280, 1400))
        settings.set(C.sk.ARRANGE_WINDOWS, False)
        assert wm.launch is False
        assert wait(lambda: "[Arrange] off (switch)" in lines)
    finally:
        arr.shutdown()


# ── windows the player moves ───────────────────────────────────────────

def two_up(rig):
    core, wm, clock, lines = rig
    start(core, wm, ["1", "2"])
    run(core, clock, C.GRACE_S + 1)
    return core, wm, clock, lines


def test_a_window_moved_within_its_screen_floats_and_the_others_stay(rig):
    core, wm, clock, lines = two_up(rig)
    two = wm.rects["2"]
    wm.rects["1"] = (300, 300, 900, 600)
    run(core, clock, C.TICK_S + 0.01)
    assert not core.wins["1"].floating                 # one look is not enough
    run(core, clock, C.TICK_S)
    assert core.wins["1"].floating
    assert wm.rects["1"] == (300, 300, 900, 600) and wm.rects["2"] == two
    assert any(line == "[Arrange] toon 1 (0x1) was moved: left where it is until Arrange now"
               for line in lines)
    # A new window: the others re-tile without the floating one.
    wm.add("3")
    core.set_windows(["1", "2", "3"])
    run(core, clock, 2)
    assert at_plan(wm, ["2", "3"]) and wm.rects["1"] == (300, 300, 900, 600)
    assert "(1 floating)" in [l for l in lines if " windows" in l][-1]


def test_arrange_now_brings_a_floating_window_back(rig):
    core, wm, clock, lines = two_up(rig)
    wm.rects["1"] = (300, 300, 900, 600)
    run(core, clock, 2)
    assert core.wins["1"].floating
    core.arrange_now()
    run(core, clock, 2)
    assert not core.wins["1"].floating and core.wins["1"].home == "A"
    assert at_plan(wm, ["1", "2"])


def test_a_window_still_moving_or_held_is_not_taken_yet(rig):
    core, wm, clock, lines = two_up(rig)
    for i in range(6):                                 # a new place every tick
        wm.rects["1"] = (100 + 50 * i, 100, 900, 600)
        run(core, clock, C.TICK_S)
    assert not core.wins["1"].floating
    wm.pointer = True                                  # held still, button down
    run(core, clock, 3 * C.TICK_S)
    assert not core.wins["1"].floating
    wm.pointer = False
    run(core, clock, C.TICK_S + 0.01)
    assert core.wins["1"].floating


def test_our_own_moves_are_not_hand_moves(rig):
    core, wm, clock, lines = rig
    start(core, wm, ["1"])
    run(core, clock, 0.5)
    # The window manager is still easing it in, inside the grace.
    wm.rects["1"] = (5, 5, 2500, 1350)
    run(core, clock, C.GRACE_S - 0.6)
    assert not core.wins["1"].floating
    wm.rects["1"] = (0, 0, 2560, 1400)
    run(core, clock, 3)
    assert not core.wins["1"].floating


def test_maximizing_or_fullscreen_by_hand_takes_it_out_until_it_leaves_that_state(rig):
    """Case N, Q3: one rule for a window maximized or made fullscreen after
    it was placed and one a pass found fullscreen: back by itself."""
    core, wm, clock, lines = two_up(rig)
    wm.states["1"] = wm.states["1"]._replace(maximized=True)
    wm.states["2"] = wm.states["2"]._replace(fullscreen=True)
    full = (0, 0, 2560, 1400)
    wm.rects["1"] = wm.rects["2"] = full
    run(core, clock, C.TICK_S + 0.01)
    assert core.wins["1"].out_for == "maximized" and core.wins["2"].out_for == "fullscreen"
    assert not core.wins["1"].floating and not core.wins["2"].floating
    assert any("toon 1 (0x1) was maximized: out of the layout until it is no longer "
               "maximized" in l for l in lines)
    assert any("toon 2 (0x2) went fullscreen: out of the layout until it is no longer "
               "fullscreen" in l for l in lines)
    placed = len(wm.placed)
    run(core, clock, 3)
    assert len(wm.placed) == placed and wm.states["1"].maximized   # left alone
    wm.states["1"] = wm.states["1"]._replace(maximized=False)
    wm.states["2"] = wm.states["2"]._replace(fullscreen=False)
    run(core, clock, 2)
    assert core.wins["1"].out_for is None and core.wins["2"].out_for is None
    assert at_plan(wm, ["1", "2"])                     # no Arrange now
    assert any("toon 1 (0x1) is no longer maximized: back in the layout" in l for l in lines)
    assert any("toon 2 (0x2) is no longer fullscreen: back in the layout" in l for l in lines)


def test_a_pass_leaves_a_window_maximized_by_hand_alone(rig):
    core, wm, clock, lines = two_up(rig)
    wm.states["1"] = wm.states["1"]._replace(maximized=True)
    wm.rects["1"] = (0, 0, 2560, 1400)
    run(core, clock, C.TICK_S + 0.01)
    wm.add("3")
    core.set_windows(["1", "2", "3"])
    run(core, clock, 2)
    assert wm.states["1"].maximized and all(w != "1" for w, _r in wm.placed[-3:])
    assert at_plan(wm, ["2", "3"])
    assert "(1 maximized)" in [l for l in lines if " windows" in l][-1]


def test_maximized_then_minimized_stays_out_until_it_is_back_and_unmaximized(rig):
    """Windows does not say a minimized window is maximized (IsZoomed): it
    stays out while minimized, and comes back maximized."""
    core, wm, clock, lines = two_up(rig)
    wm.states["1"] = wm.states["1"]._replace(maximized=True)
    wm.rects["1"] = (0, 0, 2560, 1400)
    run(core, clock, C.TICK_S + 0.01)
    wm.states["1"] = wm.states["1"]._replace(maximized=False, hidden=True)
    run(core, clock, 2)
    assert core.wins["1"].out_for == "maximized"
    wm.states["1"] = wm.states["1"]._replace(maximized=True, hidden=False)
    run(core, clock, 2)
    assert core.wins["1"].out_for == "maximized" and wm.states["1"].maximized
    wm.states["1"] = wm.states["1"]._replace(maximized=False)
    run(core, clock, 2)
    assert core.wins["1"].out_for is None and at_plan(wm, ["1", "2"])


def test_maximized_on_another_screen_lives_there_when_it_comes_back(rig):
    core, wm, clock, lines = rig
    wm._screens = [WIDE, SIDE]
    start(core, wm, ["1", "2"])
    run(core, clock, C.GRACE_S + 1)
    wm.rects["2"] = SIDE.area                          # maximized onto B
    wm.states["2"] = wm.states["2"]._replace(maximized=True)
    run(core, clock, C.TICK_S + 0.01)
    assert core.wins["2"].out_for == "maximized" and core.wins["2"].home == "B"
    assert any("toon 2 (0x2) was maximized on B (it lives there now)" in l for l in lines)
    wm.states["2"] = wm.states["2"]._replace(maximized=False)
    wm.rects["2"] = (2700, 100, 800, 600)
    run(core, clock, 2)
    assert wm.rects["2"] == SIDE.area and core.wins["2"].out_for is None


def test_arrange_now_brings_back_a_maximized_window(rig):
    core, wm, clock, lines = two_up(rig)
    wm.states["1"] = wm.states["1"]._replace(maximized=True)
    wm.rects["1"] = (0, 0, 2560, 1400)
    run(core, clock, C.TICK_S + 0.01)
    core.arrange_now()
    run(core, clock, 2)
    assert not wm.states["1"].maximized and at_plan(wm, ["1", "2"])
    assert core.wins["1"].out_for is None


def test_switching_off_forgets_a_window_out_for_its_state(rig):
    core, wm, clock, lines = two_up(rig)
    wm.states["1"] = wm.states["1"]._replace(maximized=True)
    run(core, clock, C.TICK_S + 0.01)
    core.set_enabled(False)
    assert core.wins["1"].out_for is None


def test_a_window_dropped_on_another_screen_lives_there(rig):
    core, wm, clock, lines = rig
    wm._screens = [WIDE, SIDE]
    start(core, wm, ["1", "2", "3"])
    run(core, clock, C.GRACE_S + 1)
    assert all(wm.rects[w][0] < 2560 for w in "123")
    wm.rects["2"] = (3000, 200, 1000, 700)             # dragged onto B
    run(core, clock, 2 * C.TICK_S + 0.01)
    assert core.wins["2"].home == "B" and not core.wins["2"].floating
    run(core, clock, 2)
    plan = layout.arrange([layout.Window("1"), layout.Window("2", "B"), layout.Window("3")],
                          [WIDE, SIDE])
    assert all(wm.rects[w] == plan[w].rect for w in "123")
    assert wm.rects["2"] == SIDE.area                   # alone on B: fills it
    assert wm.rects["1"] == (0, 0, 1280, 1400)          # A re-tiled: halves
    assert any("toon 2 (0x2) was moved onto B: it lives there now" in l for l in lines)
    assert "re-home" in [l for l in lines if " windows" in l][-1]


def test_a_pass_does_not_put_back_a_window_just_dropped(rig):
    core, wm, clock, lines = two_up(rig)
    wm.rects["1"] = (300, 300, 900, 600)
    wm.add("3")
    core.set_windows(["1", "2", "3"])                  # before two ticks saw it
    run(core, clock, 2)
    assert core.wins["1"].floating and wm.rects["1"] == (300, 300, 900, 600)
    assert at_plan(wm, ["2", "3"])


def test_a_home_on_a_screen_that_went_away_is_forgotten(rig):
    core, wm, clock, lines = rig
    wm._screens = [WIDE, SIDE]
    start(core, wm, ["1", "2"])
    run(core, clock, C.GRACE_S + 1)
    wm.rects["2"] = (3000, 200, 1000, 700)
    run(core, clock, 4)
    assert core.wins["2"].home == "B"
    wm._screens = [WIDE]
    run(core, clock, C.SCREENS_EVERY_S + 2)
    assert core.wins["2"].home is None and at_plan(wm, ["1", "2"])
    assert not core.wins["2"].floating                  # the window manager moved it


def test_a_fullscreen_window_joins_when_it_leaves_fullscreen(rig):
    core, wm, clock, lines = rig
    wm.add("1")
    wm.add("2", (0, 0, 2560, 1400), fullscreen=True)
    start(core, wm, ["1", "2"])
    run(core, clock, 2)
    assert wm.rects["1"] == (0, 0, 2560, 1400)
    assert core.wins["2"].out_for == "fullscreen"
    wm.states["2"] = wm.states["2"]._replace(fullscreen=False)
    run(core, clock, 2)
    assert at_plan(wm, ["1", "2"])
    assert any("toon 2 (0x2) is no longer fullscreen: back in the layout" in l for l in lines)


def test_a_minimized_window_is_checked_once_it_is_back(rig):
    core, wm, clock, lines = rig
    wm.add("1")
    wm.add("2", hidden=True)
    start(core, wm, ["1", "2"])
    run(core, clock, 2)
    assert core.wins["2"].expected is None
    wm.states["2"] = wm.states["2"]._replace(hidden=False)
    run(core, clock, 2)
    assert core.wins["2"].expected == wm.rects["2"]


def test_switching_off_forgets_homes_and_floating(rig):
    core, wm, clock, lines = rig
    wm._screens = [WIDE, SIDE]
    start(core, wm, ["1", "2"])
    run(core, clock, C.GRACE_S + 1)
    wm.rects["2"] = (3000, 200, 1000, 700)
    run(core, clock, 4)
    wm.rects["1"] = (300, 300, 900, 600)
    run(core, clock, 2)
    assert core.wins["1"].floating and core.wins["2"].home == "B"
    core.set_enabled(False)
    assert not core.wins["1"].floating and core.wins["2"].home is None
    core.set_enabled(True)
    run(core, clock, 2)
    assert at_plan(wm, ["1", "2"], (WIDE, SIDE))


def test_pass_lines_name_the_windows_they_move(rig):
    core, wm, clock, lines = rig
    start(core, wm, ["4194311", "6291463"])
    run(core, clock, 1)
    assert lines[-1] == ("[Arrange] 2 windows: A 2 moved=2 [1:0x400007, 2:0x600007]"
                         " on switch on")


# ── a game that runs above us (Windows) ─────────────────────────────────

def test_a_game_running_above_us_is_out_of_the_layout_said_once_never_refused(rig):
    """E3: Windows refuses every move of a game that runs as administrator
    from a MultiTool that does not. It is out of the layout while it reads
    so, said once, never a refused line or a move per pass; the others are
    placed as if it were not there."""
    core, wm, clock, lines = rig
    wm.add("1")
    wm.add("2", blocked=True)
    start(core, wm, ["1", "2"])
    run(core, clock, C.GRACE_S + 1)
    for _ in range(3):
        core.arrange_now()
        run(core, clock, 2)
    assert core.wins["2"].out_for == C.ADMINISTRATOR
    assert all(w != "2" for w, _rect in wm.placed)     # never asked to move
    assert at_plan(wm, ["1"])                          # 1 has the screen to itself
    said = [l for l in lines if "runs as administrator" in l]
    assert said == ["[Arrange] toon 2 (0x2) runs as administrator and MultiTool does not:"
                    " out of the layout while it does"]
    assert not any("refused" in l for l in lines)
    assert any("(1 administrator)" in l for l in lines)


def test_back_in_the_layout_when_it_no_longer_reads_above_us(rig):
    core, wm, clock, lines = rig
    wm.add("1")
    wm.add("2", blocked=True)
    start(core, wm, ["1", "2"])
    run(core, clock, C.GRACE_S + 1)
    wm.states["2"] = wm.states["2"]._replace(blocked=False)
    run(core, clock, 2)
    assert core.wins["2"].out_for is None
    assert any("toon 2 (0x2) no longer runs as administrator: back in the layout" in l
               for l in lines)
    assert at_plan(wm, ["1", "2"])
