"""Roster card identity: portrait pose, controls, selection, star.

Tall cards (2026-12-06): the card draws the toon's saved pose. An entry with
no saved pose carries the default, "portrait" (POSE below)."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("TTMT_NO_VENV_REEXEC", "1")

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from tests._render_fixtures import complete_set
from utils.toon_render_store import AccountToon
from utils.widget_text import tooltip_words
from utils.toon_renders import PREVIOUS_LOOK_TOOLTIP, ToonRenders
from utils.widgets.grandstand import palette as gp
from utils.widgets.grandstand.model import RosterEntry
from utils.widgets.grandstand.roster_card import (
    CARD_H, CARD_W, RosterCard,
)

OWNER = AccountToon("Flossbud", "a")

POSE = "portrait"       # what a card draws for a toon with no saved pose


def _entry(aid="a", *, toon="Flossbud", species="cat", game="ttr",
           footer="Primary", mode="render", state="idle"):
    return RosterEntry(
        account_id=aid, game=game, label="Gag alt", username="demouser",
        toon_name=toon, species=species, dna="74000000" if toon else "",
        accent="#4a8fe7", footer=footer, portrait_mode=mode,
        state=state, message="", raw_error="")


@pytest.fixture
def card(qapp, render_cache):
    c = RosterCard()
    c.set_entry(_entry())
    return c


@pytest.fixture
def hosted(qapp, render_cache):
    """A card owned by a parent, the way the shelf owns it.

    A standalone top-level card cannot express a resting state offscreen: Qt
    activates it on show() AND the offscreen cursor sits at the origin, inside
    a card mapped to (2,2). Both conditions legitimately reveal the controls
    (handoff §4.1d hover, §5 focus), so the widget is right and an unhosted
    assertion is simply unobservable. Host it and park focus on a sibling.
    """
    host = QWidget()
    host.resize(420, 420)
    sink = QPushButton("focus sink", host)   # someone else must own focus
    sink.move(0, 0)
    c = RosterCard(host)
    c.set_entry(_entry())
    c.move(240, 180)                         # clear of the cursor's origin
    host.show()
    qapp.processEvents()
    sink.setFocus()
    qapp.processEvents()
    yield c
    host.close()
    host.deleteLater()
    qapp.processEvents()


def test_a_new_card_is_the_smallest_card(card):
    """The shelf sizes its cards; until it does, a card is the smallest one."""
    assert (CARD_W, CARD_H) == (164, 216)
    assert card.size().width() == CARD_W
    assert card.size().height() == CARD_H


def test_shows_the_toon_name_and_username(card):
    assert card.name_text() == "Flossbud"
    assert card.user_text() == "demouser"


def test_falls_back_to_the_label_when_there_is_no_toon(qapp):
    c = RosterCard()
    c.set_entry(_entry(toon=None, footer="No toon yet", mode="waiting"))
    assert c.name_text() == "Gag alt"
    assert c.footer_text() == "No toon yet"


def test_cards_request_the_toons_saved_pose(card):
    """Tall cards reverse handoff §4.1d's 'always the head pose': the card
    draws the pose the Appearance editor saved, so an edit shows on the
    shelf. With no saved pose, the default."""
    assert card.requested_pose() == POSE
    e = _entry()
    card.set_entry(RosterEntry(**{**e.__dict__, "pose": "waving",
                                  "look": {"pose": "waving"}}))
    assert card.requested_pose() == "waving"


def test_selection_toggles_and_reports(card):
    assert card.is_selected() is False
    card.set_selected(True)
    assert card.is_selected() is True


def test_position_badge_shows_stage_place(card):
    card.set_selected(True)
    card.set_position(3)
    assert card.ribbon_text() == "3"


def test_unselected_ribbon_is_a_plus(card):
    card.set_selected(False)
    card.set_position(None)
    assert card.ribbon_text() == "+"


def test_body_click_emits_with_the_account_id(card):
    seen = []
    card.clicked.connect(seen.append)
    QTest.mouseClick(card, Qt.LeftButton, pos=QPoint(CARD_W // 2, CARD_H // 2))
    assert seen == ["a"]


def test_star_click_does_not_also_select(card):
    """Handoff §4.1d: the star needs stopPropagation against the card."""
    body, stars = [], []
    card.clicked.connect(body.append)
    card.star_clicked.connect(stars.append)
    QTest.mouseClick(card.star, Qt.LeftButton, pos=QPoint(6, 6))
    assert stars == ["a"]
    assert body == []


def test_pencil_and_gear_emit_their_own_intents(card):
    edits, gears = [], []
    card.edit_clicked.connect(edits.append)
    card.gear_clicked.connect(gears.append)
    QTest.mouseClick(card.pencil, Qt.LeftButton, pos=QPoint(6, 6))
    QTest.mouseClick(card.gear, Qt.LeftButton, pos=QPoint(6, 6))
    assert edits == ["a"] and gears == ["a"]


def test_pencil_and_gear_are_hidden_until_hover(hosted, qapp):
    assert hosted.controls_revealed() is False
    hosted.enterEvent(None)
    assert hosted.controls_revealed() is True
    hosted.leaveEvent(None)
    assert hosted.controls_revealed() is False


def test_focus_also_reveals_the_controls(hosted, qapp):
    """Hover-only controls must be keyboard-reachable (handoff §5)."""
    hosted.setFocus()
    qapp.processEvents()
    assert hosted.controls_revealed() is True


def test_the_chips_are_in_the_tab_order(hosted):
    """focusPolicy is what makes Tab reach these controls at all. It cannot be
    inferred from setFocus(), which bypasses the policy entirely."""
    assert hosted.pencil.focusPolicy() == Qt.TabFocus
    assert hosted.gear.focusPolicy() == Qt.TabFocus


def test_tab_from_the_card_reaches_one_of_its_own_controls(hosted, qapp):
    """Tab from the focused card must land on a control the card owns, not skip
    past it to the next widget in the window."""
    hosted.setFocus()
    qapp.processEvents()
    assert hosted.focusNextChild() is True
    landed = QApplication.focusWidget()
    assert landed is not None and hosted.isAncestorOf(landed)


def test_tabbing_from_the_card_to_a_chip_keeps_the_controls_revealed(hosted, qapp):
    """Focus moving card -> pencil is movement WITHIN the card, not away."""
    hosted.setFocus()
    qapp.processEvents()
    assert hosted.controls_revealed() is True
    hosted.pencil.setFocus()
    qapp.processEvents()
    assert hosted.pencil.hasFocus() is True
    assert hosted.controls_revealed() is True


def test_action_stays_revealed_as_focus_moves_within_card(hosted, qapp):
    """The action belongs to the same focus cluster as pencil and gear."""
    hosted.set_state("idle")
    hosted.set_selected(False)
    assert hosted.action_visible() is False
    hosted.setFocus()
    qapp.processEvents()
    assert hosted.action_visible() is True
    hosted.pencil.setFocus()
    qapp.processEvents()
    assert hosted.pencil.hasFocus() is True
    assert hosted.action_visible() is True


def test_keyboard_can_trigger_the_pencil_and_gear(hosted, qapp):
    """Handoff §5: revealing a control is worthless if only a mouse can use it.

    `hasFocus()` confirms that each revealed chip accepted programmatic focus
    before activation. Tab reachability is pinned separately: `setFocus()` and
    `keyClick` both bypass focus policy and cannot prove tab order themselves.
    """
    edits, gears = [], []
    hosted.edit_clicked.connect(edits.append)
    hosted.gear_clicked.connect(gears.append)

    # The card's own focus is what reveals the chips; a hidden chip cannot be
    # focused.
    hosted.setFocus()
    qapp.processEvents()
    hosted.pencil.setFocus()
    qapp.processEvents()
    assert hosted.pencil.hasFocus() is True      # reachable
    QTest.keyClick(hosted.pencil, Qt.Key_Space)  # and activatable

    hosted.gear.setFocus()
    qapp.processEvents()
    assert hosted.gear.hasFocus() is True
    QTest.keyClick(hosted.gear, Qt.Key_Space)

    assert edits == ["a"] and gears == ["a"]


def test_the_action_is_in_the_tab_order(hosted):
    """A full party refuses Space on a fifth card, so the visible per-card
    Launch is the only keyboard route for accounts 5-16. It must be reachable
    the same way the pencil and gear are."""
    assert hosted.action.focusPolicy() == Qt.TabFocus


def test_tab_walks_from_the_card_to_its_action_before_leaving(hosted, qapp):
    """Traversal, not policy: repeated Tab from the focused card must land on
    the action while still inside the card. `setFocus()` cannot show this."""
    hosted.set_state("idle")
    hosted.set_selected(False)
    hosted.setFocus()
    qapp.processEvents()
    landings = []
    for _ in range(8):
        assert hosted.focusNextChild() is True
        qapp.processEvents()
        focused = QApplication.focusWidget()
        if not hosted.isAncestorOf(focused):
            break
        landings.append(focused)
    assert hosted.action in landings


@pytest.mark.parametrize("state,signal_name", [
    ("idle", "launch_clicked"),
    ("failed", "retry_clicked"),
])
@pytest.mark.parametrize("key", [Qt.Key_Space, Qt.Key_Return])
def test_keyboard_can_trigger_the_action(hosted, qapp, state, signal_name, key):
    """Space and Return on the focused action fire the state's own signal —
    and only that. Return must not fall through to the card body, whose own
    Return toggles selection."""
    seen, toggled = [], []
    getattr(hosted, signal_name).connect(seen.append)
    hosted.clicked.connect(toggled.append)
    hosted.set_state(state)
    hosted.set_selected(False)

    hosted.setFocus()                            # reveals the action
    qapp.processEvents()
    hosted.action.setFocus()
    qapp.processEvents()
    assert hosted.action.hasFocus() is True
    QTest.keyClick(hosted.action, key)

    assert seen == ["a"]
    assert toggled == []


def test_focus_on_the_action_keeps_it_revealed_until_focus_leaves(hosted, qapp):
    """The action is the last stop in the card's focus cluster. Landing on it
    must not read as leaving the card; leaving it for another widget must."""
    hosted.set_state("idle")
    hosted.set_selected(False)
    hosted.setFocus()
    qapp.processEvents()
    hosted.gear.setFocus()
    qapp.processEvents()
    hosted.action.setFocus()
    qapp.processEvents()
    assert hosted.action.hasFocus() is True
    assert hosted.action_visible() is True
    assert hosted.controls_revealed() is True

    hosted.parentWidget().findChild(QPushButton).setFocus()   # the focus sink
    qapp.processEvents()
    assert hosted.action_visible() is False
    assert hosted.controls_revealed() is False


def test_focus_leaving_the_card_entirely_hides_the_controls(hosted, qapp):
    # The card's own focus is what reveals the chips; a hidden chip cannot be
    # focused.
    hosted.setFocus()
    qapp.processEvents()
    hosted.pencil.setFocus()
    qapp.processEvents()
    assert hosted.controls_revealed() is True
    hosted.parentWidget().findChild(QPushButton).setFocus()   # the focus sink
    qapp.processEvents()
    assert hosted.controls_revealed() is False


def test_focus_moving_from_the_card_straight_out_hides_the_controls(hosted, qapp):
    """Focus leaving the card without passing through a chip. Qt has already
    moved the application focus widget when FocusOut is delivered, so the
    synchronous refresh must observe the external owner and hide controls."""
    hosted.setFocus()
    qapp.processEvents()
    assert hosted.controls_revealed() is True
    hosted.parentWidget().findChild(QPushButton).setFocus()   # the focus sink
    qapp.processEvents()
    assert hosted.controls_revealed() is False


def test_keyboard_activates_selection(card, qapp):
    seen = []
    card.clicked.connect(seen.append)
    card.show()
    qapp.processEvents()
    QTest.keyClick(card, Qt.Key_Space)
    assert seen == ["a"]


def test_starred_state_reports(card):
    card.set_starred(True)
    assert card.is_starred() is True


def test_species_card_paints_a_silhouette(qapp, render_cache):
    """The fallback must actually draw. Rendering with a species and without
    one must differ; deleting the paint_race_silhouette call makes them equal."""
    from utils.cc_race_assets import asset_stem_for_species
    assert asset_stem_for_species("bear")      # the fallback needs a real asset

    def render(species):
        c = RosterCard()
        c.set_entry(_entry(game="cc", species=species, mode="species"))
        pm = QPixmap(CARD_W, CARD_H)
        pm.fill(Qt.black)
        c.render(pm)
        return pm.toImage()

    assert render("bear") != render(None)


def test_controls_are_seeded_before_any_setter_runs(qapp):
    """A freshly built card already reads '+' and a hollow star."""
    c = RosterCard()
    assert c.ribbon_text() == "+"
    assert c.star.text() == "☆"


def test_card_body_is_a_vertical_wash_not_a_flat_fill(card):
    """Handoff §4.1d: linear-gradient(180deg, {accent} 26%, rgba(0,0,0,.3)).
    A flat fill of the top stop makes these two samples identical."""
    pm = QPixmap(CARD_W, CARD_H)
    pm.fill(Qt.black)
    card.render(pm)
    img = pm.toImage()
    top = img.pixelColor(CARD_W // 2, 4)
    bottom = img.pixelColor(CARD_W // 2, CARD_H - 4)
    assert top != bottom
    assert top.blue() > bottom.blue()


def test_selected_ribbon_takes_the_palette_blue(card):
    """Handoff §4.1d: 'Ribbon selected: bg --blue, border --blue-border'.
    The ribbon has its own palette entry; it is not a control chip."""
    blue = gp.ribbon(True, True)["bg"].name(QColor.HexArgb)
    card.set_selected(True)
    assert blue in card.ribbon.styleSheet()
    card.set_selected(False)
    assert blue not in card.ribbon.styleSheet()


def _qss(colour):
    return colour.name(QColor.HexArgb)


def test_star_is_gold_only_while_it_marks_the_main(card):
    """The star sits on the toon's backdrop (tall cards): its own glass,
    gold ink only while it marks the main."""
    card.set_starred(True)
    assert _qss(gp.art_chip(True, gold=True)["ink"]) in card.star.styleSheet()
    card.set_starred(False)
    assert _qss(gp.art_chip(True)["ink"]) in card.star.styleSheet()
    assert _qss(gp.art_chip(True, gold=True)["ink"]) not in card.star.styleSheet()


def test_pencil_and_gear_brighten_on_their_own_hover(card):
    """Handoff §4.1d: a brighter backing and ink under the pointer, now on
    the art's own glass."""
    hot = _qss(gp.art_chip(True, hover=True)["bg"])
    card.pencil.enterEvent(None)
    assert hot in card.pencil.styleSheet()
    assert hot not in card.gear.styleSheet()
    card.pencil.leaveEvent(None)
    assert hot not in card.pencil.styleSheet()


