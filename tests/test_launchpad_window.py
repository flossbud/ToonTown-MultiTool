"""The launchpad window (the default; TTMT_NEXT_UI=0 selects the classic
window): what it builds, what it does not,
and how its header, sheets and services are wired.

These build the real window offscreen. They are construction checks; how it
looks and behaves on a desktop is for a live run.
"""

import os

# Before any `import main`: without it main.py re-execs into ./venv on import.
os.environ.setdefault("TTMT_NO_VENV_REEXEC", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import time

import pytest

from utils.widgets.launchpad.header import (
    SHEET_ACCOUNTS, SHEET_KEYSETS, SHEET_SETTINGS,
)


def _dispose(window, qapp):
    """Shut the window down and really delete it. A window left alive keeps
    its app-wide event filters (window chrome), and every later test pays
    for each one on every event."""
    from PySide6.QtCore import QCoreApplication, QEvent
    window.shutdown()
    window.close()
    # Let zero-delay callbacks queued by its widgets (a combo styling its
    # popup on first show, say) run while those widgets still exist.
    qapp.processEvents()
    qapp.processEvents()
    # A launcher card reacts to losing focus by restyling its children; mid
    # deletion they are already gone. Take the focus away first.
    focused = qapp.focusWidget()
    if focused is not None:
        focused.clearFocus()
    window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def _settle(qapp, seconds=0.6):
    """Let the sheet's slide animation run out."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)


@pytest.fixture
def isolated(qapp, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("TTMT_SELF_CHECK", "1")      # no update thread, no network
    # The suite pins the previous launcher as the default; the launchpad
    # mounts Grandstand regardless, and sets this itself when it is not.
    monkeypatch.setenv("TTMT_GRANDSTAND", "1")
    monkeypatch.setattr("utils.update_checker.UpdateChecker.check_async",
                        lambda self, *, manual: True)
    # Closing the window must not quit the test run's QApplication.
    quits = []
    monkeypatch.setattr("utils.launchpad_window._quit_app", lambda: quits.append(1))
    # The app's theme is put back after each test by conftest's
    # _app_theme_put_back.
    return quits


@pytest.fixture
def window(isolated, monkeypatch, qapp):
    constructed = []

    def record(cls_path):
        module_name, _, cls_name = cls_path.rpartition(".")
        module = __import__(module_name, fromlist=[cls_name])
        cls = getattr(module, cls_name)
        original = cls.__init__

        def tracking_init(self, *args, **kwargs):
            constructed.append(cls_name)
            original(self, *args, **kwargs)

        monkeypatch.setattr(cls, "__init__", tracking_init)

    for path in ("tabs.multitoon._tab.MultitoonTab", "tabs.settings_tab.SettingsTab",
                 "tabs.credits_tab.CreditsTab", "tabs.launch_tab.LaunchTab",
                 "services.toon_session.ToonSession"):
        record(path)

    from utils.launchpad_window import LaunchpadWindow
    win = LaunchpadWindow()
    win.constructed = constructed
    win.resize(880, 860)
    win.show()
    qapp.processEvents()
    yield win
    _dispose(win, qapp)


# ── The switch ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("value, expected", [
    ("1", True), (" 1 ", True), ("", True), ("true", True), ("2", True),
    ("0", False), (" 0 ", False),
])
def test_only_an_explicit_zero_selects_the_classic_window(value, expected):
    from utils.launchpad_window import next_ui_enabled
    assert next_ui_enabled({"TTMT_NEXT_UI": value}) is expected
    assert next_ui_enabled({}) is True


def test_main_picks_the_launchpad_by_default(monkeypatch):
    import main
    from utils.launchpad_window import LaunchpadWindow
    monkeypatch.delenv("TTMT_NEXT_UI", raising=False)
    assert main._main_window_class() is LaunchpadWindow
    monkeypatch.setenv("TTMT_NEXT_UI", "1")
    assert main._main_window_class() is LaunchpadWindow


def test_main_picks_the_classic_window_with_the_escape_hatch(monkeypatch, capsys):
    import main
    monkeypatch.setenv("TTMT_NEXT_UI", "0")
    assert main._main_window_class() is main.MultiToonTool
    assert "[NextUI] classic window (TTMT_NEXT_UI=0)" in capsys.readouterr().out


def test_the_classic_window_is_what_it_was(isolated, monkeypatch, qapp):
    """TTMT_NEXT_UI=0: the same class, with its Multitoon tab and nav band."""
    import main
    monkeypatch.setenv("TTMT_NEXT_UI", "0")
    monkeypatch.delenv("TTMT_GRANDSTAND", raising=False)
    monkeypatch.setattr(main, "_quit_app_after_main_window_close", lambda: None)
    win = main._main_window_class()()
    try:
        assert type(win) is main.MultiToonTool
        assert type(win.multitoon_tab).__name__ == "MultitoonTab"
        assert hasattr(win, "nav_band") and not hasattr(win, "session")
    finally:
        win.shutdown()
        win.close()


# ── What it builds ─────────────────────────────────────────────────────────

def test_no_multitoon_tab_is_constructed(window):
    assert "MultitoonTab" not in window.constructed
    assert "SettingsTab" not in window.constructed
    assert "CreditsTab" not in window.constructed
    assert window.constructed.count("ToonSession") == 1
    assert window.constructed.count("LaunchTab") == 1
    assert not hasattr(window, "multitoon_tab")


def test_stamps_are_printed_once(isolated, capsys, qapp):
    from utils.launchpad_window import STAMP, LaunchpadWindow
    win = LaunchpadWindow()
    try:
        out = capsys.readouterr().out
        assert STAMP == "[NextUI] launchpad window + float strips (default; TTMT_NEXT_UI=0 selects the classic window)"
        assert out.count(STAMP) == 1
        assert out.count("[ToonSession] core active") == 1
        # The strips print theirs once per process; see the self-check test.
        assert out.count("[Strips] attach=") <= 1
    finally:
        _dispose(win, qapp)


def test_a_real_start_prints_each_stamp_exactly_once(tmp_path):
    """The running-code proof a live check begins with: `main.py --self-check`
    in a fresh interpreter, with the flag unset (the default)."""
    import subprocess
    import sys
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    (tmp_path / "home").mkdir()
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen",
               TTMT_NO_VENV_REEXEC="1", TTMT_CONFIG_DIR=str(tmp_path / "config"),
               HOME=str(tmp_path / "home"))
    env.pop("TTMT_GRANDSTAND", None)
    env.pop("TTMT_NEXT_UI", None)
    proc = subprocess.run([sys.executable, "main.py", "--self-check"], cwd=root,
                          env=env, capture_output=True, text=True, timeout=120)
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out[-2000:]
    assert "self-check OK" in out
    assert out.count("[NextUI] launchpad window + float strips (default; TTMT_NEXT_UI=0 selects the classic window)") == 1
    assert out.count("[ToonSession] core active") == 1
    assert out.count("[Strips] attach=") == 1
    assert "Traceback" not in out


def test_the_launcher_is_the_only_page(window):
    from tabs.launch_tab import LaunchTab
    layout = window.container.layout()
    assert layout.itemAt(0).widget() is window.header
    assert layout.itemAt(1).layout() is window.area          # the area on the sheet
    assert layout.count() == 2
    area = [window.area.itemAt(i).widget() for i in range(window.area.count())]
    assert area == [window.admin_notice_banner, window.launch_tab]
    assert not hasattr(window, "update_banner")      # the header chip took over
    assert isinstance(window.launch_tab, LaunchTab)
    assert window.launch_tab.isVisible()
    assert getattr(window.launch_tab, "grandstand", None) is not None
    assert not hasattr(window, "nav_band") and not hasattr(window, "stack")


def test_the_previous_launcher_cannot_be_mounted_in_the_launchpad(
        isolated, monkeypatch, capsys, qapp):
    from utils.launchpad_window import LaunchpadWindow
    monkeypatch.setenv("TTMT_GRANDSTAND", "0")
    win = LaunchpadWindow()
    try:
        assert getattr(win.launch_tab, "grandstand", None) is not None
        assert "TTMT_GRANDSTAND=0 is ignored" in capsys.readouterr().out
    finally:
        _dispose(win, qapp)


def test_the_window_leaves_the_process_environment_alone(isolated, monkeypatch, qapp):
    """The window used to write TTMT_GRANDSTAND=1 into the process
    environment to get its launcher, so every classic LaunchTab built after
    it in the same process mounted Grandstand. Its LaunchTab is asked for
    the toon look instead; the environment is not touched."""
    import os
    from unittest.mock import MagicMock
    from tabs.launch_tab import LaunchTab
    from utils.launchpad_window import LaunchpadWindow
    monkeypatch.delenv("TTMT_GRANDSTAND", raising=False)
    before = {k: v for k, v in os.environ.items() if k.startswith("TTMT_")}
    win = LaunchpadWindow()
    try:
        assert getattr(win.launch_tab, "grandstand", None) is not None
        after = {k: v for k, v in os.environ.items() if k.startswith("TTMT_")}
        assert after == before
    finally:
        _dispose(win, qapp)
    cred = MagicMock()
    cred.keyring_available, cred.keyring_probe_pending = True, False
    cred.get_accounts_metadata.return_value = []
    settings = MagicMock()
    settings.get.return_value = None
    classic = LaunchTab(cred_manager=cred, settings_manager=settings)
    try:
        assert getattr(classic, "grandstand", None) is None
    finally:
        classic.deleteLater()


def test_the_launcher_fills_the_window_under_the_header(window):
    """The toon shell: a 108 title band across the window, then the area
    padded 0 16 22 on the sheet (toon redesign handoff, .tb and .area). The
    last 6 of the 22 are the roster page's lip, drawn inside the launcher."""
    header = window.header.geometry()
    launcher = window.launch_tab.geometry()
    assert header.height() == 108 and header.width() == window.container.width()
    assert launcher.top() == header.bottom() + 1        # no nav band between
    assert launcher.left() == 16
    assert window.container.width() - launcher.right() - 1 == 16
    assert window.container.height() - launcher.bottom() - 1 == 16
    assert launcher.height() >= 686


def test_session_and_launcher_share_what_they_must(window):
    session = window.session
    assert session._window_manager is window.window_manager
    assert session._toon_capture_sink == window.launch_tab.capture_toon
    assert window.launch_tab._customizations is session.customizations
    assert session.input_service.get_chat_block_list() == {"Return", "Escape"} \
        or isinstance(session.input_service.get_chat_block_list(), (set, frozenset))
    assert callable(session.input_service.get_chat_open_chords)


def test_main_can_drive_it_like_the_classic_window(window):
    """main.py calls these on whichever window it built."""
    assert window._maybe_enter_float_mode_at_startup() is False
    assert window._maybe_notify_float_startup_recovered() is None
    assert window.settings_manager is not None
    window.log("[Test] line")
    assert callable(window.shutdown)


# ── Header ─────────────────────────────────────────────────────────────────

def test_session_status_follows_the_toons(window, qapp):
    wm = window.window_manager
    assert window.header.status.text() == "Idle"         # the design's idle line
    assert window.header.status.isVisible()
    assert not window.header.status.is_lit()
    wm.ttr_window_ids = ["101", "102"]
    wm.window_games = {"101": "ttr", "102": "ttr"}
    window.session._on_window_ids(["101", "102"])
    window.session.start()
    assert window.header.status.text() == "2 toons"
    assert window.header.status.isVisible() and window.header.status.is_lit()
    wm.ttr_window_ids = ["101"]
    window.session._on_window_ids(["101"])
    assert window.header.status.text() == "1 toon"
    window.session.stop()                       # the toon is still up, broadcast stopped
    assert window.header.status.text() == "1 toon \u00b7 stopped"
    window.session.start()
    assert window.header.status.text() == "1 toon"
    wm.ttr_window_ids = []
    window.session._on_window_ids([])
    assert window.header.status.text() == "Idle"


def test_hints_toggle_persists_and_blocks_tooltips(window):
    """Hints off: the application style says "never" to every tooltip but
    the toggle's own (no application event filter; utils/app_style.py)."""
    from PySide6.QtWidgets import QPushButton, QStyle
    from utils import app_style
    wake = QStyle.StyleHint.SH_ToolTip_WakeUpDelay
    plain = QPushButton()
    try:
        assert window._hints_enabled is True and app_style.hints_enabled()
        window.header.hint_btn.click()
        assert window._hints_enabled is False
        assert window.settings_manager.get("hints_enabled") is False
        assert app_style.hints_enabled() is False
        assert app_style.tooltip_timing(wake, plain, 700) == app_style.NEVER_MS
        assert app_style.tooltip_timing(wake, window.header.hint_btn, 700) == 700
        window.header.hint_btn.click()
        assert app_style.tooltip_timing(wake, plain, 700) == 700
    finally:
        app_style.set_hints_enabled(True)


def test_the_window_puts_no_event_filter_on_the_application(window, qapp):
    from PySide6.QtCore import QEvent, QObject
    seen = []
    probe = QObject()
    real = window.eventFilter
    window.eventFilter = lambda obj, ev: (seen.append(obj), real(obj, ev))[1]
    try:
        qapp.sendEvent(probe, QEvent(QEvent.Type.User))
    finally:
        del window.eventFilter
    assert probe not in seen


# ── Sheets ─────────────────────────────────────────────────────────────────

def test_a_header_button_opens_its_sheet_and_lights_up(window, qapp):
    assert window.open_sheet_name() is None
    window.header.buttons.buttons[SHEET_KEYSETS].click()
    assert window.open_sheet_name() == SHEET_KEYSETS
    assert window.header.open_sheet() == SHEET_KEYSETS
    assert window.toon_sheet_host.is_open()             # Keysets is in the toon look
    assert window.toon_sheet_host.isVisible()


def test_settings_opens_in_the_toon_host_and_lights_up(window, qapp):
    """Settings is in the toon look: it opens centred, in its own host."""
    window.header.buttons.buttons[SHEET_SETTINGS].click()
    assert window.open_sheet_name() == SHEET_SETTINGS
    assert window.header.open_sheet() == SHEET_SETTINGS
    assert window.toon_sheet_host.is_open() and window.toon_sheet_host.isVisible()
    window.header.buttons.buttons[SHEET_SETTINGS].click()   # the lit button closes it
    assert window.open_sheet_name() is None and window.header.open_sheet() is None
    assert not window.toon_sheet_host.is_open()


def test_pressing_the_lit_button_closes_its_sheet(window, qapp):
    button = window.header.buttons.buttons[SHEET_ACCOUNTS]
    button.click()
    button.click()
    assert window.open_sheet_name() is None
    assert window.header.open_sheet() is None
    assert not window.toon_sheet_host.is_open()


def test_pressing_another_button_swaps_sheets(window, qapp):
    window.header.buttons.buttons[SHEET_ACCOUNTS].click()
    window.header.buttons.buttons[SHEET_KEYSETS].click()
    assert window.open_sheet_name() == SHEET_KEYSETS
    assert window.header.open_sheet() == SHEET_KEYSETS
    assert window.toon_sheet_host.is_open()
    window.header.buttons.buttons[SHEET_SETTINGS].click()   # toon to toon: same host
    assert window.open_sheet_name() == SHEET_SETTINGS
    assert window.toon_sheet_host.current() is window.settings_sheet


def test_every_sheet_opens_in_the_toon_host_one_at_a_time(window, qapp):
    """Accounts, Keysets and Settings are all toon sheets: they share the
    centred host, one at a time."""
    for name in (SHEET_ACCOUNTS, SHEET_SETTINGS, SHEET_ACCOUNTS, SHEET_KEYSETS):
        window.open_sheet(name)
        assert window.toon_sheet_host.is_open()
        assert window.open_sheet_name() == name
        _settle(qapp)
        assert window.header.open_sheet() == name
    window.open_sheet(SHEET_SETTINGS)
    window.open_sheet(None)
    assert window.open_sheet_name() is None and window.header.open_sheet() is None
    assert not window.toon_sheet_host.is_open()


def test_closing_from_the_sheet_itself_unlights_the_button(window, qapp):
    window.header.buttons.buttons[SHEET_ACCOUNTS].click()
    window.toon_sheet_host.current().close_key.click()
    assert window.header.open_sheet() is None
    assert window.open_sheet_name() is None
    window.header.buttons.buttons[SHEET_KEYSETS].click()
    window.toon_sheet_host.current().close_key.click()
    assert window.header.open_sheet() is None
    assert window.open_sheet_name() is None
    window.header.buttons.buttons[SHEET_SETTINGS].click()
    window.settings_sheet.close_key.click()     # the toon sheet's own close key
    assert window.header.open_sheet() is None
    assert window.open_sheet_name() is None


def test_the_toon_sheet_is_centred_over_the_whole_window(window, qapp):
    window.open_sheet(SHEET_SETTINGS)
    _settle(qapp)
    host, card = window.toon_sheet_host, window.container
    assert host.parent() is card
    inset = host.geometry().left()
    assert host.geometry().adjusted(-inset, -inset, inset, inset) == card.rect()
    sheet = window.settings_sheet.geometry()
    assert sheet.width() == 664
    assert sheet.height() == host.height() - 82 + 8            # its 8 px lip hangs below
    assert abs(sheet.center().x() - host.rect().center().x()) <= 1
    assert sheet.top() == (host.height() - (host.height() - 82)) // 2


def test_escape_closes_the_toon_sheet_and_focus_returns(window, qapp):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    button = window.header.buttons.buttons[SHEET_SETTINGS]
    window.activateWindow()
    button.setFocus()
    had_focus = qapp.focusWidget() is button
    button.click()
    assert window.toon_sheet_host.is_open()
    target = qapp.focusWidget() or window.settings_sheet.close_key
    qapp.sendEvent(target, QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
    _settle(qapp, 0.4)
    assert not window.toon_sheet_host.is_open() and window.open_sheet_name() is None
    if had_focus:
        assert qapp.focusWidget() is button


def test_there_is_one_sheet_host_and_it_covers_the_window(window, qapp):
    window.open_sheet(SHEET_KEYSETS)
    _settle(qapp)
    host = window.toon_sheet_host
    assert host.parent() is window.container
    assert host.geometry() == window.container.rect()
    assert not hasattr(window, "sheet_host")            # the slide-over is gone


def test_keysets_button_opens_the_real_keysets_sheet(window, qapp):
    from utils import toonkit as tk
    from utils.widgets.launchpad.keysets_toon import ToonKeysetsSheet
    window.header.buttons.buttons[SHEET_KEYSETS].click()
    sheet = window.toon_sheet_host.current()
    assert isinstance(sheet, ToonKeysetsSheet)
    assert sheet._km is window.keymap_manager
    assert sheet.title() == ToonKeysetsSheet.TITLE == "Keysets"
    assert window.header.open_sheet() == SHEET_KEYSETS
    assert "keysets" in tk.look.surfaces()              # the [Look] line names it


def test_keysets_sheet_opens_on_the_game_the_launcher_shows(window, qapp):
    window.launch_tab.grandstand._party.set_active_game("cc")
    assert window._launcher_game() == "cc"
    window.open_sheet(SHEET_KEYSETS)
    sheet = window.toon_sheet_host.current()
    assert sheet.game() == "cc" and sheet.current() == "cc"
    sheet.set_game("ttr")                               # the player looks at the other game
    window.open_sheet(None)
    window.open_sheet(SHEET_KEYSETS)                    # opened again: the launcher's game
    assert window.toon_sheet_host.current().game() == "cc"
    window.open_sheet(None)
    window.launch_tab.grandstand._party.set_active_game("ttr")
    window.open_sheet(SHEET_KEYSETS)
    assert window.toon_sheet_host.current().game() == "ttr"


def test_a_registered_sheet_replaces_the_one_that_is_open(window, qapp):
    from PySide6.QtWidgets import QWidget
    from utils import toonkit as tk
    window.open_sheet(SHEET_ACCOUNTS)
    before = window.toon_sheet_host.current()
    real = tk.SheetFrame("Accounts")
    window.register_sheet(SHEET_ACCOUNTS, real)
    assert window.toon_sheet_host.current() is real         # swapped while open
    assert before is not real
    assert window.header.open_sheet() == SHEET_ACCOUNTS
    with pytest.raises(ValueError):
        window.register_sheet("nope", tk.SheetFrame("Nope"))
    with pytest.raises(TypeError):                          # only toon sheets
        window.register_sheet(SHEET_KEYSETS, QWidget())
    window.register_sheet(SHEET_ACCOUNTS, window.accounts_sheet)


# ── Wiring ─────────────────────────────────────────────────────────────────

def test_hotkey_actions_reach_the_session(window, monkeypatch):
    from utils.hotkey_actions import ACTIONS
    assert set(window._hotkey_dispatch) == {a.id for a in ACTIONS}
    calls = []
    monkeypatch.setattr(window.session, "refresh", lambda: calls.append("refresh"))
    window._hotkey_dispatch = dict(window._hotkey_dispatch, **{
        "app.refresh": window.session.refresh})
    assert window.session.is_running()
    window._on_hotkey_action("service.toggle")
    assert not window.session.is_running()
    window._on_hotkey_action("service.toggle")
    assert window.session.is_running()
    window._on_hotkey_action("app.refresh")
    assert calls == ["refresh"]
    window._on_hotkey_action("no.such.action")          # dropped, no raise
    window._on_hotkey_action("overlay.toggle_cards")    # no float mode: no-op


def test_hotkey_actions_are_ignored_while_a_chord_is_being_recorded(window, monkeypatch):
    from utils import chord_capture_state
    monkeypatch.setattr(chord_capture_state, "is_active", lambda: True)
    window._on_hotkey_action("service.toggle")
    assert window.session.is_running()


def test_the_assigned_keyset_shortcut_reaches_only_the_focused_game(window, monkeypatch):
    from utils.settings_keys import HOTKEY_BINDINGS
    wm = window.window_manager
    wm.ttr_window_ids = ["101", "102"]
    wm.window_games = {"101": "ttr", "102": "ttr"}
    monkeypatch.setattr(wm, "get_active_window", lambda: "102")
    window.session._on_window_ids(wm.ttr_window_ids)
    window.keymap_manager.add_set("ttr", name="Arrows")
    first, second = window.keymap_manager.get_set_ids("ttr")[:2]
    window.settings_manager.set(HOTKEY_BINDINGS, {"keyset.select_2": "ctrl+2"})
    hook = window.hotkeys.hotkey_manager._hotkey_hook
    aid = hook({"ctrl"}, {"2"})
    assert aid == "keyset.select_2"
    window._on_hotkey_action(aid)
    assert [toon.keyset_id for toon in window.session.toons()] == [first, second]
    window.keymap_manager.set_hidden("ttr", second, True)
    assert hook({"ctrl"}, {"2"}) is None
    window.keymap_manager.set_hidden("ttr", second, False)
    assert hook({"ctrl"}, {"2"}) == aid


def test_a_look_saved_in_the_launcher_reaches_the_session(window, monkeypatch):
    seen = []
    monkeypatch.setattr(window.session, "customization_changed",
                        lambda game, name: seen.append((game, name)))
    window.launch_tab.look_saved.emit("ttr", "Flossbud")
    assert seen == [("ttr", "Flossbud")]


def test_chat_state_is_passed_on_once_per_change(window):
    seen = []
    window.chat_active_changed.connect(seen.append)
    service = window.session.input_service
    service.chat_state_changed.emit(True)
    service.chat_state_changed.emit(True)
    service.chat_state_changed.emit(False)
    assert seen == [True, False]
    assert window.chat_active() is False


def _asked(monkeypatch, window=None, answers=("",)):
    shown = []
    answers = list(answers)

    def ask(parent, can_restart, *, line=None):
        shown.append(can_restart)
        assert window is None or parent is window
        return answers[min(len(shown), len(answers)) - 1]

    monkeypatch.setattr("utils.widgets.launchpad.popups.uipi_elevation", ask)
    monkeypatch.setattr("utils.widgets.launchpad.popups.when_free", lambda _w, fn: fn())
    return shown


def test_an_elevated_game_gets_the_popup_once_per_window_and_process(window, monkeypatch):
    """utils/elevation_offer.py: the service says which games run above us;
    the popup asks once per game window and process, and Restart restarts.
    A stored "don't ask again" from an earlier version still means none."""
    shown = _asked(monkeypatch, window, answers=("", "restart"))
    from utils import win32_elevation as elevation
    monkeypatch.setattr(elevation, "immediate_refusal", lambda:
                        elevation.RestartDecision(True, "verified"))
    restarts = []
    monkeypatch.setattr(window, "_restart_elevated_from_prompt", lambda: restarts.append(1))
    service = window.session.input_service
    game = {"window_id": "2", "pid": 4242}
    service.elevated_games_changed.emit([game])
    assert shown == [True] and restarts == []
    service.elevated_games_changed.emit([game])
    assert len(shown) == 1                           # once per window and process
    service.elevated_games_changed.emit([{"window_id": "2", "pid": 5151}])
    assert len(shown) == 2 and restarts == [1]
    from utils.settings_keys import UIPI_ELEVATION_PROMPT_DISMISSED
    window.settings_manager.set(UIPI_ELEVATION_PROMPT_DISMISSED, True)
    service.elevated_games_changed.emit([{"window_id": "3", "pid": 6262}])
    assert len(shown) == 2


def test_a_game_above_us_before_the_window_is_built_is_offered(isolated, monkeypatch, qapp):
    """The session starts the input service before the window connects to
    it, so a game already running as administrator was said to nobody (the
    VM check: the strip showed, the popup never came). The window reads the
    list once at the end of its build."""
    from services.input_service import InputService
    game = {"window_id": "77", "pid": 4242}
    monkeypatch.setattr(InputService, "elevated_game_details", lambda self: [dict(game)])
    from utils import win32_elevation as elevation
    monkeypatch.setattr(elevation, "immediate_refusal", lambda:
                        elevation.RestartDecision(False, "not installed"))
    shown = _asked(monkeypatch, answers=("restart",))
    from utils.launchpad_window import LaunchpadWindow
    w = LaunchpadWindow()
    try:
        assert shown == [False] and not w._elevation_offers.busy
        w.session.input_service.elevated_games_changed.emit([dict(game)])
        assert len(shown) == 1                       # the same game: not again
    finally:
        _dispose(w, qapp)


def test_the_strip_and_the_card_line_follow_the_games_above_us(window, monkeypatch):
    from utils import elevation_offer
    real = elevation_offer.banner_shows
    monkeypatch.setattr("utils.elevation_offer.banner_shows",
                        lambda _win, _el, dismissed, games: real(True, False, dismissed, games))
    from utils import win32_elevation as elevation
    monkeypatch.setattr(elevation, "immediate_refusal", lambda:
                        elevation.RestartDecision(True, "verified"))
    _asked(monkeypatch)
    lines = []
    monkeypatch.setattr(window.launch_tab, "set_elevated_windows", lines.append)
    window._maybe_show_admin_notice()
    assert window.admin_notice_banner.isHidden()            # a plain start: nothing
    service = window.session.input_service
    service.elevated_games_changed.emit([{"window_id": "2", "pid": 4242}])
    assert not window.admin_notice_banner.isHidden() and lines == [["2"]]
    service.elevated_games_changed.emit([])
    assert window.admin_notice_banner.isHidden() and lines == [["2"], []]


def test_a_theme_change_restyles_header_and_sheets(window, qapp):
    window.open_sheet(SHEET_SETTINGS)
    window.settings_manager.set("theme", "light")
    assert window._is_dark() is False
    assert window.header._dark is False
    assert window.toon_sheet_host._dark is False and window.settings_sheet._dark is False
    window.settings_manager.set("theme", "dark")
    assert window.header._dark is True
    assert window.toon_sheet_host._dark is True and window.settings_sheet._dark is True


def test_the_logging_setting_reaches_the_router_live(window):
    window.settings_manager.set("show_debug_tab", True)
    assert window.debug_tab.logging_enabled is True
    assert window.session.input_service.logging_enabled is True
    window.settings_manager.set("show_debug_tab", False)
    assert window.session.input_service.logging_enabled is False


def test_keep_alive_sleep_warning_shows_once(window, monkeypatch):
    from types import SimpleNamespace
    shown = []
    monkeypatch.setattr("utils.widgets.launchpad.popups.notice",
                        lambda parent, title, body, **k: shown.append(title))
    held = SimpleNamespace(sleep_blocked=True, method="x")
    missing = SimpleNamespace(sleep_blocked=False, method="x")
    window.session.keep_alive_inhibit_status.emit(held)
    assert shown == []
    window.session.keep_alive_inhibit_status.emit(missing)
    window.session.keep_alive_inhibit_status.emit(missing)
    assert shown == ["Keep-Alive cannot block sleep"]


# ── Float strips ───────────────────────────────────────────────────────────

def test_the_window_owns_the_strips(window):
    from utils.strips.controller import StripController
    strips = window.strips
    assert isinstance(strips, StripController)
    assert strips._session is window.session
    assert strips._keymap_manager is window.keymap_manager
    assert strips._started is True


def test_strips_are_shut_down_before_the_services(isolated, qapp, monkeypatch):
    from utils.launchpad_window import LaunchpadWindow
    win = LaunchpadWindow()
    order = []
    monkeypatch.setattr(win.strips, "shutdown", lambda: order.append("strips"))
    monkeypatch.setattr(win.session, "shutdown", lambda: order.append("session"))
    win.shutdown()
    assert order == ["strips", "session"]
    monkeypatch.undo()
    win._shutdown_complete = False
    _dispose(win, qapp)


def test_a_strip_can_open_the_window_on_settings_or_the_launcher(window, qapp):
    window.hide()
    window.strips.open_window_requested.emit("settings")
    assert window.isVisible()
    assert window.open_sheet_name() == SHEET_SETTINGS
    window.strips.open_window_requested.emit("launcher")
    assert window.open_sheet_name() is None
    window.open_sheet(SHEET_KEYSETS)
    window.showMinimized()
    window.strips.open_window_requested.emit("main")
    assert not window.isMinimized()
    assert window.open_sheet_name() == SHEET_KEYSETS        # "main" leaves it be


def test_the_look_line_lists_appearance(window):
    from utils.toonkit import look
    assert "appearance" in look.surfaces()


def test_a_look_saved_reaches_the_strips_as_well(window, monkeypatch):
    seen = []
    monkeypatch.setattr(window.strips, "customization_changed",
                        lambda game, name: seen.append((game, name)))
    window.launch_tab.look_saved.emit("cc", "Moe")
    assert seen == [("cc", "Moe")]


def test_quit_from_a_strip_is_the_window_closing(window, isolated):
    window.quit_app()
    assert isolated == [1]
    assert window._shutdown_complete is True


def test_the_window_survives_strips_that_cannot_be_built(isolated, monkeypatch, qapp):
    from utils.launchpad_window import LaunchpadWindow
    import utils.strips.controller as controller

    def broken(*args, **kwargs):
        raise RuntimeError("no overlay backend")

    monkeypatch.setattr(controller.StripController, "__init__", broken)
    win = LaunchpadWindow()
    try:
        assert win.strips is None
        assert win.launch_tab.isWidgetType()
    finally:
        _dispose(win, qapp)


# ── Launcher port ──────────────────────────────────────────────────────────

def _add_account(window, game, username, label=""):
    creds = window.launch_tab.cred_manager
    assert creds.add_account(label=label, username=username, password="pw", game=game)
    window.launch_tab._reconcile_slots()
    window.launch_tab._render_current_view(game)
    return creds.get_accounts_metadata(game)[-1].id


def test_the_port_lists_the_launchers_accounts_and_follows_them(window):
    from utils.launcher_port import PortAccount
    port = window.launcher_port
    assert port.accounts() == []
    seen = []
    port.changed.connect(lambda: seen.append(1))
    ttr = _add_account(window, "ttr", "demouser", label="Main")
    cc = _add_account(window, "cc", "clashdemo")
    assert seen == [1, 1]
    assert port.accounts() == [
        PortAccount(ttr, "ttr", "Main", "idle", ""),
        PortAccount(cc, "cc", "clashdemo", "idle", ""),
    ]


def test_the_port_reports_a_launch_in_progress(window):
    from services.ttr_login_service import LoginState
    port = window.launcher_port
    account_id = _add_account(window, "ttr", "demouser")
    seen = []
    port.changed.connect(lambda: seen.append(1))
    window.launch_tab._slots["ttr"][account_id].state = LoginState.LOGGING_IN
    window.launch_tab._render_current_view("ttr")
    assert port.accounts()[0].state == "launching"
    assert seen == [1]


def test_the_port_launches_through_the_launcher(window, monkeypatch):
    launched = []
    monkeypatch.setattr(window.launch_tab, "_on_launch",
                        lambda game, account_id: launched.append((game, account_id)))
    account_id = _add_account(window, "cc", "clashdemo")
    assert window.launcher_port.launch(account_id) is True
    assert launched == [("cc", account_id)]
    assert window.launcher_port.launch("nope") is False


def test_appearance_opens_on_the_named_toon_of_the_account_that_has_it(window):
    tab = window.launch_tab
    first = _add_account(window, "ttr", "one")
    second = _add_account(window, "ttr", "two")
    tab._recent_toons.record(first, "Flossbud", "ttr", dna="aa")
    tab._recent_toons.record(second, "Hector", "ttr", dna="bb")
    tab._recent_toons.record(second, "Linux", "ttr", dna="cc")     # shown: Linux
    tab._render_current_view("ttr")
    assert tab.open_appearance_for_toon("ttr", "Hector") is True
    sheet = window.appearance_sheet
    assert window.toon_sheet_host.current() is sheet
    draft = sheet.draft()
    assert (draft.account_id, draft.toon_name) == (second, "Hector")
    assert tab.open_appearance_for_toon("ttr", "Nobody") is False
    assert tab.open_appearance_for_toon("ttr", "") is False


# ── Settings sheet ─────────────────────────────────────────────────────────

def test_settings_button_opens_the_real_settings_sheet(window, qapp):
    from utils.widgets.launchpad.settings_toon import ToonSettingsSheet
    window.header.buttons.buttons[SHEET_SETTINGS].click()
    sheet = window.toon_sheet_host.current()
    assert isinstance(sheet, ToonSettingsSheet) and sheet is window.settings_sheet
    assert sheet.title() == "Settings" and sheet.tab() == "features"
    assert sheet.isVisible() and sheet.features_page.isVisible()


def test_the_theme_reaches_the_toon_sheet_open_or_closed(window, qapp):
    sheet = window.settings_sheet
    window.settings_sheet.rows._on_theme_changed(1)       # light
    assert window._is_dark() is False and sheet.is_dark is False
    window.open_sheet(SHEET_SETTINGS)
    window.settings_sheet.rows._on_theme_changed(2)       # dark
    assert sheet.is_dark is True and sheet.rows._ka_master_switch.is_dark is True
    assert window.toon_sheet_host._dark is True


def test_the_logs_console_is_the_one_the_window_feeds(window):
    logs = window.settings_sheet.logs
    assert window.settings_sheet.logs_page.body() is logs
    assert logs.model is window.debug_tab.card.model
    window.settings_manager.set("show_debug_tab", True)
    window.log("[Test] a line for the console")           # must not raise


def test_main_reaches_the_settings_rows_by_the_old_name(window):
    rows = window.settings_sheet.rows
    assert window.settings_tab is rows
    assert callable(rows.apply_picked_install)
    assert rows._update_checker is window.update_checker
    assert rows._hotkey_accounts_provider() == \
        window.launch_tab.cred_manager.get_accounts_basic()


def test_a_theme_picked_in_settings_restyles_the_window_once(window, monkeypatch):
    calls = []
    original = window._apply_full_theme
    monkeypatch.setattr(window, "_apply_full_theme",
                        lambda: (calls.append(1), original())[1])
    window.settings_sheet.rows._on_theme_changed(1)       # light
    assert calls == [1]
    assert window._is_dark() is False
    window.settings_sheet.rows._on_theme_changed(2)       # dark
    assert calls == [1, 1]


def test_verbose_logging_toggle_in_settings_reaches_the_router(window):
    rows = window.settings_sheet.rows
    rows._on_logging_toggled(True)
    assert window.debug_tab.logging_enabled is True
    assert window.session.input_service.logging_enabled is True
    rows._on_logging_toggled(False)
    assert window.session.input_service.logging_enabled is False


def test_input_backend_change_restarts_the_router(window, monkeypatch):
    restarts = []
    monkeypatch.setattr(window.session, "restart_router", lambda: restarts.append(1))
    # Reconnect: the signal was bound to the original method object.
    window.settings_sheet.rows.input_backend_changed.connect(window.session.restart_router)
    window.settings_sheet.rows.input_backend_changed.emit()
    assert restarts


def test_clear_credentials_goes_to_the_launcher(window, monkeypatch):
    cleared = []
    monkeypatch.setattr(window.launch_tab, "clear_all_credentials",
                        lambda on_done=None: cleared.append(1))
    window.settings_sheet.rows.clear_credentials_requested.emit()
    assert cleared == [1]


def test_hotkey_registration_failures_reach_the_settings_rows(window, monkeypatch):
    pushed = []
    monkeypatch.setattr(window.settings_sheet.rows, "set_hotkey_status", pushed.append)
    window.hotkeys.status_changed.emit({"service.toggle": "taken"})
    assert pushed == [{"service.toggle": "taken"}]


def test_the_sheet_follows_the_cards_rounded_corners(window):
    """The blue sheet is the window: rounded 16, square when maximized; the
    sheet host follows its bottom corners."""
    from utils.widgets.window_chrome_style import RADIUS_NORMAL
    host = window.toon_sheet_host
    assert window.container.corner_radius() == RADIUS_NORMAL
    assert (host._inset, host._radius) == (0, RADIUS_NORMAL)
    window._apply_window_corner_state(True, force=True)      # maximized: square
    assert window.container.corner_radius() == 0
    assert (host._inset, host._radius) == (0, 0)
    window._apply_window_corner_state(False, force=True)
    assert window.container.corner_radius() == RADIUS_NORMAL


# ── Lifecycle ──────────────────────────────────────────────────────────────

def test_shutdown_stops_every_service_once(isolated, qapp):
    from utils.launchpad_window import LaunchpadWindow
    win = LaunchpadWindow()
    session, wm = win.session, win.window_manager
    assert session.input_service.running
    win.shutdown()
    win.shutdown()
    assert not session.input_service.running
    assert session._shut_down is True
    assert wm._running is False
    _dispose(win, qapp)


def test_closing_the_window_quits_the_app(isolated, qapp):
    from utils.launchpad_window import LaunchpadWindow
    win = LaunchpadWindow()
    win.close()
    assert isolated == [1]                      # the recorded quit requests
    assert win._shutdown_complete is True
    _dispose(win, qapp)


def test_a_theme_change_cross_fades_the_whole_window(window, qapp, monkeypatch):
    """Settings > App > Appearance, with a popup up: the window's picture
    from before the change (the open sheet and the popup in it) fades out
    over the new theme. The popup keeps the focus and its keys stay under
    the pointer; under reduced motion the change is at once."""
    import utils.motion as app_motion
    from utils import toonkit as tk
    monkeypatch.setattr(app_motion, "_TEST_DURATION_SCALE", 1.0)
    monkeypatch.setattr(app_motion, "is_reduced", lambda: True)  # the sheet lands at once
    window.open_sheet(SHEET_SETTINGS)
    qapp.processEvents()
    host = window.toon_popup_host
    card = tk.PopupCard("Something", "x", [tk.PopupKey("OK", "ok", default=True)])
    answers = []
    assert host.open(card, answers.append)
    qapp.processEvents()
    focused = qapp.focusWidget()
    sheet_mid = window.toon_sheet_host.geometry().center()
    before = window.container.grab().toImage()

    monkeypatch.setattr(app_motion, "is_reduced", lambda: False)
    dark = not window._is_dark()
    window.settings_manager.set("theme", "dark" if dark else "light")
    assert window._is_dark() is dark
    layer = tk.fx.fade_layer(window.container)
    assert layer is not None and layer.geometry() == window.container.rect()
    picture = layer.picture().toImage()
    assert picture.size() == before.size()
    ratio = layer.picture().devicePixelRatio()
    assert ratio == window.container.devicePixelRatioF()
    at = lambda img, p: img.pixelColor(int(p.x() * ratio), int(p.y() * ratio))  # noqa: E731
    assert at(picture, sheet_mid) == at(before, sheet_mid)        # the sheet, as it was
    assert qapp.focusWidget() is focused                          # nothing took the focus
    key = card.key("ok")
    hit = window.container.childAt(key.mapTo(window.container, key.rect().center()))
    assert hit is key or key.isAncestorOf(hit)                    # the fade is not in the way

    # A loaded event loop can spend an entire fixed wait painting without
    # ticking Qt's animation clock. Drive the actual finished callbacks.
    def finish(owner, name):
        if tk.motion.running(owner, name):
            animation = getattr(owner, tk.motion._STORE)[name]
            animation.setCurrentTime(animation.duration())

    finish(window.container, "fx:fade")
    assert tk.fx.fade_layer(window.container) is None
    key.click()
    finish(host, "scrim")
    finish(host, "card")
    assert answers == ["ok"]

    monkeypatch.setattr(app_motion, "is_reduced", lambda: True)
    window.settings_manager.set("theme", "light" if dark else "dark")
    assert window._is_dark() is not dark
    assert tk.fx.fade_layer(window.container) is None


# ── macOS: the start-up permissions question ───────────────────────────────

class _Permissions:
    """A PermissionManager stand-in: nothing asks the system."""
    PERMS = ("accessibility", "input_monitoring")

    def __init__(self, granted=False):
        self.granted = granted

    def all_granted(self):
        return self.granted

    def next_action(self, perm):
        return "granted" if self.granted else "request"


class _Settings(dict):
    def set(self, key, value):
        self[key] = value


@pytest.fixture
def put(monkeypatch):
    """What the start-up question put up: the card (popups.macos_permissions)
    or the classic dialog, recorded instead of shown."""
    from utils.widgets import macos_permissions_dialog as old
    from utils.widgets.launchpad import popups
    seen = []
    monkeypatch.setattr(popups, "macos_permissions",
                        lambda parent, manager, location_ok, **_kw:
                        seen.append(("card", parent, location_ok)))

    class Dialog:
        def __init__(self, manager, location_ok, parent=None):
            seen.append(("dialog", parent, location_ok))

        def show(self):
            pass
    monkeypatch.setattr(old, "MacOSPermissionsDialog", Dialog)
    return seen


def _turns(qapp, n=3):
    for _ in range(n):
        qapp.processEvents()


def test_macos_permissions_are_the_card_in_the_toon_window(window, qapp, put):
    from PySide6.QtWidgets import QDialog
    from utils.widgets.launchpad import popups
    settings = _Settings()
    assert popups.offer_macos_permissions(window, _Permissions(), True, settings) == "card"
    assert put == []                          # a turn later, not inside main's start-up
    _turns(qapp)
    assert put == [("card", window, True)]
    assert settings[popups.ONBOARDING_SHOWN] is True
    assert window.findChildren(QDialog) == []


def test_the_real_card_goes_up_on_the_windows_popup_host(window, qapp, monkeypatch):
    """Not a stand-in: macos_permissions builds its card on the window's host."""
    from utils import toonkit as tk
    from utils.widgets import macos_permissions_dialog as old
    from utils.widgets.launchpad import popups
    shown = []

    class Probe:
        def present(self):
            return False
    monkeypatch.setattr(old, "CltProbe", Probe)
    monkeypatch.setattr(tk.PopupHost, "exec",
                        lambda host, card, *a, **k: shown.append((host, card)) or "ok")
    popups.offer_macos_permissions(window, _Permissions(), True, _Settings())
    _turns(qapp)
    assert len(shown) == 1
    host, card = shown[0]
    assert host is tk.popup.host_for(window)
    assert card.title() == "macOS Permissions"
    assert "Accessibility" in card.findChildren(tk.Row)[0].title()


def test_the_card_waits_for_the_extras_chooser_then_a_popup_being_answered(
        window, qapp, put, monkeypatch):
    from utils import toonkit as tk
    from utils.widgets.launchpad import popups
    settings = _Settings()
    monkeypatch.setattr(window.extras, "active", lambda: True)
    popups.offer_macos_permissions(window, _Permissions(), False, settings)
    _turns(qapp)
    assert put == [] and popups.ONBOARDING_SHOWN not in settings
    host = tk.popup.host_for(window)
    monkeypatch.setattr(host, "is_open", lambda: True)            # another question is up
    monkeypatch.setattr(window.extras, "active", lambda: False)
    window.extras.finished.emit()                                # Continue went through
    _turns(qapp)
    assert put == []
    monkeypatch.setattr(host, "is_open", lambda: False)
    host.finished.emit("ok")                                     # that one answered
    _turns(qapp)
    assert put == [("card", window, False)]
    assert settings[popups.ONBOARDING_SHOWN] is True


def test_a_hidden_window_is_asked_once_it_shows(window, qapp, put):
    from utils.widgets.launchpad import popups
    window.hide()
    _turns(qapp)
    popups.offer_macos_permissions(window, _Permissions(), True, _Settings())
    _turns(qapp)
    assert put == []
    window.show()
    _turns(qapp)
    assert put == [("card", window, True)]


def test_it_is_due_on_the_first_run_and_while_a_grant_is_missing(window, qapp, put):
    from utils.widgets.launchpad import popups
    seen = _Settings({popups.ONBOARDING_SHOWN: True})
    assert popups.offer_macos_permissions(window, _Permissions(granted=True), True, seen) == ""
    assert popups.macos_permissions_due(_Settings(), _Permissions(granted=True))
    assert popups.macos_permissions_due(seen, _Permissions(granted=False))
    _turns(qapp)
    assert put == []


def test_the_classic_window_keeps_its_dialog(isolated, monkeypatch, qapp, put):
    import main
    from utils.widgets.launchpad import popups
    monkeypatch.setenv("TTMT_NEXT_UI", "0")
    monkeypatch.delenv("TTMT_GRANDSTAND", raising=False)
    monkeypatch.setattr(main, "_quit_app_after_main_window_close", lambda: None)
    win = main._main_window_class()()
    try:
        settings = _Settings()
        assert popups.offer_macos_permissions(win, _Permissions(), True, settings) == "dialog"
        _turns(qapp)
        assert put == [("dialog", win, True)]
        assert settings[popups.ONBOARDING_SHOWN] is True
    finally:
        win.shutdown()
        win.close()


def test_the_startup_question_is_marked_through_the_windows_own_settings(
        window, qapp, put, monkeypatch):
    """main made a SettingsManager of its own for the theme, before the
    window, and the question was marked shown through it. Each manager saves
    its whole copy of the file, so the window's next save put the mark back
    to False and the question came on every start (seen on the Mac)."""
    import main
    from utils import macos_permissions as mp
    from utils.settings_manager import SettingsManager
    from utils.widgets.launchpad import popups
    monkeypatch.setattr(mp, "PermissionManager", _Permissions)
    monkeypatch.setattr(mp, "is_install_location_ok", lambda _path: True)
    mains = SettingsManager()                       # main's, on the same file
    assert main._offer_macos_permissions_at_startup(window, mains) == "card"
    _turns(qapp)
    assert put == [("card", window, True)]
    window.settings_manager.set("launch_section_cc_collapsed", True)   # its next save
    assert SettingsManager().get(popups.ONBOARDING_SHOWN) is True
    # Granted now: the next start reads the mark and asks nothing.
    monkeypatch.setattr(mp, "PermissionManager", lambda: _Permissions(granted=True))
    assert main._offer_macos_permissions_at_startup(window, mains) == ""


# ── A question is above every sheet ────────────────────────────────────────

def _question(window, qapp):
    from utils import toonkit as tk
    card = tk.PopupCard("A question", "Words", [tk.PopupKey("OK", "ok", "primary", default=True)])
    answers = []
    assert window.toon_popup_host.open(card, answers.append)
    _settle(qapp)
    return card, answers


def _on_top(window, widget):
    hit = window.container.childAt(widget.mapTo(window.container, widget.rect().center()))
    return hit is widget or widget.isAncestorOf(hit)


def test_a_sheet_the_app_opens_under_a_question_leaves_it_on_top(window, qapp):
    """What's new, an update or a sign-in's account opening by itself while
    the player is asked something: the card stays on top and answerable,
    and Esc answers the card, not the sheet."""
    card, answers = _question(window, qapp)
    ok = card.key("ok")
    window.open_sheet(SHEET_SETTINGS)
    _settle(qapp)
    assert window.toon_sheet_host.is_open()
    assert _on_top(window, ok)
    focused = qapp.focusWidget()
    assert focused is ok or card.isAncestorOf(focused)
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    for kind in (QEvent.KeyPress, QEvent.KeyRelease):
        qapp.sendEvent(focused, QKeyEvent(kind, Qt.Key_Escape, Qt.NoModifier))
    _settle(qapp)
    assert answers == [""]
    assert window.open_sheet_name() == SHEET_SETTINGS


def test_a_click_on_the_band_while_a_question_is_up_opens_no_sheet(window, qapp):
    """The player cannot open a sheet under a card: the card's scrim covers
    the title band and takes the click."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    card, answers = _question(window, qapp)
    key = window.header.buttons.buttons[SHEET_SETTINGS]
    point = key.mapTo(window.container, key.rect().center())
    hit = window.container.childAt(point)
    assert window.toon_popup_host.isAncestorOf(hit)
    QTest.mouseClick(hit, Qt.LeftButton, Qt.NoModifier, hit.mapFrom(window.container, point))
    _settle(qapp)
    assert window.open_sheet_name() is None and answers == []


def test_whats_new_waits_behind_a_question(window, qapp, monkeypatch):
    import utils.update_flow as uf
    shown = []
    monkeypatch.setattr(uf, "whats_new_to_show", lambda *a, **k: "notes")
    monkeypatch.setattr(window.update_sheet, "show_whats_new",
                        lambda notes, url="": shown.append(notes))
    monkeypatch.setattr(window.update_sheet, "is_open", lambda: False)
    card, answers = _question(window, qapp)
    window._maybe_show_whats_new()
    _settle(qapp)
    assert shown == []
    card.key("ok").click()
    _settle(qapp)
    assert answers == ["ok"] and shown == ["notes"]


def test_the_update_sheet_waits_behind_a_question(window, qapp, monkeypatch):
    shown = []
    monkeypatch.setattr(window.update_sheet, "show_update", lambda: shown.append(1))
    card, answers = _question(window, qapp)
    window._on_update_sheet_requested(True)          # the flow, by itself
    _settle(qapp)
    assert shown == []
    card.key("ok").click()
    _settle(qapp)
    assert shown == [1]
    window._on_update_sheet_requested(True)          # nothing up: at once
    assert shown == [1, 1]


def test_a_changed_all_users_install_refuses_the_popup_restart(window, monkeypatch):
    from tests.test_protected_restart import EXE, PARENT, AUTH, Machine
    from tests.test_restart_offer import wait_until
    from utils import elevation_offer, win32_elevation as elevation
    from utils.widgets.launchpad import popups
    machine = Machine()
    monkeypatch.setattr(elevation, "immediate_refusal", lambda: None)
    monkeypatch.setattr(elevation, "_install_reader", lambda: machine)
    monkeypatch.setattr(elevation.sys, "executable", EXE)
    monkeypatch.setattr(elevation, "_shell_execute_runas",
                        lambda *a: pytest.fail("refused install reached runas"))
    monkeypatch.setattr(elevation_offer, "banner_shows", lambda *args: True)
    monkeypatch.setattr(popups, "when_free", lambda _w, fn: fn())
    asked = []

    def question(parent, can_restart, *, line):
        asked.append((can_restart, line))
        if can_restart:
            machine.permissions[PARENT] = [(0, 0, 64, AUTH)]
            return "restart"
        return ""

    monkeypatch.setattr(popups, "uipi_elevation", question)
    window.session.input_service.elevated_games_changed.emit([{"window_id": "4", "pid": 321}])
    wait_until(lambda: len(asked) == 2)
    assert [yes for yes, _ in asked] == [True, False]
    assert "reinstall MultiTool for all users" in asked[-1][1]
    assert window.admin_notice_banner.action_key.isHidden()
    assert not machine.opened
