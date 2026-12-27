"""Web panels: the windows (handoff sections 2, 3 and 5). The docked card
and its page-area cards, the popped-out window, the focus rules per
platform, and the presenter that keeps them in step with the controller,
on real strips."""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from types import SimpleNamespace

import pytest
import shiboken6
from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QRegion
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from utils.widget_text import tooltip_words
from services.toon_session_fake import DEMO_KEYSET_IDS, FakeToonSession
from utils import settings_keys as sk
from utils.overlay import key_session
from utils.overlay.backend import OverlayBackend
from utils.strips import tokens
from utils.strips.attach import AttachStrategy
from utils.strips.controller import StripController
from utils.strips.follow import StripFollower
from utils.webpanels import focus as F
from utils.webpanels import glyphs as G
from utils.webpanels import presenter as P
from utils.webpanels import state as S
from utils.webpanels.panels import FakeWebPanels, WebPanels
from utils.webpanels.presenter import WebPanelsPresenter, create_presenter
from utils.webpanels.sites import site
from utils.webpanels.window import (CardView, DockedCard, ElidedLabel, LoadingBar,
                                    PoppedWindow, address_line, back_key_for)

WIDS = ["101", "102", "103", "104"]      # 103 is Moe, the Corporate Clash toon
MAGENTA = QColor(255, 0, 255)


class Settings:
    def __init__(self, **values):
        self.values = dict(values)

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value

    def on_change(self, cb):
        pass


def settle():
    for _ in range(6):
        QApplication.processEvents()


def close(a, b, tolerance=12):
    b = QColor(b)
    return (abs(a.red() - b.red()) <= tolerance and abs(a.green() - b.green()) <= tolerance
            and abs(a.blue() - b.blue()) <= tolerance)


# ── pieces ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("url, line", [
    ("https://toonhq.org/groups/", "toonhq.org/groups"),
    ("https://ttrtracker.com/", "ttrtracker.com"),
    ("https://ttrtracker.com/tracker/?toon=2#fragment", "ttrtracker.com/tracker"),
    ("", ""),
    ("not a url", "not a url"),
])
def test_the_address_line_drops_the_scheme_and_the_trailing_slash(url, line):
    assert address_line(url) == line


def test_a_long_address_ends_in_an_ellipsis_and_keeps_the_rest_in_its_tooltip(qapp):
    label = ElidedLabel(10, "#8cc2ff")
    label.show()
    label.resize(60, 16)
    label.set_full_text("toonhq.org/groups/a-very-long-path/that-goes-on")
    assert label.text().endswith("…") and len(label.text()) < 30
    assert tooltip_words(label) == "toonhq.org/groups/a-very-long-path/that-goes-on"
    label.resize(600, 16)
    assert label.text() == label.full_text()


@pytest.mark.parametrize("site_id, view, texts", [
    ("toonhq", S.V_CONNECT, [
        "Connect ToonHQ",
        "Sign in once on toonhq.org. After that, groups open here from any toon's strip.",
        "Sign in on toonhq.org", "Not now",
        "You sign in on the site itself, inside this window."]),
    ("ttrtracker", S.V_CONNECT, [
        "Connect TTR Tracker",
        "Sign in once on ttrtracker.com. After that, your tracker opens here from any "
        "toon's strip.",
        "Sign in on ttrtracker.com", "Not now",
        "You sign in on the site itself, inside this window."]),
    ("toonhq", S.V_LOADING, ["Loading toonhq.org"]),
    ("ttrtracker", S.V_ERROR, [
        "Can't reach ttrtracker.com",
        "Check your connection, or open the site in your browser.",
        "Try again", "Open in browser"]),
    # The reduced Allow card: title, body and footnote, no per-toon rows.
    ("ttrtracker", S.V_ALLOW, [
        "Allow TTR Tracker in game",
        "Toontown Rewritten asks before it shares toon info. Click Allow on the prompt "
        "in each game window.",
        "MultiTool asks the same way, so expect two prompts per toon."]),
])
def test_the_page_area_cards_say_exactly_this(qapp, site_id, view, texts):
    card = CardView(site(site_id), view)
    assert card.plain_texts() == texts


def test_the_loading_bar_slides_unless_motion_is_reduced(qapp, monkeypatch):
    monkeypatch.setattr("utils.motion.is_reduced", lambda: False)
    bar = LoadingBar()
    bar.show()
    assert bar.is_running() and bar.size() == QSize(120, 3)
    bar.hide()
    assert not bar.is_running()
    monkeypatch.setattr("utils.motion.is_reduced", lambda: True)
    bar.show()
    assert not bar.is_running()


# ── the docked card ─────────────────────────────────────────────────────────────────

def test_the_docked_card_is_the_size_asked_with_its_header_and_padding_inside(qapp):
    card = DockedCard(site("toonhq"), card_size=(656, 403))
    c = card.card_rect()
    assert (c.width(), c.height()) == (656, 403) and card.card_size() == (656, 403)
    page = card.page_rect()
    assert (page.width(), page.height()) == (656 - 12, 403 - 2 - 34 - 4 - 2)
    assert (page.left() - c.left(), page.top() - c.top()) == (6, 36)
    assert card.host.geometry() == page.toRect()
    assert card.sizeHint() == QSize(656 + 36, 8 + 403 + 18)
    assert not hasattr(card, "grip")                        # its size is the game window's


def test_the_header_runs_emblem_name_address_then_back_and_four_buttons(qapp):
    card = DockedCard(site("ttrtracker"))
    c = card.card_rect()
    buttons = (card.back_button, card.expand_button, card.pop_button, card.browser_button,
               card.close_button)
    xs = [w.geometry().x() for w in (card.emblem, card.name, card.address) + buttons]
    assert xs == sorted(xs)
    assert {b.geometry().size().toTuple() for b in buttons} == {(24, 24)}
    assert {b.geometry().y() for b in buttons} == {card.pop_button.geometry().y()}
    for left, right in zip(buttons, buttons[1:]):
        assert right.geometry().x() - left.geometry().right() - 1 == 7
    assert card.address.geometry().right() < card.back_button.geometry().x()
    assert card.close_button.geometry().right() + 1 == int(c.right() - 2 - 5)
    assert card.address.full_text() == "ttrtracker.com"
    assert [tooltip_words(b) for b in buttons] == [
        "Back", "Expand over the whole game window", "Pop out to its own window",
        "Open in browser", "Close (Esc)"]
    assert not card.back_button.isEnabled()                 # nowhere to go yet


