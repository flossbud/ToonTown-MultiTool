"""Moving a strip by its grip: where it sits, the grip, the drag, the reset,
and what hangs off a moved strip.

A strip's place lives as long as its game window: nothing is saved, and a
new game window, like every start, begins at the default (top centre).
"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QSize, Qt
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QRegion
from PySide6.QtWidgets import QApplication, QWidget

from services.toon_session_fake import DEMO_KEYSET_IDS, FakeToonSession
from utils.overlay.backend import OverlayBackend
from utils.strips import layout as L
from utils.strips import position as P
from utils.strips import strip_widget as SW
from utils.strips.attach import AttachStrategy
from utils.strips.controller import StripController
from utils.strips.follow import StripFollower
from utils.strips.ghost_clicks import GhostClicks
from utils.strips.model import StripModel
from utils.strips.popovers.placement import place_popover
from utils.strips.strip_surface import ANCHOR_INSET, StripSurface, strip_origin
from utils.strips.strip_widget import GRIP_TIP, StripWidget

FLOSSBUD = StripModel(name="Flossbud", accent="#4a8fe7", species="rabbit")
CLIENT = QRect(100, 50, 800, 600)
MAGENTA = QColor(255, 0, 255)


def settle(n=4):
    for _ in range(n):
        QApplication.processEvents()


# -- the position model (pure) ------------------------------------------------------

def test_the_default_is_the_row_centred_with_its_top_inset():
    for k in (1.0, 1.25):
        x, y = P.box_origin(CLIENT, 400, 422, 38, k)
        assert (x, y) == (100 + (800 - 400) / 2, 50 + ANCHOR_INSET * k)
    # strip_origin without a place is exactly the old placement.
    assert strip_origin(CLIENT, QSize(380, 38), QPointF(14, 14), 1.0) == \
        QPoint(100 + 210 - 14, 50 + 10 - 14)


def test_fractions_are_of_the_free_travel():
    assert P.box_origin(CLIENT, 400, 422, 38, 1.0, P.Place(0, 0)) == (100, 50)
    assert P.box_origin(CLIENT, 400, 422, 38, 1.0, P.Place(1, 1)) == (100 + 800 - 422, 50 + 600 - 38)
    assert P.box_origin(CLIENT, 400, 422, 38, 1.0, P.Place(0.5, 0.5)) == \
        (100 + (800 - 422) / 2, 50 + (600 - 38) / 2)


@pytest.mark.parametrize("want, place", [
    ((-5000, 300), (0.0, None)),        # past the left edge
    ((5000, 300), (1.0, None)),         # past the right edge
    ((400, -5000), (None, 0.0)),        # above the top
    ((400, 5000), (None, 1.0)),         # below the bottom
])
def test_a_wanted_place_is_clamped_on_every_side(want, place):
    got = P.place_for(CLIENT, 422, 38, *want)
    fx, fy = place
    if fx is not None:
        assert got.fx == fx
    if fy is not None:
        assert got.fy == fy
    x, y = P.box_origin(CLIENT, 400, 422, 38, 1.0, got)
    assert CLIENT.contains(QRect(int(x), int(y), 422, 38))


def test_a_smaller_game_window_keeps_the_place_and_still_fits():
    place = P.place_for(CLIENT, 422, 38, 100 + 800 - 422, 50 + 600 - 38)  # bottom-right
    small = QRect(100, 50, 500, 300)
    x, y = P.box_origin(small, 400, 422, 38, 1.0, place)
    assert (x + 422, y + 38) == (100 + 500, 50 + 300)
    middle = P.place_for(CLIENT, 422, 38, 100 + (800 - 422) / 2, 50 + (600 - 38) / 2)
    x, y = P.box_origin(small, 400, 422, 38, 1.0, middle)
    assert (x, y) == (100 + (500 - 422) / 2, 50 + (300 - 38) / 2)


def test_a_client_too_small_for_the_strip_centres_it():
    tiny = QRect(0, 0, 300, 30)
    assert P.box_origin(tiny, 400, 422, 38, 1.0, P.Place(0, 1)) == ((300 - 422) / 2, (30 - 38) / 2)


def test_the_default_keeps_the_grip_inside_a_narrow_client():
    narrow = QRect(0, 0, 430, 600)
    x, _y = P.box_origin(narrow, 400, 422, 38, 1.0)
    assert x + 422 <= 430 and x == 430 - 422          # nudged left just enough


def test_the_default_as_fractions_is_the_default():
    place = P.default_place(CLIENT, 400, 422, 38, 1.0)
    assert P.box_origin(CLIENT, 400, 422, 38, 1.0, place) == pytest.approx(
        P.box_origin(CLIENT, 400, 422, 38, 1.0))


# -- the surface ------------------------------------------------------------------

class Backend(OverlayBackend):
    def apply_input_region(self, window, region):
        self.last = QRegion(region)


class Strategy(AttachStrategy):
    name = "test"
    logical_native = True


@pytest.fixture
def surface(qapp):
    made = []

    def _make(client=(100, 50, 800, 600), reduced=True):
        s = StripSurface(Strategy(), Backend(), 1.0)
        s.set_game_window("4242")
        s.set_model(FLOSSBUD)
        s.strip.set_reduced_motion_fn(lambda: reduced)
        s.place(client)
        settle()
        made.append(s)
        return s

    yield _make
    for s in made:
        s.hide()
        s.deleteLater()
    settle()


def drag(s, dx, dy, steps=4):
    """The grip's drag signals as the widget sends them, global px."""
    press = QPointF(s.mapToGlobal(s.strip.grip_rect().center().toPoint()))
    s.strip.drag_started.emit(press)
    for i in range(1, steps + 1):
        s.strip.drag_moved.emit(press + QPointF(dx * i / steps, dy * i / steps))
    s.strip.drag_finished.emit()
    settle()


