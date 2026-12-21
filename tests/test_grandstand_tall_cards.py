"""Tall cards (2026-12-06): the shelf's cards stretch to the panel, and the art
area shows each toon's own backdrop, pattern and saved pose.

Pure geometry first (card_size_for, card_layout, art_frame, fit_limit), then
the footer, the pose the card asks for, pixels of the painted card, and the
shelf's sizing and scrolling."""
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("TTMT_NO_VENV_REEXEC", "1")

import pytest
from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication, QWidget

from utils.toon_render_store import AccountToon
from utils.widget_text import tooltip_words
from utils.recent_toons import ToonRecord
from utils.widgets.grandstand import palette as gp
from utils.widgets.grandstand.card_shelf import (
    ADD_TOOLTIP, ADD_W, ROW_MARGINS, SHELF_GAP, CardShelf, fit_limit,
    shelf_card_size,
)
from utils.widgets.grandstand.model import (
    RosterEntry, played_text, roster_entry, toons_text,
)
from utils.widgets.grandstand.roster_card import (
    ART_INSET, CARD_ASPECT, CARD_H, CARD_MAX_H, CARD_MAX_W, CARD_W,
    TEXT_BLOCK, RosterCard, art_frame, card_layout, card_size_for,
)

OWNER = AccountToon("Flossbud", "a")

DAY = 86400.0
# A row the default 880x860 window gives the shelf (measured offscreen).
DEFAULT_ROW = (794, 299)


def _entry(aid="a", *, toon="Flossbud", species="dog", game="ttr",
           mode="render", state="idle", look=None, pose="portrait",
           played="", toon_count=0, footer="Primary", login_failed=False,
           message=""):
    return RosterEntry(
        account_id=aid, game=game, label="Gag alt", username="demouser",
        toon_name=toon, species=species, dna="74000000" if toon else "",
        accent="#4a8fe7", footer=footer, portrait_mode=mode, state=state,
        message=message, raw_error="", pose=pose, login_failed=login_failed,
        look=dict(look or {}), played=played, toon_count=toon_count)


