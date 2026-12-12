"""A start with game windows already open: the window comes up behind them,
without the keyboard (utils/quiet_start.py). A start with no game open, and
every later show, is as before."""
from __future__ import annotations

import threading
import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from utils import quiet_start as Q

NO_ACTIVATE = Qt.WidgetAttribute.WA_ShowWithoutActivating


def _settle(ms: int = 50) -> None:
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.005)


# ── the probe ────────────────────────────────────────────────────────────────

def test_the_probe_reads_the_game_windows_on_a_thread_of_its_own():
    seen = []

    def find():
        seen.append(threading.current_thread().name)
        return ["101", 202], {"101": "ttr", "202": "cc"}

    assert Q.GameWindowProbe(find).result() == ["101", "202"]
    assert seen == ["ttmt-start-probe"]


def test_no_game_open_reads_as_an_empty_list():
    assert Q.GameWindowProbe(lambda: ([], {})).result() == []


def test_a_probe_that_fails_or_is_late_reads_as_unknown(capsys):
    def boom():
        raise OSError("no display")

    assert Q.GameWindowProbe(boom).result() is None
    assert "[Start] the game windows could not be read: OSError('no display')" in \
        capsys.readouterr().out
    gate = threading.Event()
    late = Q.GameWindowProbe(lambda: (gate.wait(5), ([], {}))[1])
    assert late.result(wait=0.05) is None
    gate.set()
    assert late.result() == []


def test_the_probe_runs_the_window_lists_own_scan(monkeypatch):
    """One scan for both: the probe and the poll thread's pass call
    find_game_window_candidates."""
    from services import window_manager as W
    calls = []

    def scan():
        calls.append(1)
        return ["7"], {"7": "ttr"}

    monkeypatch.setattr(W, "find_game_window_candidates", scan)
    assert Q.GameWindowProbe().result() == ["7"]
    wm = W.WindowManager.__new__(W.WindowManager)
    wm._detection_enabled = True
    monkeypatch.setattr(W.WindowManager, "_assign_cells_to_wids",
                        lambda self, wids: (list(wids), [0, 1, 2, 3]))
    W.QObject.__init__(wm)
    wm._lock = threading.Lock()
    wm.ttr_window_ids, wm._launch_order, wm._launch_mode = [], [], False
    wm.window_games, wm._window_owners, wm.slot_cells = {}, {}, [0, 1, 2, 3]
    monkeypatch.setattr(W.GameRegistry, "owner_for_window", staticmethod(lambda wid: None))
    wm.assign_windows()
    assert calls == [1, 1] and wm.get_window_ids() == ["7"]


# ── the show ─────────────────────────────────────────────────────────────────

@pytest.fixture
def window(qapp):
    w = QWidget()
    w.resize(200, 120)
    yield w
    w.hide()
    w.deleteLater()


def test_no_game_open_shows_the_window_as_before(window):
    shown, stacked = [], []
    stamp = Q.show_at_start(window, lambda: shown.append(window.testAttribute(NO_ACTIVATE)),
                            [], stack=lambda w, g: stacked.append(g) or "x")
    _settle()
    assert shown == [False] and stacked == []
    assert stamp == "[Start] no game window open: the window is shown in front"


def test_games_not_read_in_time_show_the_window_as_before(window):
    shown = []
    stamp = Q.show_at_start(window, lambda: shown.append(window.testAttribute(NO_ACTIVATE)),
                            None, stack=lambda w, g: pytest.fail("restacked"))
    _settle()
    assert shown == [False]
    assert stamp == ("[Start] the game windows could not be read in 1.0 s: "
                     "the window is shown in front")


