"""Windows: a NULL foreground is reported only once it has lasted
NULL_FOREGROUND_GRACE_S; until then the last active window stays reported,
for every reader (the signal, get_active_window, should_capture_input).
The poll is driven one look at a time with a fake foreground and clock."""
from __future__ import annotations

from services import window_manager as W
from services.window_manager import WindowManager

A, B = "100", "200"


class _Poll:
    def __init__(self, hold_back=True):
        self.wm = WindowManager(settings_manager=None)
        self.wm._hold_back_null = hold_back
        self.wm.ttr_window_ids = [A, B]
        self.reports: list[str] = []
        self.wm.active_window_changed.connect(self.reports.append)
        self.t = 1000.0
        self.reads: list = []
        self.wm._read_active = lambda: (self.reads.pop(0), False)

    def look(self, read):
        """One poll reading ``read``; the clock moves on by what it asks."""
        self.reads.append(read)
        wait = self.wm._poll_active(self.t)
        self.t += wait
        return wait


def test_a_null_between_two_games_is_never_reported():
    p = _Poll()
    p.look(A)
    assert p.look(None) == W.NULL_FOREGROUND_POLL_S     # held back, looks again soon
    assert p.wm.get_active_window() == A and p.wm.should_capture_input()
    assert p.look(B) == WindowManager.POLL_INTERVAL
    assert p.reports == [A, B]                          # no "" ever


def test_a_null_past_the_grace_is_reported_once_then_the_next_window():
    p = _Poll()
    p.look(A)
    looks = 0
    while p.reports[-1] != "":
        p.look(None)
        looks += 1
        assert looks < 200
    assert p.t - 1000.0 >= W.NULL_FOREGROUND_GRACE_S
    assert p.wm.get_active_window() is None and not p.wm.should_capture_input()
    for _ in range(5):
        assert p.look(None) == WindowManager.POLL_INTERVAL
    p.look(B)
    assert p.reports == [A, "", B]


def test_the_same_window_back_after_a_null_reports_nothing():
    p = _Poll()
    p.look(A)
    p.look(None)
    p.look(None)
    p.look(A)
    assert p.reports == [A]


def test_a_new_null_gets_a_whole_grace_of_its_own():
    p = _Poll()
    p.look(A)
    for _ in range(30):                                 # 0.3 s of NULL
        p.look(None)
    p.look(B)
    for _ in range(30):                                 # another 0.3 s of NULL
        p.look(None)
    p.look(A)
    assert p.reports == [A, B, A]


def test_a_real_window_that_is_not_a_game_is_reported_at_once():
    p = _Poll()
    p.look(A)
    p.look("999")                                       # the desktop, the taskbar, an app
    assert p.reports == [A, "999"]
    assert not p.wm.should_capture_input()


def test_elsewhere_a_null_is_reported_at_once_as_before():
    p = _Poll(hold_back=False)
    p.look(A)
    assert p.look(None) == WindowManager.POLL_INTERVAL
    assert p.reports == [A, ""]