def test_render_mode_draws_the_cached_head_immediately(render_cache, qapp):
    facade, store, pf = render_cache
    complete_set(store, "ttr", OWNER, "74000000", "#ff0000")
    c = RosterCard()
    c.set_entry(_entry())
    assert c.portrait_pixmap() is not None
    assert c.portrait_tier() == "current"
    assert c.toolTip() == ""


def test_render_mode_with_nothing_cached_wants_its_pose(render_cache, qapp):
    facade, store, pf = render_cache
    store.note_dna("ttr", OWNER, "74000000")          # discovered, not yet fetched
    c = RosterCard()
    c.set_entry(_entry())
    assert c.portrait_pixmap() is None
    key = ("ttr", OWNER, "74000000", POSE)
    assert key in pf._queue or key in pf._in_flight        # the want went in


def test_species_mode_never_consults_the_render_cache(render_cache, qapp, monkeypatch):
    facade, store, pf = render_cache
    complete_set(store, "cc", OWNER, "74000000")
    asked = []
    monkeypatch.setattr(facade, "portrait_for",
                        lambda *a, account_id: asked.append((*a, account_id)))
    c = RosterCard()
    c.set_entry(_entry(game="cc", species="bear", mode="species"))
    assert asked == []
    assert c.portrait_pixmap() is None


