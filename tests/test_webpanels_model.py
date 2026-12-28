"""Web panels: the sites, each site's state, the button it makes, what is
saved, and the controller with no engine and with the fake one."""
import os
import threading

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QObject, QRect
from PySide6.QtTest import QTest

from utils import settings_keys as sk
from utils.asset_paths import asset_path
from utils.webpanels import state as S
from utils.webpanels.panels import (
    FakeWebPanels, WebPanels, create_web_panels, parse_fake_env,
)
from utils.webpanels.sites import SITES, SITE_IDS, site

# The sites you sign in to (Big Brain Town has no sign-in: its own tests below).
SIGN_IN = tuple(s.id for s in SITES if s.sign_in)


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

def test_the_three_sites_in_strip_order():
    assert SITE_IDS == ("toonhq", "ttrtracker", "bigbraintown")
    assert SIGN_IN == ("toonhq", "ttrtracker")
    hq, tk, bb = SITES
    assert (hq.name, hq.host, hq.start_url) == ("ToonHQ", "toonhq.org",
                                                "https://toonhq.org/groups/")
    assert (tk.name, tk.host, tk.start_url) == ("TTR Tracker", "ttrtracker.com",
                                                "https://ttrtracker.com/")
    assert (bb.name, bb.host, bb.start_url) == ("Big Brain Town", "big.brain.town",
                                                "https://big.brain.town/")
    assert hq.games == ("ttr", "cc") and tk.games == ("ttr",) and bb.games == ("ttr",)
    assert (hq.sign_in, tk.sign_in, bb.sign_in) == (True, True, False)
    assert (bb.about, bb.panel_size) == ("Gag calculator", (540, 648))
    assert [s.ttr_only() for s in SITES] == [False, True, True]
    for s in SITES:
        assert os.path.isfile(asset_path(s.emblem)), s.emblem


# ── the button state ───────────────────────────────────────────────────────

ON = S.SiteState(connected=True, account="demouser", load=S.READY)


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
    loaded = S.load_sites(Settings())
    assert {sid: loaded[sid] for sid in SIGN_IN} == {sid: S.SiteState() for sid in SIGN_IN}
    assert loaded["bigbraintown"] == S.SiteState(show_on_strips=False, connected=True,
                                                 panel_size=(540, 648))


def test_bad_values_fall_back_one_by_one():
    st = S.from_saved({"show_on_strips": 0, "connected": "yes", "account": 7,
                       "panel_size": [10, "x"], "window_geometry": [1, 2, 0, 4]})
    assert st.show_on_strips is True          # only False switches it off
    assert st.connected is False and st.account is None
    assert st.panel_size == (380, 500) and st.window_geometry is None


def test_round_trip_and_an_account_only_while_connected():
    st = S.SiteState(show_on_strips=False, connected=True, account=" demouser ",
                     panel_size=(1000, 100))
    back = S.from_saved(S.to_saved(st))
    assert back == S.SiteState(show_on_strips=False, connected=True, account="demouser",
                               panel_size=(720, 320))
    assert S.from_saved({"connected": False, "account": "x"}).account is None


def test_window_places_are_saved_per_toon_and_an_old_one_is_toon_1s():
    saved = S.to_saved(S.SiteState(), {1: (5, 6, 400, 500), 0: (1, 2, 300, 300)})
    assert saved["windows"] == {"0": [1, 2, 300, 300], "1": [5, 6, 400, 500]}
    assert S.windows_from_saved(saved) == {0: (1, 2, 300, 300), 1: (5, 6, 400, 500)}
    # Saved before instances (one window per site): it becomes Toon 1's.
    assert S.windows_from_saved({"window_geometry": [5, 6, 400, 500]}) == {0: (5, 6, 400, 500)}
    assert S.windows_from_saved({"windows": {"x": [1, 2, 3, 4], "2": [1, 2, 0, 4],
                                             "3": "nonsense"}}) == {}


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
    assert set(saved) == {"show_on_strips", "connected", "account", "panel_size", "windows"}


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
    panels.set_strip_host(Host())
    seen = []
    panels.changed.connect(seen.append)
    before = (dict(panels._sites), dict(panels._instances))
    panels.toggle("toonhq", "1")
    panels.connect_site("toonhq")
    panels.disconnect_site("ttrtracker")
    panels.raise_window("toonhq")
    panels.pop_out("toonhq@1")
    assert (dict(panels._sites), dict(panels._instances)) == before
    assert seen == [] and sm.writes == []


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
    assert ("[WebPanels] engine=fake pins=toonhq=loading sites=toonhq,ttrtracker,bigbraintown"
            in capsys.readouterr().out)
    pinned.shutdown()


@pytest.fixture
def fake(qapp, join_workers):
    owner = QObject()
    made = []
    workers = []

    def _fake(settings=None, pins=None, load_ms=10, port_map=None, port_scan=None):
        def scan(wids):
            workers.append(threading.current_thread())
            return port_scan(wids)

        panels = FakeWebPanels(settings or Settings(), pins=pins, parent=owner,
                               load_ms=load_ms, port_map=port_map or (lambda: {}),
                               port_scan=scan if port_scan is not None else None)
        made.append(panels)
        return panels

    yield _fake
    for panels in made:
        panels.shutdown()
    join_workers(owner, workers)