def client_of(s) -> QRect:
    return s.client_logical()


def test_a_new_strip_starts_at_the_default(surface):
    s = surface()
    assert s.place_on_client() is None
    box = s.box_rect()
    row_centre = box.x() + s.strip.row_size().width() / 2
    assert abs(row_centre - (100 + 400)) <= 1 and box.top() == 50 + 10


def test_the_strip_follows_the_drag_one_to_one(surface):
    s = surface()
    before = s.box_rect()
    seen = []
    s.dragging_changed.connect(seen.append)
    drag(s, -120, 200)
    assert s.box_rect().topLeft() == before.topLeft() + QPoint(-120, 200)
    assert seen == [True, False] and not s.is_dragging()
    assert s.place_on_client() is not None


@pytest.mark.parametrize("dx, dy, sides", [
    (-5000, 0, "left"), (5000, 0, "right"), (0, -5000, "top"), (0, 5000, "bottom"),
    (-5000, -5000, "left top"), (5000, 5000, "right bottom"),
])
def test_a_drag_past_an_edge_stops_flush_inside(surface, dx, dy, sides):
    s = surface()
    drag(s, dx, dy)
    box, c = s.box_rect(), client_of(s)
    assert c.contains(box)
    flush = {"left": box.left() == c.left(), "right": box.right() == c.right(),
             "top": box.top() == c.top(), "bottom": box.bottom() == c.bottom()}
    assert all(flush[side] for side in sides.split())


def test_the_place_survives_the_game_window_moving_and_shrinking(surface):
    s = surface()
    drag(s, 5000, 5000)                                   # bottom-right
    s.place((300, 200, 600, 400))                         # moved and smaller
    settle()
    box, c = s.box_rect(), client_of(s)
    assert c.contains(box) and box.right() == c.right() and box.bottom() == c.bottom()
    s.place((100, 50, 800, 600))
    settle()
    box, c = s.box_rect(), client_of(s)
    assert box.right() == c.right() and box.bottom() == c.bottom()


