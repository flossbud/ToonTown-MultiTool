"""Vertical strips: the same blocks in a column, turned by dragging a strip
to the left or right edge of its game window, clamped inside it on all four
sides, collapsed on a short window (never Home or Enable), and kept per toon
seat with its place."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from dataclasses import replace

import pytest
from PySide6.QtCore import QPoint, QPointF, QRect
from PySide6.QtGui import QColor, QImage, QPainter, QRegion

from tests.test_strips_controller import (            # noqa: F401  (fixtures)
    Settings, WIDS, rig, settle,
)
from tests.test_strips_move import Backend as MoveBackend, Strategy as MoveStrategy
from utils import settings_keys as sk
from utils.strips import layout as L
from utils.strips import position as P
from utils.strips.model import StripModel, WebEmblem
from utils.strips.strip_surface import StripSurface
from utils.strips.strip_widget import StripWidget
from utils.strips.tokens import FLAT_STYLE, NEON_STYLE

FULL = StripModel(name="Flossbud", accent="#4a8fe7", species="rabbit", home=True,
                  keep_alive=True, click_sync=False, keysets=(1, 2, 3), active=2,
                  web=(WebEmblem("toonhq"), WebEmblem("ttrtracker")))
MAGENTA = QColor(255, 0, 255)


@pytest.fixture(autouse=True)
def _app(qapp):
    yield qapp


def kinds(layout):
    return [(b.kind, b.number) for b in layout.blocks]


# -- the column ------------------------------------------------------------------

@pytest.mark.parametrize("style", [NEON_STYLE, FLAT_STYLE])
def test_the_column_is_the_rows_blocks_top_to_bottom(style):
    row = L.layout_strip(FULL, style, lambda _t: 60.0, L.NO_NAME)
    col = L.layout_strip(FULL, style, lambda _t: 60.0, L.FULL, vertical=True)
    assert col.vertical and not row.vertical
    assert kinds(col) == kinds(row)                   # same blocks, same order
    assert (L.NAME, 0) not in kinds(col)              # the plate's narrow form
    assert col.collapse >= L.NO_NAME                  # so the name goes to the counters
    assert kinds(col)[0] == (L.HOME, 0) and kinds(col)[-1] == ("web:ttrtracker", 0)
    assert col.width == style.height
    top = -1.0
    for b in col.blocks:
        assert b.rect.top() >= top                    # top to bottom, no overlap
        top = b.rect.bottom()
        assert 0.0 <= b.rect.left() and b.rect.right() <= col.width
        if b.kind != L.SEPARATOR:
            assert abs(b.rect.center().x() - col.width / 2) <= 0.5
    assert col.height == pytest.approx(col.blocks[-1].rect.bottom())


@pytest.mark.parametrize("style", [NEON_STYLE, FLAT_STYLE])
def test_separators_lie_across_a_column(style):
    col = L.layout_strip(FULL, style, lambda _t: 0.0, vertical=True)
    seps = [b.rect for b in col.blocks if b.kind == L.SEPARATOR]
    assert len(seps) == 2                             # after the tools, before the sites
    for r in seps:
        assert (r.width(), r.height()) == (style.sep_h, style.sep_w)


@pytest.mark.parametrize("style", [NEON_STYLE, FLAT_STYLE])
def test_a_short_window_collapses_the_column_never_home_or_the_portrait(style):
    tail = L.column_tail(style)
    full = L.layout_column(FULL, style, L.NO_NAME)
    no_web = L.layout_column(FULL, style, L.NO_WEB)
    least = L.layout_column(FULL, style, L.ACTIVE_SET_ONLY)

    def fit(h):
        return L.fit_strip(FULL, style, lambda _t: 0.0, 2000, vertical=True, client_height=h)

    assert fit(None).collapse == L.NO_NAME
    roomy = full.height + tail + L.CLIENT_MARGIN
    assert fit(roomy).collapse == L.NO_NAME
    got = fit(roomy - 1)
    assert got.collapse == L.NO_WEB and not any(k.startswith(L.WEB_PREFIX) for k, _ in kinds(got))
    got = fit(no_web.height + tail + L.CLIENT_MARGIN - 1)
    assert got.collapse == L.ACTIVE_SET_ONLY
    assert [n for k, n in kinds(got) if k == L.KEYSET] == [2]        # the active one
    assert (L.ADD, 0) in kinds(got)
    for h in (least.height, 120, 10):
        got = fit(h)
        assert (L.HOME, 0) in kinds(got) and (L.PORTRAIT, 0) in kinds(got)


def test_a_column_needs_the_client_height_and_steps_down_on_a_short_one():
    need = L.needed_width(FULL, "neon", 1.5, 1.0, 1.0, vertical=True)
    least = L.layout_column(FULL, NEON_STYLE, L.ACTIVE_SET_ONLY)
    assert need > (least.height + L.CLIENT_MARGIN) * 1.5             # grip and handle too
    short = L.needed_width(FULL, "neon", 1.25, 1.0, 1.0, vertical=True) + 1
    assert L.fitted_factor(FULL, "neon", 1.5, 1.5, short, 1.0, 1.0, vertical=True) == 1.25


# -- the turn rule ----------------------------------------------------------------

CLIENT = QRect(0, 0, 1000, 1000)


@pytest.mark.parametrize("vertical, x, y, want", [
    (False, 500, 500, False),
    (False, 110, 500, True), (False, 890, 500, True),       # into a side: turns
    (False, 130, 500, False),                               # not yet
    (False, 50, 50, False), (False, 950, 960, False),       # a corner keeps a row
    (True, 50, 50, True), (True, 30, 950, True),            # ... and a column
    (True, 150, 500, True), (True, 845, 500, True),         # in the hysteresis band
    (True, 170, 500, False), (True, 830, 500, False),       # out: a row again
    (True, 500, 950, False),                                # bottom middle: no corner
])
def test_column_wanted(vertical, x, y, want):
    assert P.column_wanted(vertical, CLIENT, x, y) is want


def test_column_wanted_reads_an_offset_client():
    c = QRect(1000, 400, 800, 600)
    assert P.column_wanted(False, c, 1000 + 0.10 * 800, 400 + 300)
    assert not P.column_wanted(False, c, 1000 + 0.10 * 800, 400 + 0.05 * 600)


# -- the widget -------------------------------------------------------------------

def column(style="neon", shown=True, scale=1.0, model=FULL):
    w = StripWidget()
    w.set_style(style)
    w.set_scale(scale)
    w.set_model(model)
    assert w.set_vertical(True) and not w.set_vertical(True)
    if shown:
        w._grip_present, w._grip_opacity = True, 1.0
    return w


def paint(w) -> QImage:
    image = QImage(w.size(), QImage.Format_ARGB32)
    image.fill(MAGENTA)
    p = QPainter(image)
    w.render_strip(p)
    p.end()
    return image


@pytest.mark.parametrize("style", ["neon", "flat"])
@pytest.mark.parametrize("scale", [1.0, 1.5])
def test_the_grip_lies_across_under_a_column_with_the_handle_under_it(style, scale):
    w = column(style, scale=scale)
    grip, handle = w.grip_rect(), w.handle_rect()
    last = w.strip_layout().blocks[-1]
    end = w.block_rect(last.kind, last.number)        # the column's last block
    assert grip.width() > grip.height()
    assert grip.top() > end.bottom()
    assert abs(grip.center().x() - end.center().x()) <= 1.0
    assert handle.top() >= grip.bottom() and handle.right() == pytest.approx(grip.right())
    box = w._box_rect()
    for r in (grip, handle, end, w.block_rect(L.HOME)):
        assert box.contains(r)
    assert box.width() == pytest.approx(w.row_size().width(), abs=1)
    assert w.rect().contains(w.handle_hit_rect().toAlignedRect())
    image = paint(w)
    for r in (grip, handle, end, w.block_rect(L.PORTRAIT)):
        assert image.pixelColor(r.center().toPoint()) != MAGENTA


def test_the_dots_turn_with_the_grip():
    """Three across and two down under a column: sample the pill's middle
    row and its middle column."""
    from utils.strips.paint import StripPainter
    w = column(scale=2.0)
    image = paint(w)
    g = w.grip_rect()
    row_y = g.center().y() - StripPainter.GRIP_PITCH * 2.0 / 2     # the upper row of dots
    xs = [x for x in range(int(g.left()) + 2, int(g.right()) - 2)
          if image.pixelColor(x, int(row_y)).lightness() > 180]
    runs = sum(1 for i, x in enumerate(xs) if i == 0 or x != xs[i - 1] + 1)
    assert runs == 3


def test_a_shown_column_takes_input_on_its_grip_and_handle_only_while_shown():
    hidden, shown = column(shown=False), column(shown=True)

    def region(w):
        out = QRegion()
        for r in w.input_rects():
            out = out.united(QRegion(r))
        return out

    for name in ("grip_rect", "handle_rect"):
        c = getattr(shown, name)().center().toPoint()
        assert region(shown).contains(c) and shown.shape_region().contains(c)
        assert not region(hidden).contains(c) and not hidden.shape_region().contains(c)
    e = shown.block_rect(L.PORTRAIT).center().toPoint()
    assert region(hidden).contains(e)


def test_a_solid_bar_wraps_the_column_and_the_grips_room():
    w = column()
    w.set_backdrop("solid", 70)
    bar = w.backdrop_rect()
    assert bar.contains(w.block_rect(L.HOME)) and bar.contains(w.grip_rect())
    assert bar.width() < w.grip_rect().width() * 2


# -- the surface: turning under the hand -------------------------------------------

@pytest.fixture
def surface(qapp):
    made = []

    def _make(client=(100, 50, 1000, 800), model=FULL, factor=1.0):
        s = StripSurface(MoveStrategy(), MoveBackend(), 1.0)
        s.set_size_policy(factor, 1.0)
        s.set_game_window("4242")
        s.set_model(model)
        s.strip.set_reduced_motion_fn(lambda: True)
        s.place(client)
        settle()
        made.append(s)
        return s

    yield _make
    for s in made:
        s.hide()
        s.deleteLater()
    settle()


def grip_global(s) -> QPointF:
    return QPointF(s.mapToGlobal(s.strip.grip_rect().center().toPoint()))


def drag_path(s, points, release=True):
    """Press on the grip and walk the pointer through `points` (global)."""
    press = grip_global(s)
    s.strip.drag_started.emit(press)
    for pt in points:
        s.strip.drag_moved.emit(QPointF(*pt))
    if release:
        s.strip.drag_finished.emit()
    settle()


def walk(a, b, steps=40):
    return [(a.x() + (b.x() - a.x()) * i / steps, a.y() + (b.y() - a.y()) * i / steps)
            for i in range(1, steps + 1)]


def inside(s) -> bool:
    return s.client_logical().contains(s.box_rect())


@pytest.mark.parametrize("side", ["left", "right"])
def test_dragged_to_a_side_it_turns_under_the_hand(surface, side, capsys):
    s = surface()
    c = s.client_logical()
    start = grip_global(s)
    x = c.left() + 0.06 * c.width() if side == "left" else c.left() + 0.94 * c.width()
    # Low enough for the column to stand above the hand (higher up, the
    # clamp would push it down and the grip below the pointer).
    end = QPointF(x, c.top() + 0.8 * c.height())
    capsys.readouterr()
    drag_path(s, walk(start, end), release=False)
    assert s.is_vertical() and s.strip.strip_layout().vertical
    assert capsys.readouterr().out.count("turned vertical") == 1
    g = grip_global(s)
    assert abs(g.x() - end.x()) <= 2 and abs(g.y() - end.y()) <= 2      # grip under the hand
    assert inside(s)
    # Back towards the middle: still a column inside the band, a row past it.
    band = QPointF(c.left() + (0.14 if side == "left" else 0.86) * c.width(), end.y())
    for pt in walk(end, band, 10):
        s.strip.drag_moved.emit(QPointF(*pt))
    assert s.is_vertical()
    # Far enough in for the whole row to stand left of the hand.
    mid = QPointF(c.left() + 0.7 * c.width(), end.y())
    for pt in walk(band, mid, 20):
        s.strip.drag_moved.emit(QPointF(*pt))
    assert not s.is_vertical()
    g = grip_global(s)
    assert abs(g.x() - mid.x()) <= 2 and abs(g.y() - mid.y()) <= 2
    s.strip.drag_finished.emit()
    assert inside(s)


def test_a_corner_keeps_a_row_a_row(surface):
    s = surface()
    c = s.client_logical()
    start = grip_global(s)
    corner = QPointF(c.left() + 0.05 * c.width(), c.top() + 0.05 * c.height())
    drag_path(s, walk(start, corner))
    assert not s.is_vertical() and inside(s)


def test_a_column_dragged_into_a_bottom_corner_stays_a_column(surface):
    s = surface()
    c = s.client_logical()
    left = QPointF(c.left() + 0.05 * c.width(), c.top() + 0.5 * c.height())
    drag_path(s, walk(grip_global(s), left))
    assert s.is_vertical()
    corner = QPointF(c.left() + 0.05 * c.width(), c.top() + 0.97 * c.height())
    drag_path(s, walk(grip_global(s), corner))
    assert s.is_vertical() and inside(s)


@pytest.mark.parametrize("dx, dy, sides", [
    (-5000, 0, "left"), (0, -5000, "top"), (0, 5000, "bottom"),
    (-5000, -5000, "left top"), (-5000, 5000, "left bottom"),
])
def test_a_column_is_kept_inside_on_every_side(surface, dx, dy, sides):
    s = surface()
    c = s.client_logical()
    drag_path(s, walk(grip_global(s), QPointF(c.left() + 0.05 * c.width(), c.center().y())))
    assert s.is_vertical()
    g = grip_global(s)
    # Along the left edge (inside the turn band) so it stays a column.
    target = QPointF(max(c.left() + 2, g.x() + dx), g.y() + dy)
    drag_path(s, walk(g, target))
    box, c = s.box_rect(), s.client_logical()
    assert c.contains(box), (box, c)
    flush = {"left": box.left() == c.left(), "top": box.top() == c.top(),
             "bottom": box.bottom() == c.bottom()}
    assert all(flush[side] for side in sides.split())
    # The whole column, grip and handle included.
    for r in (s.strip.grip_rect(), s.strip.handle_rect()):
        assert c.contains(s.mapToGlobal(r.center().toPoint()))


def test_a_column_on_the_right_is_flush_right(surface):
    s = surface()
    c = s.client_logical()
    drag_path(s, walk(grip_global(s), QPointF(c.left() + 0.97 * c.width(), c.center().y())))
    assert s.is_vertical()
    drag_path(s, walk(grip_global(s), QPointF(c.right() + 3000, c.center().y())))
    box, c = s.box_rect(), s.client_logical()
    assert s.is_vertical() and c.contains(box) and box.right() == c.right()


def test_the_column_follows_its_window_moving_and_shrinking(surface):
    s = surface()
    c = s.client_logical()
    drag_path(s, walk(grip_global(s), QPointF(c.left() + 0.95 * c.width(), c.top() + 0.6 * c.height())))
    assert s.is_vertical()
    drag_path(s, walk(grip_global(s), QPointF(c.right() + 2000, c.top() + 0.6 * c.height())))
    assert s.is_vertical() and s.box_rect().right() == c.right()
    s.place((400, 300, 700, 600))
    settle()
    assert s.is_vertical() and inside(s)
    assert s.box_rect().right() == s.client_logical().right()


def test_a_short_window_collapses_the_column_inside_it(surface):
    s = surface(client=(100, 50, 1000, 300))
    c = s.client_logical()
    drag_path(s, walk(grip_global(s), QPointF(c.left() + 0.05 * c.width(), c.center().y())))
    assert s.is_vertical()
    lay = s.strip.strip_layout()
    assert lay.collapse >= L.NO_WEB
    ks = kinds(lay)
    assert (L.HOME, 0) in ks and (L.PORTRAIT, 0) in ks
    assert inside(s)


def test_the_input_region_is_cut_again_after_a_turn(surface):
    s = surface()
    s.strip.show_grip()
    settle()
    c = s.client_logical()
    drag_path(s, walk(grip_global(s), QPointF(c.left() + 0.05 * c.width(), c.center().y())),
              release=False)
    assert s.is_vertical()
    assert s._backend.last.contains(s.strip.grip_rect().center().toPoint())
    last = s.strip.strip_layout().blocks[-1]
    assert s._backend.last.contains(s.strip.block_rect(last.kind, last.number).center().toPoint())
    s.strip.drag_finished.emit()


def test_a_reset_turns_a_column_back_into_a_row_at_top_centre(surface):
    s = surface()
    c = s.client_logical()
    drag_path(s, walk(grip_global(s), QPointF(c.left() + 0.05 * c.width(), c.center().y())))
    assert s.is_vertical()
    s.reset_place()
    settle()
    assert not s.is_vertical() and s.place_on_client() is None
    row_centre = s.box_rect().x() + s.strip.row_size().width() / 2
    assert abs(row_centre - c.center().x()) <= 1


def test_a_column_resizes_and_stays_inside(surface):
    s = surface(client=(100, 50, 1000, 900))
    c = s.client_logical()
    drag_path(s, walk(grip_global(s), QPointF(c.left() + 0.05 * c.width(), c.top() + 0.4 * c.height())))
    assert s.is_vertical()
    k0 = s.strip.scale()
    press = QPointF(s.mapToGlobal(s.strip.handle_rect().center().toPoint()))
    s.strip.resize_started.emit(press)
    s.strip.resize_moved.emit(press + QPointF(0, 120))
    s.strip.resize_finished.emit()
    settle()
    assert s.strip.scale() > k0 and s.is_vertical() and inside(s)
    s.strip.resize_started.emit(QPointF(s.mapToGlobal(s.strip.handle_rect().center().toPoint())))
    s.strip.resize_moved.emit(press + QPointF(0, 5000))
    s.strip.resize_finished.emit()
    settle()
    assert inside(s)


# -- kept per seat --------------------------------------------------------------------

def test_stored_form_reads_v_only():
    raw = {"0": {"fx": 0, "fy": 0.5, "o": "v"}, "1": {"fx": 1, "fy": 0.5, "o": "x"},
           "2": {"fx": 1, "fy": 0.5, "o": True}}
    got = sk.normalize_float_strip_places(raw)
    assert got == {0: {"fx": 0.0, "fy": 0.5, "o": "v"}, 1: {"fx": 1.0, "fy": 0.5},
                   2: {"fx": 1.0, "fy": 0.5}}
    assert sk.float_strip_places_for_storage(got)["0"] == {"fx": 0.0, "fy": 0.5, "o": "v"}


def _turn_strip(controller, wid, frac_x=0.05, frac_y=0.5):
    s = controller.follower.surface(wid)
    c = s.client_logical()
    drag_path(s, walk(grip_global(s), QPointF(c.left() + frac_x * c.width(),
                                              c.top() + frac_y * c.height())))
    return s


def test_a_column_is_kept_for_its_seat_and_comes_back_a_column(rig):
    settings = Settings()
    _session, controller, _rects = rig(settings=settings, size=None)
    s = _turn_strip(controller, "102")
    assert s.is_vertical()
    stored = sk.normalize_float_strip_places(settings.values[sk.FLOAT_STRIP_PLACES])
    assert stored[1].get("o") == "v"
    place = s.place_on_client()
    controller.shutdown()
    settle()
    _session, again, _rects = rig(settings=settings, size=None)          # the next run
    back = again.follower.surface("102")
    assert back.is_vertical()
    assert (back.place_on_client().fx, back.place_on_client().fy) == (
        pytest.approx(place.fx, abs=1e-3), pytest.approx(place.fy, abs=1e-3))
    assert back.client_logical().contains(back.box_rect())
    assert not again.follower.surface("101").is_vertical()


def test_reset_strips_turns_every_column_back(rig):
    settings = Settings()
    _session, controller, _rects = rig(settings=settings, size=None)
    _turn_strip(controller, "101")
    _turn_strip(controller, "103", frac_x=0.95)
    settings.set(sk.FLOAT_STRIP_PLACES, {})
    settle()
    from tests.test_strips_resize import finish_slides
    finish_slides()
    for wid in WIDS:
        s = controller.follower.surface(wid)
        assert not s.is_vertical() and s.place_on_client() is None, wid


def test_a_double_click_on_a_columns_grip_forgets_its_seat(rig):
    settings = Settings()
    _session, controller, _rects = rig(settings=settings, size=None)
    s = _turn_strip(controller, "101")
    _turn_strip(controller, "104", frac_x=0.95)
    s.reset_place()
    from tests.test_strips_resize import finish_slides
    finish_slides()
    stored = sk.normalize_float_strip_places(settings.values[sk.FLOAT_STRIP_PLACES])
    assert set(stored) == {3} and stored[3].get("o") == "v"
    assert not s.is_vertical()


def test_the_stamp_names_the_turn(capsys, monkeypatch):
    from tests.test_strips_surface import Backend as SB, Strategy as SS
    from utils.strips import follow
    monkeypatch.setattr(follow, "_stamped", False)
    f = follow.StripFollower(SS(), SB(), geometry_fn=lambda wid: None, scale=1.0)
    f.start()
    line = [l for l in capsys.readouterr().out.splitlines() if l.startswith("[Strips] attach=")][0]
    f.shutdown()
    assert " turn=edge" in line
