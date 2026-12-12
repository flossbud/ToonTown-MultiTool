"""utils/arrange/win32.py with the Win32 calls faked: the border
arithmetic, the monitors, the state rules, the one call that moves a
window, and the controller on top of it. Runs anywhere."""
from __future__ import annotations

import pytest

from utils.arrange import layout
from utils.arrange import win32 as W
from utils.arrange.controller import ArrangeCore, create_arranger
from utils.arrange.layout import Screen

BORDER = (7, 0, 7, 7)                  # Windows 11 at 100 %: left, top, right, bottom


class FakeApi:
    """Windows as the backend sees it: each window has a GetWindowRect
    rectangle and an invisible border; SetWindowPos moves it unless it
    refuses (an elevated game)."""

    def __init__(self, monitors=None, names=None) -> None:
        self.mons = monitors if monitors is not None else [
            W.Monitor("\\\\.\\DISPLAY1", (0, 0, 1920, 1200), (0, 0, 1920, 1128), True)]
        self.names = names if names is not None else []
        self.win: dict[int, dict] = {}
        self.calls: list[tuple] = []
        self.buttons: set[int] = set()
        self.dpi_calls = 0
        self.zoom_lag = 2                 # is_zoomed reads before a restore lands

    def add(self, hwnd, visible, border=BORDER, style=0x14CF0000, **kw):
        l, t, r, b = border
        x, y, w, h = visible
        self.win[hwnd] = dict(window=(x - l, y - t, x + w + r, y + h + b), border=border,
                              style=style, iconic=False, zoomed=False, refuse=False,
                              dwm=True)
        self.win[hwnd].update(kw)

    def visible(self, hwnd):
        d = self.win[hwnd]
        l, t, r, b = d["border"]
        wl, wt, wr, wb = d["window"]
        return (wl + l, wt + t, wr - r, wb - b)

    # the Win32Api surface
    def thread_dpi(self):
        self.dpi_calls += 1
        return "per-monitor-v2"

    def monitors(self):
        return list(self.mons)

    def friendly_names(self):
        if self.names is None:
            raise OSError("no display config")
        return list(self.names)

    def monitor_of(self, hwnd):
        return self.mons[0].monitor

    def is_window(self, hwnd):
        return hwnd in self.win

    def window_rect(self, hwnd):
        return self.win[hwnd]["window"] if hwnd in self.win else None

    def frame_bounds(self, hwnd):
        if hwnd not in self.win or not self.win[hwnd]["dwm"]:
            return None
        return self.visible(hwnd)

    def client_rect(self, hwnd):
        l, t, r, b = self.visible(hwnd)
        return (l + 1, t + 31, r - l - 2, b - t - 32)

    def style(self, hwnd):
        return self.win[hwnd]["style"]

    def is_iconic(self, hwnd):
        return self.win[hwnd]["iconic"]

    def is_zoomed(self, hwnd):
        d = self.win[hwnd]
        if d.get("restoring"):
            d["restoring"] -= 1
            if not d["restoring"]:
                d["zoomed"] = False
                d["border"] = d.pop("restored_border")
        return d["zoomed"]

    def show_no_activate(self, hwnd):
        self.calls.append(("show", hwnd))
        self.win[hwnd]["restoring"] = self.zoom_lag
        return True

    def set_window_pos(self, hwnd, x, y, w, h, flags):
        self.calls.append(("swp", hwnd, (x, y, w, h), flags))
        d = self.win[hwnd]
        if d["refuse"]:
            return False, W.ERROR_ACCESS_DENIED
        d["window"] = (x, y, x + w, y + h)
        return True, 0

    def button_down(self, vk):
        return vk in self.buttons

    def top_level_windows(self):
        return list(self.win)

    def title(self, hwnd):
        return self.win[hwnd].get("title", "")

    def is_main_window(self, hwnd):
        return True


def at_once(target):
    """The move's thread, run at once: a game that takes the move straight
    away."""
    target()


class Busy:
    """The move's thread, held: a game that is not reading its messages.
    release() lets the held calls return, in order."""

    def __init__(self):
        self.held = []

    def __call__(self, target):
        self.held.append(target)

    def release(self):
        held, self.held = self.held, []
        for target in held:
            target()


