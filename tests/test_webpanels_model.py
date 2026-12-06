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
    FakeWebPanels, WebPanels, create_web_panels, parse_fake_env,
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
    (S.SiteState(presentation=S.DOCKED, strip="1"), S.B_NOT_CONNECTED),
    # Popped out wins even while not connected (a click raises it).
    (S.SiteState(presentation=S.WINDOW), S.B_POPPED_OUT),
    (ON, S.B_READY),
    (ON.with_(presentation=S.DOCKED, strip="1"), S.B_READY),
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


@pytest.mark.parametrize("state, strip, expected", [
    # The Open ring is not a badge: it is drawn whenever the docked window
    # hangs under this very emblem, whatever else the site is doing.
    (ON.with_(presentation=S.DOCKED, strip="1"), "1", S.Button(S.B_READY, True, False)),
    (ON.with_(presentation=S.DOCKED, strip="1"), "2", S.Button(S.B_READY, False, False)),
    (ON.with_(presentation=S.DOCKED, strip="1", load=S.LOADING), "1",
     S.Button(S.B_LOADING, True, False)),
    (ON.with_(presentation=S.DOCKED, strip="1", load=S.NEEDS_ALLOW), "1",
     S.Button(S.B_NEEDS_YOU, True, False)),
    # The Connect card docked: the ring on the grey emblem.
    (S.SiteState(presentation=S.DOCKED, strip="1"), "1",
     S.Button(S.B_NOT_CONNECTED, True, True)),
    # Popped out and not connected: grey with the popped-out badge.
    (S.SiteState(presentation=S.WINDOW), "1", S.Button(S.B_POPPED_OUT, False, True)),
    (ON.with_(presentation=S.WINDOW), "1", S.Button(S.B_POPPED_OUT, False, False)),
])
def test_the_ring_and_the_grey_are_separate_from_the_badge(state, strip, expected):
    assert S.button(state, strip) == expected


@pytest.mark.parametrize("state, view", [
    (S.SiteState(), S.V_CONNECT),
    (S.SiteState(load=S.ERROR), S.V_CONNECT),           # not switched on: nothing loads
    (ON.with_(load=S.UNLOADED), S.V_LOADING),
    (ON.with_(load=S.LOADING), S.V_LOADING),
    (ON.with_(load=S.ERROR), S.V_ERROR),
    (ON.with_(load=S.NEEDS_ALLOW), S.V_ALLOW),
    (ON, S.V_LIVE),
    (ON.with_(load=S.SIGNED_OUT), S.V_LIVE),            # the site's own sign-in page
])
def test_what_the_page_area_shows(state, view):
    assert S.page_view(state) == view


def test_tooltips():
    assert S.tooltip("toonhq", S.B_READY) == "ToonHQ"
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
    panels = create_web_panels(sm, environ={"TTMT_WEB_PANELS": "0"})
    assert "[WebPanels] engine=none (switched off)" in capsys.readouterr().out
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


# ── which engine ────────────────────────────────────────────────────────────────

class _Engine(WebPanels):
    ENGINE = "qtwebengine"
    engine_stamp = "qtwebengine 6.11.2 chromium 140.0"

    def available(self):
        return True


def test_the_real_engine_when_it_starts_with_its_stamp(qapp, capsys, monkeypatch):
    made = []
    monkeypatch.setattr("utils.webpanels.engine_qt.create_engine",
                        lambda settings=None, parent=None: made.append(1) or _Engine(settings))
    panels = create_web_panels(Settings(), environ={})
    assert isinstance(panels, _Engine) and made == [1]
    assert "[WebPanels] engine=qtwebengine 6.11.2 chromium 140.0" in capsys.readouterr().out


@pytest.mark.parametrize("engine", [lambda settings=None, parent=None: None,      # no bindings
                                    lambda settings=None, parent=None: 1 / 0])    # it broke
def test_no_engine_when_it_cannot_start(qapp, capsys, monkeypatch, engine):
    monkeypatch.setattr("utils.webpanels.engine_qt.create_engine", engine)
    panels = create_web_panels(Settings(), environ={})
    assert type(panels) is WebPanels and not panels.available()
    assert "[WebPanels] engine=none" in capsys.readouterr().out


@pytest.mark.parametrize("off", ["0", "off", "false"])
def test_switched_off_wins_over_the_fake_and_the_engine(qapp, capsys, monkeypatch, off):
    monkeypatch.setattr("utils.webpanels.engine_qt.create_engine",
                        lambda settings=None, parent=None: pytest.fail("engine started"))
    panels = create_web_panels(Settings(), environ={"TTMT_WEB_PANELS": off,
                                                    "TTMT_WEB_PANELS_FAKE": "1"})
    assert type(panels) is WebPanels
    assert "[WebPanels] engine=none (switched off)" in capsys.readouterr().out