def test_expanded_the_card_is_all_of_its_window_and_shrink_takes_expands_place(qapp):
    card = DockedCard(site("toonhq"), card_size=(656, 403))
    from_right = card.card_rect().right() - card.expand_button.geometry().x()
    clicks = []
    card.expand_clicked.connect(lambda: clicks.append(1))
    card.expand_button.click()
    assert clicks == [1] and not card.is_expanded()         # the presenter decides
    card.set_expanded(True)
    card.set_card_size(1280, 694)
    assert card.card_rect() == QRectF(0, 0, 1280, 694)      # no halo, no caret room
    assert card.sizeHint() == QSize(1280, 694) and card.size() == QSize(1280, 694)
    assert card.shape_region() == QRegion(0, 0, 1280, 694)  # square: no caret
    assert card.card_rect().right() - card.expand_button.geometry().x() == from_right
    assert card.expand_button.glyph() == G.SHRINK
    assert tooltip_words(card.expand_button) == "Shrink back under the strip (Esc)"
    assert tooltip_words(card.close_button) == "Close"           # Esc shrinks it first
    image = QImage(card.size(), QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    card.render(image)
    assert image.pixelColor(0, 0).alpha() == 255            # square to the corner
    assert image.pixelColor(640, 600).alpha() == 255
    card.set_expanded(False)
    card.set_card_size(656, 403)
    assert card.card_rect().top() == 8 and card.sizeHint() == QSize(656 + 36, 8 + 403 + 18)
    assert card.expand_button.glyph() == G.EXPAND
    assert tooltip_words(card.expand_button) == "Expand over the whole game window"
    assert tooltip_words(card.close_button) == "Close (Esc)"


def test_the_caret_stays_on_the_card(qapp):
    card = DockedCard(site("toonhq"))
    c = card.card_rect()
    card.set_caret_x(c.center().x() + 50)
    assert card.caret_x() == c.center().x() + 50
    card.set_caret_x(-100)                                  # clamped clear of the corner
    assert card.caret_x() == c.left() + 10 + 4


def test_flipped_the_card_moves_down_and_the_caret_goes_under_it(qapp):
    card = DockedCard(site("toonhq"))
    top = card.card_rect().top()
    card.set_flipped(True)
    assert card.card_rect().top() == 18 and top == 8
    assert card.shape_region().contains(QPoint(int(card.caret_x()),
                                               int(card.card_rect().bottom()) + 3))


class Host(QWidget):
    def paintEvent(self, _event):
        p = QPainter(self)
        p.fillRect(self.rect(), MAGENTA)
        p.end()


def grab_card(card):
    host = Host()
    host.resize(card.sizeHint())
    card.setParent(host)
    card.move(0, 0)
    host.show()
    settle()
    return host.grab().toImage()


@pytest.mark.parametrize("look, fill", [("neon", tokens.dk(tokens.BRAND_BLUE, 24)),
                                        ("flat", tokens.POPOVER_BASE)])
def test_the_card_is_brand_blue_with_its_caret(qapp, look, fill):
    card = DockedCard(site("toonhq"), look)
    c = card.card_rect()
    card.set_caret_x(c.center().x() - 80)
    image = grab_card(card)
    y = int(c.top() + 120)
    assert close(image.pixelColor(int(c.left()), y), tokens.BRAND_BLUE, 16)     # border
    assert close(image.pixelColor(int(c.left()) + 3, int(c.top()) + 20), fill, 24)
    caret = image.pixelColor(int(card.caret_x()), int(c.top()) - 3)
    assert caret.red() < 60                                 # the caret covers the magenta
    if look == "flat":                         # only where the caret is
        away = image.pixelColor(int(c.center().x() + 80), int(c.top()) - 3)
        assert away.red() > 150


# ── the popped-out window ───────────────────────────────────────────────────────────────

def test_the_popped_window_title_bar_and_its_controls(qapp):
    win = PoppedWindow(site("toonhq"))
    t = win.title
    assert t.height() == 38 and win.chrome is not None
    assert win.windowFlags() & Qt.FramelessWindowHint
    assert tooltip_words(t.dock) == "Dock back under the strip" and t.dock.text() == "Dock"
    assert t.address.full_text() == "toonhq.org/groups"
    # Back: first in the button group, the size of Open in browser, off.
    order = [t.layout().indexOf(x) for x in (t.address, t.back, t.dock, t.browser)]
    assert order == sorted(order) and order[1] == order[0] + 1
    assert t.back.size() == t.browser.size() and not t.back.isEnabled()
    win.set_can_dock(False)
    assert not t.dock.isEnabled()
    assert win.page_size_for(368, 500) == QSize(368 + 10, 500 + 38 + 10)
    native = PoppedWindow(site("toonhq"), native_title_bar=True)
    assert native.chrome is None and not native.windowFlags() & Qt.FramelessWindowHint
    for w in (win, native):
        w.dispose()


def test_the_popped_title_bar_moves_the_window_and_its_buttons_still_click(qapp):
    win = PoppedWindow(site("toonhq"))
    win.resize(500, 400)
    win.show()
    settle()
    handle = win.windowHandle()
    moves, resizes = [], []
    handle.startSystemMove = lambda: moves.append(1) or True
    handle.startSystemResize = lambda edge: resizes.append(edge) or True
    docked = []
    win.dock_clicked.connect(lambda: docked.append(1))
    title = QPoint(win.title.name.mapTo(win, QPoint(4, 0)).x(), win.title.height() // 2)
    QTest.mousePress(handle, Qt.LeftButton, Qt.NoModifier, title)
    QTest.mouseRelease(handle, Qt.LeftButton, Qt.NoModifier, title)
    pill = win.title.dock.mapTo(win, win.title.dock.rect().center())
    QTest.mouseClick(handle, Qt.LeftButton, Qt.NoModifier, pill)
    QTest.mousePress(handle, Qt.LeftButton, Qt.NoModifier, QPoint(499, 200))
    QTest.mouseRelease(handle, Qt.LeftButton, Qt.NoModifier, QPoint(499, 200))
    page = win.host.mapTo(win, win.host.rect().center())
    QTest.mousePress(handle, Qt.LeftButton, Qt.NoModifier, page)
    QTest.mouseRelease(handle, Qt.LeftButton, Qt.NoModifier, page)
    assert moves == [1] and docked == [1] and len(resizes) == 1
    win.dispose()


def test_closing_the_popped_window_asks_and_does_not_close_it_itself(qapp):
    win = PoppedWindow(site("toonhq"))
    win.show()
    asked = []
    win.close_requested.connect(lambda: asked.append(1))
    assert win.close() is False and win.isVisible() and asked == [1]
    QTest.mouseClick(win.chrome.btn_close, Qt.LeftButton)
    assert asked == [1, 1]
    win.dispose()
    assert not win.isVisible()


# ── focus ──────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name, kind", [
    ("x11-transient", F.X11Focus), ("win32-topmost-gate", F.KeySessionFocus),
    ("cocoa-panel-gate", F.KeySessionFocus), ("floating", F.FocusPolicy),
])
def test_one_focus_policy_per_strip_platform(name, kind):
    policy = F.pick_focus_policy(SimpleNamespace(name=name))
    assert type(policy) is kind
    flags = Qt.Window | Qt.FramelessWindowHint | Qt.WindowDoesNotAcceptFocus
    kept = bool(policy.window_flags(flags) & Qt.WindowDoesNotAcceptFocus)
    # X11 and floating: the window manager may focus it. Windows and macOS:
    # it stays non-activating and takes the keyboard through a key session.
    assert kept is (kind is F.KeySessionFocus)