def backend(api, capability=None, start=at_once, **kw):
    clock = [0.0]

    def sleep(s):
        clock[0] += s

    return W.Win32Backend(environ={}, api=api, capability=capability or (lambda h: "ok"),
                          sleep=sleep, clock=lambda: clock[0], version=(10, 0, 26300),
                          start=start, **kw)


# ── pure parts ──────────────────────────────────────────────────────────────

def test_the_invisible_border_is_measured_between_the_two_rectangles():
    assert W.border_of((93, 200, 1107, 907), (100, 200, 1100, 900)) == (7, 0, 7, 7)
    assert W.border_of((0, 0, 10, 10), None) == (0, 0, 0, 0)
    # never negative, whatever a broken frame reports
    assert W.border_of((100, 100, 200, 200), (90, 90, 210, 210)) == (0, 0, 0, 0)


def test_setwindowpos_gets_the_visible_rectangle_grown_by_the_border():
    assert W.window_rect_for((0, 0, 960, 564), (7, 0, 7, 7)) == (-7, 0, 974, 571)
    # 150 %: the border scales with the monitor
    assert W.window_rect_for((960, 0, 960, 564), (11, 0, 11, 11)) == (949, 0, 982, 575)


def test_fullscreen_is_no_caption_covering_the_whole_monitor():
    mon = (0, 0, 1920, 1200)
    assert W.is_fullscreen(0x90000000, (0, 0, 1920, 1200), mon)          # WS_POPUP
    assert W.is_fullscreen(0x90000000, (-8, -8, 1928, 1208), mon)
    assert not W.is_fullscreen(0x14CF0000, (-8, -8, 1928, 1208), mon)    # maximized, captioned
    assert not W.is_fullscreen(0x90000000, (0, 0, 1920, 1128), mon)      # taskbar showing
    assert not W.is_fullscreen(0x90000000, None, mon)


def test_windows_names():
    assert W.windows_name(10, 0, 26300) == "Windows 11 build 26300"
    assert W.windows_name(10, 0, 19045) == "Windows 10 build 19045"
    assert W.windows_name(6, 3, 9600) == "Windows 6.3 build 9600"
    assert W.dpi_name(2, v2=True) == "per-monitor-v2"
    assert W.dpi_name(1) == "system" and W.dpi_name(0) == "unaware"


def test_screen_labels_a_person_recognises():
    labels = W.screen_labels([
        ("\\\\.\\DISPLAY1", "", True),
        ("\\\\.\\DISPLAY2", "DELL U2720Q", False),
        ("\\\\.\\DISPLAY3", "DELL U2720Q", False),
        ("\\\\.\\DISPLAY4", "", False)])
    assert labels == {"\\\\.\\DISPLAY1": "Built-in display",
                      "\\\\.\\DISPLAY2": "DELL U2720Q (2)",
                      "\\\\.\\DISPLAY3": "DELL U2720Q (3)",
                      "\\\\.\\DISPLAY4": "Display 4"}


# ── screens ─────────────────────────────────────────────────────────────────

def test_screens_are_the_work_areas_by_device_name_with_the_primary():
    api = FakeApi(monitors=[
        W.Monitor("\\\\.\\DISPLAY1", (0, 0, 1920, 1200), (0, 0, 1920, 1128), True),
        W.Monitor("\\\\.\\DISPLAY2", (1920, -200, 4480, 1240), (1920, -200, 4480, 1192), False)],
        names=[("\\\\.\\DISPLAY1", "", True), ("\\\\.\\DISPLAY2", "LG ULTRAGEAR", False)])
    b = backend(api)
    assert b.screens() == [Screen("\\\\.\\DISPLAY1", (0, 0, 1920, 1128), True),
                           Screen("\\\\.\\DISPLAY2", (1920, -200, 2560, 1392), False)]
    assert b.screen_label("\\\\.\\DISPLAY2") == "LG ULTRAGEAR"
    assert b.screen_label("\\\\.\\DISPLAY1") == "Built-in display"
    assert b.screen_label("gone") == "gone"


def test_no_display_config_names_them_by_number():
    b = backend(FakeApi(names=None))
    b.screens()
    assert b.screen_label("\\\\.\\DISPLAY1") == "Display 1"


def test_the_screens_override_works_here_too():
    b = W.Win32Backend(environ={W.ENV_SCREENS: "A:0,0,1280,720;B*:1280,0,1280,720"},
                       api=FakeApi(), capability=lambda h: "ok")
    assert [s.id for s in b.screens()] == ["A", "B"]
    assert b.screen_label("B") == "B"