def test_previous_look_is_shown_with_the_tooltip(render_cache, qapp):
    facade, store, pf = render_cache
    complete_set(store, "ttr", OWNER, "7400aa01", "#ff0000")
    store.note_dna("ttr", OWNER, "74000000")          # new outfit, nothing landed
    c = RosterCard()
    c.set_entry(_entry())
    assert c.portrait_tier() == "previous"
    assert tooltip_words(c) == PREVIOUS_LOOK_TOOLTIP


def test_a_persisting_silhouette_says_the_origin_has_not_drawn_the_toon(render_cache, qapp):
    """Roboroni, 2026-09-22: the toon was discovered and asked for, the origin
    produced nothing. A mute silhouette looked like a bug; the card says what
    is happening. Once anything of the outfit lands the note goes."""
    from utils.toon_renders import AWAITING_RENDER_TOOLTIP
    facade, store, pf = render_cache
    c = RosterCard()
    c.set_entry(_entry())
    assert c.toolTip() == ""                            # never discovered: nothing to say
    store.note_dna("ttr", OWNER, "74000000")           # the hook reported the outfit
    c.set_entry(_entry())
    assert c.portrait_pixmap() is None
    assert tooltip_words(c) == AWAITING_RENDER_TOOLTIP.format(name="Flossbud")
    complete_set(store, "ttr", OWNER, "74000000", "#00ff00")
    pf.set_promoted.emit("ttr", "Flossbud")
    assert c.portrait_pixmap() is not None and c.toolTip() == ""


