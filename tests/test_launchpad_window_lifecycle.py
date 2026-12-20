"""The launchpad window's lifecycle and tray, wired: when the window hides,
shows, minimizes or quits on its own, and what the tray icon does. Fake
launcher states and live-toon counts drive it; the tray's reachability is
set per test (the offscreen platform has no tray).

Kept apart from test_launchpad_window.py so each file builds fewer windows:
a LaunchpadWindow leaves about 30 MB behind after it is disposed, which adds
up across one pytest process."""

import os

os.environ.setdefault("TTMT_NO_VENV_REEXEC", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from tests.test_launchpad_window import isolated, window  # noqa: F401 (fixtures)
from utils.widgets.launchpad.header import SHEET_KEYSETS, SHEET_SETTINGS


class _Launches:
    """Drives the window's launch tracker the way the launcher would: a list
    of accounts with LoginState values, plus the party-staged ids."""

    def __init__(self, window, monkeypatch, ids=("a", "b", "c")):
        from services.ttr_login_service import LoginState
        self.S = LoginState
        self.window = window
        self.states = {aid: LoginState.IDLE for aid in ids}
        self.staged = set()
        monkeypatch.setattr(window.launch_tab, "launch_overview", lambda: [
            {"account_id": aid, "game": "ttr", "label": aid, "state": st, "toon": ""}
            for aid, st in self.states.items()])
        monkeypatch.setattr(window.launch_tab, "staged_launches", lambda: set(self.staged))
        window._launch_states = window._read_launch_states()

    def set(self, **states):
        for aid, st in states.items():
            self.states[aid] = getattr(self.S, st.upper())
        self.window.launch_tab.launch_states_changed.emit()


def _toons(window, monkeypatch, n):
    monkeypatch.setattr(window.session, "toons", lambda: [object()] * n)
    window.session.toons_changed.emit()


@pytest.fixture
def lw(window, monkeypatch):
    """The window with a reachable tray, launch states under test control."""
    monkeypatch.setattr(window.tray, "reachable", lambda: True)
    window._sync_tray_reachability()
    return window, _Launches(window, monkeypatch)


def test_hides_on_the_last_landing_not_the_first(lw, monkeypatch, qapp, capsys):
    win, L = lw
    L.set(a="logging_in", b="logging_in")
    _toons(win, monkeypatch, 1)
    L.set(a="running")
    assert win.isVisible()
    _toons(win, monkeypatch, 2)
    L.set(b="running")
    assert not win.isVisible()
    assert "[NextUI] window hidden: all launches landed" in capsys.readouterr().out


def test_a_failed_launch_keeps_the_window_up(lw):
    win, L = lw
    L.set(a="logging_in", b="logging_in")
    L.set(a="failed")
    L.set(b="running")
    assert win.isVisible()


def test_a_cancelled_launch_counts_as_failed(lw):
    win, L = lw
    L.set(a="need_2fa")
    L.set(a="idle")                       # 2FA cancelled
    assert win.isVisible()


def test_party_staged_accounts_are_pending(lw):
    win, L = lw
    L.staged = {"b"}
    L.set(a="logging_in")                 # b waits its turn, still idle itself
    L.set(a="running")
    assert win.isVisible()
    L.staged = set()
    L.set(b="logging_in")
    L.set(b="running")
    assert not win.isVisible()


def test_the_setting_off_keeps_it_up_live(lw):
    from utils.settings_keys import HIDE_WINDOW_WHEN_TOONS_UP
    win, L = lw
    win.settings_manager.set(HIDE_WINDOW_WHEN_TOONS_UP, False)
    L.set(a="logging_in")
    L.set(a="running")
    assert win.isVisible()


def test_shown_again_when_the_last_game_window_closes(lw, monkeypatch, capsys):
    win, L = lw
    _toons(win, monkeypatch, 1)
    L.set(a="logging_in")
    L.set(a="running")
    assert not win.isVisible()
    _toons(win, monkeypatch, 0)
    assert win.isVisible() and win.open_sheet_name() is None
    assert "[NextUI] window shown: last game window closed" in capsys.readouterr().out


def test_a_user_minimize_is_seen(lw, monkeypatch, qapp):
    win, L = lw
    _toons(win, monkeypatch, 1)
    win.showMinimized()
    qapp.processEvents()
    _toons(win, monkeypatch, 0)
    assert win.isVisible() and not win.isMinimized()


def test_no_tray_minimizes_instead_of_hiding(window, monkeypatch, qapp):
    monkeypatch.setattr(window.tray, "reachable", lambda: False)
    L = _Launches(window, monkeypatch)
    L.set(a="logging_in")
    L.set(a="running")
    assert window.isMinimized()           # never hidden with no way back


def test_turning_the_tray_off_while_hidden_minimizes(lw, monkeypatch, qapp):
    from utils.settings_keys import TRAY_ICON
    win, L = lw
    _toons(win, monkeypatch, 1)
    win.close()                           # hides: a game window is up
    assert not win.isVisible()
    monkeypatch.setattr(win.tray, "reachable", lambda: False)
    win.settings_manager.set(TRAY_ICON, False)
    assert win.isMinimized()


def test_close_with_game_windows_hides_and_keeps_running(lw, monkeypatch, isolated):
    win, L = lw
    _toons(win, monkeypatch, 2)
    win.close()
    assert not win.isVisible()
    assert isolated == []                 # did not quit
    assert not win._shutdown_complete


def test_close_with_launches_pending_hides(lw, isolated):
    win, L = lw
    L.set(a="logging_in")
    win.close()
    assert not win.isVisible() and isolated == []


def test_close_with_no_tray_minimizes(window, monkeypatch, isolated):
    monkeypatch.setattr(window.tray, "reachable", lambda: False)
    _toons(window, monkeypatch, 1)
    window.close()
    assert window.isMinimized() and isolated == []


def _record_shutdown_order(window, monkeypatch):
    order = []
    for name, method in (("strips", "shutdown"), ("tray", "shutdown"),
                         ("session", "shutdown")):
        target = getattr(window, name)
        original = getattr(target, method)
        monkeypatch.setattr(target, method,
                            lambda o=original, n=name: (order.append(n), o())[1])
    return order


def test_close_with_nothing_up_quits_strips_first(window, monkeypatch, isolated):
    order = _record_shutdown_order(window, monkeypatch)
    window.close()
    assert isolated == [1]
    assert order[:2] == ["strips", "tray"] and "session" in order


@pytest.mark.parametrize("route", ["quit_app", "home_menu", "tray"])
def test_every_quit_route_quits_even_with_toons_up(window, monkeypatch, isolated, route):
    _toons(window, monkeypatch, 3)
    order = _record_shutdown_order(window, monkeypatch)
    if route == "quit_app":
        window.quit_app()
    elif route == "home_menu":
        window.strips.quit_requested.emit()
    else:
        window.tray.quit_requested.emit()
    assert isolated == [1]
    assert window._shutdown_complete
    assert order[0] == "strips"


def test_quit_from_a_hidden_window(lw, monkeypatch, isolated):
    win, L = lw
    _toons(win, monkeypatch, 1)
    win.close()
    assert not win.isVisible()
    win.tray.quit_requested.emit()
    assert isolated == [1] and win._shutdown_complete


@pytest.mark.parametrize("signal,sheet", [
    ("settings_requested", SHEET_SETTINGS),
    ("launch_accounts_requested", None),
])
def test_tray_rows_show_the_window_on_their_sheet(lw, monkeypatch, qapp, signal, sheet):
    win, L = lw
    _toons(win, monkeypatch, 1)
    win.open_sheet(SHEET_KEYSETS)
    win.close()
    getattr(win.tray, signal).emit()
    assert win.isVisible()
    assert win.open_sheet_name() == sheet


def test_tray_open_brings_it_back_as_it_was_left(lw, monkeypatch):
    win, L = lw
    _toons(win, monkeypatch, 1)
    win.open_sheet(SHEET_KEYSETS)
    win.close()
    win.tray.open_requested.emit()
    assert win.isVisible() and win.open_sheet_name() == SHEET_KEYSETS


def test_tray_stop_start_and_running_state(window, monkeypatch):
    calls = []
    monkeypatch.setattr(window.session, "stop", lambda: calls.append("stop"))
    monkeypatch.setattr(window.session, "start", lambda: calls.append("start"))
    window.session.running_changed.emit(True)
    assert window.tray.toggle_action.text() == "Stop all toons"
    window.tray.toggle_action.trigger()
    window.session.running_changed.emit(False)
    window.tray.toggle_action.trigger()
    assert calls == ["stop", "start"]


def test_tray_counts_running_accounts(window, monkeypatch):
    from utils.launcher_port import PortAccount
    accts = [PortAccount("a", "ttr", "A", "running", "Flossbud"),
             PortAccount("b", "ttr", "B", "launching", ""),
             PortAccount("c", "cc", "C", "running", "Hiro")]
    monkeypatch.setattr(window.launcher_port, "accounts", lambda: accts)
    window.launch_tab.launch_states_changed.emit()
    assert window.tray.launch_action.text().endswith("2 running ›")


def test_strip_requests_go_through_the_lifecycle(lw, monkeypatch):
    win, L = lw
    _toons(win, monkeypatch, 1)
    win.close()
    assert win.lifecycle.window == "hidden"
    win.strips.open_window_requested.emit("settings")
    assert win.isVisible() and win.lifecycle.window == "visible"
    assert win.open_sheet_name() == SHEET_SETTINGS


def test_the_tray_goes_in_shutdown(window):
    window.shutdown()
    assert not window.tray.is_shown()


@pytest.mark.parametrize("target,sheet", [
    ("settings", SHEET_SETTINGS), ("keysets", SHEET_KEYSETS), ("launcher", None),
])
def test_show_for_opens_the_window_on_its_target(lw, monkeypatch, target, sheet):
    win, L = lw
    _toons(win, monkeypatch, 1)
    win.close()
    win.show_for(target)
    assert win.isVisible() and win.lifecycle.window == "visible"
    assert win.open_sheet_name() == sheet


def test_show_for_an_account_opens_it_in_accounts(lw, monkeypatch):
    from utils.widgets.launchpad.header import SHEET_ACCOUNTS
    win, L = lw
    opened = []
    sheet = win._sheet_content(SHEET_ACCOUNTS)
    monkeypatch.setattr(sheet, "open_account", lambda aid, *a, **k: opened.append(aid) or True,
                        raising=False)
    win.close()
    win.show_for("account", "acct-7")
    assert win.isVisible() and win.open_sheet_name() == SHEET_ACCOUNTS
    assert opened == ["acct-7"]


def test_the_window_turns_off_quit_on_last_window(isolated, qapp):
    from PySide6.QtWidgets import QApplication
    from tests.test_launchpad_window import _dispose
    from utils.launchpad_window import LaunchpadWindow
    QApplication.setQuitOnLastWindowClosed(True)
    win = LaunchpadWindow()
    try:
        assert QApplication.quitOnLastWindowClosed() is False
    finally:
        _dispose(win, qapp)


_SURVIVAL_SCRIPT = r"""
import os, sys
from scripts.rig_keyring import install_null_keyring
install_null_keyring()
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QWidget
app = QApplication([])
import utils.update_checker as uc
uc.UpdateChecker.check_async = lambda self, *, manual: True
from utils.launchpad_window import LaunchpadWindow
win = LaunchpadWindow()
win.show(); app.processEvents()
win.hide()                                  # behind the strips
transient = QWidget(); transient.show()     # a dialog / popover, the only visible one
def survived():
    print("SURVIVED", flush=True)
    win.shutdown()
    app.exit(0)
QTimer.singleShot(200, transient.close)
QTimer.singleShot(1500, survived)
rc = app.exec()
win.shutdown()
print("EXEC RETURNED", rc, flush=True)
"""


def test_a_transient_window_closing_while_hidden_does_not_quit(tmp_path):
    """Qt's quit-on-last-window only acts inside a running app.exec(), which
    the test process never runs, so this runs a real event loop in a child:
    the window hidden, the only visible top-level (a dialog, a popover)
    closes, and the app must still be running a second later."""
    import subprocess
    import sys
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "TTMT_NO_VENV_REEXEC": "1",
           "TTMT_SELF_CHECK": "1", "TTMT_GRANDSTAND": "1",
           "TTMT_CONFIG_DIR": str(tmp_path / "cfg"), "HOME": str(tmp_path)}
    out = subprocess.run([sys.executable, "-c", _SURVIVAL_SCRIPT], cwd=repo, env=env,
                         capture_output=True, text=True, timeout=120)
    assert "SURVIVED" in out.stdout, out.stdout[-2000:] + out.stderr[-2000:]