# ── reading a window ────────────────────────────────────────────────────────

def test_outer_rect_is_the_visible_frame_not_getwindowrect():
    api = FakeApi()
    api.add(1, (100, 200, 1000, 700))
    b = backend(api)
    assert api.window_rect(1) == (93, 200, 1107, 907)
    assert b.outer_rect(1) == (100, 200, 1000, 700)
    assert b.border(1) == BORDER
    api.win[1]["dwm"] = False                    # DWM cannot say: the window rect
    assert b.outer_rect(1) == (93, 200, 1014, 707)
    assert b.outer_rect(99) is None              # gone


def test_every_read_runs_on_a_per_monitor_aware_thread():
    api = FakeApi()
    api.add(1, (0, 0, 800, 600))
    b = backend(api)
    for call in (b.screens, lambda: b.outer_rect(1), lambda: b.state(1),
                 lambda: b.place(1, (0, 0, 640, 480)), lambda: b.client_rect(1)):
        before = api.dpi_calls
        call()
        assert api.dpi_calls > before


def test_state_minimized_maximized_fullscreen():
    api = FakeApi()
    api.add(1, (0, 0, 800, 600))
    b = backend(api)
    assert b.state(1) == W.WindowState()
    api.win[1]["iconic"] = True
    assert b.state(1) == W.WindowState(hidden=True)
    api.win[1].update(iconic=False, zoomed=True)
    assert b.state(1).maximized and not b.state(1).fullscreen
    api.add(2, (0, 0, 1920, 1200), border=(0, 0, 0, 0), style=0x90000000)
    assert b.state(2).fullscreen
    assert b.state(99) == W.WindowState()       # gone


def test_pointer_down_is_any_of_the_three_buttons():
    api = FakeApi()
    b = backend(api)
    assert not b.pointer_down()
    for vk in (0x01, 0x02, 0x04):                # swapped buttons: the primary is 0x02
        api.buttons = {vk}
        assert b.pointer_down()


# ── the one call ────────────────────────────────────────────────────────────

def test_place_puts_the_visible_frame_there_without_activating_or_raising():
    api = FakeApi()
    api.add(1, (300, 200, 800, 600))
    b = backend(api)
    assert b.place(1, (0, 0, 960, 564))
    (_, hwnd, rect, flags), = api.calls
    assert rect == (-7, 0, 974, 571)
    assert flags == W.SWP_NOZORDER | W.SWP_NOACTIVATE | W.SWP_NOOWNERZORDER
    assert not flags & W.SWP_ASYNCWINDOWPOS      # returns once the game took it
    assert b.placed(1) is True
    assert b.outer_rect(1) == (0, 0, 960, 564)


def test_the_call_runs_on_its_own_thread_set_per_monitor_aware():
    import threading
    api = FakeApi()
    api.add(1, (300, 200, 800, 600))
    seen = []
    real = api.set_window_pos

    def swp(*a):
        seen.append(threading.current_thread().name)
        return real(*a)

    api.set_window_pos = swp
    b = W.Win32Backend(environ={}, api=api, capability=lambda h: "ok",
                       version=(10, 0, 26300))
    before = api.dpi_calls
    assert b.place(1, (0, 0, 960, 564))
    assert b.wait_placed(1, 5.0) is True
    assert seen == ["ttmt-arrange-move"]
    assert api.dpi_calls >= before + 2           # the caller's thread and the move's


def test_a_move_the_game_has_not_taken_is_pending_and_not_asked_again():
    api = FakeApi()
    api.add(1, (300, 200, 800, 600))
    busy = Busy()
    b = backend(api, start=busy)
    assert b.place(1, (0, 0, 960, 564))
    assert b.placed(1) is None
    assert b.place(1, (960, 0, 960, 564))        # one move at a time per window
    assert len(busy.held) == 1 and api.calls == []
    busy.release()
    assert b.placed(1) is True and b.outer_rect(1) == (0, 0, 960, 564)