def test_card_repaints_when_its_own_pose_lands(render_cache, qapp):
    facade, store, pf = render_cache
    store.note_dna("ttr", OWNER, "74000000")
    c = RosterCard()
    c.set_entry(_entry())
    assert c.portrait_pixmap() is None
    complete_set(store, "ttr", OWNER, "74000000", "#00ff00")
    pf.render_landed.emit("ttr", "Flossbud", "crying")     # not our pose
    assert c.portrait_pixmap() is None
    pf.render_landed.emit("ttr", "Flossbud", POSE)
    assert c.portrait_pixmap() is not None


def test_a_card_built_without_render_cache_still_gets_the_offline_facade(qapp):
    """tests/conftest.py installs an offline ToonRenders for every test; a
    test that forgets `render_cache` must never lazily build the real one."""
    from tests.conftest import _NeverRuns
    c = RosterCard()
    c.set_entry(_entry())
    facade = ToonRenders.instance()
    assert c._renders is facade
    assert isinstance(facade.prefetcher._executor, _NeverRuns)
    with pytest.raises(Exception, match="offline"):
        facade.prefetcher._download("74000000", POSE)


def test_a_destroyed_card_no_longer_receives_the_caches_signals(render_cache, qapp):
    """The connections are receiver-owned: destroying the card must drop them,
    so a landing after destruction neither raises nor reaches a dead wrapper.
    The DeferredDelete is flushed explicitly -- outside a running event loop
    processEvents() alone leaves it posted. `QObject.receivers` takes the
    SIGNAL() spelling as a str on PySide6 6.11."""
    facade, store, pf = render_cache
    landed_sig = "2render_landed(QString,QString,QString)"
    promoted_sig = "2set_promoted(QString,QString)"
    before = (pf.receivers(landed_sig), pf.receivers(promoted_sig))
    c = RosterCard()
    c.set_entry(_entry())
    assert pf.receivers(landed_sig) == before[0] + 1
    assert pf.receivers(promoted_sig) == before[1] + 1

    c.setParent(None)
    c.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    qapp.processEvents()

    assert pf.receivers(landed_sig) == before[0]
    assert pf.receivers(promoted_sig) == before[1]
    facade.render_landed.emit("ttr", "Flossbud", POSE)     # must not raise
    facade.set_promoted.emit("ttr", "Flossbud")