def test_window_hotkeys_toggle_the_strips_and_never_grab_scaling(window, monkeypatch):
    from utils.hotkey_actions import effective_bindings
    from utils.settings_keys import HOTKEY_BINDINGS
    calls = []
    monkeypatch.setattr(window.strips, "toggle_user_hidden", lambda: calls.append(1),
                        raising=False)
    window._on_hotkey_action("overlay.toggle_cards")
    window._on_hotkey_action("overlay.scale_up")          # no target in this shell
    assert calls == [1]
    window.settings_manager.set(HOTKEY_BINDINGS, {"overlay.scale_up": "ctrl+alt+u",
                                                  "overlay.toggle_cards": "ctrl+alt+h"})
    if window.hotkeys is not None:
        eff = effective_bindings(window.hotkeys._settings)
        assert "overlay.scale_up" not in eff and eff["overlay.toggle_cards"] == "ctrl+alt+h"


# ── Launch dialogs over a hidden window (A) ────────────────────────────────

def _hide_behind_toons(win, monkeypatch):
    _toons(win, monkeypatch, 1)
    win.close()
    assert not win.isVisible()


@pytest.fixture
def raised(monkeypatch):
    import tabs.launch_tab as lt
    calls = []
    monkeypatch.setattr(lt, "_raise_active_modal", lambda: calls.append(1))
    return calls