def test_a_window_forgotten_or_a_backend_closed_takes_its_move_with_it():
    api = FakeApi()
    api.add(1, (300, 200, 800, 600))
    api.add(2, (300, 200, 800, 600))
    api.win[2]["refuse"] = True
    busy = Busy()
    b = backend(api, start=busy)
    b.place(1, (0, 0, 960, 564))
    b.forget(1)
    assert b.placed(1) is True                   # nothing outstanding any more
    b.place(2, (0, 0, 960, 564))
    b.close()
    busy.release()                               # both calls return after the end
    assert b._errors == {} and b._moves == {}
    assert not b.place(1, (0, 0, 960, 564))      # a closed backend moves nothing


def test_a_maximized_window_is_restored_first_and_measured_after():
    api = FakeApi()
    # Maximized: no invisible border showing; restored it gets one back.
    api.add(1, (0, 0, 1920, 1128), border=(0, 0, 0, 0))
    api.win[1].update(zoomed=True, restored_border=(11, 0, 11, 11))
    b = backend(api)
    assert b.place(1, (960, 0, 960, 564))
    assert api.calls[0] == ("show", 1)
    swp = api.calls[1]
    assert swp[0] == "swp" and swp[2] == (949, 0, 982, 575)
    assert b.outer_rect(1) == (960, 0, 960, 564)


def test_a_minimized_window_is_left_for_later():
    api = FakeApi()
    api.add(1, (300, 200, 800, 600))
    api.win[1]["iconic"] = True
    b = backend(api)
    assert b.place(1, (0, 0, 960, 564)) is True
    assert api.calls == []


def test_refusal_says_why():
    api = FakeApi()
    api.add(1, (300, 200, 800, 600))
    api.win[1]["refuse"] = True
    elevated = backend(api, capability=lambda h: "blocked")
    elevated.place(1, (0, 0, 960, 564))
    assert elevated.placed(1) is False
    assert "administrator" in elevated.refusal(1)
    plain = backend(api)
    plain.place(1, (0, 0, 960, 564))
    assert plain.refusal(1) == "Windows denied the move (access denied)"
    api.win[1]["refuse"] = False
    plain.place(1, (0, 0, 960, 564))
    assert plain.refusal(1) is None


def test_the_stamp_names_windows_and_the_dpi_mode():
    assert backend(FakeApi()).wm_name() == "Windows 11 build 26300 dpi=per-monitor-v2"


def test_game_windows_are_found_by_title_read_only():
    api = FakeApi()
    api.add(1, (0, 0, 800, 600), title="Toontown Rewritten")
    api.add(2, (0, 0, 800, 600), title="Notepad")
    api.add(3, (0, 0, 800, 600), title="Corporate Clash [1.2.3]")
    assert backend(api).game_windows() == [(1, "Toontown Rewritten"),
                                           (3, "Corporate Clash [1.2.3]")]
    assert api.calls == []


# ── choosing it ─────────────────────────────────────────────────────────────

def test_a_backend_only_on_windows():
    assert W.create_backend("linux", {}) is None
    assert W.create_backend("darwin", {}) is None


def test_the_arranger_picks_win32_only_while_qt_draws_on_the_desktop(monkeypatch):
    made = []
    monkeypatch.setattr(W, "create_backend", lambda p, e: made.append(p) or "BACKEND")

    class Settings:
        def get(self, k, d=None):
            return d

        def on_change(self, cb):
            pass

    arr = create_arranger(Settings(), platform="win32", qt_platform="windows")
    assert arr.available() and made == ["win32"]
    off = create_arranger(Settings(), platform="win32", qt_platform="offscreen")
    assert not off.available() and made == ["win32"]
    assert "win32 (Qt offscreen)" in off._platform


# ── the controller on top ───────────────────────────────────────────────────

class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def run(core, clock, seconds):
    end = clock.t + seconds
    while True:
        core.step()
        wait = core.wake_in()
        if wait is None or clock.t + wait > end:
            clock.t = end
            core.step()
            return
        clock.t += max(wait, 0.001)


def rig(capability=lambda h: "ok", start=at_once):
    api = FakeApi()
    clock = Clock()
    b = W.Win32Backend(environ={}, api=api, capability=capability, sleep=clock.sleep,
                       clock=clock, version=(10, 0, 26300), start=start)
    lines = []
    core = ArrangeCore(b, clock=clock, sleep=clock.sleep, log=lines.append)
    return core, api, clock, lines