def test_the_fake_wins_over_the_engine(qapp, monkeypatch):
    monkeypatch.setattr("utils.webpanels.engine_qt.create_engine",
                        lambda settings=None, parent=None: pytest.fail("engine started"))
    panels = create_web_panels(Settings(), environ={"TTMT_WEB_PANELS_FAKE": "1"})
    assert isinstance(panels, FakeWebPanels)
    panels.shutdown()


def test_importing_the_controller_loads_no_web_engine():
    import subprocess
    import sys
    code = ("import sys; import utils.webpanels.panels, utils.webpanels.presenter; "
            "print(any(m.startswith('PySide6.QtWebEngine') for m in sys.modules))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         env=dict(os.environ, QT_QPA_PLATFORM="offscreen"), timeout=60)
    assert out.stdout.strip() == "False", out.stderr


# ── the fake engine ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("value, expected", [
    (None, None), ("", None), ("0", None), ("off", None),
    ("1", {}), ("true", {}),
    ("toonhq=allow", {"toonhq": "allow"}),
    ("toonhq=needs_you", {"toonhq": "allow"}),           # the old name still works
    ("toonhq=loading, ttrtracker=popped_out", {"toonhq": "loading", "ttrtracker": "popped_out"}),
    ("toonhq=error", {"toonhq": "error"}),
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


def rings(panels, strip="1"):
    return tuple(panels.button(s, strip).open for s in SITE_IDS)


class Host:
    """A stand-in for the strips: their order, and emblems on screen."""

    def __init__(self, order=(("1", "ttr"), ("2", "ttr"), ("3", "cc"))):
        self.strips = list(order)

    def order(self):
        return list(self.strips)

    def anchor_rect(self, site_id, strip):
        for i, (wid, game) in enumerate(self.strips):
            if wid == strip and site(site_id).shows_for(game):
                return QRect(100 + 1000 * i, 50, 28, 28)
        return None

    def surface(self, strip):
        return None


def test_strip_sites_by_game_and_switch(fake):
    panels = fake()
    assert panels.strip_sites("ttr") == ("toonhq", "ttrtracker")
    assert panels.strip_sites("cc") == ("toonhq",)          # Corporate Clash: ToonHQ only
    panels.set_show_on_strips("toonhq", False)
    assert panels.strip_sites("ttr") == ("ttrtracker",) and panels.strip_sites("cc") == ()
    panels.set_show_on_strips("ttrtracker", False)
    assert panels.strip_sites("ttr") == ()


@pytest.mark.parametrize("pin, button, view", [
    ("not_connected", "not_connected", S.V_CONNECT),
    ("ready", "ready", S.V_LIVE),
    ("loading", "loading", S.V_LOADING),
    ("allow", "needs_you", S.V_ALLOW),
    ("error", "needs_you", S.V_ERROR),
    ("popped_out", "popped_out", S.V_LIVE),
])
def test_every_pin_gives_its_button_and_its_page(fake, pin, button, view):
    panels = fake(pins={"toonhq": pin, "ttrtracker": pin})
    panels.set_strip_host(Host())
    panels.start()
    assert buttons(panels) == (button, button)
    assert tuple(panels.page_view(s) for s in SITE_IDS) == (view, view)


def test_a_pin_holds_until_the_player_acts(fake):
    panels = fake(pins={"toonhq": "error"}, load_ms=10)
    panels.toggle("toonhq", "1")
    QTest.qWait(50)
    assert panels.state("toonhq").load == S.ERROR
    panels.retry("toonhq")                                  # Try again
    assert panels.state("toonhq").load == S.LOADING and "toonhq" not in panels.pins()
    assert wait_for(lambda: panels.state("toonhq").load == S.READY)


def test_the_fake_loads_in_the_background_when_a_game_starts(fake):
    panels = fake()
    assert buttons(panels) == ("ready", "not_connected")
    panels.start()
    assert buttons(panels) == ("ready", "not_connected")      # no game yet
    panels.set_strip_host(Host())
    panels.strips_changed()
    assert buttons(panels) == ("loading", "not_connected")    # never a site not switched on
    assert wait_for(lambda: buttons(panels)[0] == "ready")


def test_only_a_game_the_site_serves_preloads_it(fake):
    panels = fake(pins={"toonhq": "not_connected"})
    panels.connect_site("ttrtracker")
    panels.connect_site("toonhq")
    panels.set_strip_host(Host([("3", "cc")]))              # Corporate Clash only
    panels.start()
    assert panels.state("toonhq").load == S.LOADING
    assert panels.state("ttrtracker").load == S.UNLOADED    # needs a TTR window


def test_without_preload_a_site_loads_on_its_first_click(fake):
    panels = fake(Settings(**{sk.WEB_PANELS_PRELOAD: False}))
    panels.set_strip_host(Host())
    panels.start()
    assert panels.state("toonhq").load == S.UNLOADED
    panels.toggle("toonhq", "1")
    assert buttons(panels) == ("loading", "not_connected") and rings(panels) == (True, False)
    assert wait_for(lambda: buttons(panels)[0] == "ready")
    assert rings(panels) == (True, False)


def test_clicks_open_close_move_and_swap_one_docked_window(fake):
    panels = fake(pins={"toonhq": "ready", "ttrtracker": "ready"})
    panels.toggle("toonhq", "1")
    assert rings(panels, "1") == (True, False) and rings(panels, "2") == (False, False)
    panels.toggle("toonhq", "2")                       # another strip: it moves there
    assert rings(panels, "1") == (False, False) and rings(panels, "2") == (True, False)
    panels.toggle("ttrtracker", "2")                   # the other emblem: swap
    assert rings(panels, "2") == (False, True)
    assert panels.docked() == ("ttrtracker", "2")
    panels.toggle("ttrtracker", "2")                   # the same emblem: close
    assert rings(panels, "2") == (False, False) and panels.docked() is None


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


def test_a_strip_that_goes_away_takes_its_docked_window(fake):
    panels = fake(pins={"toonhq": "ready"})
    host = Host()
    panels.set_strip_host(host)
    panels.toggle("toonhq", "2")
    host.strips = [("1", "ttr")]
    panels.strips_changed()
    assert panels.docked() is None


def test_switching_a_site_off_closes_its_docked_window(fake):
    panels = fake(pins={"toonhq": "ready"})
    panels.toggle("toonhq", "1")
    panels.set_show_on_strips("toonhq", False)
    assert panels.state("toonhq").presentation == S.BACKGROUND


def test_a_not_connected_emblem_docks_the_connect_card_and_loads_nothing(fake):
    panels = fake()
    loads = []
    panels._load = lambda sid, real=panels._load: (loads.append(sid), real(sid))
    panels.toggle("ttrtracker", "1")
    assert panels.docked() == ("ttrtracker", "1")
    assert panels.page_view("ttrtracker") == S.V_CONNECT
    assert panels.button("ttrtracker", "1") == S.Button(S.B_NOT_CONNECTED, True, True)
    assert loads == []                                    # no third-party page yet
    panels.connect_site("ttrtracker")                     # the card's button
    assert loads == ["ttrtracker"] and panels.docked() == ("ttrtracker", "1")
    assert panels.page_view("ttrtracker") == S.V_LOADING
    assert wait_for(lambda: panels.page_view("ttrtracker") == S.V_ALLOW)


def test_settings_connect_pops_the_site_out_loading_then_live(fake):
    panels = fake(pins={"toonhq": "not_connected"})
    panels.connect_site("toonhq")
    panels.pop_out("toonhq")
    st = panels.state("toonhq")
    assert st.connected and st.presentation == S.WINDOW and st.load == S.LOADING
    assert buttons(panels)[0] == "popped_out"
    assert wait_for(lambda: panels.page_view("toonhq") == S.V_LIVE)


def test_the_allow_card_clears_once_a_window_shows_it(fake):
    panels = fake()
    panels.connect_site("ttrtracker")
    panels.pop_out("ttrtracker")
    assert wait_for(lambda: panels.state("ttrtracker").load == S.NEEDS_ALLOW)
    assert buttons(panels)[1] == "popped_out"             # outranks needs you
    assert wait_for(lambda: panels.state("ttrtracker").load == S.READY)


def test_a_pinned_allow_card_stays_until_the_player_acts(fake):
    panels = fake(pins={"ttrtracker": "allow"})
    panels.pop_out("ttrtracker")
    QTest.qWait(60)
    assert panels.page_view("ttrtracker") == S.V_ALLOW


def test_disconnect_returns_to_not_connected_and_keeps_the_window(fake):
    panels = fake(pins={"toonhq": "ready"})
    panels.pop_out("toonhq")
    panels.disconnect_site("toonhq")
    st = panels.state("toonhq")
    assert (st.connected, st.account, st.load) == (False, None, S.UNLOADED)
    assert st.presentation == S.WINDOW and panels.page_view("toonhq") == S.V_CONNECT
    assert panels.button("toonhq", "1") == S.Button(S.B_POPPED_OUT, False, True)


def test_pop_out_dock_and_where_dock_goes(fake):
    panels = fake(pins={"toonhq": "ready", "ttrtracker": "ready"})
    host = Host()
    panels.set_strip_host(host)
    raised = []
    panels.raise_requested.connect(raised.append)
    panels.toggle("toonhq", "2")
    panels.pop_out("toonhq")
    assert panels.state("toonhq").presentation == S.WINDOW and panels.docked() is None
    panels.pop_out("toonhq")                              # already out: raised
    panels.toggle("toonhq", "1")                          # its emblem: raised too
    assert raised == ["toonhq", "toonhq"]
    assert panels.can_dock("toonhq")
    assert panels.dock("toonhq") and panels.docked() == ("toonhq", "2")   # where it was
    panels.pop_out("toonhq")
    host.strips = [("1", "ttr"), ("3", "cc")]             # that strip is gone
    assert panels.dock("toonhq") and panels.docked() == ("toonhq", "1")   # toon 1's
    panels.pop_out("ttrtracker")
    host.strips = [("3", "cc")]                           # no TTR strip draws it
    assert not panels.can_dock("ttrtracker") and not panels.dock("ttrtracker")
    assert panels.state("ttrtracker").presentation == S.WINDOW
    panels.set_show_on_strips("toonhq", False)
    assert not panels.can_dock("toonhq")


def test_closing_a_window_leaves_the_site_in_the_background(fake):
    panels = fake(pins={"toonhq": "ready"})
    panels.pop_out("toonhq")
    panels.close_site("toonhq")
    st = panels.state("toonhq")
    assert st.presentation == S.BACKGROUND and st.load == S.READY and st.connected


def test_try_again_only_once_switched_on(fake):
    panels = fake(pins={"toonhq": "error", "ttrtracker": "not_connected"})
    panels.retry("ttrtracker")
    assert panels.state("ttrtracker").load == S.UNLOADED
    panels.retry("toonhq")
    assert panels.state("toonhq").load == S.LOADING


def test_sizes_and_places_are_clamped_and_saved(qapp):
    sm = Settings()
    panels = WebPanels(sm)
    panels.set_panel_size("toonhq", (5000, 10))
    assert panels.state("toonhq").panel_size == (720, 320)
    panels.set_window_geometry("toonhq", (10, 20, 500, 600))
    panels.set_window_geometry("toonhq", (10, 20, 0, 600))     # not a window: ignored
    panels.set_window_geometry("toonhq", "nonsense")
    assert panels.state("toonhq").window_geometry == (10, 20, 500, 600)
    saved = sm.values[sk.WEB_PANELS_SITES]["toonhq"]
    assert saved["panel_size"] == [720, 320] and saved["window_geometry"] == [10, 20, 500, 600]


def test_open_in_browser_uses_the_page_address(fake, monkeypatch):
    opened = []
    monkeypatch.setattr("PySide6.QtGui.QDesktopServices.openUrl",
                        lambda url: opened.append(url.toString()) or True)
    panels = fake(pins={"toonhq": "ready"})
    assert panels.open_in_browser("toonhq")
    page = panels.page_widget("toonhq")
    page.set_path("/invasions/")
    assert panels.open_in_browser("toonhq")
    assert opened == ["https://toonhq.org/groups/", "https://toonhq.org/invasions/"]


def test_the_fake_page_lives_from_the_first_load_until_disconnect(fake):
    import shiboken6
    panels = fake(pins={"toonhq": "ready"})
    assert panels.page_widget("ttrtracker") is None          # not switched on: no page
    page = panels.page_widget("toonhq")
    assert page is not None and panels.page_widget("toonhq") is page
    seen = []
    page.urlChanged.connect(lambda url: seen.append(url.toString()))
    page.links[1].click()
    assert panels.page_url("toonhq") == "https://toonhq.org/invasions/"
    assert seen == ["https://toonhq.org/invasions/"]
    panels.disconnect_site("toonhq")                         # deleted, as the engine does
    assert not shiboken6.isValid(page)
    assert panels.page_widget("toonhq") is None
    assert panels.page_url("toonhq") == "https://toonhq.org/groups/"
    panels.connect_site("toonhq")
    panels.toggle("toonhq", "1")                             # the next load makes a new one
    assert panels.page_widget("toonhq") is not None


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


def test_the_anchor_and_the_strips_come_from_the_strip_host(fake):
    panels = fake()
    assert panels.anchor_rect("toonhq", "1") is None and panels.strips() == []
    host = Host()
    panels.set_strip_host(host)
    assert panels.anchor_rect("toonhq", 1) == QRect(100, 50, 28, 28)
    assert panels.anchor_rect("ttrtracker", "3") is None    # not on a CC strip
    assert panels.strips() == [("1", "ttr"), ("2", "ttr"), ("3", "cc")]
    panels.release_strip_host(Host())                       # not the one: kept
    assert panels.strip_host() is host
    panels.release_strip_host(host)
    assert panels.anchor_rect("toonhq", "1") is None