def _capture_popup(monkeypatch, win, seen, name, answer):
    """The launch popups are cards inside the window (utils.widgets.launchpad
    .popups), so there is no dialog to keep on top: the window comes up."""
    from utils.widgets.launchpad import popups

    def fake(parent, *args, **kwargs):
        seen.append({"visible": win.isVisible(), "parent": parent, "args": args,
                     "host": popups.can_ask(parent)})
        return answer
    monkeypatch.setattr(popups, name, fake)


def _capture_login_failed(monkeypatch, win, seen):
    """The login-failed card goes through the window's batch of cards."""
    from utils.widgets.launchpad import popups

    def fake(cards, game, account_id, position, message):
        seen.append({"visible": win.isVisible(), "parent": cards._window,
                     "args": (game, position, message),
                     "host": popups.can_ask(cards._window)})
    monkeypatch.setattr(popups.LoginFailedCards, "add", fake)


def test_login_failed_box_brings_the_window_up(lw, monkeypatch, qapp, raised):
    win, L = lw
    _hide_behind_toons(win, monkeypatch)
    seen = []
    _capture_login_failed(monkeypatch, win, seen)
    win.launch_tab._show_failure_dialog("ttr", "a", "Wrong password")
    qapp.processEvents()
    assert seen and seen[0]["visible"] is True
    assert seen[0]["parent"] is win and seen[0]["host"] is True
    assert seen[0]["args"][0] == "ttr" and seen[0]["args"][2] == "Wrong password"
    assert win.lifecycle.window == "visible"
    assert raised == [1]


