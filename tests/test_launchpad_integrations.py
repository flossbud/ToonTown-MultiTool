"""Settings › Integrations (web panels handoff, section 6): where the card
sits, its copy, and that every control goes through the web panels
controller."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from utils import settings_keys as sk
from utils.webpanels import state as S
from utils.webpanels.panels import FakeWebPanels, WebPanels
from utils.webpanels.sites import site
from utils.widgets.launchpad import integrations as I
from utils.widgets.launchpad.settings_sheet import SettingsSheet


class _Settings:
    def __init__(self, data=None):
        self.data = dict(data or {})

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value

    def on_change(self, cb):
        pass


@pytest.fixture
def quiet(monkeypatch):
    import utils.widgets.settings_rows as sr
    monkeypatch.setattr(sr, "find_engine_path", lambda: None)
    monkeypatch.setattr(sr, "find_cc_engine_path", lambda: None)
    monkeypatch.setattr(sr, "discover_cc_installs", lambda: [])
    monkeypatch.setattr("services.cc_login_service.discover_cc_installs", lambda: [])
    import utils.motion as motion
    monkeypatch.setattr(motion, "is_reduced", lambda: True)


@pytest.fixture
def panels(qapp):
    made = []

    def _panels(sm=None, **pins):
        p = FakeWebPanels(sm or _Settings(), pins=pins, load_ms=10_000)
        made.append(p)
        return p

    yield _panels
    for p in made:
        p.shutdown()


def _plain(text):
    from PySide6.QtGui import QTextDocument
    doc = QTextDocument()
    doc.setHtml(text)
    return doc.toPlainText()


# ── on the sheet ────────────────────────────────────────────────────────────

def test_the_card_comes_after_float_strips_and_before_app(qapp, quiet, panels):
    sheet = SettingsSheet(_Settings(), is_dark=True, web_panels=panels())
    order = list(sheet._cards)
    assert order.index("strips") + 1 == order.index("integrations")
    assert order.index("integrations") < order.index("app")
    card = sheet._cards["integrations"]
    assert card.title_label.text() == "Integrations"
    assert card.meta_label.text() == "Sites that open from the strip"
    assert not card.isHidden()


def test_no_controller_or_no_engine_means_no_card(qapp, quiet):
    assert "integrations" not in SettingsSheet(_Settings(), is_dark=True)._cards
    sheet = SettingsSheet(_Settings(), is_dark=True, web_panels=WebPanels(_Settings()))
    assert sheet._cards["integrations"].isHidden()


def test_the_sheet_still_themes_with_the_card(qapp, quiet, panels):
    sheet = SettingsSheet(_Settings(), is_dark=True, web_panels=panels())
    sheet.apply_theme(False)
    sheet.apply_theme(True)


# ── the card ────────────────────────────────────────────────────────────────

def _card(p):
    return I.IntegrationsCard(p, is_dark=True)


def test_rows_and_exact_copy(qapp, panels):
    card = _card(panels())
    titles = [r.label_widget.text() for r in card.rows() if hasattr(r, "label_widget")]
    assert titles == ["ToonHQ", "TTR Tracker", "Load when a game starts",
                      "Close when I click away"]
    assert card.preload_row.helper_widget.text() == (
        "Sites load in the background, so sign-in and in-game prompts happen once, "
        "up front, and the window opens instantly.")
    assert card.click_away_row.helper_widget.text() == (
        "Off keeps the window open until you press Esc or its close button.")
    assert card.footer.text() == "The switch on each row shows or hides that button on every strip."
    assert card.rows()[-1] is card.footer


def test_subtitles():
    hq, tk = site("toonhq"), site("ttrtracker")
    on = S.SiteState(connected=True, account="flossbud")
    assert _plain(I.subtitle_html(hq, on)) == "Connected as flossbud · toonhq.org"
    assert "<b" in I.subtitle_html(hq, on)
    assert _plain(I.subtitle_html(hq, on.with_(account=None))) == "Connected · toonhq.org"
    assert I.subtitle_html(hq, S.SiteState()) == "Not connected · toonhq.org"
    assert I.subtitle_html(tk, S.SiteState()) == (
        "Not connected · ttrtracker.com · Toontown Rewritten only")
    sneaky = on.with_(account="<i>x</i>")
    assert "<i>" not in I.subtitle_html(hq, sneaky)
    assert _plain(I.subtitle_html(hq, sneaky)) == "Connected as <i>x</i> · toonhq.org"


def test_a_row_shows_the_connection(qapp, panels):
    card = _card(panels(toonhq="ready", ttrtracker="not_connected"))
    hq, tk = card.site_rows["toonhq"], card.site_rows["ttrtracker"]
    assert hq.pill.text() == "Disconnect" and not hq.pill.is_primary()
    assert not hq.emblem.is_grey()
    # The site's account is not read: "connected" means switched on.
    assert _plain(hq.helper_widget.text()) == "Connected · toonhq.org"
    assert tk.pill.text() == "Connect" and tk.pill.is_primary()
    assert tk.emblem.is_grey()


def test_connect_and_disconnect_go_through_the_controller(qapp, panels):
    p = panels(toonhq="ready", ttrtracker="not_connected")
    card = _card(p)
    QTest.mouseClick(card.site_rows["ttrtracker"].pill, Qt.LeftButton)
    st = p.state("ttrtracker")
    # The pill is the opt-in: switched on and popped out, loading, no
    # second confirmation on a Connect card.
    assert st.connected and (st.presentation, st.load) == (S.WINDOW, S.LOADING)
    assert p.page_view("ttrtracker") == S.V_LOADING
    row = card.site_rows["ttrtracker"]
    assert row.pill.text() == "Disconnect" and not row.emblem.is_grey()
    QTest.mouseClick(card.site_rows["toonhq"].pill, Qt.LeftButton)
    assert not p.state("toonhq").connected
    assert card.site_rows["toonhq"].pill.text() == "Connect"


class _Strips:
    """Strips as (window id, game, session slot, toon name): a Corporate
    Clash toon in slot 0, Toontown Rewritten toons after it."""

    def order(self):
        return [("5", "cc", 0, "Moe"), ("6", "ttr", 1, "Hector"), ("7", "ttr", 2, "")]

    def anchor_rect(self, site_id, strip):
        return None

    def surface(self, strip):
        return None


def test_connect_opens_toon_1s_instance_and_the_row_follows_the_site(qapp, panels):
    p = panels(toonhq="ready", ttrtracker="not_connected")
    p.set_strip_host(_Strips())
    card = _card(p)
    QTest.mouseClick(card.site_rows["ttrtracker"].pill, Qt.LeftButton)
    # Toon 1 for TTR Tracker: the lowest strip that draws it (not a CC one).
    assert p.state("ttrtracker@1").presentation == S.WINDOW
    assert p.state("ttrtracker@0").presentation == S.BACKGROUND
    assert p.state("ttrtracker@2").presentation == S.BACKGROUND
    p.disconnect_site("ttrtracker")                # elsewhere: the row follows
    assert card.site_rows["ttrtracker"].pill.text() == "Connect"
    assert p.state("ttrtracker@1").presentation == S.BACKGROUND


def test_the_row_switch_shows_or_hides_the_button_on_every_strip(qapp, panels):
    sm = _Settings()
    p = panels(sm)
    card = _card(p)
    switch = card.site_rows["toonhq"].switch
    assert switch.isChecked()
    switch.setChecked(False)
    assert p.strip_sites("ttr") == ("ttrtracker",) and p.strip_sites("cc") == ()
    assert sm.data[sk.WEB_PANELS_SITES]["toonhq"]["show_on_strips"] is False
    p.set_show_on_strips("toonhq", True)                 # changed elsewhere: follows
    assert switch.isChecked()


def test_the_app_wide_switches(qapp, panels):
    sm = _Settings({sk.WEB_PANELS_CLOSE_ON_CLICK_AWAY: False})
    p = panels(sm)
    card = _card(p)
    assert card.preload_toggle.isChecked() and not card.click_away_toggle.isChecked()
    card.preload_toggle.setChecked(False)
    card.click_away_toggle.setChecked(True)
    assert sm.data[sk.WEB_PANELS_PRELOAD] is False
    assert sm.data[sk.WEB_PANELS_CLOSE_ON_CLICK_AWAY] is True


def test_switches_are_the_pink_pair(qapp, panels):
    card = _card(panels())
    switch = card.site_rows["toonhq"].switch
    assert (switch._track_on, switch._border_on) == (I.COLOR, I.BORDER) == ("#b03064", "#d4548a")
    assert card.color() == "#b03064"


def test_the_emblem_greys_when_not_connected(qapp, panels):
    card = _card(panels(toonhq="ready", ttrtracker="not_connected"))
    hq = card.site_rows["toonhq"].emblem.grab().toImage()
    tk = card.site_rows["ttrtracker"].emblem.grab().toImage()

    def spread(image):
        c = image.pixelColor(image.width() // 2, image.height() // 2)
        return max(c.red(), c.green(), c.blue()) - min(c.red(), c.green(), c.blue())

    assert spread(tk) <= 3 < spread(hq)


def test_a_light_sheet_gets_light_pills_from_the_start(qapp, panels):
    card = I.IntegrationsCard(panels(toonhq="ready"), is_dark=False)
    pill = card.site_rows["toonhq"].pill
    assert "color: #ffffff" not in pill.styleSheet()
    card.apply_theme(True)
    assert "color: #ffffff" in pill.styleSheet()