def test_x11_hands_the_keyboard_back_only_when_it_still_has_it(qapp, monkeypatch):
    sent = []
    monkeypatch.setattr(F, "x11_activate", lambda game, requester=0: sent.append(game))
    policy = F.X11Focus()
    window = QWidget()
    monkeypatch.setattr(F.X11Focus, "holds", lambda self, w: True)
    policy.release(window, "102", give_back=True)
    policy.release(window, "102", give_back=False)          # clicked elsewhere
    monkeypatch.setattr(F.X11Focus, "holds", lambda self, w: False)
    policy.release(window, "102", give_back=True)           # never had it
    assert sent == ["102"]


def test_windows_and_macos_use_a_key_session_and_end_it_on_close(qapp, monkeypatch):
    calls = []
    monkeypatch.setattr(key_session, "begin", lambda w: calls.append("begin") or True)
    monkeypatch.setattr(key_session, "end", lambda w, restore=True: calls.append(("end", restore)))
    policy = F.KeySessionFocus()
    window = QWidget()
    policy.release(window, "102", True)                     # no session: nothing
    assert calls == []
    monkeypatch.setattr(F.KeySessionFocus, "holds",
                        lambda self, w: id(w) in self._held)
    policy.take(window)
    policy.take(window)                                     # held already: once
    policy.release(window, "102", True)
    policy.take(window)
    policy.release(window, "102", False)                    # click-away: stays there
    assert calls == ["begin", ("end", True), "begin", ("end", False)]


def test_ending_a_key_session_without_handing_the_foreground_back(qapp, monkeypatch):
    seen = []

    class New:
        def end_key_session(self, window, restore=True):
            seen.append(restore)

    class Old:
        def end_key_session(self, window):
            seen.append("old")

    window = QWidget(None, Qt.Window | Qt.WindowDoesNotAcceptFocus)
    for backend in (New(), Old()):
        monkeypatch.setattr(key_session, "_get_backend", lambda b=backend: b)
        key_session.end(window, restore=False)
        key_session.end(window)
    assert seen == [False, True, "old", "old"]


# ── the presenter, on real strips ──────────────────────────────────────────────────────────

class _Backend(OverlayBackend):
    def apply_input_region(self, window, region):
        pass


class _Strategy(AttachStrategy):
    name = "test"
    logical_native = True


class Recorder(F.FocusPolicy):
    name = "recorder"

    def __init__(self):
        self.calls = []

    def take(self, window):
        self.calls.append("take")

    def release(self, window, game_wid, give_back):
        self.calls.append(("release", game_wid, give_back))


class Probe:
    """Stands in for the pointer: no grab, buttons as the test says."""

    def __init__(self):
        self.down = False

    def buttons_down(self):
        return self.down

    def grab_escape(self, on):
        pass

    def escape_pressed(self):
        return False

    def close(self):
        pass


@pytest.fixture
def world(qapp, monkeypatch):
    monkeypatch.setattr("utils.motion._TEST_DURATION_SCALE", 0.0)
    screen = [QRect(0, 0, 4000, 2000)]
    monkeypatch.setattr(WebPanelsPresenter, "_screen_rect",
                        staticmethod(lambda anchor: QRect(screen[0])))
    monkeypatch.setattr(WebPanelsPresenter, "_on_screen",
                        staticmethod(lambda rect: screen[0].contains(rect.center())))
    made = []

    def _world(pins=None, settings=None):
        sm = settings or Settings()
        web = FakeWebPanels(sm, pins=pins if pins is not None
                            else {"toonhq": "ready", "ttrtracker": "ready"}, load_ms=10_000)
        session = FakeToonSession.demo(window_ids=WIDS)
        rects = {wid: (100 + 900 * i, 300, 800, 600) for i, wid in enumerate(WIDS)}
        follower = StripFollower(_Strategy(), _Backend(), geometry_fn=rects.get, scale=1.0)
        controller = StripController(session, follower, keyset_ids=DEMO_KEYSET_IDS,
                                     size="small", settings_manager=Settings(),
                                     web_panels=web)
        controller.start()
        follower.tracker.stop()
        follower.tracker.sample_now()
        follower.tracker.sample_now()
        settle()
        shown = []
        pres = WebPanelsPresenter(web, sm, strategy=_Strategy(), focus=Recorder(),
                                  show_popped=lambda w: (w.show(), shown.append(w)),
                                  popped_mode="plain")
        # The click-away watch reads the buttons from the test's probe, never
        # Qt's: a tick between a QTest press and its release saw the button
        # down with the cursor outside (QTest does not move it) and closed
        # the window, on a loaded machine. The click-away tests set the
        # buttons themselves.
        pres._watch._probe = Probe()
        w = SimpleNamespace(web=web, session=session, controller=controller, follower=follower,
                            rects=rects, pres=pres, focus=pres.focus_policy(), shown=shown,
                            screen=screen, settings=sm)
        made.append(w)
        return w

    yield _world
    for w in made:
        w.pres.shutdown()
        w.controller.shutdown()
        w.web.shutdown()
    settle()


def card_on_screen(d):
    r = d.card.card_rect().toAlignedRect()
    return QRect(d.surface.mapToGlobal(r.topLeft()), r.size())


def caret_on_screen(d):
    return d.surface.mapToGlobal(QPoint(int(d.card.caret_x()), 0)).x()


def open_docked(w, site_id="toonhq", strip="102"):
    w.web.toggle(site_id, strip)
    settle()
    return w.pres.docked(strip)


HQ1 = "toonhq@1"          # Hector's ToonHQ: the instance on strip 102


def strip_box(w, strip="102"):
    return w.follower.surface(strip).box_rect()


def client_of(w, strip="102"):
    return w.follower.surface(strip).client_logical()


def test_the_docked_window_hangs_11px_under_the_strip_centred_with_the_caret_at_it(world):
    w = world()
    d = open_docked(w)
    assert (d.key, d.site, d.strip) == (HQ1, "toonhq", "102") and d.surface.isVisible()
    anchor = w.web.anchor_rect("toonhq", "102")
    card, box = card_on_screen(d), strip_box(w)
    assert card.top() == anchor.y() + anchor.height() + 11
    assert abs(card.center().x() - box.center().x()) <= 1          # the strip's middle
    assert abs(caret_on_screen(d) - (anchor.x() + anchor.width() / 2)) <= 1
    client = client_of(w)
    assert client.size() == QSize(800, 600)
    assert card.size().toTuple() == S.docked_card_size(800, 600, (box.width(), 0))
    assert card.width() >= box.width() and card.height() == 348    # as wide as its strip
    assert d.card.host.view() == S.V_LIVE