def test_the_controller_tiles_visible_frames_on_the_work_area():
    core, api, clock, lines = rig()
    api.add(1, (300, 200, 800, 600))
    api.add(2, (500, 300, 800, 600))
    core.set_windows(["1", "2"])
    core.set_enabled(True)
    run(core, clock, 3)
    assert lines[0] == ("[Arrange] on backend=win32 wm=Windows 11 build 26300"
                        " dpi=per-monitor-v2 main=\\\\.\\DISPLAY1"
                        " screens=\\\\.\\DISPLAY1*(0,0 1920x1128)")
    assert api.visible(1) == (0, 0, 960, 1128)
    assert api.visible(2) == (960, 0, 1920, 1128)
    assert not any("refused" in line for line in lines)


def test_an_elevated_game_is_out_of_the_layout_said_once_and_never_moved():
    """E3: a game that runs above us is read from its process before any
    move: no SetWindowPos for it, no refused line per pass, one line; the
    other game is placed as if it were not there."""
    core, api, clock, lines = rig(capability=lambda h: "blocked" if h == 2 else "ok")
    api.add(1, (300, 200, 800, 600))
    api.add(2, (500, 300, 800, 600))
    api.win[2]["refuse"] = True
    core.set_windows(["1", "2"])
    core.set_enabled(True)
    run(core, clock, 10)
    core.arrange_now()
    run(core, clock, 3)
    assert not any("refused" in line for line in lines)
    assert len([line for line in lines if "runs as administrator" in line]) == 1
    assert api.visible(1) == (0, 0, 1920, 1128)
    assert [c for c in api.calls if c[0] == "swp" and c[1] == 2] == []


def test_blocked_is_read_from_the_process_and_an_unreadable_read_keeps_the_last():
    api = FakeApi()
    api.add(1, (0, 0, 800, 600))
    answers = ["blocked"]
    b = backend(api, capability=lambda h: answers[-1])
    assert b.state(1).blocked
    answers.append("unknown")                    # one read that failed
    assert b.state(1).blocked
    answers.append("ok")
    assert not b.state(1).blocked
    answers.append("unknown")
    assert not b.state(1).blocked
    answers.append("blocked")
    assert b.state(1).blocked
    b.forget("1")
    answers.append("unknown")
    assert not b.state(1).blocked                # a new window under that id starts clean


def test_a_minimized_game_is_placed_once_it_is_back():
    core, api, clock, lines = rig()
    api.add(1, (300, 200, 800, 600))
    api.add(2, (500, 300, 800, 600))
    api.win[2]["iconic"] = True
    core.set_windows(["1", "2"])
    core.set_enabled(True)
    run(core, clock, 3)
    assert api.visible(2) == (500, 300, 1300, 900)     # untouched while minimized
    api.win[2]["iconic"] = False
    run(core, clock, 3)
    assert api.visible(2) == (960, 0, 1920, 1128)
    assert any("window back" in line for line in lines)


def test_a_maximized_game_is_restored_and_placed_and_fullscreen_is_not_touched():
    core, api, clock, lines = rig()
    api.add(1, (0, 0, 1920, 1128), border=(0, 0, 0, 0))
    api.win[1].update(zoomed=True, restored_border=BORDER)
    api.add(2, (0, 0, 1920, 1200), border=(0, 0, 0, 0), style=0x90000000)
    core.set_windows(["1", "2"])
    core.set_enabled(True)
    run(core, clock, 3)
    assert api.visible(1) == (0, 0, 1920, 1128)
    assert not api.win[1]["zoomed"]
    assert api.visible(2) == (0, 0, 1920, 1200)
    assert not any(c[1] == 2 for c in api.calls)


# ── a game that is not reading its messages ─────────────────────────────────

def busy_rig():
    busy = Busy()
    core, api, clock, lines = rig(start=busy)
    api.add(1, (300, 200, 800, 600))
    api.add(2, (500, 300, 800, 600))
    core.set_windows(["1", "2"])
    return busy, core, api, clock, lines


