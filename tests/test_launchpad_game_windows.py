"""Settings › Game windows: where the card sits, its rows, and that its
controls go to the setting and the arranger."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from utils import settings_keys as sk
from utils.arrange.layout import Screen
from utils.widgets.launchpad import game_windows as G
from utils.widgets.launchpad.settings_sheet import SettingsSheet

DP4 = Screen("DP-4", (0, 1109, 2560, 1411), True)
DP5 = Screen("DP-5", (1771, 0, 1920, 1080), False)


class _Settings:
    def __init__(self, data=None):
        self.data = dict(data or {})
        self.callbacks = []

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value
        for cb in self.callbacks:
            cb(key, value)

    def on_change(self, cb):
        self.callbacks.append(cb)


class _Arranger(QObject):
    screens_changed = Signal(list)

    def __init__(self, screens=(), available=True):
        super().__init__()
        self._screens = list(screens)
        self._available = available
        self.now = 0

    def available(self):
        return self._available

    def screens(self):
        return list(self._screens)

    def arrange_now(self):
        self.now += 1


@pytest.fixture
def quiet(monkeypatch):
    import utils.widgets.settings_rows as sr
    monkeypatch.setattr(sr, "find_engine_path", lambda: None)
    monkeypatch.setattr(sr, "find_cc_engine_path", lambda: None)
    monkeypatch.setattr(sr, "discover_cc_installs", lambda: [])
    monkeypatch.setattr("services.cc_login_service.discover_cc_installs", lambda: [])
    import utils.motion as motion
    monkeypatch.setattr(motion, "is_reduced", lambda: True)


def card_for(screens=(DP4, DP5), data=None, available=True):
    sm = _Settings(data)
    arr = _Arranger(screens, available)
    return G.GameWindowsCard(arr, sm, is_dark=True), sm, arr


def test_the_card_comes_after_float_strips(qapp, quiet):
    from utils.webpanels.panels import FakeWebPanels
    panels = FakeWebPanels(_Settings(), load_ms=10_000)
    try:
        sheet = SettingsSheet(_Settings(), is_dark=True, web_panels=panels,
                              arranger=_Arranger([DP4]))
        order = list(sheet._cards)
        assert order.index("strips") + 1 == order.index("game_windows")
        assert order.index("game_windows") + 1 == order.index("integrations")
        assert not sheet._cards["game_windows"].isHidden()
    finally:
        panels.shutdown()


def test_no_arranger_or_no_backend_means_no_card(qapp, quiet):
    assert "game_windows" not in SettingsSheet(_Settings(), is_dark=True)._cards
    sheet = SettingsSheet(_Settings(), is_dark=True, arranger=_Arranger(available=False))
    assert sheet._cards["game_windows"].isHidden()


def test_rows_and_copy(qapp):
    card, _sm, _arr = card_for()
    assert card.arrange_row.label_widget.text() == "Arrange game windows automatically"
    assert card.arrange_row.helper_widget.text() == (
        "One toon fills the screen, two share it, and so on."
        " A window you move yourself is left alone.")
    assert card.main_row.label_widget.text() == "Main screen"
    assert card.now_button.text() == "Arrange now"


def test_the_switch_is_on_by_default_and_writes_the_setting(qapp):
    card, sm, _arr = card_for()
    assert card.arrange_toggle.isChecked()
    card.arrange_toggle.setChecked(False)
    assert sm.data[sk.ARRANGE_WINDOWS] is False
    assert not card.main_row.isEnabled() and not card.now_row.isEnabled()
    sm.set(sk.ARRANGE_WINDOWS, True)
    assert card.arrange_toggle.isChecked() and card.now_row.isEnabled()


def test_main_screen_lists_the_screens_and_starts_on_the_primary(qapp):
    card, sm, _arr = card_for()
    assert card.screen_names() == ["DP-4", "DP-5"]
    assert card.main_picker.currentIndex() == 0
    assert not card.main_row.isHidden()
    card, sm, _arr = card_for(data={sk.ARRANGE_MAIN_SCREEN: "DP-5"})
    assert card.main_picker.currentIndex() == 1
    card, sm, _arr = card_for(data={sk.ARRANGE_MAIN_SCREEN: "HDMI-1"})   # unplugged
    assert card.main_picker.currentIndex() == 0


def test_picking_a_screen_stores_its_name_and_the_primary_stores_nothing(qapp):
    card, sm, _arr = card_for()
    card.main_picker.index_changed.emit(1)
    assert sm.data[sk.ARRANGE_MAIN_SCREEN] == "DP-5"
    card.main_picker.index_changed.emit(0)
    assert sm.data[sk.ARRANGE_MAIN_SCREEN] == ""


def test_one_screen_hides_the_main_screen_row_and_a_new_screen_brings_it(qapp):
    card, sm, arr = card_for(screens=(DP4,))
    assert card.main_row.isHidden()
    arr.screens_changed.emit([DP4, DP5])
    assert not card.main_row.isHidden() and card.screen_names() == ["DP-4", "DP-5"]
    arr.screens_changed.emit([DP4])
    assert card.main_row.isHidden()


def test_screens_from_the_worker_thread_reach_the_card(qapp):
    import threading
    card, sm, arr = card_for(screens=(DP4,))
    t = threading.Thread(target=lambda: arr.screens_changed.emit([DP4, DP5]))
    t.start()
    t.join()
    QApplication.processEvents()
    assert card.screen_names() == ["DP-4", "DP-5"]


def test_arrange_now_asks_the_arranger(qapp):
    card, sm, arr = card_for()
    card.show()
    QTest.mouseClick(card.now_button, Qt.LeftButton)
    assert arr.now == 1
    card.hide()


def test_the_card_themes_both_ways(qapp):
    card, sm, arr = card_for()
    card.apply_theme(False)
    card.apply_theme(True)
    assert card.arrange_toggle._track_on == G.COLOR


class _NamedArranger(_Arranger):
    def __init__(self, screens, labels):
        super().__init__(screens)
        self.labels = labels

    def screen_label(self, screen_id):
        return self.labels.get(screen_id, screen_id)


def test_the_picker_shows_the_monitors_own_names_and_stores_the_device(qapp):
    d1 = Screen("\\\\.\\DISPLAY1", (0, 0, 1920, 1128), True)
    d2 = Screen("\\\\.\\DISPLAY2", (1920, 0, 1920, 1040), False)
    arr = _NamedArranger([d1, d2], {d1.id: "Built-in", d2.id: "DELL"})
    sm = _Settings()
    card = G.GameWindowsCard(arr, sm, is_dark=True)
    assert card.screen_labels() == ["Built-in", "DELL"]
    assert card.main_picker._options == ["Built-in", "DELL"]
    assert card.main_row._placement == "single"
    card.main_picker.index_changed.emit(1)
    assert sm.data[sk.ARRANGE_MAIN_SCREEN] == "\\\\.\\DISPLAY2"


def test_long_names_put_the_picker_under_the_text(qapp):
    d1 = Screen("\\\\.\\DISPLAY1", (0, 0, 1920, 1128), True)
    d2 = Screen("\\\\.\\DISPLAY2", (1920, 0, 2560, 1400), False)
    d3 = Screen("\\\\.\\DISPLAY3", (4480, 0, 2560, 1400), False)
    arr = _NamedArranger([d1, d2, d3], {d1.id: "Built-in display",
                                        d2.id: "LG ULTRAGEAR (2)", d3.id: "LG ULTRAGEAR (3)"})
    card = G.GameWindowsCard(arr, _Settings(), is_dark=True)
    assert card.main_row._placement == "full_width"
    assert not card.main_row._bottom_row.isHidden()
