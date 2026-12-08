"""The macOS arranging backend, against a fake of the system.

Proven live on 2026-12-08 on a throwaway window: three moves landed exactly
where asked, and one larger than the screen was cut to its visible frame.
"""
from __future__ import annotations

from utils.arrange import macos
from utils.arrange.controller import create_arranger


class FakeWindow:
    def __init__(self, frame, movable=True, resizable=True, fullscreen=False,
                 minimized=False):
        self.frame = tuple(frame)
        self.movable, self.resizable = movable, resizable
        self.flags = {"AXFullScreen": fullscreen, "AXMinimized": minimized}
        self.calls = []


class FakeNative:
    """One app (pid 7) per window id; AX answers only while trusted."""

    def __init__(self, windows=None, is_trusted=True):
        self.windows = dict(windows or {})
        self.is_trusted = is_trusted
        self.error = 0
        self.down = False
        self.screen_list = [("display-1-2-3", "Built-in Retina Display", True,
                             (0, 33, 1470, 923), True)]

    def trusted(self):
        return self.is_trusted

    def window_info(self, wid):
        win = self.windows.get(int(wid))
        if win is None:
            return None
        return (7, tuple(int(v) for v in win.frame), True)

    def screens(self):
        return list(self.screen_list)

    def pointer_down(self):
        return self.down

    def ax_window(self, pid, frame):
        assert self.is_trusted, "the Accessibility API was asked without permission"
        for win in self.windows.values():
            if macos.same_frame(win.frame, frame):
                return win
        return None

    def ax_frame(self, win):
        return win.frame

    def ax_flag(self, win, name):
        return win.flags[name]

    def ax_settable(self, win, name):
        return win.movable if name == "AXPosition" else win.resizable

    def ax_set_position(self, win, x, y):
        win.calls.append(("pos", x, y))
        if not self.error:
            win.frame = (x, y) + win.frame[2:]
        return self.error

    def ax_set_size(self, win, w, h):
        win.calls.append(("size", w, h))
        if not self.error:
            win.frame = win.frame[:2] + (w, h)
        return self.error


def _backend(**windows_and_more):
    native = FakeNative(**windows_and_more)
    return macos.MacOSBackend(native=native), native


def test_rectangles_are_measured_from_the_top_left_of_the_primary_screen():
    # AppKit: a 1470 x 923 visible frame sitting on the bottom of a 956 screen.
    assert macos.flip_rect((0, 0, 1470, 923), 956) == (0, 33, 1470, 923)
    # A second screen above the primary one has a negative top.
    assert macos.flip_rect((200, 956, 1920, 1080), 956) == (200, -1080, 1920, 1080)


def test_a_screen_is_named_by_its_monitor_and_keeps_its_id():
    assert macos.display_id(1552, 41058, 4251086178, 1) == "display-610-a062-fd626d62"
    assert macos.display_id(0, 0, 0, 5) == "display-5"
    assert macos.unique_ids(["a", "b", "a"]) == ["a#1", "b", "a#2"]
    labels = macos.screen_labels([("a", "DELL U2720Q", False), ("b", "DELL U2720Q", False),
                                  ("c", "", True), ("d", "", False)])
    assert labels == {"a": "DELL U2720Q (1)", "b": "DELL U2720Q (2)",
                      "c": "Built-in display", "d": "Display"}


def test_the_screens_are_the_visible_frames_with_their_labels():
    backend, _native = _backend()
    screens = backend.screens()
    assert [(s.id, s.area, s.primary) for s in screens] == [
        ("display-1-2-3", (0, 33, 1470, 923), True)]
    assert backend.screen_label("display-1-2-3") == "Built-in Retina Display"
    assert backend.screen_label("gone") == "gone"


def test_a_window_is_read_from_the_window_list_without_permission():
    backend, _native = _backend(windows={12110: FakeWindow((613, 144, 720, 478))},
                                is_trusted=False)
    assert backend.outer_rect(12110) == (613, 144, 720, 478)
    assert backend.outer_rect(999) is None
    assert backend.state(12110) == macos.WindowState()      # nothing asked, nothing known


def test_a_move_sets_position_size_and_position_again():
    win = FakeWindow((613, 144, 720, 478))
    backend, _native = _backend(windows={12110: win})
    assert backend.place("12110", (0, 33, 735, 923)) is True
    assert win.calls == [("pos", 0, 33), ("size", 735, 923), ("pos", 0, 33)]
    assert backend.outer_rect(12110) == (0, 33, 735, 923)
    assert backend.refusal(12110) is None


def test_without_permission_nothing_is_asked_and_the_reason_is_given():
    win = FakeWindow((613, 144, 720, 478))
    backend, _native = _backend(windows={12110: win}, is_trusted=False)
    assert backend.place(12110, (0, 33, 735, 923)) is False
    assert win.calls == []
    assert backend.refusal(12110) == macos.NEEDS_PERMISSION
    assert "no Accessibility permission" in backend.wm_name()


def test_a_window_that_cannot_be_resized_is_only_moved():
    win = FakeWindow((613, 144, 720, 478), resizable=False)
    backend, _native = _backend(windows={12110: win})
    assert backend.place(12110, (0, 33, 735, 923)) is True
    assert win.calls == [("pos", 0, 33)]
    assert backend.refusal(12110) == "the game window cannot be resized"


def test_a_window_that_cannot_be_moved_or_refuses_stays_and_says_why():
    fixed = FakeWindow((613, 144, 720, 478), movable=False)
    backend, native = _backend(windows={1: fixed, 2: FakeWindow((0, 33, 400, 300))})
    assert backend.place(1, (0, 33, 735, 923)) is False
    assert backend.refusal(1) == "the game window cannot be moved"
    native.error = -25204
    assert backend.place(2, (10, 40, 500, 400)) is False
    assert "-25204" in backend.refusal(2)
    assert backend.place(404, (0, 0, 10, 10)) is False
    assert backend.refusal(404) == "the window is gone"


def test_full_screen_and_minimized_are_reported_and_nothing_is_maximized():
    backend, _native = _backend(windows={
        1: FakeWindow((0, 0, 1470, 956), fullscreen=True),
        2: FakeWindow((100, 100, 720, 478), minimized=True)})
    assert backend.state(1) == macos.WindowState(fullscreen=True)
    assert backend.state(2) == macos.WindowState(hidden=True)


def test_a_held_mouse_button_is_passed_on():
    backend, native = _backend()
    assert backend.pointer_down() is False
    native.down = True
    assert backend.pointer_down() is True


def test_the_backend_exists_only_on_macos():
    assert macos.create_backend("linux") is None
    assert macos.create_backend("win32") is None


class _Settings:
    def get(self, key, default=None):
        return default

    def on_change(self, callback):
        pass


def test_the_arranger_takes_the_macos_backend_only_while_qt_draws_through_cocoa(monkeypatch):
    made = []
    monkeypatch.setattr(macos, "create_backend",
                        lambda platform=None, environ=None: made.append(platform) or "backend")
    on = create_arranger(_Settings(), platform="darwin", qt_platform="cocoa")
    assert made == ["darwin"] and on.available()
    off = create_arranger(_Settings(), platform="darwin", qt_platform="offscreen")
    assert made == ["darwin"] and not off.available()      # --self-check, tests: no window moved