def _pixel(pixmap):
    return pixmap.toImage().pixelColor(0, 0)


def test_a_landing_that_is_not_yet_servable_keeps_the_picture(render_cache, qapp):
    """A landing only ever adds a file. When that file belongs to an outfit
    the store cannot serve yet, the head on screen is still the best the
    card has: it keeps it. Only a promotion replaces it. (The toon keeps a
    complete set here -- with one lost file, so the read genuinely misses --
    because a toon with no complete set at all IS served its candidate.)"""
    from tests._render_fixtures import real_png

    facade, store, pf = render_cache
    complete_set(store, "ttr", OWNER, "74000000", "#ff0000")
    c = RosterCard()
    c.set_entry(_entry())
    assert _pixel(c.portrait_pixmap()) == QColor("#ff0000")
    os.remove(store.path_for("ttr", OWNER, "74000000", POSE))   # lost; nothing told the card
    store.note_dna("ttr", OWNER, "74000002")      # ...and the toon changed outfit meanwhile
    real_png(store.path_for("ttr", OWNER, "74000002", POSE), "#00ff00")
    assert store.mark_landed("ttr", OWNER, "74000002", POSE)
    assert facade.pixmap_for("ttr", "Flossbud", POSE) is None   # landed, not servable
    pf.render_landed.emit("ttr", "Flossbud", POSE)
    assert c.portrait_pixmap() is not None, "a landing cleared the head"
    assert _pixel(c.portrait_pixmap()) == QColor("#ff0000")
    complete_set(store, "ttr", OWNER, "74000002", "#00ff00")
    pf.set_promoted.emit("ttr", "Flossbud")
    assert _pixel(c.portrait_pixmap()) == QColor("#00ff00")


