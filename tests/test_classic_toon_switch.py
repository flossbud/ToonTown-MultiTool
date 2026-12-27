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