def test_with_games_open_it_is_shown_without_the_keyboard_and_put_behind_them(
        window, monkeypatch):
    shown, stacked = [], []

    def show():
        shown.append(window.testAttribute(NO_ACTIVATE))
        window.show()

    monkeypatch.setattr(window, "isActiveWindow", lambda: False)
    stamp = Q.show_at_start(window, show, ["11", "22"],
                            stack=lambda w, g: stacked.append((w, list(g))) or "below 22")
    assert shown == [True]
    _settle(1000)
    # Every later show (a second copy, the tray's Open) activates as before.
    assert window.testAttribute(NO_ACTIVATE) is False
    assert stacked == [(window, ["11", "22"])] * len(Q.RESTACK_MS)
    assert stamp.startswith("[Start] 2 game window(s) open: the window is shown behind them, "
                            "without the keyboard (")


def test_a_window_the_player_brought_in_front_is_not_pushed_back(window, monkeypatch):
    stacked = []
    monkeypatch.setattr(window, "isActiveWindow", lambda: True)
    Q.show_at_start(window, window.show, ["11"], stack=lambda w, g: stacked.append(g) or "x")
    _settle(1000)
    assert stacked == []


def test_a_restack_that_fails_is_said_once(window, monkeypatch, capsys):
    monkeypatch.setattr(window, "isActiveWindow", lambda: False)
    Q.show_at_start(window, window.show, ["11"], stack=lambda w, g: "not restacked (error 5)")
    _settle(1000)
    out = capsys.readouterr().out
    assert out.count("[Start] the window could not be put behind the games: "
                     "not restacked (error 5)") == 1


# ── Windows: right below the lowest game ─────────────────────────────────────

def test_the_lowest_game_is_the_last_one_in_a_top_first_order():
    assert Q.lowest_of([5, 11, 7, 22, 9], ["11", "22"]) == 22
    assert Q.lowest_of([5, 9], ["11"]) is None


def test_on_windows_the_window_goes_right_below_the_lowest_game():
    asked = []
    said = Q._stack_win32(900, ["11", "22"], zorder=lambda: [900, 11, 5, 22, 6],
                          set_pos=lambda after: asked.append(after) or 0)
    assert said == "below 22" and asked == [22]


def test_on_windows_a_refused_restack_falls_back_to_the_bottom():
    asked = []
    said = Q._stack_win32(900, ["11"], zorder=lambda: [900, 11],
                          set_pos=lambda after: asked.append(after) or (5 if after == 11 else 0))
    assert asked == [11, Q.HWND_BOTTOM]
    assert said == "at the bottom (below 11 refused, error 5)"
    asked.clear()
    assert Q._stack_win32(900, ["11"], zorder=lambda: [900],
                          set_pos=lambda after: asked.append(after) or 0) == "at the bottom"
    assert asked == [Q.HWND_BOTTOM]


# ── main: the launchpad's first show ─────────────────────────────────────────

_ENV = {"platform": "linux", "session_type": "x11", "qpa_platform": "xcb",
        "wm_name": "KWin", "use_system_title_bar": False, "qt_version": "6.8.0"}


class _Settings:
    def get(self, key, default=None):
        return default


class _Probe:
    def __init__(self, games):
        self.games = games

    def result(self):
        return self.games


def test_main_shows_the_launchpad_behind_open_games(window, monkeypatch, capsys):
    from main import _show_or_float_at_startup
    window._maybe_enter_float_mode_at_startup = lambda: False
    monkeypatch.setattr(Q, "stack_below", lambda w, g: "below 1")
    seen = []
    _show_or_float_at_startup(
        window, settings=_Settings(), env=_ENV, probe=_Probe(["1"]),
        _show=lambda w, settings, env: seen.append(w.testAttribute(NO_ACTIVATE)))
    assert seen == [True]
    assert "[Start] 1 game window(s) open: the window is shown behind them" in \
        capsys.readouterr().out


def test_main_without_a_probe_shows_as_before(window, capsys):
    from main import _show_or_float_at_startup
    window._maybe_enter_float_mode_at_startup = lambda: False
    seen = []
    _show_or_float_at_startup(
        window, settings=_Settings(), env=_ENV,
        _show=lambda w, settings, env: seen.append(w.testAttribute(NO_ACTIVATE)))
    assert seen == [False] and "[Start]" not in capsys.readouterr().out
