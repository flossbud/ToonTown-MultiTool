"""The classic window's administrator banner (utils/elevation_offer.py):
shown only while a listed game runs above us, never on a plain start."""
import pytest
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="session")
def qapp():
    return QApplication.instance() or QApplication([])


def _make_window(monkeypatch, tmp_path, *, can_restart=True, settings=None):
    import json
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    if settings:
        (tmp_path / "settings.json").write_text(json.dumps(settings))
    from utils.install_method import InstallMethod
    monkeypatch.setattr("utils.install_method.detect", lambda: InstallMethod.SOURCE)
    monkeypatch.setattr("utils.update_checker.UpdateChecker.check_async",
                        lambda self, *, manual: True)
    # Windows and not elevated, whatever this machine is.
    from utils import elevation_offer
    real = elevation_offer.banner_shows
    monkeypatch.setattr("utils.elevation_offer.banner_shows",
                        lambda _win, _el, dismissed, games: real(True, False, dismissed, games))
    monkeypatch.setattr("utils.elevation_offer.can_restart", lambda: can_restart)
    # The classic tab's popup (tests/test_multitoon_uipi_wiring.py) would
    # run a modal dialog here.
    monkeypatch.setattr("tabs.multitoon._tab.MultitoonTab._on_elevated_game",
                        lambda self, game: None)
    from main import MultiToonTool
    return MultiToonTool()


def _games(w, ids):
    w.multitoon_tab.input_service.elevated_games_changed.emit(
        [{"window_id": i, "pid": 4000 + n} for n, i in enumerate(ids)])


def test_a_plain_start_shows_no_banner(qapp, monkeypatch, tmp_path):
    w = _make_window(monkeypatch, tmp_path)
    try:
        assert w.admin_notice_banner.isHidden()
    finally:
        w.close()


def test_the_banner_shows_while_a_game_runs_above_us(qapp, monkeypatch, tmp_path):
    w = _make_window(monkeypatch, tmp_path)
    try:
        _games(w, ["2"])
        assert not w.admin_notice_banner.isHidden()
        assert w.admin_notice_banner._restart_btn.isVisibleTo(w.admin_notice_banner)
        _games(w, [])
        assert w.admin_notice_banner.isHidden()
    finally:
        w.close()


def test_an_account_that_cannot_restart_gets_no_restart_key(qapp, monkeypatch, tmp_path):
    w = _make_window(monkeypatch, tmp_path, can_restart=False)
    try:
        _games(w, ["2"])
        assert not w.admin_notice_banner.isHidden()
        assert not w.admin_notice_banner._restart_btn.isVisibleTo(w.admin_notice_banner)
    finally:
        w.close()


def test_restart_calls_relaunch_and_reenables_on_cancel(qapp, monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr("utils.win32_elevation.relaunch_elevated",
                        lambda **kw: calls.append(kw) or False)   # simulate UAC cancel
    w = _make_window(monkeypatch, tmp_path)
    try:
        _games(w, ["2"])
        w.admin_notice_banner.restart_as_admin.emit()
        assert len(calls) == 1
        assert w.admin_notice_banner._restart_btn.isEnabled()     # re-enabled on cancel
        assert not w.admin_notice_banner.isHidden()               # banner stays
    finally:
        w.close()


def test_restart_success_does_not_reenable_button(qapp, monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr("utils.win32_elevation.relaunch_elevated",
                        lambda **kw: calls.append(kw) or True)   # simulate success
    w = _make_window(monkeypatch, tmp_path)
    try:
        _games(w, ["2"])
        w.admin_notice_banner.restart_as_admin.emit()
        assert calls[0].get("on_success_shutdown") == w._shutdown_and_quit
        assert not w.admin_notice_banner._restart_btn.isEnabled()  # success -> stays disabled
    finally:
        w.close()


def test_dismiss_persists_and_keeps_it_hidden(qapp, monkeypatch, tmp_path):
    from utils.settings_keys import (
        WINDOWS_ADMIN_NOTICE_DISMISSED, UIPI_ELEVATION_PROMPT_DISMISSED,
    )
    w = _make_window(monkeypatch, tmp_path)
    try:
        _games(w, ["2"])
        w.admin_notice_banner.dismissed.emit()
        assert w.settings_manager.get(WINDOWS_ADMIN_NOTICE_DISMISSED, False) is True
        assert w.admin_notice_banner.isHidden()
        _games(w, ["2", "3"])
        assert w.admin_notice_banner.isHidden()
        # Dismissing the banner does not stop the popup.
        assert w.settings_manager.get(UIPI_ELEVATION_PROMPT_DISMISSED, False) is False
    finally:
        w.close()


def test_admin_banner_ordered_after_update_banner(qapp, monkeypatch, tmp_path):
    w = _make_window(monkeypatch, tmp_path)
    try:
        layout = w.update_banner.parentWidget().layout()
        ui = layout.indexOf(w.update_banner)
        ai = layout.indexOf(w.admin_notice_banner)
        assert ui != -1 and ai != -1 and ai == ui + 1   # admin banner just below update banner
    finally:
        w.close()