def test_a_new_game_window_starts_at_the_default(qapp):
    rects = {"201": (100, 50, 800, 600)}
    follower = StripFollower(Strategy(), Backend(), geometry_fn=rects.get, scale=1.0)
    s = follower.add("201")
    s.set_model(FLOSSBUD)
    s.place(rects["201"])
    settle()
    drag(s, 0, 300)
    assert s.place_on_client() is not None
    follower.remove("201")                                # the game window closed
    settle()
    again = follower.add("201")                           # a new one (or the same id again)
    again.set_model(FLOSSBUD)
    again.place(rects["201"])
    settle()
    assert again is not s and again.place_on_client() is None
    assert again.box_rect().top() == 50 + 10
    follower.remove("201")
    settle()


def test_reset_under_reduced_motion_is_immediate(surface):
    s = surface(reduced=True)
    default = s.box_rect()
    drag(s, 200, 300)
    assert s.box_rect() != default
    s.strip.reset_requested.emit()
    assert s.place_on_client() is None and s.box_rect() == default
    assert not s.is_sliding()


def test_reset_slides_back_in_150_ms(surface):
    s = surface(reduced=False)
    default = s.box_rect()
    drag(s, 200, 300)
    moved = s.box_rect()
    s.reset_place()
    assert s.is_sliding()
    end = time.monotonic() + 1.0
    mid = None
    while s.is_sliding() and time.monotonic() < end:
        QApplication.processEvents()
        if mid is None and s.box_rect() not in (moved, default):
            mid = s.box_rect()
        time.sleep(0.005)
    assert mid is not None                                # it travelled
    assert s.place_on_client() is None and s.box_rect() == default


def test_a_drag_stops_a_slide_where_it_is(surface):
    s = surface(reduced=False)
    drag(s, 200, 300)
    s.reset_place()
    for _ in range(3):
        QApplication.processEvents()
        time.sleep(0.02)
    s.strip.drag_started.emit(QPointF(s.mapToGlobal(QPoint(0, 0))))
    assert not s.is_sliding() and s.is_dragging()
    s.strip.drag_finished.emit()


def test_a_hidden_strip_has_no_grip(surface):
    s = surface()
    s.strip.show_grip()
    assert s.strip.grip_shown()
    s.conceal()
    assert not s.strip.grip_shown()


# -- the grip on the widget ------------------------------------------------------

class Host(QWidget):
    def paintEvent(self, _event):
        QPainter(self).fillRect(self.rect(), MAGENTA)


@pytest.fixture
def mount(qapp):
    hosts = []

    def _mount(style="neon"):
        host = Host()
        host.resize(700, 140)
        strip = StripWidget(host)
        strip.set_style(style)
        strip.set_model(FLOSSBUD)
        strip.set_reduced_motion_fn(lambda: True)
        strip.move(20, 20)
        host.show()
        settle()
        hosts.append(host)
        return host, strip

    yield _mount
    for host in hosts:
        host.close()
        host.deleteLater()


def pixel(host, strip, local: QPointF) -> QColor:
    settle()
    image = host.grab().toImage()
    p = strip.pos() + local.toPoint()
    return image.pixelColor(p)


def mouse(strip, etype, local: QPointF, button=Qt.LeftButton, buttons=None):
    if buttons is None:
        buttons = button if etype in (QEvent.MouseButtonPress, QEvent.MouseMove,
                                      QEvent.MouseButtonDblClick) else Qt.NoButton
    if etype == QEvent.MouseMove and button == Qt.NoButton:
        buttons = Qt.NoButton
    ev = QMouseEvent(etype, local, QPointF(strip.mapToGlobal(local.toPoint())),
                     button, buttons, Qt.NoModifier)
    QApplication.sendEvent(strip, ev)


@pytest.mark.parametrize("style", ["neon", "flat"])
def test_hidden_the_grip_is_not_painted_and_takes_no_input(mount, style):
    host, strip = mount(style)
    centre = strip.grip_rect().center()
    assert not strip.grip_shown()
    assert pixel(host, strip, centre) == MAGENTA
    assert not any(r.contains(centre.toPoint()) for r in strip.input_rects())
    assert not strip.shape_region().contains(centre.toPoint())