def test_a_busy_game_is_pending_not_refused_and_judged_once_it_takes_the_move():
    """The game's thread does not read its messages for a while: the move
    waits for it, the window is pending (said once), and once the call
    returns the window is where it was asked and watched."""
    busy, core, api, clock, lines = busy_rig()
    core.set_enabled(True)
    run(core, clock, 3)
    assert not any("refused" in line for line in lines)
    pending = [line for line in lines if "pending" in line and "not answering" in line]
    assert len(pending) == 2                     # one per window, once
    assert core.wins["1"].pending is not None and core.wins["1"].expected is None
    core.arrange_now()                           # another pass meanwhile
    run(core, clock, 3)
    assert len([c for c in api.calls if c[0] == "swp"]) == 0
    assert len(busy.held) == 2                   # not asked again
    assert len([line for line in lines if "not answering" in line]) == 2
    busy.release()                               # the game reads its messages
    run(core, clock, 1)
    assert api.visible(1) == (0, 0, 960, 1128) and api.visible(2) == (960, 0, 1920, 1128)
    for wid in ("1", "2"):
        info = core.wins[wid]
        assert info.pending is None and info.expected == api.visible(int(wid))[:2] + (960, 1128)
    assert any("answered after" in line for line in lines)
    assert not any("refused" in line for line in lines)


def test_a_window_moved_by_hand_after_a_late_move_floats():
    busy, core, api, clock, lines = busy_rig()
    core.set_enabled(True)
    run(core, clock, 3)
    busy.release()
    run(core, clock, 3)
    l, t, r, b = BORDER
    api.win[1]["window"] = (100 - l, 100 - t, 900 + r, 700 + b)   # the player moves it
    run(core, clock, 3)
    assert core.wins["1"].floating
    core.set_main("")                            # a pass: leaves it where it was put
    core.set_main("\\\\.\\DISPLAY1")
    run(core, clock, 3)
    assert api.visible(1) == (100, 100, 900, 700)


def test_the_newest_wanted_rectangle_wins_when_the_late_move_returns():
    busy, core, api, clock, lines = busy_rig()
    api.add(3, (700, 300, 800, 600))
    core.set_windows(["1", "2"])
    core.set_enabled(True)
    run(core, clock, 3)
    core.set_windows(["1", "2", "3"])            # a third game: 1 is wanted elsewhere
    run(core, clock, 3)
    held = len(busy.held)
    busy.release()                               # 1 and 2 land where the first pass said
    run(core, clock, 3)
    busy.release()                               # ...and are placed where they go now
    run(core, clock, 3)
    plan = layout.arrange([layout.Window(w) for w in ("1", "2", "3")], core.screens)
    for wid in ("1", "2", "3"):
        assert api.visible(int(wid))[:2] == plan[wid].rect[:2], (wid, held, lines)
    assert not any("refused" in line for line in lines)


def test_a_window_that_closes_while_pending_gets_no_verdict():
    busy, core, api, clock, lines = busy_rig()
    core.set_enabled(True)
    run(core, clock, 3)
    core.set_windows(["1"])                      # toon 2 closed
    del api.win[2]
    run(core, clock, 3)                          # toon 1 is wanted full width now
    busy.release()
    run(core, clock, 3)
    busy.release()                               # ...and placed there
    run(core, clock, 3)
    assert "2" not in core.wins
    assert not any("toon 2" in line and ("answered" in line or "refused" in line
                                         or "settled" in line) for line in lines)
    assert core.wins["1"].expected == (0, 0, 1920, 1128) == api.visible(1)


def test_a_call_that_fails_refuses_at_once_with_its_reason():
    # A game not read as running above us whose move fails anyway (the
    # read said "ok", or could not be made): refused at once, with the
    # call's own reason, never "pending".
    core, api, clock, lines = rig()
    api.add(1, (300, 200, 800, 600))
    api.add(2, (500, 300, 800, 600))
    api.win[2]["refuse"] = True
    core.set_windows(["1", "2"])
    core.set_enabled(True)
    run(core, clock, 3)
    refused = [line for line in lines if "refused" in line]
    assert len(refused) == 1 and "toon 2" in refused[0] and "denied" in refused[0]
    assert not any("pending" in line for line in lines)


def test_switched_off_while_pending_then_on_after_the_call_returned():
    busy, core, api, clock, lines = busy_rig()
    core.set_enabled(True)
    run(core, clock, 3)
    core.set_enabled(False)
    busy.release()                               # returns while off: no verdict
    core.set_enabled(True)
    run(core, clock, 3)
    assert all(core.wins[w].pending is None and core.wins[w].expected is not None
               for w in ("1", "2"))
    assert not any("refused" in line for line in lines)
