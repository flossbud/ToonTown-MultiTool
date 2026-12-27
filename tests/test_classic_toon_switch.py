"""A window-list notification must not undo the player's input switch."""
import pytest

from tests.test_multitoon_tab_cc_hide_ttr_widgets import _make_tab


@pytest.fixture
def classic(qapp, monkeypatch, tmp_path):
    from tabs.multitoon._tab import MultitoonTab

    monkeypatch.setattr(MultitoonTab, "_build_click_sync", lambda self: None)
    monkeypatch.setattr("services.input_service.InputService.start", lambda self: None)
    tab = _make_tab(monkeypatch, tmp_path)
    yield tab
    tab.close()
    tab.deleteLater()


def show(tab, *ids, game="ttr"):
    manager = tab.window_manager
    manager.ttr_window_ids = list(ids)
    manager.window_games = {wid: game for wid in ids}
    manager.window_ids_updated.emit(list(ids))


@pytest.mark.parametrize("order", [
    ("101", "102", "103"),               # repeat notification
    ("101", "103", "102"),               # swap
    ("103", "101"),                      # another toon closed
    ("104", "103", "101", "102"),        # insertion and reorder
])
def test_input_stays_off_for_the_same_game_window(classic, order):
    show(classic, "101", "102", "103")
    assert classic.get_enabled_toons() == [True, True, True, False]
    classic.toon_buttons[2].click()
    assert not classic.get_enabled_toons()[2]
    show(classic, *order)
    expected = [wid != "103" for wid in order] + [False] * (4 - len(order))
    assert classic.get_enabled_toons() == expected
    assert [b.isChecked() for b in classic.toon_buttons] == expected


def test_only_the_new_occupant_defaults_on_while_running(classic):
    show(classic, "101")
    classic.toon_buttons[0].click()
    show(classic, "102")
    assert classic.get_enabled_toons()[0]
    classic.toon_buttons[0].click()
    show(classic, "102", game="cc")
    assert classic.get_enabled_toons()[0]
    classic.toon_buttons[0].click()
    show(classic)
    show(classic, "102", game="cc")
    assert classic.get_enabled_toons()[0]
    classic.stop_service()
    show(classic, "101", "102")
    assert not any(classic.get_enabled_toons())
    assert not any(b.isChecked() for b in classic.toon_buttons)
    classic.start_service()
    assert classic.get_enabled_toons() == [True, True, False, False]


def test_manual_reset_still_treats_rediscovered_windows_as_new(classic, monkeypatch):
    show(classic, "101")
    classic.toon_buttons[0].click()
    monkeypatch.setattr("tabs.multitoon._tab.refresh_stale_requests", lambda: None)
    classic.manual_refresh()
    show(classic, "101")
    assert classic.get_enabled_toons()[0]


def test_start_enables_windows_reported_during_stop(qapp, monkeypatch, tmp_path):
    """Deliver a real queued scan after Stop cleared the manager's list."""
    import threading
    from services import window_manager as wm
    from tabs.multitoon._tab import MultitoonTab
    from utils.settings_manager import SettingsManager

    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(MultitoonTab, "_build_click_sync", lambda self: None)
    monkeypatch.setattr(MultitoonTab, "schedule_toon_data_fetch", lambda self, delay: None)
    monkeypatch.setattr("services.input_service.InputService.start", lambda self: None)
    found = ["101"]
    monkeypatch.setattr(wm, "find_game_window_candidates",
                        lambda: (list(found), {wid: "ttr" for wid in found}))
    monkeypatch.setattr(wm.GameRegistry, "owner_for_window", staticmethod(int))
    settings = SettingsManager()
    manager = wm.WindowManager(settings)
    monkeypatch.setattr(manager, "_assign_cells_to_wids",
                        lambda ids: (list(ids), [0, 1, 2, 3]))
    tab = MultitoonTab(settings_manager=settings, window_manager=manager)
    manager.enable_detection()

    def scan():
        worker = threading.Thread(target=manager.assign_windows)
        worker.start()
        worker.join()

    try:
        scan()
        qapp.processEvents()
        assert tab.get_enabled_toons() == [True, False, False, False]
        found.append("102")
        scan()
        tab.stop_service()
        qapp.processEvents()
        assert not manager.ttr_window_ids and tab._last_window_ids == found
        assert not any(tab.get_enabled_toons())
        tab.start_service()
        scan()
        qapp.processEvents()
        assert tab.get_enabled_toons() == [True, True, False, False]
        assert [b.isChecked() for b in tab.toon_buttons] == tab.get_enabled_toons()
    finally:
        tab.close()
        tab.deleteLater()


def test_automatic_keys_stay_with_the_old_window_when_a_new_one_takes_its_seat(
        classic, monkeypatch):
    monkeypatch.setattr(classic, "_keep_alive_globally_enabled", lambda: True)
    monkeypatch.setattr(classic, "_start_keep_alive", lambda: None)
    show(classic, "101")
    classic.toggle_keep_alive(0)
    classic.toggle_rapid_fire(0, True)
    show(classic, "104", "101")
    assert classic.keep_alive_enabled[:2] == [False, True]
    assert classic.rapid_fire_enabled[:2] == [False, True]
    assert [b.is_rapid_fire for b in classic.keep_alive_buttons[:2]] == [False, True]


def test_new_game_does_not_inherit_the_previous_occupants_disabled_chat(classic):
    show(classic, "101")
    classic.toon_buttons[0].click()
    assert not classic.chat_enabled[0]
    show(classic, "102")
    assert classic.chat_enabled[0] and classic.chat_buttons[0].isChecked()