@pytest.mark.parametrize("style", ["neon", "flat"])
def test_hover_on_a_block_shows_the_grip_and_the_row_stays_put(mount, style):
    host, strip = mount(style)
    blocks = [strip.block_rect(L.NAME), strip.block_rect(L.ADD)]
    size = strip.size()
    mouse(strip, QEvent.MouseMove, strip.block_rect(L.NAME).center(), Qt.NoButton)
    assert strip.grip_shown() and strip.grip_opacity() == 1.0
    centre = strip.grip_rect().center()
    assert pixel(host, strip, centre) != MAGENTA
    assert any(r.contains(centre.toPoint()) for r in strip.input_rects())
    assert strip.shape_region().contains(centre.toPoint())
    assert [strip.block_rect(L.NAME), strip.block_rect(L.ADD)] == blocks
    assert strip.size() == size


def test_the_grip_is_one_gap_after_the_last_block(mount):
    _host, strip = mount("neon")
    last, grip = strip.block_rect(L.ADD), strip.grip_rect()
    assert strip.strip_layout().blocks[-1].kind == L.ADD
    assert grip.left() - last.right() == pytest.approx(6.0)
    assert grip.height() == last.height() and grip.center().y() == last.center().y()


def test_a_press_moves_the_strip_only_past_three_pixels(mount):
    _host, strip = mount()
    mouse(strip, QEvent.MouseMove, strip.block_rect(L.ADD).center(), Qt.NoButton)
    got = {"clicked": [], "started": [], "moved": [], "finished": 0}
    strip.clicked.connect(lambda *a: got["clicked"].append(a))
    strip.drag_started.connect(got["started"].append)
    strip.drag_moved.connect(got["moved"].append)
    strip.drag_finished.connect(lambda: got.__setitem__("finished", got["finished"] + 1))
    g = strip.grip_rect().center()
    mouse(strip, QEvent.MouseButtonPress, g)
    mouse(strip, QEvent.MouseMove, g + QPointF(2, 2))
    assert got["started"] == [] and not strip.is_dragging()
    assert strip.cursor().shape() != Qt.ClosedHandCursor
    mouse(strip, QEvent.MouseMove, g + QPointF(10, -4))
    assert len(got["started"]) == 1 and strip.is_dragging()
    assert strip.cursor().shape() == Qt.ClosedHandCursor
    assert got["moved"][-1] == QPointF(strip.mapToGlobal((g + QPointF(10, -4)).toPoint()))
    mouse(strip, QEvent.MouseButtonRelease, g + QPointF(10, -4))
    assert got["finished"] == 1 and got["clicked"] == [] and not strip.is_dragging()


def test_a_click_on_the_grip_opens_nothing(mount):
    _host, strip = mount()
    mouse(strip, QEvent.MouseMove, strip.block_rect(L.ADD).center(), Qt.NoButton)
    clicked, started = [], []
    strip.clicked.connect(lambda *a: clicked.append(a))
    strip.context_requested.connect(lambda *a: clicked.append(a))
    strip.drag_started.connect(started.append)
    g = strip.grip_rect().center()
    mouse(strip, QEvent.MouseButtonPress, g)
    mouse(strip, QEvent.MouseButtonRelease, g)
    assert clicked == [] and started == []


def test_a_double_click_on_the_grip_asks_for_the_reset(mount):
    _host, strip = mount()
    mouse(strip, QEvent.MouseMove, strip.block_rect(L.ADD).center(), Qt.NoButton)
    resets, clicked = [], []
    strip.reset_requested.connect(lambda: resets.append(1))
    strip.clicked.connect(lambda *a: clicked.append(a))
    g = strip.grip_rect().center()
    mouse(strip, QEvent.MouseButtonPress, g)
    mouse(strip, QEvent.MouseButtonRelease, g)
    mouse(strip, QEvent.MouseButtonDblClick, g)
    mouse(strip, QEvent.MouseButtonRelease, g)
    assert resets == [1] and clicked == []