def test_every_emblem_opens_it_in_the_same_place_and_size(world):
    w = world(pins={"toonhq": "ready", "ttrtracker": "ready", "bigbraintown": "ready"})
    w.web.set_show_on_strips("bigbraintown", True)
    settle()
    places = []
    for site_id in ("toonhq", "ttrtracker", "bigbraintown"):
        d = open_docked(w, site_id)
        assert d.site == site_id
        anchor = w.web.anchor_rect(site_id, "102")
        assert abs(caret_on_screen(d) - (anchor.x() + anchor.width() / 2)) <= 1
        places.append(card_on_screen(d))
    assert places[0] == places[1] == places[2]
    assert w.pres.docked("102").card.page_size()[1] == 348 - 42     # not its popped size


def test_the_size_follows_the_game_window_and_counts_an_ultrawide_as_16_9(world):
    assert S.docked_card_size(1280, 694) == (654, 403)      # the mockup's game window
    assert S.docked_card_size(2560, 694) == (654, 403)      # ultrawide: the same card
    assert S.docked_card_size(600, 1000) == (320, 580)      # narrow: at least 320 across
    assert S.docked_card_size(300, 200) == (300, 200)       # never more than the window
    assert S.docked_card_size(1280, 694, (700, 0)) == (700, 403)    # its strip is wider
    assert S.docked_card_size(800, 600, (0, 500)) == (424, 500)     # its column is taller
    assert S.docked_card_size(800, 600, (900, 0)) == (800, 348)
    w = world()
    d = open_docked(w)
    x, y, ww, hh = w.rects["102"]
    w.rects["102"] = (x, y, 1600, 900)                      # the game window grew
    w.follower.tracker.sample_now()
    w.follower.tracker.sample_now()
    settle()
    d = w.pres.docked("102")
    card, box = card_on_screen(d), strip_box(w)
    assert card.size().toTuple() == S.docked_card_size(1600, 900) == (848, 522) \
        and card.width() > box.width()
    assert abs(card.center().x() - box.center().x()) <= 1


def test_clamped_sideways_the_caret_still_points_at_the_emblem(world):
    w = world()
    anchor = w.web.anchor_rect("toonhq", "102")
    free = card_on_screen(open_docked(w))
    w.web.toggle("toonhq", "102")
    settle()
    w.screen[0] = QRect(0, 0, free.right() + 1 + 18 + 4 - 20, 2000)   # 20 px short
    d = open_docked(w)
    card = card_on_screen(d)
    assert card == free.translated(-20, 0)                  # moved left, same size
    assert abs(caret_on_screen(d) - (anchor.x() + anchor.width() / 2)) <= 1


def test_it_flips_above_only_with_no_room_below(world):
    w = world()
    w.rects["102"] = (1000, 900, 800, 600)                  # low on the screen
    w.follower.tracker.sample_now()
    w.follower.tracker.sample_now()
    settle()
    anchor = w.web.anchor_rect("toonhq", "102")
    w.screen[0] = QRect(0, 0, 4000, anchor.bottom() + 300)
    d = open_docked(w)
    card = card_on_screen(d)
    assert d.card.is_flipped()
    assert card.top() + card.height() == anchor.y() - 11


def test_a_second_emblem_swaps_the_window_and_a_strip_move_takes_it_along(world):
    w = world()
    first = open_docked(w)
    w.web.toggle("ttrtracker", "102")                       # the other emblem: swap
    settle()
    d = w.pres.docked("102")
    assert d is not first and d.key == "ttrtracker@1"
    assert not shiboken6.isValid(first.surface) or not first.surface.isVisible()
    other = open_docked(w, "ttrtracker", "101")             # toon 1's: its own, too
    assert other.key == "ttrtracker@0" and w.pres.docked("102") is d
    anchor = w.web.anchor_rect("ttrtracker", "101")
    assert abs(caret_on_screen(other) - (anchor.x() + 14)) <= 1
    before = card_on_screen(d)
    x, y, ww, hh = w.rects["101"]
    w.rects["101"] = (x + 60, y + 40, ww, hh)               # toon 1's game window moved
    w.follower.tracker.sample_now()
    w.follower.tracker.sample_now()
    settle()
    moved = w.web.anchor_rect("ttrtracker", "101")
    assert moved.topLeft() == anchor.topLeft() + QPoint(60, 40)
    assert card_on_screen(w.pres.docked("101")).top() == moved.y() + 28 + 11
    assert card_on_screen(d) == before                      # the other toon's stayed


def test_two_toons_each_have_their_own_window_and_page(world):
    w = world()
    a = open_docked(w, strip="101")
    b = open_docked(w, strip="102")
    assert a is not b and a.surface.isVisible() and b.surface.isVisible()
    assert [d.key for d in w.pres.docked_all()] == ["toonhq@0", HQ1]
    pa, pb = w.web.page_widget("toonhq@0"), w.web.page_widget(HQ1)
    assert pa is not pb and a.card.host.page() is pa and b.card.host.page() is pb
    w.web.toggle("ttrtracker", "102")                       # swap on one strip only
    settle()
    assert w.pres.docked("101") is a and a.surface.isVisible() and a.card.host.page() is pa
    assert w.pres.docked("102").key == "ttrtracker@1" and pb.parent() is w.pres.park()
    w.web.pop_out("toonhq@0")
    settle()
    assert w.pres.docked("101") is None and w.pres.popped("toonhq@0").host.page() is pa
    tracker = w.web.page_widget("ttrtracker@1")
    w.session.remove_toon("102")                            # Hector's game closes
    settle()
    assert w.pres.docked_all() == [] and w.pres.popped("toonhq@0") is not None
    assert not shiboken6.isValid(pb) and not shiboken6.isValid(tracker)    # freed
    assert shiboken6.isValid(pa) and w.pres.popped("toonhq@0").host.page() is pa


def test_a_click_in_one_docked_window_leaves_the_other_open(world):
    w = world()
    a = open_docked(w, strip="101")
    b = open_docked(w, strip="102")
    watch = w.pres._watch
    probe, where = Probe(), [QPoint()]
    watch._probe, watch._cursor_fn = probe, lambda: where[0]

    def press(point):
        where[0] = point
        probe.down = True
        watch.tick()
        probe.down = False
        watch.tick()
        settle()

    for point in (card_on_screen(a).center(), card_on_screen(b).center(),
                  w.web.anchor_rect("toonhq", "101").center(),
                  w.web.anchor_rect("ttrtracker", "104").center()):   # any web emblem
        press(point)
    assert [d.key for d in w.pres.docked_all()] == ["toonhq@0", HQ1]
    handle = b.surface.windowHandle()
    QTest.keyClick(handle, Qt.Key_Escape)                   # Esc: only the one it is in
    settle()
    assert [d.key for d in w.pres.docked_all()] == ["toonhq@0"]


