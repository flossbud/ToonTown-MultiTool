"""The chooser screen's widgets (utils/widgets/extras): tiles as switches,
the bubble following the pointer, the footer, the grid's rows and scrolling,
the pictures, and paint checks in both themes."""
import os

os.environ.setdefault("TTMT_NO_VENV_REEXEC", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QMovie
from PySide6.QtTest import QTest

from utils import motion
from utils.extras import catalogue as C
from utils.extras import plan as P
from utils.widgets.extras import paint as X
from utils.widgets.extras.chooser import HOST_W, ExtrasChooser
from utils.widgets.extras.parts import FOOTER_H
from utils.widgets.extras.tiles import GAP, MARGIN

DEFAULTS = {e.key: e.default for e in C.EXTRAS}


def _new_plan(extras=C.EXTRAS):
    return P.make_plan(extras, current=DEFAULTS, stored=(), presented_raw=None, first_run=True)


def _update_plan():
    return P.make_plan(C.EXTRAS, current=dict(DEFAULTS, keep_alive=True),
                       stored={"keep_alive"}, presented_raw=None, first_run=False)


@pytest.fixture
def make(qapp):
    made = []

    def _make(plan=None, dark=True, size=(880, 748)):
        w = ExtrasChooser(plan or _new_plan(), is_dark=dark)
        w.resize(*size)
        w.show()
        qapp.processEvents()
        made.append(w)
        return w

    yield _make
    for w in made:
        w.close()
        w.deleteLater()


def _px(widget, x, y) -> QColor:
    return widget.grab().toImage().pixelColor(int(x), int(y))


def _close(a: QColor, b, tol=14) -> bool:
    b = QColor(b)
    return all(abs(x - y) <= tol for x, y in ((a.red(), b.red()), (a.green(), b.green()),
                                              (a.blue(), b.blue())))


# ── structure ───────────────────────────────────────────────────────────────

def test_one_switch_per_extra_in_order_and_the_reminder_fills_the_spare_cell(make):
    w = make()
    grid = w.column.grid
    assert [t.key for t in grid.tiles] == [e.key for e in C.EXTRAS]
    assert all(t.isCheckable() for t in grid.tiles)
    assert w.values() == DEFAULTS
    assert len(grid.tiles) == 7                      # Big Brain Town is the seventh
    assert grid.rows() == 4 and grid.reminder is not None
    last = grid.tiles[-1].geometry()
    assert grid.reminder.geometry().top() == last.top()
    assert grid.reminder.geometry().left() > last.left()


def test_an_eighth_extra_fills_the_fourth_row_and_the_reminder_goes(make):
    extra = C.Extra("next", "The next extra", "Placeholder.", colour="#666666", glyph="plus",
                    picture="drawn:arrange")
    w = make(_new_plan(C.EXTRAS + (extra,)))
    grid = w.column.grid
    assert grid.rows() == 4 and grid.reminder is None


def test_new_tiles_carry_a_new_tag_on_their_top_edge(make):
    w = make(_update_plan())
    grid = w.column.grid
    assert sorted(grid._tags) == ["arrange_windows", "bigbraintown", "instant_action", "toonhq",
                                  "ttrtracker"]
    tile = grid.tile("toonhq")
    tag = grid._tags["toonhq"]
    card_top = tile.geometry().top() + MARGIN
    assert tag.geometry().top() == card_top - 8
    assert tag.geometry().right() < tile.geometry().right() - MARGIN - 9


def test_cards_are_eight_apart_and_share_the_height(make):
    w = make()
    a, b, c = (w.column.grid.tile(k).geometry() for k in ("keep_alive", "click_sync",
                                                          "instant_action"))
    assert b.left() - a.right() - 1 == GAP - 2 * MARGIN
    assert c.top() - a.bottom() - 1 == GAP - 2 * MARGIN
    assert abs(a.height() - c.height()) <= 1


def test_the_columns_and_footer(make):
    w = make()
    assert w.host.geometry().width() == HOST_W
    assert w.footer.geometry().height() == FOOTER_H
    assert w.footer.geometry().bottom() == w.height() - 1
    assert w.column.geometry().left() == HOST_W


# ── switching ───────────────────────────────────────────────────────────────

def test_a_click_flips_the_tile_and_the_bubble_shows_it(make):
    w = make()
    tile = w.tile("arrange_windows")
    QTest.mouseClick(tile, Qt.LeftButton, pos=tile.rect().center())
    assert tile.isChecked() is False
    assert w.values()["arrange_windows"] is False
    assert w.bubble_key() == "arrange_windows"


def test_the_bubble_follows_the_pointer_and_opens_on_the_first_tile(make, qapp):
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QEnterEvent
    w = make()
    assert w.bubble_key() == "keep_alive"
    tile = w.tile("toonhq")
    pos = QPointF(tile.rect().center())
    qapp.sendEvent(tile, QEnterEvent(pos, pos, QPointF(tile.mapToGlobal(pos.toPoint()))))
    assert w.bubble_key() == "toonhq" and tile._hover


def test_an_updating_player_opens_on_the_first_new_tile(make):
    assert make(_update_plan()).bubble_key() == "instant_action"


def test_keyboard_tab_focuses_tiles_with_a_ring_and_space_toggles(make, qapp):
    w = make()
    tile = w.tile("click_sync")
    tile.setFocus(Qt.TabFocusReason)
    qapp.processEvents()
    assert tile._focus_ring and w.bubble_key() == "click_sync"
    QTest.keyClick(tile, Qt.Key_Space)
    assert tile.isChecked() is True
    # The ring is drawn 3 px outside the card, in #3399ff.
    card = tile.geometry().adjusted(MARGIN, MARGIN, -MARGIN, -MARGIN)
    top_mid = tile.mapTo(w, QPoint(tile.width() // 2, MARGIN - 3))
    assert _close(_px(w, top_mid.x(), top_mid.y()), X.FOCUS, 40)
    assert card.isValid()


def test_a_click_gives_no_focus_ring(make):
    w = make()
    tile = w.tile("click_sync")
    QTest.mouseClick(tile, Qt.LeftButton, pos=tile.rect().center())
    assert tile._focus_ring is False


def test_continue_has_focus_so_enter_goes_on(make):
    w = make()
    assert w.continue_button.hasFocus() or w.focusWidget() is w.continue_button
    got = []
    w.continued.connect(got.append)
    QTest.keyClick(w.continue_button, Qt.Key_Return)
    QTest.keyClick(w.tile("toonhq"), Qt.Key_Enter)
    assert len(got) == 2 and got[0] == DEFAULTS


def test_the_footer_names_the_sites_switched_on(make):
    w = make()
    assert w.footer_text() == ("Change these any time in Settings › Features, "
                               "Games and Sites.")
    w.tile("ttrtracker").click()
    assert w.footer_text().startswith("Next you’ll sign in to TTR Tracker. ")
    w.tile("toonhq").click()
    assert w.footer_text().startswith("Next you’ll sign in to ToonHQ and TTR Tracker. ")


def test_keep_alive_switched_on_grows_its_note(make):
    w = make()
    tile = w.tile("keep_alive")
    assert tile.note()[0] == C.by_key("keep_alive").note
    tile.click()
    assert tile.note()[0] == C.KEEP_ALIVE_CONFIRM_NOTE


def test_the_switch_slides_in_160_ms_and_snaps_under_reduced_motion(make, monkeypatch, qapp):
    w = make()
    tile = w.tile("click_sync")
    tile.click()
    assert tile._anim.duration() == 160
    assert tile._anim.state() == tile._anim.State.Running
    monkeypatch.setattr(motion, "is_reduced", lambda: True)
    tile.click()
    assert tile._t == 0.0


# ── the grid's rows ─────────────────────────────────────────────────────────

def test_past_eight_tiles_the_grid_scrolls(make):
    more = tuple(C.Extra(f"x{i}", f"Extra {i}", "Placeholder.", colour="#666666",
                         glyph="plus", picture="drawn:arrange") for i in range(3))
    w = make(_new_plan(C.EXTRAS + more))
    assert w.column.scrolls is True
    assert w.column.grid.height() > w.column.scroll.viewport().height()


def test_a_short_window_scrolls_instead_of_squashing_the_tiles(make):
    w = make(size=(820, 400))
    assert w.column.scrolls is True
    grid = w.column.grid
    assert grid.row_height >= 58
    # Every tile's text fits its card.
    for t in grid.tiles:
        assert t.content_height(t.card_rect().width()) <= t.card_rect().height()


def test_at_full_size_six_tiles_fit_without_scrolling(make):
    w = make()
    assert w.column.scrolls is False


# ── paint ───────────────────────────────────────────────────────────────────

def test_the_host_column_is_the_stage_and_the_bubble_is_white(make):
    w = make()
    stage = _px(w, 6, w.height() - FOOTER_H - 300)
    assert stage.blue() > stage.red() + 40            # the blue stage
    bubble = _px(w, 275, 190)                          # beside the name, in the bubble
    assert bubble.lightness() > 200


def test_an_on_tile_is_bordered_in_its_colour_and_an_off_tile_in_the_themes(make):
    w = make()
    on = w.tile("arrange_windows")
    off = w.tile("click_sync")
    left_on = on.mapTo(w, QPoint(MARGIN, on.height() // 2))
    left_off = off.mapTo(w, QPoint(MARGIN, off.height() // 2))
    assert _close(_px(w, left_on.x(), left_on.y()),
                  X.mix("#43b862", "#ffffff", 0.70), 30)
    assert _close(_px(w, left_off.x(), left_off.y()), "#363636", 20)


def test_an_off_badge_is_grey_and_an_on_badge_has_its_colour(make):
    w = make()

    def badge_centre(key):
        t = w.tile(key)
        p = t.mapTo(w, QPoint(MARGIN + 11 + 8, t.height() // 2))
        return _px(w, p.x(), p.y())

    on = badge_centre("instant_action")
    off = badge_centre("keep_alive")
    assert on.saturation() > 120
    assert off.saturation() < 60


def test_a_new_tile_has_the_gold_ring(make):
    w = make(_update_plan())
    t = w.tile("toonhq")
    p = t.mapTo(w, QPoint(MARGIN - 1, t.height() // 2))
    assert _close(_px(w, p.x(), p.y()), X.GOLD_LIGHT, 40)


def test_light_theme_cards_and_footer(make):
    w = make(dark=False)
    t = w.tile("click_sync")
    p = t.mapTo(w, QPoint(t.width() // 2, MARGIN + 6))
    assert _px(w, p.x(), p.y()).lightness() > 240                  # a white card
    foot = _px(w, w.width() // 2, w.height() - 10)
    assert foot.lightness() > 200                                   # a pale footer
    stage = _px(w, 6, w.height() - FOOTER_H - 300)
    assert stage.blue() > stage.red() + 40                          # the stage stays


def test_continue_is_gold(make):
    w = make()
    b = w.continue_button
    p = b.mapTo(w, QPoint(10, b.height() // 2))
    assert _close(_px(w, p.x(), p.y()), X.GOLD, 20)


# ── pictures ────────────────────────────────────────────────────────────────

def test_footage_plays_while_its_extra_is_on(make, qapp):
    w = make()
    pic = w.host.picture
    w.tile("instant_action").pointed.emit("instant_action")
    assert pic.kind() == "footage:instant_action.webp"
    assert pic._movie is not None and pic._movie.state() == QMovie.Running
    w.tile("instant_action").click()                               # off
    assert pic._movie.state() == QMovie.NotRunning


def test_off_footage_rests_greyed_on_its_first_frame(make, qapp):
    w = make()
    pic = w.host.picture
    assert pic.kind() == "footage:keep_alive.webp" and not pic.playing()
    img = pic.grab().toImage()
    sat = [img.pixelColor(x, y).saturation() for x in range(20, 230, 20) for y in (30, 60, 90)]
    assert max(sat) < 90


def test_drawn_pictures_loop_only_while_on(make, qapp):
    w = make()
    pic = w.host.picture
    w.tile("arrange_windows").pointed.emit("arrange_windows")
    assert pic.kind() == "drawn:arrange" and pic.playing()
    w.tile("toonhq").pointed.emit("toonhq")
    assert pic.kind() == "drawn:site:toonhq.png" and not pic.playing()


def test_reduced_motion_rests_on_the_first_frame(make, monkeypatch):
    monkeypatch.setattr(motion, "is_reduced", lambda: True)
    w = make()
    pic = w.host.picture
    w.tile("instant_action").pointed.emit("instant_action")
    assert not pic.playing()
    w.tile("arrange_windows").pointed.emit("arrange_windows")
    assert not pic.playing()
