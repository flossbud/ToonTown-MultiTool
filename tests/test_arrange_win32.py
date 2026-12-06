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


def backend(api, capability=None, **kw):
    clock = [0.0]

    def sleep(s):
        clock[0] += s

    return W.Win32Backend(environ={}, api=api, capability=capability or (lambda h: "ok"),
                          sleep=sleep, clock=lambda: clock[0], version=(10, 0, 26300), **kw)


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
    assert flags == W.SWP_NOZORDER | W.SWP_NOACTIVATE | W.SWP_NOOWNERZORDER | W.SWP_ASYNCWINDOWPOS
    assert b.outer_rect(1) == (0, 0, 960, 564)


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
    assert not elevated.place(1, (0, 0, 960, 564))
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


def rig(capability=lambda h: "ok"):
    api = FakeApi()
    clock = Clock()
    b = W.Win32Backend(environ={}, api=api, capability=capability, sleep=clock.sleep,
                       clock=clock, version=(10, 0, 26300))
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


def test_an_elevated_game_is_refused_once_per_pass_with_the_reason():
    core, api, clock, lines = rig(capability=lambda h: "blocked" if h == 2 else "ok")
    api.add(1, (300, 200, 800, 600))
    api.add(2, (500, 300, 800, 600))
    api.win[2]["refuse"] = True
    core.set_windows(["1", "2"])
    core.set_enabled(True)
    run(core, clock, 10)
    refused = [line for line in lines if "refused" in line]
    assert len(refused) == 1
    assert "toon 2" in refused[0] and "administrator" in refused[0]
    assert api.visible(1) == (0, 0, 960, 1128)
    swp = [c for c in api.calls if c[0] == "swp" and c[1] == 2]
    assert len(swp) == 2                         # the try and the one retry, then nothing
    core.arrange_now()
    run(core, clock, 3)
    assert len([line for line in lines if "refused" in line]) == 2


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