def test_a_minimised_or_closed_game_closes_it_a_moving_one_only_hides_it(world):
    w = world()
    d = open_docked(w)
    d.strip_surface.presentation_changed.emit(False)        # moving or covered
    assert w.web.docked_all() == [(HQ1, "102")] and not d.surface.is_presented()
    d.strip_surface.presentation_changed.emit(True)
    settle()
    assert d.surface.is_presented()
    w.rects["102"] = None                                   # minimised
    w.follower.tracker.sample_now()
    w.follower.tracker.sample_now()
    settle()
    assert w.web.docked_all() == [] and w.pres.docked_all() == []
    d = open_docked(w, strip="104")
    d.surface.minimized.emit()                              # X11: minimised with its game
    assert w.web.docked_all() == []


def test_an_emblem_dropped_from_a_narrow_strip_closes_it(world, monkeypatch):
    w = world()
    d = open_docked(w)
    monkeypatch.setattr(w.web, "anchor_rect", lambda site_id, strip: None)
    d.strip_surface.geometry_applied.emit()
    assert w.web.docked_all() == []


def test_the_page_moves_between_windows_and_is_never_destroyed(world):
    w = world()
    d = open_docked(w)
    page = w.web.page_widget(HQ1)
    assert d.card.host.page() is page and page.window() is d.surface
    assert d.card.host.current() is page
    w.web.toggle("toonhq", "102")                           # closed: parked
    settle()
    assert page.parent() is w.pres.park() and shiboken6.isValid(page)
    w.web.pop_out(HQ1)
    settle()
    win = w.pres.popped(HQ1)
    assert page.window() is win and win.host.current() is page
    assert win in w.shown
    w.web.dock(HQ1)
    settle()
    assert w.pres.popped(HQ1) is None and page.window() is w.pres.docked("102").surface


def _pages_at_first_show(monkeypatch):
    """What each docked window's card holds when the window is first shown."""
    seen = []
    present = P.DockedSurface.present

    def recording(self, top_left, above):
        if not self.isVisible():
            seen.append(self.content.host.page())
        return present(self, top_left, above)

    monkeypatch.setattr(P.DockedSurface, "present", recording)
    return seen


def test_a_loaded_page_is_in_the_docked_window_before_it_is_first_shown(world, monkeypatch):
    seen = _pages_at_first_show(monkeypatch)
    w = world()
    d = open_docked(w)
    page = w.web.page_widget(HQ1)
    assert seen == [page] and d.card.host.current() is page


def test_docking_a_popped_window_moves_its_page_in_before_the_first_show(world, monkeypatch):
    w = world()
    w.web.pop_out(HQ1)
    settle()
    page = w.web.page_widget(HQ1)
    assert w.pres.popped(HQ1).host.page() is page
    seen = _pages_at_first_show(monkeypatch)
    w.web.dock(HQ1)
    settle()
    d = w.pres.docked("102")
    assert seen == [page] and w.pres.popped(HQ1) is None
    assert d.card.host.page() is page and d.card.host.current() is page
    assert page.window() is d.surface and page.isVisible()


def test_a_docked_open_of_a_page_that_draws_on_the_gpu_makes_one_native_window(
        world, monkeypatch):
    """A page asking for an RHI surface (QRhiWidget stands in for the web
    view, which asks for one on the GPU) put into a window already shown
    makes Qt replace the window (test_docked_surface_recreate.py). Put in
    before the first show, the window is made once, with that surface."""
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QRhiWidget, QVBoxLayout
    from utils.webpanels import fake_page
    made = fake_page.FakePage.__init__

    def with_gpu(self, *a, **k):
        made(self, *a, **k)
        gpu = QRhiWidget(self)
        gpu.setFixedSize(16, 16)

    monkeypatch.setattr(fake_page.FakePage, "__init__", with_gpu)
    ids = []
    event = P.DockedSurface.event

    def counting(self, e):
        if e.type() == QEvent.WinIdChange and int(self.internalWinId() or 0):
            ids.append(int(self.internalWinId()))
        return event(self, e)

    monkeypatch.setattr(P.DockedSurface, "event", counting)
    w = world()
    d = open_docked(w)
    assert d.card.host.page() is w.web.page_widget(HQ1)
    assert len(ids) == 1 and int(d.surface.winId()) == ids[0]


def test_a_not_connected_emblem_docks_the_connect_card_and_asks_for_no_page(world, monkeypatch):
    w = world(pins={"toonhq": "ready", "ttrtracker": "not_connected"})
    asked = []
    real = w.web.page_widget
    monkeypatch.setattr(w.web, "page_widget", lambda key: (asked.append(key), real(key))[1])
    d = open_docked(w, "ttrtracker", "101")
    assert d.card.host.view() == S.V_CONNECT and asked == []
    QTest.mouseClick(d.card.host.card(S.V_CONNECT).primary, Qt.LeftButton)
    settle()
    assert w.web.site_state("ttrtracker").connected and d.card.host.view() == S.V_LOADING
    assert "ttrtracker@0" in asked and w.pres.docked("101") is d     # same window
    w.web.disconnect_site("ttrtracker")                              # closes it
    settle()
    assert w.pres.docked("101") is None and w.web.docked_all() == []
    d = open_docked(w, "ttrtracker", "101")                          # the Connect card again
    assert d.card.host.view() == S.V_CONNECT
    QTest.mouseClick(d.card.host.card(S.V_CONNECT).secondary, Qt.LeftButton)   # Not now
    settle()
    assert w.web.docked_all() == []


def test_disconnect_closes_every_window_of_the_site_and_deletes_its_pages(world):
    w = world()
    a = open_docked(w, strip="101")
    open_docked(w, strip="102")
    w.web.pop_out("toonhq@3")
    settle()
    pages = [w.web.page_widget(k) for k in ("toonhq@0", HQ1, "toonhq@3")]
    assert a.card.host.page() is pages[0]
    w.web.disconnect_site("toonhq")             # the engine deletes the views
    settle()
    assert not any(shiboken6.isValid(p) for p in pages)
    assert w.pres.docked_all() == [] and w.pres.popped("toonhq@3") is None
    d = open_docked(w, strip="101")             # on the Connect card, no page
    assert d.card.host.view() == S.V_CONNECT and d.card.host.page() is None
    QTest.mouseClick(d.card.host.card(S.V_CONNECT).primary, Qt.LeftButton)
    settle()
    fresh = w.web.page_widget("toonhq@0")
    assert fresh is not None and d.card.host.page() is fresh
    assert d.card.host.view() == S.V_LOADING


def test_a_page_deleted_while_parked_is_never_touched(world):
    w = world()
    open_docked(w)
    page = w.web.page_widget(HQ1)
    w.web.toggle("toonhq", "102")
    settle()
    assert page.parent() is w.pres.park()
    w.web.disconnect_site("toonhq")
    settle()
    assert not shiboken6.isValid(page)
    w.web.pop_out(HQ1)                          # on the Connect card, no page
    settle()
    assert w.pres.popped(HQ1).host.page() is None
    w.pres.shutdown()                           # nothing dead is reparented