def test_cc_update_failed_box_brings_the_window_up(lw, monkeypatch, qapp, raised):
    from tabs.launch_tab import AccountSlot
    win, L = lw
    win.launch_tab._slots["cc"]["c1"] = AccountSlot(account_id="c1")
    _hide_behind_toons(win, monkeypatch)
    seen = []
    _capture_popup(monkeypatch, win, seen, "cc_update_failed", False)
    win.launch_tab._offer_cc_launcher_fallback("c1", "patch failed")
    qapp.processEvents()
    assert seen and seen[0]["visible"] is True and seen[0]["parent"] is win
    assert seen[0]["args"] == ("patch failed",)
    assert raised == [1]


def test_2fa_prompt_brings_the_window_up(lw, monkeypatch, qapp, raised):
    from unittest.mock import MagicMock
    import tabs.launch_tab as lt
    from tabs.launch_tab import AccountSlot
    win, L = lw
    worker = MagicMock(name="asker")
    win.launch_tab._slots["ttr"]["t1"] = AccountSlot(account_id="t1", worker=worker)
    _hide_behind_toons(win, monkeypatch)
    seen = []
    # The toon window asks on its popup card; the old dialog must not show.
    monkeypatch.setattr(lt.QInputDialog, "getText", staticmethod(
        lambda *a, **k: pytest.fail("the toon window asked through QInputDialog")))
    _capture_popup(monkeypatch, win, seen, "ask_toonguard", None)
    win.launch_tab._prompt_2fa("ttr", "t1", "Enter your code")
    qapp.processEvents()
    assert seen and seen[0]["visible"] is True
    assert seen[0]["parent"] is win and seen[0]["host"] is True
    assert seen[0]["args"][1] == "Enter your code"
    assert raised == [1]
    worker.cancel.assert_called_once_with()