def _land(store, name, pose, colour, dna="74000000", game="ttr"):
    """One pose on disk: a 64 px transparent square holding a 24 px block of
    `colour` in its middle, so the backdrop shows around the 'toon'."""
    path = store.path_for(game, name, dna, pose)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    img = QImage(64, 64, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.fillRect(20, 20, 24, 24, QColor(colour))
    p.end()
    assert img.save(path, "PNG")
    assert store.mark_landed(game, name, dna, pose)


def _land_set(store, name, colour, dna="74000000"):
    store.note_dna("ttr", name, dna)
    for pose in store.poses:
        _land(store, name, pose, colour, dna)
    assert store.promote_if_complete("ttr", name)


def _grab(card):
    """The card at the default window's size, painted."""
    card.set_card_size(card_size_for(DEFAULT_ROW[1]))
    host = QWidget()
    host.resize(card.size())
    card.setParent(host)
    card.move(0, 0)
    host.show()
    QApplication.instance().processEvents()
    img = card.grab().toImage()
    return host, img


def _close(a, b):
    return (abs(a.red() - b.red()) + abs(a.green() - b.green())
            + abs(a.blue() - b.blue())) <= 24


# ── the size rule ───────────────────────────────────────────────────────────

def test_the_smallest_card_is_the_floor():
    assert card_size_for(0) == QSize(CARD_W, CARD_H) == QSize(164, 216)
    assert card_size_for(CARD_H) == QSize(CARD_W, CARD_H)


def test_the_width_follows_the_height_at_the_mockups_proportions():
    """The mockup's card is 196 x 356."""
    assert card_size_for(356) == QSize(196, 356)
    assert CARD_ASPECT == 0.55
    for h in range(300, CARD_MAX_H + 1, 7):
        assert card_size_for(h).width() == round(h * CARD_ASPECT)


def test_the_card_stops_growing_at_the_largest_card():
    assert card_size_for(CARD_MAX_H) == QSize(CARD_MAX_W, CARD_MAX_H) == QSize(248, 450)
    assert card_size_for(2000) == QSize(CARD_MAX_W, CARD_MAX_H)


def test_the_size_never_shrinks_as_the_height_grows():
    last = card_size_for(0)
    for h in range(0, 600):
        size = card_size_for(h)
        assert size.width() >= last.width() and size.height() >= last.height()
        last = size


# ── the layout ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("h", [CARD_H, 299, 356, CARD_MAX_H])
def test_every_rectangle_sits_where_the_mockup_puts_it(h):
    size = card_size_for(h)
    w, h = size.width(), size.height()
    lay = card_layout(w, h)
    card = QRect(0, 0, w, h)
    # The art area: 8 px in from three sides, the text block under it.
    assert lay.art == QRect(ART_INSET, ART_INSET, w - 2 * ART_INSET,
                            h - ART_INSET - TEXT_BLOCK)
    # Star top-left, party chip top-right, pencil and gear in the bottom
    # corners, the action between them: all on the art.
    star = QRect(lay.star, QSize(26, 26))
    ribbon = QRect(lay.ribbon, QSize(24, 24))
    pencil = QRect(lay.pencil, QSize(24, 24))
    gear = QRect(lay.gear, QSize(24, 24))
    for r in (star, ribbon, pencil, gear, lay.action):
        assert lay.art.contains(r), r
    assert star.center().x() < lay.art.center().x() < ribbon.center().x()
    assert star.center().y() < lay.art.center().y() < pencil.center().y()
    assert pencil.right() < lay.action.left() and lay.action.right() < gear.left()
    assert not star.intersects(pencil) and not ribbon.intersects(gear)
    # Under the art: name, user name, the hairline, the footer, in order.
    art_bottom = lay.art.y() + lay.art.height()
    assert art_bottom < lay.name.top() < lay.user.top() < lay.rule_y < lay.footer.top()
    assert lay.footer.bottom() < h - 4
    for r in (lay.name, lay.user, lay.footer):
        assert card.contains(r)


def test_the_text_block_is_the_same_height_on_every_card():
    a, b = card_layout(164, 216), card_layout(248, 450)
    assert (a.footer.y() - a.art.bottom()) == (b.footer.y() - b.art.bottom())


# ── framing ─────────────────────────────────────────────────────────────────

def test_a_bust_starts_at_the_top_and_is_cut_by_the_bottom_edge():
    art = card_layout(164, 299).art
    frame = art_frame(art, "portrait", "dog")
    assert frame.top() == pytest.approx(art.y(), abs=1)
    assert frame.bottom() > art.y() + art.height()           # cut at the chest
    assert frame.center().x() == pytest.approx(art.center().x() + 0.5, abs=1)


@pytest.mark.parametrize("pose", ["portrait", "portrait-thinking", "waving",
                                  "crying", "cake-topper", "laffmeter"])
@pytest.mark.parametrize("h", [CARD_H, 299, CARD_MAX_H])
def test_a_render_never_ends_above_the_art_s_bottom_edge(pose, h):
    """A render's bust (or legs) stops at its own edge; that edge must never
    show inside the art area, at any card size. A square shorter than the art
    stands on the art's bottom edge, with backdrop above the head."""
    size = card_size_for(h)
    art = card_layout(size.width(), size.height()).art
    frame = art_frame(art, pose, "cat")
    art_bottom = art.y() + art.height()
    assert frame.bottom() >= art_bottom - 1
    if frame.height() >= art.height():
        assert frame.top() <= art.y() + 1
    else:
        assert frame.bottom() == pytest.approx(art_bottom, abs=1)


def test_a_standing_toon_is_shown_large_and_cut_at_the_legs():
    art = card_layout(164, 299).art
    frame = art_frame(art, "waving")
    assert frame.height() > art.height()


def test_a_head_render_and_a_race_icon_are_centred():
    art = card_layout(164, 299).art
    for frame in (art_frame(art, "head"),
                  art_frame(art, "portrait", "bear", "species")):
        assert frame.center().y() == pytest.approx(art.center().y() + 0.5, abs=1)
        assert frame.height() <= art.height()


# ── the shelf's fit rule ────────────────────────────────────────────────────

def test_four_accounts_in_the_default_window_take_the_full_height():
    assert shelf_card_size(299, 794, 4) == card_size_for(299) == QSize(164, 299)


def test_a_tall_narrow_window_stops_the_cards_where_four_still_fit():
    """880 x 1000: the row is 439 tall, but four 241 px cards would not fit
    in 794 px. The cards stop at the tallest size that fits all four."""
    size = shelf_card_size(439, 794, 4)
    room = 794 - ROW_MARGINS[0] - ROW_MARGINS[2] - ADD_W - 4 * SHELF_GAP
    assert 4 * size.width() <= room
    bigger = card_size_for(size.height() + 1)
    assert 4 * bigger.width() > room
    assert size.width() == round(size.height() * CARD_ASPECT)


def test_too_many_accounts_scroll_at_full_size():
    """Eight never fit at 880 px, so there is nothing to shrink for."""
    assert fit_limit(794, 8) == CARD_MAX_H
    assert shelf_card_size(299, 794, 8) == card_size_for(299)


def test_no_accounts_and_wide_rows_have_no_width_limit():
    assert fit_limit(794, 0) == CARD_MAX_H
    assert fit_limit(1314, 4) == CARD_MAX_H
    assert shelf_card_size(474, 1314, 4) == QSize(CARD_MAX_W, CARD_MAX_H)


def test_the_width_limit_never_goes_below_the_smallest_card():
    for row_w in range(300, 1400, 13):
        for count in range(1, 9):
            assert fit_limit(row_w, count) >= CARD_H


# ── the model ───────────────────────────────────────────────────────────────

def test_the_footer_words():
    now = 1_000_000_000.0
    assert played_text(None, now) == ""
    assert played_text(now - 60, now) == "Played today"
    assert played_text(now - 1.2 * DAY, now) == "Played yesterday"
    assert played_text(now - 4 * DAY, now) == "Played 4d ago"
    assert toons_text(0) == "" and toons_text(1) == "1 toon"
    assert toons_text(3) == "3 toons"


def _rec(name, played_at, species="dog"):
    return ToonRecord(name, "ttr", "74000000", 100, 120, species, None, played_at)


def _built(toons, look=None, rec=None):
    rec = rec or (toons[0] if toons else None)
    return roster_entry(account_id="a", game="ttr", label="L", username="u",
                        rec=rec, entry=look or {}, state="idle", message="",
                        raw_error="", is_primary=False, toons=toons)


def test_the_entry_carries_the_newest_played_time_and_the_seen_toons():
    now = time.time()
    e = _built([_rec("A", now - 3 * DAY), _rec("B", now - 1.2 * DAY),
                _rec("C", None)])
    assert e.toon_count == 3
    assert e.played == "Played yesterday"
    assert e.played_at == pytest.approx(now - 1.2 * DAY)


def test_an_account_never_stamped_keeps_todays_footer():
    e = _built([_rec("A", None)])
    assert e.played == "" and e.footer == "Last played"


def test_a_ten_minute_restamp_does_not_change_the_entry():
    """A playing toon is re-stamped every ten minutes; a capture that changes
    nothing the card shows must not rebuild the shelf (launch_tab compares
    entries)."""
    now = time.time()
    a = _built([_rec("A", now - 1200)])
    b = _built([_rec("A", now - 600)])
    assert a.played_at != b.played_at and a == b


def test_the_entry_carries_the_toons_look():
    look = {"portrait": {"color": "#12ab34"}, "pose": "waving"}
    e = _built([_rec("A", None)], look=look)
    assert e.look == look and e.pose == "waving"
    toonless = roster_entry(account_id="a", game="ttr", label="L", username="u",
                            rec=None, entry=look, state="idle", message="",
                            raw_error="", is_primary=False)
    assert toonless.look == {} and toonless.toon_count == 0


# ── the footer ──────────────────────────────────────────────────────────────

@pytest.fixture
def card(qapp, render_cache):
    c = RosterCard()
    c.set_card_size(card_size_for(299))
    yield c
    c.deleteLater()


def test_idle_shows_when_it_was_played_and_how_many_toons(card):
    card.set_entry(_entry(played="Played yesterday", toon_count=4))
    assert card.footer_text() == "Played yesterday"
    assert card.count_text() == "4 toons"
    assert card.count.geometry().right() <= card.layout_rects().footer.right() + 1
    assert card.footer.geometry().right() < card.count.geometry().left()


def test_without_a_played_stamp_todays_footer_is_the_fallback(card):
    card.set_entry(_entry(played="", footer="Primary", toon_count=1))
    assert card.footer_text() == "Primary"
    assert card.count_text() == "1 toon"


def test_no_seen_toons_shows_no_count(card):
    card.set_entry(_entry(toon=None, species=None, mode="waiting",
                          footer="No toon yet"))
    assert card.footer_text() == "No toon yet"
    assert card.count_text() == ""


def test_a_status_takes_the_left_side_and_keeps_the_count_when_both_fit(card):
    card.set_entry(_entry(played="Played yesterday", toon_count=4))
    card.set_state("running")
    assert card.footer_text() == "Running" and card.count_text() == "4 toons"
    assert card.dot_visible()
    assert card.dot.geometry().right() <= card.footer.geometry().left() + 4
    card.set_state("need_2fa")
    assert card.footer_text() == "2FA required" and card.count_text() == "4 toons"


def test_a_status_that_needs_the_whole_line_takes_it(card):
    card.set_entry(_entry(played="Played yesterday", toon_count=4))
    card.set_state("failed", "Login failed: the password you entered is wrong")
    assert card.count_text() == ""
    assert card.footer.width() == card.layout_rects().footer.width()
    assert tooltip_words(card.footer).startswith("Login failed")


def test_fix_login_keeps_its_pill_and_the_count(card):
    card.set_entry(_entry(played="Played yesterday", toon_count=2,
                          login_failed=True))
    assert card.shows_fix_login()
    assert card.fix_pill.isVisibleTo(card) and not card.footer.isVisibleTo(card)
    assert card.count_text() == "2 toons"
    row = card.layout_rects().footer
    assert card.fix_pill.geometry().left() == row.left()
    assert card.fix_pill.geometry().right() < card.count.geometry().left()


def test_a_long_name_is_elided_and_kept_in_its_tooltip(card):
    long = "Professor Hector Pepperoni the Third"
    card.set_entry(RosterEntry(**{**_entry().__dict__, "toon_name": long}))
    assert card.name.text() != long and card.name.text().endswith("…")
    assert tooltip_words(card.name) == long
    assert card.name_text() == long


# ── the pose the card draws ─────────────────────────────────────────────────

def test_the_card_draws_the_saved_pose(render_cache, card):
    _facade, store, _pf = render_cache
    _land_set(store, OWNER, "#ff0000")
    card.set_entry(_entry(pose="waving", look={"pose": "waving"}))
    assert card.requested_pose() == "waving"
    assert card.portrait_pixmap() is not None


def test_until_the_saved_pose_lands_the_stage_pose_stands_in(render_cache, card):
    facade, store, pf = render_cache
    store.note_dna("ttr", OWNER, "74000000")
    _land(store, OWNER, "portrait", "#ff0000")
    card.set_entry(_entry(pose="crying", look={"pose": "crying"}))
    pm = card.portrait_pixmap()
    assert pm is not None
    assert pm.toImage().pixelColor(32, 32) == QColor("#ff0000")
    key = ("ttr", OWNER, "74000000", "crying")
    assert key in pf._queue or key in pf._in_flight          # asked for
    _land(store, OWNER, "crying", "#00ff00")
    pf.render_landed.emit("ttr", "Flossbud", "crying")
    assert card.portrait_pixmap().toImage().pixelColor(32, 32) == QColor("#00ff00")


# ── pixels ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("is_dark", [True, False])
def test_the_art_area_is_the_toons_backdrop_with_the_toon_on_it(
        render_cache, qapp, is_dark):
    _facade, store, _pf = render_cache
    _land_set(store, OWNER, "#ff0000")
    c = RosterCard()
    c.apply_theme(is_dark)
    c.set_entry(_entry(look={"portrait": {"color": "#12ab34"}}))
    host, img = _grab(c)
    art = c.layout_rects().art
    frame = c.art_frame()
    # The backdrop at the art's left edge, below the star chip.
    assert _close(img.pixelColor(art.x() + 3, art.y() + 60), QColor("#12ab34"))
    # The toon (the render's red block) in the middle of its frame.
    mid = frame.center().toPoint()
    assert _close(img.pixelColor(mid.x(), min(mid.y(), art.bottom() - 2)),
                  QColor("#ff0000"))
    # Outside the art area: the card, not the backdrop.
    assert not _close(img.pixelColor(art.x() + 3, art.bottom() + 6),
                      QColor("#12ab34"))
    host.close()


def test_a_look_with_no_backdrop_falls_back_to_the_neutral(render_cache, qapp):
    _facade, store, _pf = render_cache
    _land_set(store, OWNER, "#ff0000")
    c = RosterCard()
    c.set_entry(_entry(look={}))
    host, img = _grab(c)
    art = c.layout_rects().art
    assert _close(img.pixelColor(art.x() + 3, art.y() + 60), gp.portrait_fallback(True))
    host.close()


def test_the_pattern_is_drawn_over_the_backdrop(render_cache, qapp):
    _facade, store, _pf = render_cache
    _land_set(store, OWNER, "#ff0000")

    def light_pixels(look):
        c = RosterCard()
        c.set_entry(_entry(look=look))
        host, img = _grab(c)
        art = c.layout_rects().art
        n = sum(1 for y in range(art.y() + 40, art.bottom() - 30)
                for x in range(art.x() + 1, art.x() + 22)
                if img.pixelColor(x, y).lightness() > 200)
        host.close()
        return n

    plain = {"portrait": {"color": "#202060"}}
    dotted = {"portrait": {"color": "#202060",
                           "pattern": {"name": "dots", "color": "#ffffff"}}}
    assert light_pixels(plain) == 0
    assert light_pixels(dotted) > 20


def test_a_gradient_backdrop_runs_corner_to_corner(render_cache, qapp):
    _facade, store, _pf = render_cache
    _land_set(store, OWNER, "#ff0000")
    c = RosterCard()
    c.set_entry(_entry(look={"portrait": {"gradient": {"start": "#ff0000",
                                                       "end": "#0000ff"}}}))
    host, img = _grab(c)
    art = c.layout_rects().art
    top = img.pixelColor(art.x() + 3, art.y() + 40)
    low = img.pixelColor(art.x() + 3, art.bottom() - 30)
    assert top.red() > low.red() and top.blue() < low.blue()
    host.close()


@pytest.mark.parametrize("backdrop", ["#ffffff", "#101010"])
@pytest.mark.parametrize("is_dark", [True, False])
def test_the_chips_stand_out_from_any_backdrop(render_cache, qapp, is_dark,
                                               backdrop):
    """The chips carry their own glass and ring (palette.art_chip), so they
    read on a toon's brightest or darkest backdrop. Probed on the chip's edge
    band (ring and glass), away from its glyph."""
    _facade, store, _pf = render_cache
    _land_set(store, OWNER, "#ff0000")
    c = RosterCard()
    c.apply_theme(is_dark)
    c.set_entry(_entry(look={"portrait": {"color": backdrop}}))
    host, img = _grab(c)
    art = c.layout_rects().art
    assert _close(img.pixelColor(art.x() + 3, art.y() + 60), QColor(backdrop))
    for chip in (c.star, c.ribbon):
        g = chip.geometry()
        band = [img.pixelColor(x, g.center().y()) for x in range(g.x(), g.x() + 4)]
        assert any(not _close(px, QColor(backdrop)) for px in band), (
            chip.objectName(), [px.name() for px in band])
    host.close()


@pytest.mark.parametrize("is_dark", [True, False])
def test_a_card_in_the_party_has_the_blue_outline(render_cache, qapp, is_dark):
    c = RosterCard()
    c.apply_theme(is_dark)
    c.set_entry(_entry())
    c.set_selected(True)
    c.set_position(2)
    host, img = _grab(c)
    blue = gp.card_surface("#4a8fe7", True, is_dark)["border"]
    assert _close(img.pixelColor(c.width() // 2, 1), blue)
    assert c.ribbon_text() == "2"
    c.set_selected(False)
    c.set_position(None)
    img = c.grab().toImage()
    assert not _close(img.pixelColor(c.width() // 2, 1), blue)
    assert c.ribbon_text() == "+"
    host.close()


@pytest.mark.parametrize("is_dark", [True, False])
def test_an_account_with_no_toon_gets_a_neutral_art_area(render_cache, qapp, is_dark):
    c = RosterCard()
    c.apply_theme(is_dark)
    c.set_entry(_entry(toon=None, species=None, mode="waiting",
                       footer="No toon yet"))
    host, img = _grab(c)
    art = c.layout_rects().art
    assert _close(img.pixelColor(art.x() + 3, art.center().y()),
                  gp.card_art_empty(is_dark))
    host.close()


def test_a_corporate_clash_toon_shows_its_race_on_its_backdrop(render_cache, qapp):
    c = RosterCard()
    c.set_entry(_entry(game="cc", species="bear", mode="species",
                       look={"portrait": {"color": "#ffd76a"}}))
    host, img = _grab(c)
    art = c.layout_rects().art
    assert _close(img.pixelColor(art.x() + 3, art.y() + 60), QColor("#ffd76a"))
    centre = img.pixelColor(art.center())
    assert not _close(centre, QColor("#ffd76a"))           # the race is drawn
    host.close()


# ── the shelf ───────────────────────────────────────────────────────────────

@pytest.fixture
def shelf(qapp, render_cache):
    host = QWidget()
    s = CardShelf(host)
    host.show()
    yield s
    host.close()
    host.deleteLater()
    qapp.processEvents()


def _set_height(shelf, w, h):
    shelf.parentWidget().resize(w, h)
    shelf.setGeometry(0, 0, w, h)
    for _ in range(4):
        QApplication.instance().processEvents()


def _four(shelf):
    shelf.set_entries([_entry(a) for a in "abcd"])


def test_the_cards_stretch_with_the_panel(shelf):
    _four(shelf)
    _set_height(shelf, 818, 381)                 # the default window's panel
    assert [c.size() for c in shelf.cards()] == [QSize(164, 299)] * 4
    _set_height(shelf, 818, 330)
    assert shelf.cards()[0].height() < 299
    assert len({c.size().toTuple() for c in shelf.cards()}) == 1


def test_the_add_tile_is_slim_and_as_tall_as_the_cards(shelf):
    _four(shelf)
    _set_height(shelf, 818, 381)
    assert shelf.add_tile.size() == QSize(ADD_W, shelf.cards()[0].height())
    assert shelf.add_tile.text() == "+"
    assert tooltip_words(shelf.add_tile) == ADD_TOOLTIP == "Add account"
    assert shelf.strip_widgets()[-1] is shelf.add_tile


def test_past_the_largest_card_the_panel_stops_growing(shelf):
    shelf.set_entries([_entry("a")])
    _set_height(shelf, 1338, 1200)
    assert shelf.cards()[0].size() == QSize(CARD_MAX_W, CARD_MAX_H)
    assert shelf.height() == shelf.maximumHeight() < 1200


def test_a_narrow_panel_caps_its_height_where_its_accounts_fit(shelf):
    _four(shelf)
    _set_height(shelf, 818, 900)
    size = shelf.cards()[0].size()
    assert size == shelf_card_size(10_000, shelf.scroll.width(), 4)
    assert shelf.fade_sides() == ()                      # nothing scrolls
    assert shelf.maximumHeight() < 900


def test_too_many_accounts_scroll_without_shrinking_the_cards(shelf):
    shelf.set_entries([_entry(str(i)) for i in range(8)])
    _set_height(shelf, 818, 381)
    bar = shelf.scroll.horizontalScrollBar()
    assert bar.maximum() > 0
    assert shelf.fade_sides() == ("right",)
    # The bar's room is kept whether or not it shows: same size as four.
    assert shelf.cards()[0].size() == QSize(164, 299)
    strip = shelf._strip.minimumSizeHint().height()
    assert strip <= shelf.scroll.viewport().height()


def test_the_floor_is_the_smallest_card_whatever_the_cards_are_now(shelf):
    """A floor that grew with the cards would stop the window from ever
    getting shorter again."""
    _four(shelf)
    _set_height(shelf, 818, 520)
    assert shelf.cards()[0].height() > CARD_H
    assert shelf.scroll.minimumHeight() == CARD_H + ROW_MARGINS[1] + ROW_MARGINS[3]


def test_the_card_size_is_a_function_of_the_panel_alone(shelf):
    """Growing and shrinking through the same heights gives the same cards:
    nothing about a previous size, or the scroll bar, feeds back."""
    _four(shelf)
    seen = {}
    for h in list(range(300, 560, 9)) + list(range(560, 300, -9)):
        _set_height(shelf, 818, h)
        size = shelf.cards()[0].size().toTuple()
        assert seen.setdefault(shelf.height(), size) == size
