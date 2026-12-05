"""Web panels: the sites, each site's state, the button it makes, what is
saved, and the controller with no engine and with the fake one."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QRect
from PySide6.QtTest import QTest

from utils import settings_keys as sk
from utils.asset_paths import asset_path
from utils.webpanels import state as S
from utils.webpanels.panels import (
    FAKE_ACCOUNT, FakeWebPanels, WebPanels, create_web_panels, parse_fake_env,
)
from utils.webpanels.sites import SITES, SITE_IDS, site


class Settings:
    def __init__(self, **values):
        self.values = dict(values)
        self.writes = []

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value
        self.writes.append(key)


# ── the sites ──────────────────────────────────────────────────────────────

def test_the_two_sites_in_strip_order():
    assert SITE_IDS == ("toonhq", "ttrtracker")
    hq, tk = SITES
    assert (hq.name, hq.host, hq.start_url) == ("ToonHQ", "toonhq.org",
                                                "https://toonhq.org/groups/")
    assert (tk.name, tk.host, tk.start_url) == ("TTR Tracker", "ttrtracker.com",
                                                "https://ttrtracker.com/")
    assert hq.games == ("ttr", "cc") and tk.games == ("ttr",)
    for s in SITES:
        assert os.path.isfile(asset_path(s.emblem)), s.emblem


# ── the button state ───────────────────────────────────────────────────────

ON = S.SiteState(connected=True, account="flossbud", load=S.READY)


@pytest.mark.parametrize("state, expected", [
    (S.SiteState(), S.B_NOT_CONNECTED),
    # Not connected wins over everything, the docked Connect card included.
    (S.SiteState(presentation=S.DOCKED, strip="1"), S.B_NOT_CONNECTED),
    (S.SiteState(presentation=S.WINDOW, load=S.SIGNED_OUT), S.B_NOT_CONNECTED),
    (ON, S.B_READY),
    (ON.with_(presentation=S.DOCKED, strip="1"), S.B_OPEN),
    (ON.with_(presentation=S.DOCKED, strip="2"), S.B_READY),     # open elsewhere
    (ON.with_(load=S.LOADING), S.B_LOADING),
    (ON.with_(load=S.SIGNED_OUT), S.B_NEEDS_YOU),
    (ON.with_(load=S.NEEDS_ALLOW), S.B_NEEDS_YOU),
    (ON.with_(load=S.ERROR), S.B_NEEDS_YOU),
    (ON.with_(load=S.UNLOADED), S.B_READY),
    # Badge priority: popped out > needs you > loading.
    (ON.with_(presentation=S.WINDOW, load=S.ERROR), S.B_POPPED_OUT),
    (ON.with_(presentation=S.WINDOW, load=S.LOADING), S.B_POPPED_OUT),
    (ON.with_(load=S.ERROR, presentation=S.DOCKED, strip="1"), S.B_NEEDS_YOU),
    (ON.with_(load=S.LOADING, presentation=S.DOCKED, strip="1"), S.B_LOADING),
])
def test_button_state_follows_section_8_in_order(state, expected):
    assert S.button_state(state, "1") == expected


def test_tooltips():
    assert S.tooltip("toonhq", S.B_READY) == "ToonHQ"
    assert S.tooltip("toonhq", S.B_OPEN) == "ToonHQ"
    assert S.tooltip("ttrtracker", S.B_NOT_CONNECTED) == "TTR Tracker · not connected"
    assert S.tooltip("toonhq", S.B_NEEDS_YOU) == "ToonHQ · needs you"
    assert S.tooltip("toonhq", S.B_LOADING) == "ToonHQ · loading"
    assert S.tooltip("ttrtracker", S.B_POPPED_OUT) == "TTR Tracker · in its own window"


def test_what_a_click_does():
    assert S.click_action(ON, "1") == S.DOCK
    assert S.click_action(ON.with_(presentation=S.DOCKED, strip="1"), "1") == S.CLOSE
    assert S.click_action(ON.with_(presentation=S.DOCKED, strip="1"), "2") == S.DOCK
    assert S.click_action(ON.with_(presentation=S.WINDOW), "1") == S.RAISE


def test_panel_size_is_clamped_to_the_window_limits():
    assert S.clamp_panel_size(380, 500) == (380, 500)
    assert S.clamp_panel_size(100, 2000) == (320, 900)
    assert S.clamp_panel_size(9999, 10) == (720, 320)


# ── what is saved ──────────────────────────────────────────────────────────

def test_nothing_saved_reads_as_the_defaults():
    st = S.from_saved(None)
    assert st == S.SiteState()
    assert (st.show_on_strips, st.connected, st.account, st.panel_size,
            st.window_geometry) == (True, False, None, (380, 500), None)
    assert S.load_sites(Settings()) == {sid: S.SiteState() for sid in SITE_IDS}


def test_bad_values_fall_back_one_by_one():
    st = S.from_saved({"show_on_strips": 0, "connected": "yes", "account": 7,
                       "panel_size": [10, "x"], "window_geometry": [1, 2, 0, 4]})
    assert st.show_on_strips is True          # only False switches it off
    assert st.connected is False and st.account is None
    assert st.panel_size == (380, 500) and st.window_geometry is None


def test_round_trip_and_an_account_only_while_connected():
    st = S.SiteState(show_on_strips=False, connected=True, account=" flossbud ",
                     panel_size=(1000, 100), window_geometry=(5, 6, 400, 500))
    back = S.from_saved(S.to_saved(st))
    assert back == S.SiteState(show_on_strips=False, connected=True, account="flossbud",
                               panel_size=(720, 320), window_geometry=(5, 6, 400, 500))
    assert S.from_saved({"connected": False, "account": "x"}).account is None


def test_saving_one_site_keeps_the_other():
    sm = Settings()
    S.save_site(sm, "toonhq", S.SiteState(connected=True, account="a"))
    S.save_site(sm, "ttrtracker", S.SiteState(show_on_strips=False))
    saved = sm.values[sk.WEB_PANELS_SITES]
    assert saved["toonhq"]["account"] == "a" and saved["ttrtracker"]["show_on_strips"] is False
    writes = len(sm.writes)
    S.save_site(sm, "ttrtracker", S.SiteState(show_on_strips=False))
    assert len(sm.writes) == writes            # unchanged: not written again


def test_runtime_state_is_never_saved():
    saved = S.to_saved(ON.with_(load=S.LOADING, presentation=S.DOCKED, strip="1"))
    assert set(saved) == {"show_on_strips", "connected", "account", "panel_size",
                          "window_geometry"}


def test_app_wide_switches_default_on():
    assert S.preload(Settings()) and S.close_on_click_away(Settings())
    assert not S.preload(Settings(**{sk.WEB_PANELS_PRELOAD: False}))
    assert not S.close_on_click_away(Settings(**{sk.WEB_PANELS_CLOSE_ON_CLICK_AWAY: False}))


# ── no engine ───────────────────────────────────────────────────────────────

def test_without_an_engine_nothing_is_available_and_nothing_happens(qapp, capsys):
    sm = Settings()
    panels = create_web_panels(sm, environ={})
    assert "[WebPanels] engine=none" in capsys.readouterr().out
    assert type(panels) is WebPanels and panels.engine == "none"
    assert not panels.available()
    assert panels.strip_sites("ttr") == () and panels.strip_sites("cc") == ()
    seen = []
    panels.changed.connect(seen.append)
    before = dict(panels._states)
    panels.toggle("toonhq", "1")
    panels.connect_site("toonhq")
    panels.disconnect_site("ttrtracker")
    panels.raise_window("toonhq")
    assert panels._states == before and seen == [] and sm.writes == []


# ── the fake engine ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("value, expected", [
    (None, None), ("", None), ("0", None), ("off", None),
    ("1", {}), ("true", {}),
    ("toonhq=needs_you", {"toonhq": "needs_you"}),
    ("toonhq=loading, ttrtracker=popped_out", {"toonhq": "loading", "ttrtracker": "popped_out"}),
    ("toonhq=open,nope=ready", {}),                 # open needs a strip: not a pin
])
def test_the_fake_switch(value, expected):
    assert parse_fake_env(value) == expected


def test_the_fake_switch_builds_the_fake_and_stamps_it(qapp, capsys):
    panels = create_web_panels(Settings(), environ={"TTMT_WEB_PANELS_FAKE": "1"})
    assert "[WebPanels] engine=fake" in capsys.readouterr().out
    assert isinstance(panels, FakeWebPanels) and panels.available()
    panels.shutdown()
    pinned = create_web_panels(Settings(), environ={"TTMT_WEB_PANELS_FAKE": "toonhq=loading"})
    assert "[WebPanels] engine=fake pins=toonhq=loading" in capsys.readouterr().out
    pinned.shutdown()


@pytest.fixture
def fake(qapp):
    made = []

    def _fake(settings=None, pins=None, load_ms=10):
        panels = FakeWebPanels(settings or Settings(), pins=pins, load_ms=load_ms)
        made.append(panels)
        return panels

    yield _fake
    for panels in made:
        panels.shutdown()


def wait_for(cond, ms=2000):
    for _ in range(ms // 10):
        if cond():
            return True
        QTest.qWait(10)
    return cond()


def buttons(panels, strip="1"):
    return tuple(panels.button_state(s, strip) for s in SITE_IDS)


def test_strip_sites_by_game_and_switch(fake):
    panels = fake()
    assert panels.strip_sites("ttr") == ("toonhq", "ttrtracker")
    assert panels.strip_sites("cc") == ("toonhq",)          # Corporate Clash: ToonHQ only
    panels.set_show_on_strips("toonhq", False)
    assert panels.strip_sites("ttr") == ("ttrtracker",) and panels.strip_sites("cc") == ()
    panels.set_show_on_strips("ttrtracker", False)
    assert panels.strip_sites("ttr") == ()


@pytest.mark.parametrize("pin", ["not_connected", "ready", "loading", "needs_you", "popped_out"])
def test_every_pin_gives_its_button(fake, pin):
    panels = fake(pins={"toonhq": pin, "ttrtracker": pin})
    panels.start()
    assert buttons(panels) == (pin, pin)


def test_the_fake_loads_in_the_background_when_a_game_starts(fake):
    panels = fake()
    assert buttons(panels) == ("ready", "not_connected")
    panels.start()
    assert buttons(panels) == ("loading", "not_connected")
    assert wait_for(lambda: buttons(panels)[0] == "ready")


def test_without_preload_a_site_loads_on_its_first_click(fake):
    panels = fake(Settings(**{sk.WEB_PANELS_PRELOAD: False}))
    panels.start()
    assert panels.state("toonhq").load == S.UNLOADED
    panels.toggle("toonhq", "1")
    assert buttons(panels) == ("loading", "not_connected")
    assert wait_for(lambda: buttons(panels)[0] == "open")


def test_clicks_open_close_move_and_swap_one_docked_window(fake):
    panels = fake(pins={"toonhq": "ready", "ttrtracker": "ready"})
    panels.toggle("toonhq", "1")
    assert buttons(panels, "1") == ("open", "ready") and buttons(panels, "2") == ("ready", "ready")
    panels.toggle("toonhq", "2")                       # another strip: it moves there
    assert buttons(panels, "1") == ("ready", "ready") and buttons(panels, "2") == ("open", "ready")
    panels.toggle("ttrtracker", "2")                   # the other emblem: swap
    assert buttons(panels, "2") == ("ready", "open")
    assert panels.docked() == ("ttrtracker", "2")
    panels.toggle("ttrtracker", "2")                   # the same emblem: close
    assert buttons(panels, "2") == ("ready", "ready") and panels.docked() is None


def test_a_popover_or_a_closed_game_closes_the_docked_window_on_that_strip(fake):
    panels = fake(pins={"toonhq": "ready"})
    panels.toggle("toonhq", "1")
    panels.close_docked("2")
    assert panels.docked() == ("toonhq", "1")
    panels.close_docked("1")
    assert panels.docked() is None
    panels.toggle("toonhq", "3")
    panels.strip_removed("3")
    assert panels.docked() is None


def test_switching_a_site_off_closes_its_docked_window(fake):
    panels = fake(pins={"toonhq": "ready"})
    panels.toggle("toonhq", "1")
    panels.set_show_on_strips("toonhq", False)
    assert panels.state("toonhq").presentation == S.BACKGROUND


def test_connect_signs_in_popped_out_and_tracker_waits_for_allow(fake):
    panels = fake()
    panels.connect_site("ttrtracker")
    st = panels.state("ttrtracker")
    assert (st.presentation, st.load) == (S.WINDOW, S.SIGNED_OUT)
    assert buttons(panels)[1] == "not_connected"          # until signed in
    assert wait_for(lambda: panels.state("ttrtracker").connected)
    assert panels.state("ttrtracker").account == FAKE_ACCOUNT
    assert buttons(panels)[1] == "popped_out"
    assert wait_for(lambda: panels.state("ttrtracker").load == S.NEEDS_ALLOW)
    assert buttons(panels)[1] == "popped_out"             # outranks needs you
    panels.toggle("ttrtracker", "1")                      # raise: the fake closes it
    assert buttons(panels)[1] == "needs_you"
    panels.toggle("ttrtracker", "1")                      # opened on what is pending
    assert buttons(panels)[1] == "needs_you"
    assert wait_for(lambda: buttons(panels)[1] == "open")


def test_disconnect_returns_to_not_connected(fake):
    panels = fake(pins={"toonhq": "ready"})
    panels.disconnect_site("toonhq")
    st = panels.state("toonhq")
    assert (st.connected, st.account, st.load) == (False, None, S.UNLOADED)
    assert buttons(panels)[0] == "not_connected"


def test_the_fake_saves_only_the_switches(fake):
    sm = Settings()
    panels = fake(sm, pins={"toonhq": "ready"})
    panels.disconnect_site("toonhq")
    panels.toggle("toonhq", "1")
    assert sk.WEB_PANELS_SITES not in sm.values
    panels.set_show_on_strips("ttrtracker", False)
    saved = sm.values[sk.WEB_PANELS_SITES]
    assert saved == {"ttrtracker": {"show_on_strips": False, "connected": False,
                                    "account": None, "panel_size": [380, 500],
                                    "window_geometry": None}}
    seen = []
    panels.options_changed.connect(lambda: seen.append(1))
    panels.set_preload(False)
    panels.set_close_on_click_away(False)
    assert sm.values[sk.WEB_PANELS_PRELOAD] is False
    assert sm.values[sk.WEB_PANELS_CLOSE_ON_CLICK_AWAY] is False
    assert not panels.preload() and not panels.close_on_click_away() and len(seen) == 2


def test_every_change_is_signalled_per_site(fake):
    panels = fake(pins={"toonhq": "ready", "ttrtracker": "ready"})
    seen = []
    panels.changed.connect(seen.append)
    panels.toggle("toonhq", "1")
    panels.toggle("ttrtracker", "1")
    assert seen == ["toonhq", "toonhq", "ttrtracker"]       # docked, undocked, docked


def test_the_anchor_comes_from_whoever_draws_the_emblems(fake):
    panels = fake()
    assert panels.anchor_rect("toonhq", "1") is None
    panels.set_anchor_provider(lambda sid, strip: QRect(10, 20, 28, 28) if strip == "1" else None)
    assert panels.anchor_rect("toonhq", 1) == QRect(10, 20, 28, 28)
    assert panels.anchor_rect("toonhq", "2") is None
    panels.set_anchor_provider(None)
    assert panels.anchor_rect("toonhq", "1") is None
