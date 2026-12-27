"""Regression tests: CC slots must hide TTR-only widgets (laff label,
bean label, chat button). Chat is hidden because cross-game chat is not
yet integrated for CC; laff/bean are hidden because CC log data doesn't
expose them."""

from __future__ import annotations

import os
import sys

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from utils.cc_toon_info import CCToonInfo

os.environ.setdefault("TTMT_NO_VENV_REEXEC", "1")


@pytest.fixture(scope="module")
def qt_app():
    app = QApplication.instance() or QApplication(sys.argv)
    return app


class _FakeWindowManager(QObject):
    window_ids_updated = Signal(list)

    def __init__(self):
        super().__init__()
        self.window_games = {}
        self.ttr_window_ids = []

    def get_window_ids(self):
        return list(self.ttr_window_ids)

    def clear_window_ids(self):
        self.ttr_window_ids = []

    def assign_windows(self):
        pass

    def enable_detection(self):
        pass

    def disable_detection(self):
        pass


def _make_tab(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("TTMT_NO_VENV_REEXEC", "1")
    from tabs.multitoon._tab import MultitoonTab
    from utils.settings_manager import SettingsManager

    monkeypatch.setattr(MultitoonTab, "schedule_toon_data_fetch", lambda self, delay: None)
    return MultitoonTab(
        settings_manager=SettingsManager(),
        window_manager=_FakeWindowManager(),
    )


def test_cc_populated_state_hides_chat_laff_and_bean(qt_app, monkeypatch, tmp_path):
    tab = _make_tab(monkeypatch, tmp_path)
    # Pretend slot 0 corresponds to a known CC window id.
    wid = 12345
    tab.window_manager.ttr_window_ids = [wid]
    tab.update_toon_controls([wid])

    # Precondition: chat/laff/bean labels start in the "shown" state.
    # Use isHidden() instead of isVisible() because the tab's parent
    # window isn't actually displayed in offscreen test mode.
    tab.chat_buttons[0].show()
    tab.laff_labels[0].show()
    tab.bean_labels[0].show()
    assert not tab.chat_buttons[0].isHidden(), "precondition: chat shown"

    info = CCToonInfo(
        name="Gecko",
        head_code="rls",
        species_letter="r",
        species_name="RABBIT",
        species_emoji="❓",
        dna_colors=(
            (0.4, 0.6, 0.3),
            (1.0, 1.0, 1.0),
            (0.4, 0.6, 0.3),
            (0.4, 0.6, 0.3),
            (0.4, 0.6, 0.3),
        ),
    )
    tab._apply_cc_toon_info([wid], [info])

    assert tab.chat_buttons[0].isHidden(), "chat must hide for CC slot"
    assert tab.laff_labels[0].isHidden(), "laff must hide for CC slot"
    assert tab.bean_labels[0].isHidden(), "bean must hide for CC slot"


def test_cc_empty_state_hides_chat(qt_app, monkeypatch, tmp_path):
    """The empty-info branch of `_apply_cc_toon_info` already hides
    laff/bean. Chat must also be hidden so a CC window with no data yet
    doesn't show a chat affordance."""
    tab = _make_tab(monkeypatch, tmp_path)
    wid = 12345
    tab.window_manager.ttr_window_ids = [wid]
    tab.update_toon_controls([wid])
    tab.chat_buttons[0].show()
    assert not tab.chat_buttons[0].isHidden()

    tab._apply_cc_toon_info([wid], [None])

    assert tab.chat_buttons[0].isHidden(), "chat must hide for CC empty slot"


def test_cc_to_ttr_transition_restores_chat(qt_app, monkeypatch, tmp_path):
    """When a slot was hosting a CC toon (chat hidden) and then a TTR
    toon takes over that slot, the chat button must come back.

    Chat buttons show only in Per-Toon chat handling (2f1aca98, after this
    test was written), so the test runs in that mode; under the default
    mode the slot's wish to show it must still be restored for later."""
    from utils.settings_keys import CHAT_HANDLING_MODE, CHAT_HANDLING_PER_TOON
    tab = _make_tab(monkeypatch, tmp_path)
    tab.settings_manager.set(CHAT_HANDLING_MODE, CHAT_HANDLING_PER_TOON)
    wid = 12345
    tab.window_manager.ttr_window_ids = [wid]
    tab.update_toon_controls([wid])

    # Paint CC on slot 0 to hide the chat button.
    cc_info = CCToonInfo(
        name="Gecko",
        head_code="rls",
        species_letter="r",
        species_name="RABBIT",
        species_emoji="❓",
        dna_colors=(
            (0.4, 0.6, 0.3),
            (1.0, 1.0, 1.0),
            (0.4, 0.6, 0.3),
            (0.4, 0.6, 0.3),
            (0.4, 0.6, 0.3),
        ),
    )
    tab._apply_cc_toon_info([wid], [cc_info])
    assert tab.chat_buttons[0].isHidden(), "precondition: chat hidden by CC paint"

    # TTR data arrives for the same window id.
    tab._apply_merged_toon_data(
        [wid],
        ["Flossbud"],          # names
        [None],                # styles
        [None],                # colors
        [50],                  # laffs
        [100],                 # max_laffs
        [25],                  # beans
    )

    assert not tab.chat_buttons[0].isHidden(), (
        "chat button must re-show after CC -> TTR transition"
    )
    assert tab._chat_button_game_wants_visible[0] is True