def test_an_unloaded_site_has_no_page_in_its_window(world):
    w = world(pins={"toonhq": "not_connected", "ttrtracker": "ready"})
    w.web.pop_out("toonhq")
    settle()
    win = w.pres.popped("toonhq")
    assert win.host.view() == S.V_CONNECT and win.host.page() is None


def test_cant_load_tries_again_or_opens_the_browser(world, monkeypatch):
    opened = []
    monkeypatch.setattr("PySide6.QtGui.QDesktopServices.openUrl",
                        lambda url: opened.append(url.toString()) or True)
    w = world(pins={"toonhq": "error"})
    d = open_docked(w)
    card = d.card.host.card(S.V_ERROR)
    assert d.card.host.view() == S.V_ERROR
    QTest.mouseClick(card.secondary, Qt.LeftButton)
    QTest.mouseClick(card.primary, Qt.LeftButton)
    settle()
    assert opened == ["https://toonhq.org/groups/"]
    assert d.card.host.view() == S.V_LOADING


def test_the_header_buttons(world, monkeypatch):
    opened = []
    monkeypatch.setattr("PySide6.QtGui.QDesktopServices.openUrl",
                        lambda url: opened.append(url.toString()) or True)
    w = world()
    d = open_docked(w)
    w.web.page_widget(HQ1).set_path("/invasions/")
    settle()
    assert d.card.address.full_text() == "toonhq.org/invasions"     # follows the page
    QTest.mouseClick(d.card.browser_button, Qt.LeftButton)
    assert opened == ["https://toonhq.org/invasions/"] and w.web.docked_all() != []
    QTest.mouseClick(d.card.close_button, Qt.LeftButton)
    settle()
    assert w.web.docked_all() == []
    d = open_docked(w)
    QTest.mouseClick(d.card.pop_button, Qt.LeftButton)
    settle()
    assert w.web.state(HQ1).presentation == S.WINDOW and w.pres.docked("102") is None
    assert w.pres.popped(HQ1).title.address.full_text() == "toonhq.org/invasions"


GROUPS = "https://toonhq.org/groups/"
GOOGLE = "https://accounts.google.com/o/oauth2/v2/auth?client_id=toonhq"
BACK_KEY, BACK_MODS = back_key_for(sys.platform)


def test_back_in_a_docked_window_follows_its_page(world):
    w = world()
    d = open_docked(w)
    back, page = d.card.back_button, w.web.page_widget(HQ1)
    assert not back.isEnabled()
    page.set_path("/invasions/")
    assert back.isEnabled() and tooltip_words(back) == "Back"
    QTest.mouseClick(back, Qt.LeftButton)
    settle()
    assert page.url().toString() == GROUPS and d.card.address.full_text() == "toonhq.org/groups"
    assert not back.isEnabled()
    # A sign-in page that replaced the history: Back still reaches ToonHQ.
    page.navigate(GOOGLE, replace=True)
    assert back.isEnabled() and tooltip_words(back) == back.accessibleName() == "Back to ToonHQ"
    QTest.mouseClick(back, Qt.LeftButton)
    settle()
    assert page.url().toString() == GROUPS
    assert w.web.docked_all() == [(HQ1, "102")]              # and it stays open


def test_the_windows_follow_the_engines_word_that_the_page_moved(world, monkeypatch):
    """The real engine says so a turn after the page's address changes (its
    history has the new entry by then) and when a load ends: nav_changed,
    not only the page's own urlChanged."""
    w = world()
    d = open_docked(w)
    w.web.pop_out("toonhq@0")
    settle()
    win = w.pres.popped("toonhq@0")
    assert not d.card.back_button.isEnabled() and not win.title.back.isEnabled()
    monkeypatch.setattr(w.web, "_history_can_go_back", lambda key: True)
    w.web.nav_changed.emit(HQ1)
    assert d.card.back_button.isEnabled() and not win.title.back.isEnabled()
    w.web.nav_changed.emit("toonhq@0")
    assert win.title.back.isEnabled()


def test_the_mouses_back_button_and_backs_key_in_a_docked_window(world):
    w = world()
    d = open_docked(w)
    handle, page = d.surface.windowHandle(), w.web.page_widget(HQ1)

    def press(button, spot):
        QTest.mousePress(handle, button, Qt.NoModifier, spot)
        QTest.mouseRelease(handle, button, Qt.NoModifier, spot)
        settle()

    page.set_path("/invasions/")
    press(Qt.BackButton, d.card.name.mapTo(d.surface, QPoint(3, 3)))   # the header
    assert page.url().toString().endswith("/invasions/")
    press(Qt.BackButton, page.mapTo(d.surface, QPoint(40, 40)))        # the page
    assert page.url().toString() == GROUPS
    page.set_path("/invasions/")
    page.field.setFocus()
    QTest.keyClick(handle, BACK_KEY, BACK_MODS)
    settle()
    assert page.url().toString() == GROUPS
    assert w.web.docked_all() == [(HQ1, "102")]


def test_back_in_a_popped_window_by_its_button_the_mouse_and_the_key(world):
    w = world()
    key = "toonhq@0"
    w.web.pop_out(key)
    settle()
    win = w.pres.popped(key)
    back, page = win.title.back, w.web.page_widget(key)
    assert win.host.page() is page and not back.isEnabled()
    page.set_path("/invasions/")
    assert back.isEnabled() and back.focusPolicy() == Qt.NoFocus   # the page keeps Tab
    QTest.mouseClick(back, Qt.LeftButton)
    settle()
    assert page.url().toString() == GROUPS and not back.isEnabled()
    page.navigate(GOOGLE, replace=True)
    assert tooltip_words(back) == "Back to ToonHQ"
    spot = page.mapTo(win, QPoint(40, 40))
    QTest.mousePress(win.windowHandle(), Qt.BackButton, Qt.NoModifier, spot)
    QTest.mouseRelease(win.windowHandle(), Qt.BackButton, Qt.NoModifier, spot)
    settle()
    assert page.url().toString() == GROUPS
    page.set_path("/invasions/")
    win.activateWindow()
    assert QTest.qWaitForWindowActive(win)
    page.field.setFocus()                    # in the page, as a press there leaves it
    QTest.keyClick(win.windowHandle(), BACK_KEY, BACK_MODS)
    settle()
    assert page.url().toString() == GROUPS


def test_escape_in_the_window_closes_it_and_gives_the_keyboard_back(world):
    w = world()
    d = open_docked(w)
    handle = d.surface.windowHandle()
    field = w.web.page_widget(HQ1).field
    spot = field.mapTo(d.surface, QPoint(5, 5))
    QTest.mousePress(handle, Qt.LeftButton, Qt.NoModifier, spot)
    QTest.mouseRelease(handle, Qt.LeftButton, Qt.NoModifier, spot)
    assert w.focus.calls == ["take"]                         # a press inside takes it
    QTest.keyClick(handle, Qt.Key_Escape)
    settle()
    assert w.web.docked_all() == []
    assert w.focus.calls[-1] == ("release", "102", True)