def wait_for(cond, ms=2000):
    for _ in range(ms // 10):
        if cond():
            return True
        QTest.qWait(10)
    return cond()


def buttons(panels, strip="1", sites=SIGN_IN):
    return tuple(panels.button_state(s, strip) for s in sites)


def rings(panels, strip="1", sites=SIGN_IN):
    return tuple(panels.button(s, strip).open for s in sites)


class Host:
    """A stand-in for the strips: (window id, game, session slot, toon name)
    of each, and emblems on screen."""

    def __init__(self, order=(("1", "ttr", 0, "Flossbud"), ("2", "ttr", 1, ""),
                              ("3", "cc", 2, ""))):
        self.strips = list(order)

    def order(self):
        return list(self.strips)

    def anchor_rect(self, site_id, strip):
        for i, row in enumerate(self.strips):
            if row[0] == strip and site(site_id).shows_for(row[1]):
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
    assert tuple(panels.page_view(s) for s in SIGN_IN) == (view, view)


def test_a_pin_holds_until_the_player_acts(fake):
    panels = fake(pins={"toonhq": "error"}, load_ms=10)
    panels.set_strip_host(Host())
    panels.toggle("toonhq", "1")
    QTest.qWait(50)
    assert panels.state("toonhq@0").load == S.ERROR
    panels.retry("toonhq@0")                                # Try again
    assert panels.state("toonhq@0").load == S.LOADING and "toonhq" not in panels.pins()
    assert wait_for(lambda: panels.state("toonhq@0").load == S.READY)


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


def test_each_strip_opens_its_own_toons_instance(fake):
    panels = fake(pins={"toonhq": "ready", "ttrtracker": "ready"})
    panels.set_strip_host(Host())
    panels.toggle("toonhq", "1")
    panels.toggle("toonhq", "2")                       # another toon: its own, open too
    assert rings(panels, "1") == (True, False) and rings(panels, "2") == (True, False)
    assert panels.docked_all() == [("toonhq@0", "1"), ("toonhq@1", "2")]
    panels.toggle("ttrtracker", "2")                   # the other emblem there: swap
    assert rings(panels, "2") == (False, True) and rings(panels, "1") == (True, False)
    assert panels.docked_on("2") == "ttrtracker@1" and panels.docked_on("1") == "toonhq@0"
    panels.toggle("ttrtracker", "2")                   # the same emblem: close
    assert rings(panels, "2") == (False, False)
    assert panels.docked_all() == [("toonhq@0", "1")]


def test_each_emblem_shows_its_own_toons_instance(fake):
    panels = fake(pins={"toonhq": "ready"})
    panels.set_strip_host(Host())
    panels.pop_out("toonhq@1")
    assert panels.button_state("toonhq", "2") == S.B_POPPED_OUT
    assert panels.button_state("toonhq", "1") == S.B_READY
    raised = []
    panels.raise_requested.connect(raised.append)
    panels.toggle("toonhq", "2")                       # its window is out: raised
    panels.toggle("toonhq", "1")                       # toon 1's docks
    assert raised == ["toonhq@1"] and panels.docked_all() == [("toonhq@0", "1")]


def test_an_emblem_on_a_strip_it_does_not_know_does_nothing(fake):
    panels = fake(pins={"toonhq": "ready"})
    panels.toggle("toonhq", "1")                       # no strips yet
    panels.set_strip_host(Host())
    panels.toggle("toonhq", "9")
    assert panels.docked_all() == [] and panels.keys() == []


def test_a_popover_or_a_closed_game_closes_the_docked_window_on_that_strip(fake):
    panels = fake(pins={"toonhq": "ready"})
    panels.set_strip_host(Host())
    panels.toggle("toonhq", "1")
    panels.toggle("toonhq", "2")
    panels.close_docked("2")
    assert panels.docked_all() == [("toonhq@0", "1")]
    panels.close_docked("1")
    assert panels.docked_all() == []
    panels.toggle("toonhq", "3")
    panels.strip_removed("3")
    assert panels.docked_all() == []
    panels.toggle("toonhq", "1")
    panels.toggle("toonhq", "2")
    panels.close_docked()                              # all of them
    assert panels.docked_all() == []


def test_a_game_that_closes_takes_only_its_toons_instances(fake):
    panels = fake(pins={"toonhq": "ready", "ttrtracker": "ready"})
    host = Host()
    panels.set_strip_host(host)
    panels.strips_changed()
    panels.toggle("toonhq", "1")
    panels.toggle("toonhq", "2")
    panels.pop_out("ttrtracker@1")
    unloaded = []
    panels._unload = lambda key, real=panels._unload: (unloaded.append(key), real(key))
    host.strips = [row for row in host.strips if row[0] != "2"]
    panels.strips_changed()
    assert panels.docked_all() == [("toonhq@0", "1")]
    for key in ("toonhq@1", "ttrtracker@1"):              # windows closed, pages freed
        st = panels.state(key)
        assert (st.presentation, st.load) == (S.BACKGROUND, S.UNLOADED)
        assert panels.page_widget(key) is None
    assert sorted(unloaded) == ["toonhq@1", "ttrtracker@1"]
    assert panels.state("toonhq@0").load == S.READY and panels.site_state("toonhq").connected


def test_another_game_in_the_slot_is_another_toon(fake):
    panels = fake(pins={"toonhq": "ready"})
    host = Host()
    panels.set_strip_host(host)
    panels.strips_changed()
    panels.toggle("toonhq", "2")
    host.strips[1] = ("7", "ttr", 1, "")                  # slot 1 is a new game
    panels.strips_changed()
    st = panels.state("toonhq@1")
    assert (st.presentation, st.load) == (S.BACKGROUND, S.UNLOADED)


def test_switching_a_site_off_closes_its_docked_window(fake):
    panels = fake(pins={"toonhq": "ready"})
    panels.toggle("toonhq", "1")
    panels.set_show_on_strips("toonhq", False)
    assert panels.state("toonhq").presentation == S.BACKGROUND


def test_a_not_connected_emblem_docks_the_connect_card_and_loads_nothing(fake):
    panels = fake()
    panels.set_strip_host(Host())
    loads = []
    panels._load = lambda key, real=panels._load: (loads.append(key), real(key))
    panels.toggle("ttrtracker", "1")
    assert panels.docked_all() == [("ttrtracker@0", "1")]
    assert panels.page_view("ttrtracker@0") == S.V_CONNECT
    assert panels.button("ttrtracker", "1") == S.Button(S.B_NOT_CONNECTED, True, True)
    assert loads == []                                    # no third-party page yet
    panels.connect_site("ttrtracker")                     # the card's button
    assert loads == ["ttrtracker@0"] and panels.docked_all() == [("ttrtracker@0", "1")]
    assert panels.page_view("ttrtracker@0") == S.V_LOADING
    assert wait_for(lambda: panels.page_view("ttrtracker@0") == S.V_ALLOW)


def test_settings_connect_pops_the_site_out_loading_then_live(fake):
    panels = fake(pins={"toonhq": "not_connected"})
    panels.connect_site("toonhq")
    panels.pop_out(panels.lead_instance("toonhq"))        # no game open: Toon 1's
    st = panels.state("toonhq@0")
    assert st.connected and st.presentation == S.WINDOW and st.load == S.LOADING
    assert panels.keys() == ["toonhq@0"]                  # nothing else loads
    assert wait_for(lambda: panels.page_view("toonhq@0") == S.V_LIVE)


def test_toon_1s_instance_is_the_lowest_strip_that_draws_the_site(fake):
    panels = fake()
    panels.set_strip_host(Host([("5", "cc", 1, ""), ("6", "ttr", 2, ""), ("7", "ttr", 3, "")]))
    assert panels.lead_instance("toonhq") == "toonhq@1"
    assert panels.lead_instance("ttrtracker") == "ttrtracker@2"     # not on a CC strip
    panels.set_strip_host(Host([]))
    assert panels.lead_instance("ttrtracker") == "ttrtracker@0"


def test_each_instance_says_which_toon_it_is(fake):
    panels = fake()
    panels.set_strip_host(Host())
    assert panels.toon_label("toonhq@0") == "Flossbud"
    assert panels.toon_label("toonhq@1") == "Toon 2"      # no name read yet
    assert panels.toon_label("ttrtracker@5") == "Toon 6"  # no strip
    assert panels.toon_label("toonhq") == "Flossbud"      # a bare site id is Toon 1's


def test_the_allow_card_clears_once_a_window_shows_it(fake):
    panels = fake()
    panels.set_strip_host(Host())
    panels.connect_site("ttrtracker")
    panels.pop_out("ttrtracker@0")
    assert wait_for(lambda: panels.state("ttrtracker@0").load == S.NEEDS_ALLOW)
    assert panels.button_state("ttrtracker", "1") == "popped_out"   # outranks needs you
    assert wait_for(lambda: panels.state("ttrtracker@0").load == S.READY)


def test_a_pinned_allow_card_stays_until_the_player_acts(fake):
    panels = fake(pins={"ttrtracker": "allow"})
    panels.pop_out("ttrtracker")
    QTest.qWait(60)
    assert panels.page_view("ttrtracker") == S.V_ALLOW


def test_disconnect_closes_and_clears_every_instance(fake):
    panels = fake(pins={"toonhq": "ready"})
    panels.set_strip_host(Host())
    panels.toggle("toonhq", "1")
    panels.pop_out("toonhq@1")
    cleared = []
    panels._clear_session = lambda sid, real=panels._clear_session: (cleared.append(sid),
                                                                     real(sid))
    panels.disconnect_site("toonhq")
    assert cleared == ["toonhq"]
    for key in ("toonhq@0", "toonhq@1"):
        st = panels.state(key)
        assert (st.connected, st.account, st.load, st.presentation) == (
            False, None, S.UNLOADED, S.BACKGROUND)
    assert panels.docked_all() == []
    assert panels.button("toonhq", "2") == S.Button(S.B_NOT_CONNECTED, False, True)


def test_pop_out_dock_and_where_dock_goes(fake):
    panels = fake(pins={"toonhq": "ready", "ttrtracker": "ready"})
    host = Host()
    panels.set_strip_host(host)
    raised = []
    panels.raise_requested.connect(raised.append)
    panels.toggle("toonhq", "2")
    panels.pop_out("toonhq@1")
    assert panels.state("toonhq@1").presentation == S.WINDOW and panels.docked_all() == []
    panels.pop_out("toonhq@1")                            # already out: raised
    panels.toggle("toonhq", "2")                          # its emblem: raised too
    assert raised == ["toonhq@1", "toonhq@1"]
    assert panels.can_dock("toonhq@1")
    assert panels.dock("toonhq@1") and panels.docked_all() == [("toonhq@1", "2")]
    panels.pop_out("toonhq@1")
    host.strips = [("1", "ttr", 0, ""), ("3", "cc", 2, "")]   # its toon's strip is gone
    assert not panels.can_dock("toonhq@1") and not panels.dock("toonhq@1")
    panels.pop_out("ttrtracker@2")
    assert not panels.can_dock("ttrtracker@2")            # a CC strip does not draw it
    panels.pop_out("toonhq@0")
    panels.set_show_on_strips("toonhq", False)
    assert not panels.can_dock("toonhq@0")


def test_several_windows_pop_out_at_once(fake):
    panels = fake(pins={"toonhq": "ready", "ttrtracker": "ready"})
    panels.set_strip_host(Host())
    for key in ("toonhq@0", "toonhq@1", "ttrtracker@0"):
        panels.pop_out(key)
    assert [panels.state(k).presentation for k in ("toonhq@0", "toonhq@1", "ttrtracker@0")] \
        == [S.WINDOW] * 3
    panels.close_window("toonhq@1")
    assert panels.state("toonhq@1").presentation == S.BACKGROUND
    assert panels.state("toonhq@0").presentation == S.WINDOW


def test_closing_a_window_leaves_the_instance_in_the_background(fake):
    panels = fake(pins={"toonhq": "ready"})
    panels.set_strip_host(Host())
    panels.pop_out("toonhq@0")
    panels.close_window("toonhq@0")
    st = panels.state("toonhq@0")
    assert st.presentation == S.BACKGROUND and st.load == S.READY and st.connected


def test_closing_the_window_of_a_toon_with_no_game_unloads_it(fake):
    panels = fake(pins={"toonhq": "not_connected"})
    panels.connect_site("toonhq")
    panels.pop_out("toonhq@0")                            # Settings, no game open
    assert panels.state("toonhq@0").load == S.LOADING
    panels.close_window("toonhq@0")
    assert panels.state("toonhq@0").load == S.UNLOADED
    assert panels.page_widget("toonhq@0") is None


def test_try_again_only_once_switched_on(fake):
    panels = fake(pins={"toonhq": "error", "ttrtracker": "not_connected"})
    assert panels.state("toonhq@0").load == S.ERROR
    panels.retry("ttrtracker@0")
    assert panels.state("ttrtracker@0").load == S.UNLOADED
    panels.retry("toonhq@1")
    assert panels.state("toonhq@1").load == S.LOADING
    assert panels.state("toonhq@0").load == S.ERROR       # the other toon's is its own


def test_window_places_are_checked_and_saved_per_toon(qapp):
    sm = Settings()
    panels = WebPanels(sm)
    panels.set_window_geometry("toonhq@1", (10, 20, 500, 600))
    panels.set_window_geometry("toonhq@1", (10, 20, 0, 600))     # not a window: ignored
    panels.set_window_geometry("toonhq@1", "nonsense")
    assert panels.state("toonhq@1").window_geometry == (10, 20, 500, 600)
    assert panels.state("toonhq@0").window_geometry is None         # one place per toon
    saved = sm.values[sk.WEB_PANELS_SITES]["toonhq"]
    assert saved["windows"] == {"1": [10, 20, 500, 600]}
    again = WebPanels(sm)                                           # next start
    assert again.state("toonhq@1").window_geometry == (10, 20, 500, 600)


def test_a_window_place_saved_before_instances_is_toon_1s(qapp):
    sm = Settings(**{sk.WEB_PANELS_SITES: {"toonhq": {"connected": True,
                                                      "window_geometry": [5, 6, 400, 500]}}})
    panels = WebPanels(sm)
    assert panels.state("toonhq@0").window_geometry == (5, 6, 400, 500)
    assert panels.state("toonhq@1").window_geometry is None


def test_open_in_browser_uses_the_page_address(fake, monkeypatch):
    opened = []
    monkeypatch.setattr("utils.webpanels.panels.open_url", lambda url: opened.append(url) or True)
    panels = fake(pins={"toonhq": "ready"})
    assert panels.open_in_browser("toonhq@1")
    page = panels.page_widget("toonhq@1")
    page.set_path("/invasions/")
    assert panels.open_in_browser("toonhq@1")
    assert panels.open_in_browser("toonhq@0")             # another toon's page
    assert opened == ["https://toonhq.org/groups/", "https://toonhq.org/invasions/",
                      "https://toonhq.org/groups/"]


def test_open_in_browser_hands_the_shell_the_encoded_address(fake, monkeypatch):
    """The page address is kept decoded for the address line; the link
    handed to the desktop shell is encoded (security audit, S1 check, P3)."""
    from utils.webpanels import panels as panels_mod
    handed = []
    monkeypatch.setattr(panels_mod, "open_url", lambda t: handed.append(t) or True)
    panels = fake(pins={"toonhq": "ready"})
    panels.page_widget("toonhq@1").set_path('/a" --flag b')
    assert panels.page_url("toonhq@1") == 'https://toonhq.org/a%22 --flag b'
    assert panels.open_in_browser("toonhq@1")
    assert handed == ["https://toonhq.org/a%22%20--flag%20b"]


def test_open_in_browser_opens_only_a_web_address(fake, monkeypatch):
    from utils.webpanels import panels as panels_mod
    handed = []
    monkeypatch.setattr(panels_mod, "open_url", lambda t: handed.append(t) or True)
    panels = fake(pins={"toonhq": "ready"})
    panels.page_widget("toonhq@1")
    monkeypatch.setattr(type(panels), "page_url", lambda self, key: "file:///C:/Windows/notepad.exe")
    assert panels.open_in_browser("toonhq@1") is False
    assert handed == []


def test_the_fake_page_lives_from_the_first_load_until_disconnect(fake):
    import shiboken6
    panels = fake(pins={"toonhq": "ready"})
    panels.set_strip_host(Host())
    assert panels.page_widget("ttrtracker@0") is None       # not switched on: no page
    page = panels.page_widget("toonhq@0")
    assert page is not None and panels.page_widget("toonhq@0") is page
    other = panels.page_widget("toonhq@1")
    assert other is not None and other is not page          # one page per toon
    seen = []
    page.urlChanged.connect(lambda url: seen.append(url.toString()))
    page.links[1].click()
    assert panels.page_url("toonhq@0") == "https://toonhq.org/invasions/"
    assert panels.page_url("toonhq@1") == "https://toonhq.org/groups/"
    assert seen == ["https://toonhq.org/invasions/"]
    panels.disconnect_site("toonhq")                        # deleted, as the engine does
    assert not shiboken6.isValid(page) and not shiboken6.isValid(other)
    assert panels.page_widget("toonhq@0") is None
    assert panels.page_url("toonhq@0") == "https://toonhq.org/groups/"
    panels.connect_site("toonhq")
    panels.toggle("toonhq", "1")                            # the next load makes a new one
    assert panels.page_widget("toonhq@0") is not None


def test_the_fake_saves_only_the_switches(fake):
    sm = Settings()
    panels = fake(sm, pins={"toonhq": "ready"})
    panels.set_strip_host(Host())
    panels.disconnect_site("toonhq")
    panels.toggle("toonhq", "1")
    assert sk.WEB_PANELS_SITES not in sm.values
    panels.set_show_on_strips("ttrtracker", False)
    saved = sm.values[sk.WEB_PANELS_SITES]
    assert saved == {"ttrtracker": {"show_on_strips": False, "connected": False,
                                    "account": None, "panel_size": [380, 500],
                                    "windows": {}}}
    seen = []
    panels.options_changed.connect(lambda: seen.append(1))
    panels.set_preload(False)
    panels.set_close_on_click_away(False)
    assert sm.values[sk.WEB_PANELS_PRELOAD] is False
    assert sm.values[sk.WEB_PANELS_CLOSE_ON_CLICK_AWAY] is False
    assert not panels.preload() and not panels.close_on_click_away() and len(seen) == 2


def test_every_change_is_signalled_per_instance_and_per_site(fake):
    panels = fake(pins={"toonhq": "ready", "ttrtracker": "ready"})
    panels.set_strip_host(Host())
    seen, sites = [], []
    panels.changed.connect(seen.append)
    panels.site_changed.connect(sites.append)
    panels.toggle("toonhq", "1")
    panels.toggle("ttrtracker", "1")
    panels.toggle("toonhq", "2")
    assert seen == ["toonhq@0", "toonhq@0", "ttrtracker@0", "toonhq@1"]  # docked, swapped
    assert sites == []
    panels.set_show_on_strips("toonhq", False)            # a site's: each instance too
    assert sites == ["toonhq"]
    assert seen[4:] == ["toonhq@0", "toonhq@1",  # setting change
                        "toonhq@0", "toonhq@1", "toonhq@1"]  # unload, undock, unload


def test_the_anchor_and_the_strips_come_from_the_strip_host(fake):
    panels = fake()
    assert panels.anchor_rect("toonhq", "1") is None and panels.strips() == []
    host = Host()
    panels.set_strip_host(host)
    assert panels.anchor_rect("toonhq", 1) == QRect(100, 50, 28, 28)
    assert panels.anchor_rect("ttrtracker", "3") is None    # not on a CC strip
    assert [s[:4] for s in panels.strips()] == [("1", "ttr", 0, "Flossbud"), ("2", "ttr", 1, ""),
                                                ("3", "cc", 2, "")]
    assert panels.key_for("toonhq", "3") == "toonhq@2" and panels.key_for("toonhq", "9") is None
    panels.set_strip_host(Host([("8", "ttr"), ("9", "cc")]))     # no slots: their order
    assert [(s.window_id, s.slot) for s in panels.strips()] == [("8", 0), ("9", 1)]
    panels.release_strip_host(Host())                       # not the one: kept
    assert panels.strip_host() is not None
    panels.set_strip_host(host)
    panels.release_strip_host(host)
    assert panels.anchor_rect("toonhq", "1") is None


def test_a_toon_keeps_its_copy_when_an_earlier_game_closes(fake):
    """Session slots move up when a game closes. A strip's seat does not: the
    second toon's open page and window stay its own."""
    panels = fake()
    host = Host([("1", "ttr", 0, "Flossbud"), ("2", "ttr", 1, "Hector")])
    panels.set_strip_host(host)
    panels.connect_site("toonhq")
    panels.strips_changed()
    hector = panels.key_for("toonhq", "2")
    assert hector == "toonhq@1"
    panels.toggle("toonhq", "2")
    assert panels.docked_on("2") == hector

    host.strips = [("2", "ttr", 0, "Hector")]              # Flossbud's game closed
    panels.strips_changed()
    assert panels.key_for("toonhq", "2") == hector         # not Flossbud's copy
    assert panels.docked_on("2") == hector                 # and its window stays
    assert panels.toon_label(hector) == "Hector"
    assert panels.lead_instance("toonhq") == hector

    host.strips = [("2", "ttr", 0, "Hector"), ("7", "ttr", 1, "")]   # a game starts
    panels.strips_changed()
    assert panels.key_for("toonhq", "7") == "toonhq@0"     # the free seat
    assert panels.toon_label("toonhq@0") == "Toon 2"       # named by its place
    assert panels.key_for("toonhq", "2") == hector

# ── instances: loading, and the game ports ─────────────────────────────────────

def test_preload_loads_one_instance_per_strip_and_none_without(fake):
    panels = fake()
    panels.connect_site("ttrtracker")
    panels.start()
    assert panels.keys() == []                              # no game: nothing loads
    panels.set_strip_host(Host())
    panels.strips_changed()
    assert panels.keys() == ["toonhq@0", "toonhq@1", "toonhq@2",
                             "ttrtracker@0", "ttrtracker@1"]   # none for the CC strip
    assert all(panels.state(k).load == S.LOADING for k in panels.keys())


def test_a_bare_site_id_is_toon_1s_instance(fake):
    panels = fake(pins={"toonhq": "ready"})
    panels._update("toonhq", load=S.ERROR)
    assert panels.state("toonhq@0").load == S.ERROR and panels.keys() == ["toonhq@0"]
    panels._update("ttrtracker", connected=True, load=S.LOADING)   # the engine at start
    assert panels.site_state("ttrtracker").connected
    assert panels.state("ttrtracker@0").load == S.LOADING
    assert panels.state("toonhq") == panels.state("toonhq@0")


def test_the_engine_is_told_each_toons_game_port(fake):
    ports = {"1": 1547}
    panels = fake(port_map=lambda: dict(ports))
    host = Host()
    panels.set_strip_host(host)
    panels.start()
    panels.strips_changed()
    # Loaded with the port known: the engine read it as it loaded (not told again).
    assert panels.game_port("toonhq@0") == 1547 and panels.game_port("toonhq@1") is None
    assert panels.ports_told == []
    ports["2"] = 1548                                       # the map learns toon 2's game
    panels._refresh_ports()
    assert panels.ports_told == [("toonhq@1", 1548)]
    panels._refresh_ports()                                 # no change: nothing told
    assert panels.ports_told == [("toonhq@1", 1548)]
    assert panels.game_port("toonhq@5") is None and panels.game_port("nonsense") is None


def test_a_known_port_holds_while_the_strip_lives(fake):
    ports = {"1": 1547}
    panels = fake(port_map=lambda: dict(ports))
    host = Host()
    panels.set_strip_host(host)
    panels.strips_changed()
    assert panels.game_port("toonhq@0") == 1547
    ports.clear()                                           # the map was cleared
    assert panels.game_port("toonhq@0") == 1547
    ports["2"] = 1547                                       # that port is another game's now
    assert panels.game_port("toonhq@1") == 1547 and panels.game_port("toonhq@0") is None
    host.strips = [row for row in host.strips if row[0] != "2"]
    panels.strips_changed()
    ports.clear()
    host.strips.append(("2", "ttr", 1, ""))                 # a strip again: forgotten
    panels.strips_changed()
    assert panels.game_port("toonhq@1") is None


def test_a_tracker_loads_after_its_port_is_known(fake):
    ports = {"1": 1547}
    panels = fake(port_map=lambda: dict(ports))
    panels.connect_site("ttrtracker")
    seen = []
    panels._load = lambda key, real=panels._load: (seen.append((key, panels.game_port(key))),
                                                  real(key))
    panels.set_strip_host(Host([("1", "ttr", 0, "")]))
    panels.start()
    panels.strips_changed()
    assert ("ttrtracker@0", 1547) in seen


def test_a_scan_runs_only_for_a_strip_with_no_port(fake):
    ports = {"1": 1547}
    scans = []
    done = threading.Event()
    panels = fake(port_map=lambda: dict(ports),
                  port_scan=lambda wids: (scans.append(sorted(wids)), done.set()))
    panels.set_strip_host(Host([("1", "ttr", 0, "")]))
    panels.strips_changed()
    assert scans == []                                      # every strip has its port
    panels.set_strip_host(Host([("1", "ttr", 0, ""), ("2", "ttr", 1, "")]))
    panels.strips_changed()
    assert done.wait(2) and scans == [["1", "2"]]


# ── Big Brain Town: a site with no sign-in ─────────────────────────────────

BBT = "bigbraintown"


def test_a_site_with_no_sign_in_is_always_connected_and_starts_off_the_strips():
    assert S.from_saved(None, BBT) == S.SiteState(show_on_strips=False, connected=True,
                                                  panel_size=(540, 648))
    st = S.from_saved({"show_on_strips": True, "connected": False, "account": "x",
                       "panel_size": [400, 400]}, BBT)
    assert (st.show_on_strips, st.connected, st.account, st.panel_size) == \
        (True, True, None, (400, 400))
    assert S.from_saved({"show_on_strips": 1}, BBT).show_on_strips is False   # only true shows
    # The others keep their rule: only an explicit false hides them.
    assert S.from_saved({"show_on_strips": 1}, "toonhq").show_on_strips is True
    assert S.from_saved(None, "toonhq").panel_size == S.PANEL_SIZE_DEFAULT


def test_no_sign_in_never_shows_connect_or_greys_its_emblem(fake):
    panels = fake(pins={BBT: "not_connected"})          # a pin cannot disconnect it
    panels.set_show_on_strips(BBT, True)
    panels.set_strip_host(Host())
    assert panels.site_state(BBT).connected
    assert panels.button(BBT, "1") == S.Button(S.B_READY, False, False)
    assert panels.page_view(BBT) != S.V_CONNECT


def test_disconnect_does_nothing_to_a_site_with_no_sign_in(fake):
    panels = fake(pins={BBT: "ready"})
    panels.set_show_on_strips(BBT, True)
    panels.set_strip_host(Host())
    panels.toggle(BBT, "1")
    cleared = []
    panels._clear_session = cleared.append
    panels.disconnect_site(BBT)
    panels._update_site(BBT, connected=False, account="x")    # nor any other path
    assert panels.site_state(BBT).connected and panels.site_state(BBT).account is None
    assert cleared == [] and panels.docked_all() == [("bigbraintown@0", "1")]


def test_no_sign_in_site_draws_on_rewritten_strips_once_switched_on(fake):
    panels = fake()
    assert panels.strip_sites("ttr") == ("toonhq", "ttrtracker")    # off until chosen
    panels.set_show_on_strips(BBT, True)
    assert panels.strip_sites("ttr") == ("toonhq", "ttrtracker", BBT)
    assert panels.strip_sites("cc") == ("toonhq",)                   # Rewritten only


def test_no_sign_in_site_preloads_only_while_on_the_strips(fake):
    panels = fake()
    panels.set_strip_host(Host())
    panels.start()
    panels.strips_changed()
    assert panels.state("bigbraintown@0").load == S.UNLOADED       # not chosen: no page
    panels.set_show_on_strips(BBT, True)                           # switched on: loads
    assert panels.state("bigbraintown@0").load == S.LOADING
    assert panels.state("bigbraintown@1").load == S.LOADING
    assert panels.state("bigbraintown@2").load == S.UNLOADED       # a Clash strip
    assert wait_for(lambda: panels.state("bigbraintown@0").load == S.READY)
    panels.pop_out("bigbraintown@1")
    panels.set_show_on_strips(BBT, False)                          # off: pages freed
    assert panels.state("bigbraintown@0").load == S.UNLOADED
    assert panels.state("bigbraintown@1").presentation == S.BACKGROUND
    assert panels.state("bigbraintown@1").load == S.UNLOADED


@pytest.mark.parametrize("preload", [False, True])
def test_hidden_sign_in_site_saved_place_never_opens_a_window_or_loads(fake, preload):
    saved = S.to_saved(S.SiteState(connected=True, show_on_strips=False),
                       {0: (5, 6, 400, 500)})
    panels = fake(Settings(**{sk.WEB_PANELS_PRELOAD: preload,
                              sk.WEB_PANELS_SITES: {"toonhq": saved}}))
    panels.start()
    host = Host([])
    panels.set_strip_host(host)
    panels.strips_changed()
    host.strips = Host().strips
    panels.strips_changed()
    assert panels.state("toonhq").window_geometry == (5, 6, 400, 500)
    assert panels.state("toonhq").presentation == S.BACKGROUND
    assert not panels._pages and not panels._pending
    panels.load("toonhq@0")
    panels.retry("toonhq@1")
    panels.toggle("toonhq", "1")  # a late click from the hidden strip
    assert not panels._pages and not panels._pending and not panels.docked_all()
    panels.set_show_on_strips("toonhq", True)
    assert set(panels._pages) == ({"toonhq@0", "toonhq@1", "toonhq@2"} if preload else set())


@pytest.mark.parametrize("preload", [False, True])
def test_hidden_sign_in_page_exists_only_while_its_window_is_open(fake, preload):
    import shiboken6
    panels = fake(Settings(**{sk.WEB_PANELS_PRELOAD: preload}), load_ms=5000)
    panels.set_strip_host(Host())
    panels.start()
    panels._update_site("toonhq", account="player")
    panels.toggle("toonhq", "1")
    panels.pop_out("toonhq@1")
    panels.load("toonhq@2")
    panels.load("toonhq@7")  # no strip for this instance
    pages = dict(panels._pages)
    assert len(pages) == 4
    panels.set_show_on_strips("toonhq", False)
    assert not panels.docked_all()
    assert panels.site_state("toonhq").connected and panels.site_state("toonhq").account == "player"
    assert not panels.can_dock("toonhq@1")
    assert panels.state("toonhq@1").presentation == S.WINDOW
    assert panels._pages == {"toonhq@1": pages["toonhq@1"]}
    for key, page in pages.items():
        if key != "toonhq@1":
            assert not shiboken6.isValid(page) and panels.state(key).load == S.UNLOADED
            assert key not in panels._pending and not panels._timers[key].isActive()
    panels.close_window("toonhq@1")
    assert not panels._pages and not panels._pending and not panels._timers["toonhq@1"].isActive()
    panels.strips_changed()
    assert not panels._pages and not panels._pending


def test_hidden_site_connect_loads_only_the_open_window_and_setup_is_borrowed(fake):
    from utils.webpanels.panels import setup_key
    from utils.widgets.launchpad.integrations import toggle_connection
    panels = fake()
    panels.set_show_on_strips("ttrtracker", False)
    panels.set_strip_host(Host())
    panels.start()
    panels.pop_out("ttrtracker@0")
    assert panels.page_view("ttrtracker@0") == S.V_CONNECT and not panels.can_dock("ttrtracker@0")
    assert panels.page_widget("ttrtracker@0") is None
    panels.close_window("ttrtracker@0")
    toggle_connection(panels, "ttrtracker")
    shown = panels.lead_instance("ttrtracker")
    assert panels.state(shown).presentation == S.WINDOW
    assert [k for k in panels._pages if k.startswith("ttrtracker")] == [shown]
    panels.close_window(shown)
    step = setup_key("ttrtracker")
    panels.load(step)
    assert panels.page_widget(step) is not None
    panels.close_window(step)
    panels.retry(step)
    assert not any(k.startswith("ttrtracker") for k in panels._pages)


def test_big_brain_town_off_clears_all_pages_timers_and_refuses_opens(fake):
    from utils.webpanels.panels import setup_key
    import shiboken6

    panels = fake(load_ms=5000)
    panels.set_strip_host(Host())
    panels.start()
    panels.set_show_on_strips(BBT, True)
    panels.pop_out(BBT)
    panels.toggle(BBT, "2")
    pages = [panels.page_widget(k) for k in panels.keys(BBT)]
    cleared = []
    clear = panels._clear_session

    def record(sid):
        cleared.append(sid)
        clear(sid)

    panels._clear_session = record
    panels.set_show_on_strips(BBT, False)
    assert cleared == [BBT]
    assert len(pages) == 2 and not any(shiboken6.isValid(page) for page in pages)
    panels.pop_out(BBT)
    panels.toggle(BBT, "1")
    panels.load(setup_key(BBT))
    panels.retry(BBT)
    panels.connect_site(BBT)
    panels.strips_changed()
    for key in panels.keys(BBT):
        assert panels.state(key).presentation == S.BACKGROUND
        assert panels.state(key).load == S.UNLOADED and panels.page_widget(key) is None
        assert key not in panels._pending and not panels._timers[key].isActive()
    assert panels.page_widget("toonhq") is not None
    panels.set_show_on_strips(BBT, True)
    assert panels.page_widget(BBT) is not None


@pytest.mark.parametrize("busy", [False, True])
def test_big_brain_town_off_erases_only_its_folder_and_retries_before_reuse(qapp, tmp_path, monkeypatch, busy):
    # A cold restart has no browser workers still targeting the old path.
    from utils.webpanels.profile_folders import ProfileFolders
    from types import SimpleNamespace
    from utils.webpanels import engine_qt as engine

    monkeypatch.setattr(engine, "config_dir", lambda: str(tmp_path))
    core = SimpleNamespace(qWebEngineChromiumVersion=lambda: "unused")
    settings = Settings()
    panels = engine.QtWebPanels(settings, None, core, None, None)
    panels.set_show_on_strips(BBT, True)
    root = tmp_path / "web-panels"
    for sid in (BBT, "toonhq"):
        folder = root / sid
        folder.mkdir(parents=True)
        (folder / "store").write_text("test")
    marker = root / (BBT + ".disconnect")
    with monkeypatch.context() as m:
        if busy:
            def refuse(*args, **kwargs):
                raise PermissionError("busy")
            m.setattr(engine.shutil, "rmtree", refuse)
            m.setattr(engine.time, "sleep", lambda _: None)
        panels.set_show_on_strips(BBT, False)
    assert marker.exists()
    assert (root / BBT).exists() == busy
    panels.shutdown()
    monkeypatch.setattr(engine, "_FOLDERS", ProfileFolders())
    restarted = engine.QtWebPanels(settings, None, core, None, None)
    assert not (root / BBT).exists() and not marker.exists()
    assert (root / "toonhq" / "store").read_text() == "test"
    assert not restarted.site_state(BBT).show_on_strips and not restarted._tabs
    restarted.shutdown()


def test_tracker_browser_button_only_hands_out_home_even_in_setup(fake, monkeypatch):
    from utils.webpanels import panels as panels_mod
    handed = []
    monkeypatch.setattr(panels_mod, "open_url", lambda t: handed.append(t) or True)
    panels = fake(pins={"ttrtracker": "ready"})
    for key in ("ttrtracker@0", "ttrtracker@1", panels_mod.setup_key("ttrtracker")):
        for address in ("https://discord.com/login?redirect_to=private",
                        "https://hjiywpgsjgjcbdssanko.supabase.co/auth/v1/callback?code=private",
                        "https://ttrtracker.com/?signin=private#access_token=private"):
            monkeypatch.setattr(panels, "page_url", lambda key: address)
            assert panels.open_in_browser(key)
            assert handed.pop() == "https://ttrtracker.com/"
