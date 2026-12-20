import os
import sys
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("TTMT_NO_VENV_REEXEC", "1")

import pytest
from utils import win32_elevation as elevation
from PySide6.QtTest import QTest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="module")
def qt_app():
    return QApplication.instance() or QApplication(sys.argv)


class _FakeWindowManager(QObject):
    window_ids_updated = Signal(list)
    def __init__(self):
        super().__init__()
        self.ttr_window_ids = []
    def get_window_ids(self): return list(self.ttr_window_ids)
    def get_active_window(self): return None
    def clear_window_ids(self): self.ttr_window_ids = []
    def assign_windows(self): pass
    def enable_detection(self): pass
    def disable_detection(self): pass


class _FakeSignal:
    def __init__(self): self._slots = []
    def connect(self, fn): self._slots.append(fn)
    def emit(self):
        for fn in list(self._slots): fn()


class _FakeDialog:
    instances = []
    def __init__(self, can_restart=True, parent=None, *, line=None):
        self.line = line
        self.can_restart = can_restart
        self.restart_as_admin = _FakeSignal()
        _FakeDialog.instances.append(self)
    def exec(self): return 0


def _make_tab(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    from tabs.multitoon._tab import MultitoonTab
    from utils.settings_manager import SettingsManager
    return MultitoonTab(settings_manager=SettingsManager(), window_manager=_FakeWindowManager())


GAME = {"window_id": "w2", "pid": 4242}


@pytest.mark.parametrize("can", [True, False])
def test_an_elevated_game_shows_the_popup(qt_app, monkeypatch, tmp_path, can):
    _FakeDialog.instances = []
    monkeypatch.setattr("utils.widgets.uipi_elevation_dialog.UipiElevationDialog", _FakeDialog)
    monkeypatch.setattr(elevation, "immediate_refusal", lambda:
                        elevation.RestartDecision(can, "test installation"))
    tab = _make_tab(monkeypatch, tmp_path)
    try:
        tab.input_service.elevated_games_changed.emit([GAME])   # wired to the service
        assert len(_FakeDialog.instances) == 1
        assert _FakeDialog.instances[0].can_restart is can
        if not can:
            assert "reinstall MultiTool for all users" in _FakeDialog.instances[0].line
        tab.input_service.elevated_games_changed.emit([GAME])
        assert len(_FakeDialog.instances) == 1                  # once per window and process
        tab.input_service.elevated_games_changed.emit([{**GAME, "pid": 5151}])
        assert len(_FakeDialog.instances) == 2
    finally:
        tab.input_service.shutdown()


def test_restart_invokes_relaunch(qt_app, monkeypatch, tmp_path):
    _FakeDialog.instances = []
    monkeypatch.setattr("utils.widgets.uipi_elevation_dialog.UipiElevationDialog", _FakeDialog)
    calls = []
    decision = elevation.RestartDecision(True, "verified")
    monkeypatch.setattr(elevation, "immediate_refusal", lambda: decision)
    tab = _make_tab(monkeypatch, tmp_path)
    try:
        tab._on_elevated_games([GAME])
        monkeypatch.setattr(elevation, "immediate_refusal", lambda: None)
        monkeypatch.setattr(elevation, "restart_attempt",
                            lambda *, launch, cancelled: (decision, calls.append(launch) or True))
        monkeypatch.setattr(tab, "_shutdown_for_relaunch", lambda: calls.append("shutdown"))
        _FakeDialog.instances[0].restart_as_admin.emit()
        for _ in range(200):
            if not tab._elevation_offers.busy:
                break
            QTest.qWait(10)
        assert calls == [True, "shutdown"]
    finally:
        tab.input_service.shutdown()


def test_a_stored_dont_ask_again_still_means_no_popup(qt_app, monkeypatch, tmp_path):
    _FakeDialog.instances = []
    monkeypatch.setattr("utils.widgets.uipi_elevation_dialog.UipiElevationDialog", _FakeDialog)
    tab = _make_tab(monkeypatch, tmp_path)
    try:
        from utils.settings_keys import UIPI_ELEVATION_PROMPT_DISMISSED
        tab.input_service.settings_manager.set(UIPI_ELEVATION_PROMPT_DISMISSED, True)
        tab._on_elevated_games([GAME])
        assert _FakeDialog.instances == []
    finally:
        tab.input_service.shutdown()