def test_other_keys_reach_the_page(world):
    w = world()
    d = open_docked(w)
    field = w.web.page_widget(HQ1).field
    field.setFocus()
    QTest.keyClick(d.surface.windowHandle(), Qt.Key_A)
    assert w.web.docked_all() == [(HQ1, "102")]


def watched_by(qapp, filter_owner, target):
    """True if `filter_owner`'s eventFilter sees an event sent to `target`."""
    from PySide6.QtCore import QEvent
    seen = []
    real = filter_owner.eventFilter
    filter_owner.eventFilter = lambda obj, ev: (seen.append(obj), real(obj, ev))[1]
    try:
        QApplication.sendEvent(target, QEvent(QEvent.Type.User))
    finally:
        del filter_owner.eventFilter
    return target in seen


def test_the_windows_never_filter_the_whole_application(world, qapp):
    """With any Python event filter on the application, the pointer events
    QtWebEngine forwards to its internal window crash the process (PySide6
    6.11 and 6.12): the web windows watch only themselves."""
    w = world()
    open_docked(w)
    elsewhere = QWidget()
    assert not watched_by(qapp, w.pres, elsewhere)
    w.web.pop_out(HQ1)
    settle()
    win = w.pres.popped(HQ1)
    assert not watched_by(qapp, win.chrome, elsewhere)
    assert watched_by(qapp, win.chrome, win.windowHandle())


def test_a_click_away_closes_it_and_leaves_the_keyboard_where_it_went(world):
    w = world()
    d = open_docked(w)
    other = open_docked(w, strip="101")
    watch = w.pres._watch
    assert watch.is_watching()
    probe, where = Probe(), [QPoint()]
    watch._probe, watch._cursor_fn = probe, lambda: where[0]

    def press(point):
        where[0] = point
        probe.down = True
        watch.tick()
        probe.down = False
        watch.tick()
        settle()

    press(card_on_screen(d).center())                        # inside: stays
    press(w.web.anchor_rect("toonhq", "102").center())       # its emblem: its own click
    assert w.web.docked_all() == [("toonhq@0", "101"), (HQ1, "102")]
    assert other.surface.isVisible()
    press(QPoint(5, 5))                                      # away from all: all close
    assert w.web.docked_all() == [] and not watch.is_watching()
    assert ("release", "102", False) in w.focus.calls and w.focus.calls[-1][2] is False


def test_with_click_away_off_only_esc_or_close_closes_it(world):
    w = world(settings=Settings(**{sk.WEB_PANELS_CLOSE_ON_CLICK_AWAY: False}))
    open_docked(w)
    assert not w.pres._watch.is_watching()
    w.web.set_close_on_click_away(True)
    assert w.pres._watch.is_watching()


def test_expand_covers_the_game_window_and_shrink_puts_it_back(world):
    w = world()
    d = open_docked(w)
    normal = card_on_screen(d)
    d.card.expand_button.click()
    settle()
    d = w.pres.docked("102")
    assert d.card.is_expanded() and w.web.state(HQ1).presentation == S.DOCKED
    client = client_of(w)
    assert card_on_screen(d) == client                      # over the strip too
    assert d.surface.geometry() == client
    x, y, ww, hh = w.rects["102"]
    w.rects["102"] = (x + 50, y + 30, 1000, 700)            # the game window moved and grew
    w.follower.tracker.sample_now()
    w.follower.tracker.sample_now()
    settle()
    d = w.pres.docked("102")
    assert card_on_screen(d) == client_of(w) and client_of(w).size() == QSize(1000, 700)
    w.rects["102"] = (x, y, ww, hh)
    w.follower.tracker.sample_now()
    w.follower.tracker.sample_now()
    settle()
    d.card.expand_button.click()                            # Shrink
    settle()
    d = w.pres.docked("102")
    assert not d.card.is_expanded() and card_on_screen(d) == normal


def test_escape_shrinks_an_expanded_window_before_it_closes_it(world):
    w = world()
    d = open_docked(w)
    d.card.expand_button.click()
    settle()
    handle = d.surface.windowHandle()
    QTest.keyClick(handle, Qt.Key_Escape)
    settle()
    assert w.pres.docked("102") is d and not d.card.is_expanded()
    QTest.keyClick(handle, Qt.Key_Escape)
    settle()
    assert w.pres.docked("102") is None
    assert w.web.state(HQ1).presentation == S.BACKGROUND


def test_it_opens_unexpanded_and_pops_out_where_it_hung_not_over_the_game(world):
    w = world()
    d = open_docked(w)
    normal = card_on_screen(d)
    d.card.expand_button.click()
    settle()
    w.web.toggle("toonhq", "102")                           # closed while expanded
    settle()
    d = open_docked(w)
    assert not d.card.is_expanded() and card_on_screen(d) == normal
    d.card.expand_button.click()
    settle()
    w.web.pop_out(HQ1)
    settle()
    assert w.pres.popped(HQ1).geometry() == normal


def test_popped_out_opens_where_the_docked_window_was_and_saves_its_place(world):
    w = world()
    d = open_docked(w)
    was = card_on_screen(d)
    w.web.pop_out(HQ1)
    settle()
    win = w.pres.popped(HQ1)
    assert win.geometry() == was
    assert w.focus.calls[-1] == ("release", "102", False)   # the keyboard goes to it
    win.move(win.x() + 30, win.y() + 20)
    win.geometry_settled.emit()
    g = win.geometry()
    assert w.web.state(HQ1).window_geometry == (g.x(), g.y(), g.width(), g.height())
    assert w.web.state("toonhq@0").window_geometry is None   # its own place
    w.web.close_window(HQ1)
    settle()
    assert w.pres.popped(HQ1) is None
    w.web.pop_out(HQ1)
    settle()
    assert w.pres.popped(HQ1).geometry() == g                 # where it was last


def test_a_popped_window_says_which_toon_it_is(world):
    w = world()
    w.web.pop_out(HQ1)
    settle()
    win = w.pres.popped(HQ1)
    assert win.windowTitle() == "ToonHQ · Hector" and win.title.name.text() == "ToonHQ · Hector"
    w.session.update_toon("102", name="Hectorious")
    settle()
    assert win.windowTitle() == "ToonHQ · Hectorious"
    w.web.pop_out("toonhq@0")
    settle()
    first = w.pres.popped("toonhq@0")
    assert first.windowTitle() == "ToonHQ · Flossbud"
    assert first.geometry().topLeft() != win.geometry().topLeft()   # not on top of it
    w.web.pop_out("ttrtracker@5")                                  # no strip: "Toon 6"
    settle()
    assert w.pres.popped("ttrtracker@5").windowTitle() == "TTR Tracker · Toon 6"