def test_open_hand_over_the_grip_and_its_hint(mount, monkeypatch):
    _host, strip = mount()
    mouse(strip, QEvent.MouseMove, strip.block_rect(L.ADD).center(), Qt.NoButton)
    mouse(strip, QEvent.MouseMove, strip.grip_rect().center(), Qt.NoButton)
    assert strip.cursor().shape() == Qt.OpenHandCursor
    shown = []
    monkeypatch.setattr(SW.QToolTip, "showText", lambda pos, text, w=None: shown.append(text))
    from PySide6.QtGui import QHelpEvent
    g = strip.grip_rect().center().toPoint()
    QApplication.sendEvent(strip, QHelpEvent(QEvent.ToolTip, g, strip.mapToGlobal(g)))
    from PySide6.QtGui import QTextDocument
    hint, = shown
    doc = QTextDocument()
    doc.setHtml(hint)
    assert doc.toPlainText() == GRIP_TIP == "Drag to move. Double-click to put it back."


def test_a_ghost_press_on_the_grip_does_nothing(qapp, surface):
    s = surface()
    s.strip.show_grip()
    clicked, started = [], []
    s.strip.clicked.connect(lambda *a: clicked.append(a))
    s.strip.drag_started.connect(started.append)
    controller = SimpleNamespace(
        window_for_slot=lambda slot: "4242",
        popovers=SimpleNamespace(open_surface=lambda wid: None, counters_surface=lambda wid: None),
        follower=SimpleNamespace(surface=lambda wid: s))
    ghosts = GhostClicks(controller)
    g = s.mapToGlobal(s.strip.grip_rect().center().toPoint())
    assert ghosts.press(0, g) is True                     # taken: the game never gets it
    assert clicked == [] and started == [] and s.place_on_client() is None
    add = s.mapToGlobal(s.strip.block_rect(L.ADD).center().toPoint())
    assert ghosts.press(0, add) is True and clicked       # blocks still work


# -- what hangs off a moved strip ----------------------------------------------------

def test_popovers_open_inside_the_game_window_when_the_strip_sits_low():
    screen = QRect(0, 0, 1920, 1080)
    client = QRect(100, 100, 800, 600)
    size = QSize(240, 200)
    low = QRect(400, 100 + 600 - 40, 28, 28)               # strip at the bottom
    spot = place_popover(low, size, screen, gap=5, within=client)
    assert spot.flipped and spot.pos.y() == low.top() - 5 - 200
    assert client.contains(QRect(spot.pos, size))
    # Without the game window it would have dropped below it (room on screen).
    assert not place_popover(low, size, screen, gap=5).flipped


def test_a_strip_at_the_top_places_popovers_exactly_as_before():
    screen = QRect(0, 0, 1920, 1080)
    for client in (QRect(100, 100, 800, 600), QRect(100, 100, 800, 150)):
        top = QRect(400, client.top() + 10, 28, 28)
        size = QSize(240, 200)
        assert place_popover(top, size, screen, gap=5, within=client) == \
            place_popover(top, size, screen, gap=5)


def test_with_no_room_inside_either_way_the_screen_rule_decides():
    screen = QRect(0, 0, 1920, 1080)
    client = QRect(100, 100, 800, 160)
    mid = QRect(400, 160, 28, 28)
    size = QSize(240, 200)
    assert place_popover(mid, size, screen, gap=5, within=client) == \
        place_popover(mid, size, screen, gap=5)


class Settings:
    def __init__(self):
        self.values = {}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value

    def on_change(self, cb):
        pass


@pytest.fixture
def rig(qapp, monkeypatch):
    monkeypatch.setattr("utils.motion._TEST_DURATION_SCALE", 0.0)
    made = []

    def _rig(web=None):
        wids = ["101", "102", "103", "104"]
        session = FakeToonSession.demo(window_ids=wids)
        rects = {wid: (100 + 900 * i, 50, 800, 600) for i, wid in enumerate(wids)}
        follower = StripFollower(Strategy(), Backend(), geometry_fn=rects.get, scale=1.0)
        controller = StripController(session, follower, keyset_ids=DEMO_KEYSET_IDS,
                                     size="small", settings_manager=Settings(),
                                     web_panels=web)
        controller.start()
        follower.tracker.stop()
        follower.tracker.sample_now()
        follower.tracker.sample_now()
        settle()
        made.append(controller)
        controller.rects = rects
        return controller

    yield _rig
    for c in made:
        c.shutdown()
    settle()


