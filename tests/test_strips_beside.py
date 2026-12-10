"""What hangs off a strip turned into a column opens BESIDE its block: on
the side facing the middle of the game window, vertically centred on the
block and kept inside, the caret on the card's side edge. A row is as
before."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, QPointF, QRect, QSize
from PySide6.QtGui import QColor, QImage, QPainter

from tests.test_strips_controller import (            # noqa: F401  (fixtures)
    _real_session, real_keymaps, rig, settle,
)
from tests.test_strips_popovers import ACCOUNTS, MODEL
from utils.strips import layout as L
from utils.strips import paint
from utils.strips.popovers.counters import CountersModel, CountersView
from utils.strips.popovers.editor import KeysetEditor
from utils.strips.popovers.home import HomePanel
from utils.strips.popovers.manager import IDENTITY, StripPopovers
from utils.strips.popovers.menu import MenuItem, PillMenu
from utils.strips.popovers.placement import (ABOVE, BELOW, LEFT_OF, RIGHT_OF, START,
                                             place_beside)
from utils.strips.position import Place
from utils.webpanels.sites import site
from utils.webpanels.window import DockedCard

SCREEN = QRect(0, 0, 1920, 1080)
CLIENT = QRect(100, 100, 1000, 800)
MAGENTA = QColor(255, 0, 255)
BIG = QRect(0, 0, 4000, 2000)


# -- the rule --------------------------------------------------------------------

def test_beside_a_column_on_the_left_it_opens_to_the_right_centred():
    a = QRect(110, 400, 38, 38)
    spot = place_beside(a, QSize(200, 120), SCREEN, gap=5, within=CLIENT)
    assert spot.side == RIGHT_OF and not spot.flipped
    assert spot.pos == QPoint(110 + 38 + 5, 400 + 19 - 60)
    assert spot.caret_y == 60


def test_beside_a_column_on_the_right_it_opens_to_the_left():
    a = QRect(1050, 400, 38, 38)
    spot = place_beside(a, QSize(200, 120), SCREEN, gap=5, within=CLIENT)
    assert spot.side == LEFT_OF
    assert spot.pos == QPoint(1050 - 5 - 200, 400 + 19 - 60)


@pytest.mark.parametrize("top, want_y", [(110, 100), (860, 900 - 300)])
def test_kept_inside_the_window_and_the_caret_still_points_at_the_block(top, want_y):
    a = QRect(110, top, 38, 38)
    spot = place_beside(a, QSize(200, 300), SCREEN, gap=5, within=CLIENT)
    assert spot.pos.y() == want_y
    assert spot.caret_y == top + 19 - want_y


def test_taller_than_the_window_it_is_kept_on_the_screen():
    short = QRect(100, 300, 1000, 200)
    a = QRect(110, 400, 38, 38)
    spot = place_beside(a, QSize(200, 400), SCREEN, gap=5, within=short)
    assert spot.pos.y() == 419 - 200 and spot.caret_y == 200
    a = QRect(110, 1040, 38, 38)
    spot = place_beside(a, QSize(200, 400), SCREEN, gap=5, within=short)
    assert spot.pos.y() == 1080 - 4 - 400


def test_centred_down_its_whole_column_the_caret_still_at_the_block():
    a = QRect(110, 300, 38, 38)
    column = QRect(110, 250, 38, 300)
    spot = place_beside(a, QSize(200, 360), SCREEN, gap=5, within=CLIENT, centre_on=column)
    assert spot.side == RIGHT_OF and spot.pos == QPoint(153, 250 + 150 - 180)
    assert spot.caret_y == 300 + 19 - spot.pos.y()


def test_too_wide_for_the_window_it_still_opens_inward_on_the_screen():
    narrow = QRect(100, 100, 300, 800)
    a = QRect(110, 400, 38, 38)
    spot = place_beside(a, QSize(400, 120), SCREEN, gap=5, within=narrow)
    assert spot.side == RIGHT_OF and spot.pos.x() == 153


def test_with_no_room_inward_on_the_screen_it_takes_the_other_side():
    # A column near the screen's right edge whose game window reaches past
    # the screen: the inward side (right) is off the screen.
    within = QRect(1700, 100, 1000, 800)
    a = QRect(1720, 400, 38, 38)
    spot = place_beside(a, QSize(300, 120), SCREEN, gap=5, within=within)
    assert spot.side == LEFT_OF and spot.pos.x() == 1720 - 5 - 300


def test_nothing_fits_it_stays_on_the_screen_inward():
    tiny = QRect(0, 0, 300, 300)
    a = QRect(130, 130, 38, 38)
    spot = place_beside(a, QSize(280, 500), tiny, gap=5)
    assert spot.side == RIGHT_OF
    assert spot.pos.x() == 300 - 4 - 280 and spot.pos.y() == 4


def test_the_card_not_its_halo_is_kept_inside_the_window():
    a = QRect(110, 100, 38, 28)                          # a block at the window's top
    spot = place_beside(a, QSize(200, 300), SCREEN, gap=5, within=CLIENT, halo=(18, 18))
    assert spot.pos.y() == 100 - 18                      # the card's top at the window's
    assert spot.caret_y == 100 + 14 - spot.pos.y()
    spot = place_beside(QRect(110, 880, 38, 20), QSize(200, 300), SCREEN, gap=5,
                        within=CLIENT, halo=(18, 18))
    assert spot.pos.y() + 300 - 18 == 900


def test_start_alignment_puts_a_line_of_the_card_level_with_the_block():
    a = QRect(110, 400, 38, 38)
    spot = place_beside(a, QSize(300, 300), SCREEN, gap=11, within=CLIENT, align=START, start=37)
    assert spot.pos.y() == 419 - 37 and spot.caret_y == 37


# -- the cards ----------------------------------------------------------------------

def menu():
    return PillMenu([MenuItem("a", "Edit keyset"), MenuItem("b", "Hide keyset")],
                    "#4a8fe7", "neon", 1.5)


def editor(look="neon"):
    return KeysetEditor(MODEL, "list", look, 1.25)


def home(look="neon"):
    return HomePanel(look, 1.0, accounts=ACCOUNTS)


def docked(look="neon"):
    return DockedCard(site("toonhq"), look, (380, 420))


def card_of(w) -> QRect:
    if isinstance(w, PillMenu):
        r = w.pill_rect(0)
        for i in range(1, len(w.items())):
            r = r.united(w.pill_rect(i))
        return r.toAlignedRect()
    return w.card_rect().toAlignedRect()


def render(w) -> QImage:
    image = QImage(w.sizeHint(), QImage.Format_ARGB32_Premultiplied)
    image.fill(MAGENTA)
    p = QPainter(image)
    for name in ("render_menu", "render_editor", "render_panel"):
        if hasattr(w, name):
            getattr(w, name)(p)
            break
    p.end()
    return image


@pytest.mark.parametrize("make", [menu, editor, home, docked])
@pytest.mark.parametrize("side", [RIGHT_OF, LEFT_OF])
def test_a_card_beside_has_its_caret_on_its_side_edge(qapp, make, side):
    w = make()
    below = w.sizeHint()
    w.set_side(side)
    assert w.side() == side
    size = w.sizeHint()
    card = card_of(w)
    # The caret's room is on the side that faces the block, halo room on
    # the three others.
    if side == RIGHT_OF:
        assert card.left() < size.width() - card.right() - 1
    else:
        assert size.width() - card.right() - 1 < card.left()
    at = card.center().y()
    w.set_caret_y(at)
    shape = w.shape_region()
    out = card.left() - 2 if side == RIGHT_OF else card.right() + 2
    if isinstance(w, PillMenu):
        # The menu's caret stands off the pills: its tip is at the edge.
        out = 2 if side == RIGHT_OF else size.width() - 3
    assert shape.contains(QPoint(out, at))                     # the caret's tip
    assert not shape.contains(QPoint(out, card.top() + 4))     # nothing else out there
    assert not shape.contains(QPoint(card.center().x(), card.top() - 3))   # nor on top
    if not isinstance(w, DockedCard):
        image = render(w)
        assert image.pixelColor(out, at) != MAGENTA
    w.set_side(BELOW)
    assert w.sizeHint() == below
    w.set_flipped(True)
    assert w.side() == ABOVE and w.sizeHint() == below


@pytest.mark.parametrize("make", [editor, home])
def test_a_side_caret_stays_clear_of_the_corners(qapp, make):
    w = make("flat")
    w.set_side(RIGHT_OF)
    card = card_of(w)
    w.set_caret_y(-500)
    shape = w.shape_region()
    tip = [y for y in range(card.top() - 20, card.bottom()) if shape.contains(QPoint(card.left() - 2, y))]
    # As a caret on the top edge: clear of the corner's curve (radius + 4).
    assert tip and min(tip) > card.top()
    assert (min(tip) + max(tip)) / 2 >= card.top() + 5 + 4 - 1


def test_the_counters_beside_have_their_hover_gap_facing_the_portrait(qapp):
    v = CountersView()
    v.set_model(CountersModel(beans=456, bank=12840, name="Flossbud"))
    below = v.input_rects()[0]
    assert below.top() == 0
    v.set_side(RIGHT_OF)
    pill, area = v.pill_rect().toAlignedRect(), v.input_rects()[0]
    assert area.left() == 0 and pill.left() > 0 and area.top() == pill.top()
    v.set_side(LEFT_OF)
    pill, area = v.pill_rect().toAlignedRect(), v.input_rects()[0]
    assert area.right() >= v.sizeHint().width() - 1 and pill.right() < v.sizeHint().width() - 1
    v.set_side(BELOW)
    assert v.input_rects()[0] == below


# -- on the strips --------------------------------------------------------------------------

@pytest.fixture
def big_screen(monkeypatch):
    monkeypatch.setattr(StripPopovers, "_screen_rect", staticmethod(lambda anchor: BIG))
    from utils.webpanels.presenter import WebPanelsPresenter
    monkeypatch.setattr(WebPanelsPresenter, "_screen_rect", staticmethod(lambda anchor: BIG))


def make_column(controller, wid, fx, fy=0.35):
    s = controller.follower.surface(wid)
    s.set_vertical(True)
    s.set_place(Place(fx, fy))
    settle()
    assert s.is_vertical()
    return s


def caret_global_y(content, surface_geometry) -> float:
    if isinstance(content, PillMenu):
        y = content._caret()[0].y() * content._scale
    else:
        y = paint.caret_along(content._card, content._caret_at, content.side(), 0.0) * content._scale
    return surface_geometry.top() + y


def check_beside(controller, wid, side, anchor):
    pop = controller.popovers.open_surface(wid)
    assert pop is not None and pop.isVisible()
    g, content = pop.geometry(), pop.content
    assert content.side() == side
    if side == RIGHT_OF:
        assert g.left() > anchor.right()
    else:
        assert g.right() < anchor.left()
    client = controller.follower.surface(wid).client_logical()
    body = content.input_rects()[0]
    for r in content.input_rects()[1:]:
        body = body.united(r)
    body = body.translated(g.topLeft())
    assert client.contains(body), (body, client)     # the card; its halo may hang past
    assert abs(caret_global_y(content, g) - anchor.center().y()) <= 2
    return g


@pytest.mark.parametrize("wid, fx, side", [("101", 0.0, RIGHT_OF), ("102", 1.0, LEFT_OF)])
def test_menus_cards_and_the_editor_open_beside_a_column(rig, real_keymaps, big_screen,
                                                           wid, fx, side):
    _session, controller, _rects = rig(_real_session(real_keymaps), real_keymaps)
    make_column(controller, wid, fx)
    pops = controller.popovers
    controller._on_context(wid, L.PORTRAIT, 0)
    assert pops.open_tag(wid) == "toon"
    check_beside(controller, wid, side, pops.anchor_rect(wid, IDENTITY))
    controller._on_context(wid, L.KEYSET, 2)
    assert pops.open_tag(wid) == "set:2"
    check_beside(controller, wid, side, pops.anchor_rect(wid, L.KEYSET, 2))
    pops.close(wid)
    assert controller.open_editor(wid, 1) is not None
    check_beside(controller, wid, side, pops.anchor_rect(wid, L.KEYSET, 1))
    pops.close(wid)


def test_the_home_panel_opens_beside_a_column(rig, big_screen):
    _session, controller, _rects = rig()
    wid = "101"
    make_column(controller, wid, 0.0, 0.0)            # at the top: the panel is kept inside
    assert controller.toggle_home_panel(wid) is not None
    g = check_beside(controller, wid, RIGHT_OF, controller.popovers.anchor_rect(wid, L.HOME))
    # The Home block is at the window's top: the card is too, its halo past it.
    card = controller.popovers.open_content(wid).card_rect().toAlignedRect().translated(g.topLeft())
    assert card.top() == controller.follower.surface(wid).client_logical().top()


@pytest.mark.parametrize("wid, fx, side", [("101", 0.0, RIGHT_OF), ("102", 1.0, LEFT_OF)])
def test_the_counters_sit_beside_the_portrait(rig, big_screen, wid, fx, side):
    _session, controller, _rects = rig()
    make_column(controller, wid, fx)
    pops = controller.popovers
    pops.set_identity_hover(wid, True)
    settle()
    assert pops.counters_shown(wid)
    view, g = pops._entries[wid].counters_view, pops.counters_surface(wid).geometry()
    portrait = pops.anchor_rect(wid, IDENTITY)
    assert view.side() == side
    if side == RIGHT_OF:
        assert g.left() == portrait.right() + 1
    else:
        assert g.right() == portrait.left() - 1
    pill = view.pill_rect().translated(QPointF(g.topLeft())).toAlignedRect()
    assert abs(pill.center().y() - portrait.center().y()) <= 1
    assert view.model().name                     # the plate's narrow form: the name in the counters
    # Turned back into a row: below the identity again.
    controller.follower.surface(wid).set_vertical(False)
    settle()
    g = pops.counters_surface(wid).geometry()
    assert view.side() == BELOW and g.top() >= pops.anchor_rect(wid, IDENTITY).bottom()


def test_a_row_still_drops_its_menus_below(rig, big_screen):
    _session, controller, _rects = rig()
    s = make_column(controller, "101", 0.0)
    controller._on_context("101", L.PORTRAIT, 0)
    controller.popovers.close("101")
    s.set_vertical(False)
    settle()
    controller._on_context("101", L.PORTRAIT, 0)
    pop = controller.popovers.open_surface("101")
    assert pop.content.side() == BELOW
    assert pop.geometry().top() > controller.popovers.anchor_rect("101", IDENTITY).bottom()


# -- the docked web window -------------------------------------------------------------------

@pytest.fixture
def web_rig(qapp, monkeypatch, big_screen):
    from tests.test_strips_controller import Settings
    from tests.test_strips_move import Backend, Strategy
    from services.toon_session_fake import DEMO_KEYSET_IDS, FakeToonSession
    from utils.strips.controller import StripController
    from utils.strips.follow import StripFollower
    from utils.webpanels import focus as F
    from utils.webpanels.panels import FakeWebPanels
    from utils.webpanels.presenter import WebPanelsPresenter

    class Recorder(F.FocusPolicy):
        def take(self, window):
            pass

        def release(self, window, game_wid, give_back):
            pass

    monkeypatch.setattr("utils.motion._TEST_DURATION_SCALE", 0.0)
    sm = Settings()
    web = FakeWebPanels(sm, pins={"toonhq": "ready", "ttrtracker": "ready"}, load_ms=10_000)
    wids = ["101", "102", "103", "104"]
    rects = {wid: (100 + 1300 * i, 50, 1200, 1000) for i, wid in enumerate(wids)}
    follower = StripFollower(Strategy(), Backend(), geometry_fn=rects.get, scale=1.0)
    controller = StripController(FakeToonSession.demo(window_ids=wids), follower,
                                 keyset_ids=DEMO_KEYSET_IDS, size="small",
                                 settings_manager=sm, web_panels=web)
    controller.start()
    follower.tracker.stop()
    follower.tracker.sample_now()
    follower.tracker.sample_now()
    settle()
    pres = WebPanelsPresenter(web, sm, strategy=Strategy(), focus=Recorder(),
                              show_popped=lambda w: w.show(), popped_mode="plain")
    yield controller, web, pres
    pres.shutdown()
    web.shutdown()
    controller.shutdown()
    settle()


def card_global(d) -> QRect:
    r = d.card.card_rect().toAlignedRect()
    return QRect(d.surface.mapToGlobal(r.topLeft()), r.size())


@pytest.mark.parametrize("wid, fx, side", [("101", 0.0, RIGHT_OF), ("102", 1.0, LEFT_OF)])
def test_the_docked_web_window_docks_beside_a_column(web_rig, wid, fx, side):
    controller, web, pres = web_rig
    s = make_column(controller, wid, fx, 0.2)
    web.toggle("toonhq", wid)
    settle()
    d = pres.docked(wid)
    assert d is not None and d.surface.is_presented()
    anchor = web.anchor_rect("toonhq", wid)
    card = card_global(d)
    assert d.card.side() == side
    if side == RIGHT_OF:
        assert card.left() > anchor.right()
    else:
        assert card.right() < anchor.left()
    assert s.client_logical().contains(card)
    caret_y = d.surface.mapToGlobal(QPoint(0, int(d.card.caret_at()))).y()
    assert abs(caret_y - anchor.center().y()) <= 1
    # Centred down the column (kept inside), at least as tall as it.
    box, client = s.box_rect(), s.client_logical()
    assert card.height() >= box.height()
    want = max(client.top(), min(box.center().y() - card.height() // 2,
                                 client.bottom() + 1 - card.height()))
    assert abs(card.top() - want) <= 1
    # A press on the side caret is in the window, not away from it.
    tip = QPoint(card.left() - 3, caret_y) if side == RIGHT_OF else QPoint(card.right() + 3, caret_y)
    assert pres._inside(tip)


def test_the_docked_card_goes_back_under_the_emblem_when_the_column_turns_back(web_rig):
    controller, web, pres = web_rig
    s = make_column(controller, "101", 0.0, 0.2)
    web.toggle("toonhq", "101")
    settle()
    d = pres.docked("101")
    assert d.card.side() == RIGHT_OF
    s.set_vertical(False)
    settle()
    d = pres.docked("101")
    anchor = web.anchor_rect("toonhq", "101")
    assert d.card.side() in (BELOW, ABOVE)
    card = card_global(d)
    assert card.top() > anchor.bottom() or card.bottom() < anchor.top()


def test_the_stamp_names_the_openings_beside(capsys, monkeypatch):
    from tests.test_strips_surface import Backend as SB, Strategy as SS
    from utils.strips import follow
    monkeypatch.setattr(follow, "_stamped", False)
    f = follow.StripFollower(SS(), SB(), geometry_fn=lambda wid: None, scale=1.0)
    f.start()
    line = [l for l in capsys.readouterr().out.splitlines() if l.startswith("[Strips] attach=")][0]
    f.shutdown()
    assert " turn=edge open=beside" in line


def test_the_painter_and_the_placement_name_the_sides_alike():
    assert (BELOW, ABOVE, RIGHT_OF, LEFT_OF) == (
        paint.CARD_BELOW, paint.CARD_ABOVE, paint.CARD_RIGHT_OF, paint.CARD_LEFT_OF)


@pytest.mark.parametrize("name,stamped", [("x11-transient", True), ("test", False)])
def test_the_stamp_says_an_x11_strip_takes_no_focus(capsys, monkeypatch, name, stamped):
    """focus=none: the strips offer no WM_TAKE_FOCUS (attach.py), so a click
    on one never makes it the active window. The live check starts here."""
    from tests.test_strips_surface import Backend as SB, Strategy as SS
    from utils.strips import follow
    monkeypatch.setattr(follow, "_stamped", False)
    strategy = SS()
    strategy.name = name
    f = follow.StripFollower(strategy, SB(), geometry_fn=lambda wid: None, scale=1.0)
    f.start()
    line = [l for l in capsys.readouterr().out.splitlines() if l.startswith("[Strips] attach=")][0]
    f.shutdown()
    assert (" focus=none" in line) is stamped