def test_the_popped_window_closes_docks_and_is_raised(world):
    w = world()
    w.web.pop_out("toonhq@0")
    settle()
    win = w.pres.popped("toonhq@0")
    win.showMinimized()
    w.web.toggle("toonhq", "101")                            # its emblem raises it
    assert not win.isMinimized()
    QTest.mouseClick(win.title.dock, Qt.LeftButton)
    settle()
    assert w.web.docked_all() == [("toonhq@0", "101")] and w.pres.popped("toonhq@0") is None
    w.web.pop_out("toonhq@0")
    settle()
    win = w.pres.popped("toonhq@0")
    QTest.mouseClick(win.chrome.btn_close, Qt.LeftButton)
    settle()
    st = w.web.state("toonhq@0")
    assert st.presentation == S.BACKGROUND and st.load == S.READY   # back to the background


def test_dock_is_off_while_no_strip_draws_the_site(world):
    w = world()
    w.web.pop_out("toonhq@0")
    w.web.pop_out("toonhq@5")
    settle()
    win = w.pres.popped("toonhq@0")
    assert win.title.dock.isEnabled()
    assert not w.pres.popped("toonhq@5").title.dock.isEnabled()     # that toon has no strip
    w.web.set_show_on_strips("toonhq", False)
    settle()
    assert not win.title.dock.isEnabled()


def test_settings_connect_opens_it_popped_out_on_loading(world):
    w = world(pins={"toonhq": "not_connected", "ttrtracker": "ready"})
    w.web.connect_site("toonhq")
    w.web.pop_out(w.web.lead_instance("toonhq"))
    settle()
    win = w.pres.popped("toonhq@0")
    assert win.host.view() == S.V_LOADING and win.isVisible()


def test_a_pinned_popped_out_site_opens_its_window_at_once(world):
    w = world(pins={"toonhq": "popped_out"})
    assert w.pres.popped("toonhq@0") is not None and w.pres.popped(HQ1) is None


def test_shutdown_closes_everything_and_hands_the_pages_back_alive(world):
    w = world()
    open_docked(w)
    open_docked(w, strip="101")
    w.web.pop_out("ttrtracker@0")
    settle()
    pages = [w.web.page_widget(k) for k in (HQ1, "toonhq@0", "ttrtracker@0")]
    follower = w.follower
    w.pres.shutdown()
    assert w.pres.docked_all() == [] and w.pres.popped("ttrtracker@0") is None
    for page in pages:
        assert shiboken6.isValid(page) and page.parent() is None
    assert all(fn != w.pres._own_ids for fn in follower._extra_own)


def test_no_engine_no_presenter_and_the_stamp_once(qapp, capsys, monkeypatch):
    assert create_presenter(WebPanels(Settings())) is None
    monkeypatch.setattr(P, "_stamped", False)
    web = FakeWebPanels(Settings(), pins={})
    first = WebPanelsPresenter(web, None, strategy=_Strategy(), focus=Recorder(),
                               popped_mode="plain")
    second = WebPanelsPresenter(web, None, strategy=_Strategy(), focus=Recorder(),
                                popped_mode="plain")
    out = capsys.readouterr().out
    assert out.count("[WebPanels] window=") == 1
    assert ("[WebPanels] window=docked=test (recorder) centred size=53x58% expand"
            " popped=plain") in out
    for p in (first, second):
        p.shutdown()
    web.shutdown()


_LEGACY_MESSAGE = (
    "This Mac uses an older built-in browser that no longer gets security fixes. "
    "The current one needs macOS 14.4 or later. ToonHQ, TTR Tracker and Big Brain Town "
    "still work here. Sign in to any other site in your normal browser."
)


@pytest.mark.parametrize("first", ["docked", "settings"])
def test_legacy_browser_notice_on_first_visible_page_only(world, monkeypatch, first):
    from PySide6.QtWidgets import QLabel, QPushButton
    from utils import engine_payload
    monkeypatch.setattr(engine_payload, "legacy_notice_needed", lambda: True)
    settings = Settings()
    w = world(settings=settings)
    w.web.start()
    settle()
    assert not settings.get(sk.LEGACY_BROWSER_NOTICE_SHOWN)
    if first == "settings":
        w.web.disconnect_site("toonhq")
        w.web.pop_out(HQ1)
        settle()
        assert not settings.get(sk.LEGACY_BROWSER_NOTICE_SHOWN)
        w.web.connect_site("toonhq")
        w.web.pop_out(HQ1)
        settle()
        assert not settings.get(sk.LEGACY_BROWSER_NOTICE_SHOWN)
        w.web._fire(HQ1)
        settle()
        host = w.pres.popped(HQ1).host
    else:
        host = open_docked(w).card.host
    assert host.page() is host.current()
    label = host.findChild(QLabel, "legacyBrowserText")
    button = host.findChild(QPushButton, "legacyBrowserOK")
    assert label.isVisible() and label.textFormat() == Qt.PlainText
    assert label.text() == _LEGACY_MESSAGE and button.text() == "OK"
    assert button.accessibleDescription() == _LEGACY_MESSAGE
    assert button.focusPolicy() & Qt.TabFocus
    assert settings.get(sk.LEGACY_BROWSER_NOTICE_SHOWN) is True
    w.web.pop_out("ttrtracker@0")
    settle()
    assert w.pres.popped("ttrtracker@0").host.findChild(QLabel, "legacyBrowserText") is None
    button.setFocus()
    QTest.keyClick(button, Qt.Key_Space)
    settle()
    assert not label.isVisible() and host.page() is host.current()
    again = world(settings=settings)
    assert open_docked(again).card.host.findChild(QLabel, "legacyBrowserText") is None


def test_current_browser_never_records_a_notice(world, monkeypatch):
    from utils import engine_payload
    monkeypatch.setattr(engine_payload, "legacy_notice_needed", lambda: False)
    w = world()
    host = open_docked(w).card.host
    assert host.page() is host.current()
    assert host.findChild(QWidget, "legacyBrowserText") is None
    assert not w.settings.get(sk.LEGACY_BROWSER_NOTICE_SHOWN)


@pytest.mark.parametrize("load", [S.LOADING, S.ERROR])
def test_legacy_notice_survives_navigation_until_ok(world, monkeypatch, load):
    from utils import engine_payload
    monkeypatch.setattr(engine_payload, "legacy_notice_needed", lambda: True)
    w = world(settings=Settings())
    host = open_docked(w).card.host
    notice = host.findChild(QWidget, "legacyBrowserText")
    assert notice.isVisible()
    for state in (load, S.READY):
        w.web._update(HQ1, load=state)
        settle()
        assert notice.isVisible()
    host.findChild(QWidget, "legacyBrowserOK").click()
    for state in (load, S.READY):
        w.web._update(HQ1, load=state)
        settle()
        assert not notice.isVisible()