def test_a_drag_closes_the_strips_popover(rig):
    controller = rig()
    assert controller.toggle_home_panel("101") is not None
    assert controller.popovers.open_tag("101") == "home"
    s = controller.follower.surface("101")
    s.strip.drag_started.emit(QPointF(s.mapToGlobal(QPoint(0, 0))))
    assert controller.popovers.open_tag("101") == ""
    s.strip.drag_finished.emit()


def test_the_docked_web_window_hides_for_a_drag_and_comes_back_under_the_strip(rig, monkeypatch):
    from utils.webpanels.panels import FakeWebPanels
    from utils.webpanels.presenter import WebPanelsPresenter
    from utils.webpanels import focus as F

    class Recorder(F.FocusPolicy):
        def take(self, window):
            pass

        def release(self, window, game_wid, give_back):
            pass

    monkeypatch.setattr(WebPanelsPresenter, "_screen_rect",
                        staticmethod(lambda anchor: QRect(0, 0, 4000, 2000)))
    sm = Settings()
    web = FakeWebPanels(sm, pins={"toonhq": "ready", "ttrtracker": "ready"}, load_ms=10_000)
    controller = rig(web)
    controller.rects["102"] = (1000, 50, 1200, 1400)        # a tall game window
    controller.follower.tracker.sample_now()
    controller.follower.tracker.sample_now()
    settle()
    pres = WebPanelsPresenter(web, sm, strategy=Strategy(), focus=Recorder(),
                              show_popped=lambda w: w.show(), popped_mode="plain")
    try:
        web.toggle("toonhq", "102")
        settle()
        d = pres.docked("102")
        assert d is not None and d.surface.is_presented() and not d.card.is_flipped()
        s = controller.follower.surface("102")
        press = QPointF(s.mapToGlobal(s.strip.grip_rect().center().toPoint()))
        s.strip.drag_started.emit(press)
        s.strip.drag_moved.emit(press + QPointF(0, 5000))      # to the bottom
        assert not d.surface.is_presented()               # hidden, not closed
        assert web.docked_all() == [("toonhq@1", "102")]
        s.strip.drag_finished.emit()
        settle()
        d = pres.docked("102")
        assert d.surface.is_presented()
        anchor = web.anchor_rect("toonhq", "102")
        r = d.card.card_rect().toAlignedRect()
        card = QRect(d.surface.mapToGlobal(r.topLeft()), r.size())
        # Low in its game window now: the card opens upwards, inside it.
        assert d.card.is_flipped() and card.bottom() < anchor.top()
        assert s.client_logical().contains(card)
    finally:
        pres.shutdown()
        web.shutdown()


def test_a_press_on_its_own_strips_grip_is_not_away_from_the_docked_window(rig, monkeypatch):
    from utils.webpanels.panels import FakeWebPanels
    from utils.webpanels.presenter import WebPanelsPresenter
    from utils.webpanels import focus as F

    class Recorder(F.FocusPolicy):
        def take(self, window):
            pass

        def release(self, window, game_wid, give_back):
            pass

    sm = Settings()
    web = FakeWebPanels(sm, pins={"toonhq": "ready", "ttrtracker": "ready"}, load_ms=10_000)
    controller = rig(web)
    pres = WebPanelsPresenter(web, sm, strategy=Strategy(), focus=Recorder(),
                              show_popped=lambda w: w.show(), popped_mode="plain")
    try:
        web.toggle("toonhq", "102")
        settle()
        s = controller.follower.surface("102")
        s.strip.show_grip()
        grip = s.grip_global()
        assert grip is not None and pres._inside(grip.center())
        other = controller.follower.surface("101")
        other.strip.show_grip()
        assert not pres._inside(other.grip_global().center())   # another strip's: away
    finally:
        pres.shutdown()
        web.shutdown()