def test_dialogs_go_through_the_lifecycle_and_keep_the_open_sheet(lw, monkeypatch, qapp, raised):
    win, L = lw
    win.open_sheet(SHEET_KEYSETS)
    _hide_behind_toons(win, monkeypatch)
    _capture_login_failed(monkeypatch, win, [])
    win.launch_tab._show_failure_dialog("ttr", "a", "x")
    assert win.lifecycle.window == "visible"
    assert win.open_sheet_name() == SHEET_KEYSETS


def test_raise_active_modal_raises_whatever_modal_is_up(monkeypatch):
    import tabs.launch_tab as lt
    from PySide6.QtWidgets import QApplication
    calls = []

    class _Modal:
        def raise_(self): calls.append("raise")
        def activateWindow(self): calls.append("activate")
    monkeypatch.setattr(QApplication, "activeModalWidget", staticmethod(lambda: _Modal()))
    lt._raise_active_modal()
    assert calls == ["raise", "activate"]
    monkeypatch.setattr(QApplication, "activeModalWidget", staticmethod(lambda: None))
    lt._raise_active_modal()                    # nothing up: no error


def test_account_target_opens_fix_login_for_a_failed_login(lw, monkeypatch):
    from types import SimpleNamespace
    win, L = lw
    calls = []
    monkeypatch.setattr(win.accounts_backend, "account",
                        lambda aid: SimpleNamespace(login="failed", running=False))
    monkeypatch.setattr(win.accounts_sheet, "open_fix_login", lambda aid: calls.append(("fix", aid)))
    monkeypatch.setattr(win.accounts_sheet, "open_account", lambda aid, *a, **k: calls.append(("acct", aid)))
    _hide_behind_toons(win, monkeypatch)
    win.show_for("account", "a1")
    assert win.isVisible()
    assert calls == [("fix", "a1")]