def test_a_toon_with_nothing_else_paints_what_has_landed(render_cache, qapp):
    """No complete set, one landed pose of the newest outfit: the card paints
    it (tier "candidate", no tooltip -- there is no previous look), and the
    head swaps to "current" on promotion without a set-entry."""
    from tests._render_fixtures import real_png

    facade, store, pf = render_cache
    store.note_dna("ttr", OWNER, "74000000")
    real_png(store.path_for("ttr", OWNER, "74000000", POSE), "#ff0000")
    assert store.mark_landed("ttr", OWNER, "74000000", POSE)
    c = RosterCard()
    c.set_entry(_entry())
    assert c.portrait_pixmap() is not None
    assert _pixel(c.portrait_pixmap()) == QColor("#ff0000")
    assert c.portrait_tier() == "candidate"
    assert c.toolTip() == ""
    assert pf.pending_count == 0                    # a hit: the card wanted nothing
    complete_set(store, "ttr", OWNER, "74000000", "#ff0000")
    pf.set_promoted.emit("ttr", "Flossbud")
    assert c.portrait_tier() == "current"


def test_a_card_with_no_toon_name_never_reads_the_facade(render_cache, qapp, monkeypatch):
    """The cache is keyed by toon name; a nameless entry (dna known, name not
    yet captured) must not ask it about "" -- that is a read for nobody
    (mirrors card_preview_widget's guard)."""
    facade, store, pf = render_cache
    asked = []
    monkeypatch.setattr(facade, "portrait_for",
                        lambda *a, account_id: asked.append((*a, account_id)))
    c = RosterCard()
    c.set_entry(RosterEntry(
        account_id="a", game="ttr", label="Gag alt", username="demouser",
        toon_name="", species="cat", dna="74000000", accent="#4a8fe7",
        footer="Primary", portrait_mode="render", state="idle",
        message="", raw_error=""))
    assert asked == []
    assert c.portrait_pixmap() is None
    pf.render_landed.emit("ttr", "", POSE)
    pf.set_promoted.emit("ttr", "")
    assert asked == []


# ── a card with nothing to draw ─────────────────────────────────────────────

def _ink_pixels(img, x0, y0, x1, y1, base):
    """How many pixels in the box differ visibly from `base`."""
    n = 0
    for y in range(y0, y1):
        for x in range(x0, x1):
            c = img.pixelColor(x, y)
            if (abs(c.red() - base.red()) + abs(c.green() - base.green())
                    + abs(c.blue() - base.blue())) > 24:
                n += 1
    return n


def _render_card_in_host(card, is_dark):
    from PySide6.QtGui import QRegion
    host = QWidget()
    host.resize(CARD_W, CARD_H)
    card.setParent(host)
    card.move(0, 0)
    card.apply_theme(is_dark)
    host.show()
    QApplication.instance().processEvents()
    pm = QPixmap(CARD_W, CARD_H)
    pm.fill(QColor("#252525" if is_dark else "#ffffff"))
    card.render(pm, QPoint(), QRegion(), QWidget.DrawChildren)
    return host, pm.toImage()


@pytest.mark.parametrize("is_dark", [True, False])
def test_a_toonless_card_draws_a_ring_with_the_account_initial(qapp, render_cache,
                                                               is_dark):
    """Seen live: two thirds of a toonless card was blank. No species means
    no silhouette either, so the card draws the hero's empty-slot vocabulary
    (dashed ring, initial) at card size."""
    from utils.widgets.grandstand.roster_card import PLACEHOLDER_D
    card = RosterCard()
    card.set_entry(_entry(toon=None, species=None, mode="waiting",
                          footer="No toon yet"))
    host, img = _render_card_in_host(card, is_dark)
    art = card.layout_rects().art
    cx, cy = art.center().x(), art.center().y()
    # The art area's neutral at the ring's centre row, left of the ring.
    wash = img.pixelColor(art.x() + 4, cy)
    assert wash == gp.card_art_empty(is_dark)
    half = PLACEHOLDER_D // 2
    painted = _ink_pixels(img, cx - half - 2, cy - half - 2,
                          cx + half + 2, cy + half + 2, wash)
    assert painted > 150, painted          # a ring and a glyph, not a speck
    host.close()


@pytest.mark.parametrize("is_dark", [True, False])
def test_a_card_with_a_species_keeps_its_silhouette_not_the_ring(
        qapp, render_cache, monkeypatch, is_dark):
    """The ring is only for 'nothing to draw'. A known species still gets
    its silhouette while its render is outstanding."""
    import utils.widgets.grandstand.roster_card as rc
    calls = []
    monkeypatch.setattr(rc.RosterCard, "_paint_placeholder",
                        lambda self, p, box, e: calls.append(e.account_id))
    card = RosterCard()
    card.set_entry(_entry(species="cat"))
    host, _img = _render_card_in_host(card, is_dark)
    assert calls == []
    host.close()
