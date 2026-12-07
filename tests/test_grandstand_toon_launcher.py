"""The launcher in the toon look (toon redesign handoff, "Launcher";
demo-launcher.css): the game keys and the roster page, mounted by the
launchpad window only. Construction checks, offscreen."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter, QRegion  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QWidget  # noqa: E402

from utils.toonkit import tokens as T  # noqa: E402
from utils.widgets.grandstand.toon import game_keys as gk  # noqa: E402
from utils.widgets.grandstand.toon import roster  # noqa: E402


def _near(c: QColor, target, tol=4) -> bool:
    t = QColor(target)
    return (abs(c.red() - t.red()) <= tol and abs(c.green() - t.green()) <= tol
            and abs(c.blue() - t.blue()) <= tol)


def _grab(widget, under=None) -> QImage:
    image = QImage(widget.size(), QImage.Format_ARGB32)
    image.fill(QColor(under) if under is not None else Qt.transparent)
    p = QPainter(image)
    widget.render(p, QPoint(0, 0), QRegion(), QWidget.RenderFlag.DrawChildren)
    p.end()
    return image


# ── game keys ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("count, text", [(0, "No accounts"), (1, "1 account"),
                                         (4, "4 accounts"), (-1, "No accounts")])
def test_the_meta_line(count, text):
    assert gk.meta_text(count) == text


def test_two_keys_68_high_with_a_4_px_lip_10_apart(qapp):
    keys = gk.ToonGameKeys()
    keys.resize(820, gk.HEIGHT)
    keys.show()
    qapp.processEvents()
    ttr, cc = keys.card("ttr"), keys.card("cc")
    assert keys.height() == 72 and ttr.face_rect().height() == 68
    assert cc.x() - (ttr.x() + ttr.width()) == 10
    assert ttr.name_text() == "Toontown Rewritten" and cc.name_text() == "Corporate Clash"
    keys.close()


@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
def test_the_active_key_is_a_key_and_the_other_a_chip(qapp, dark):
    keys = gk.ToonGameKeys(is_dark=dark)
    keys.resize(820, gk.HEIGHT)
    keys.set_active("ttr")
    t = T.tokens(dark)
    on, off = keys.card("ttr"), keys.card("cc")
    assert on.is_active() and not off.is_active()
    c_on, c_off = on.colours(), off.colours()
    assert c_on["face"] == (t.kbg if dark else t.paper)
    assert c_on["lip"] == t.lip
    assert (c_on["ring"] is not None) == dark          # the dark key's blue ring
    assert c_off["face"] == t.chip and c_off["lip"] is None
    on.resize(400, gk.HEIGHT)
    image = _grab(on, under=t.sheet)
    assert _near(image.pixelColor(300, 34), c_on["face"])
    assert _near(image.pixelColor(200, 69), t.lip)      # the lip under the face


def test_a_game_key_answers_click_space_and_enter(qapp):
    keys = gk.ToonGameKeys()
    keys.resize(820, gk.HEIGHT)
    keys.show()
    seen = []
    keys.game_clicked.connect(seen.append)
    cc = keys.card("cc")
    QTest.mouseClick(cc, Qt.LeftButton, pos=QPoint(40, 30))
    QTest.keyClick(cc, Qt.Key_Space)
    QTest.keyClick(cc, Qt.Key_Return)
    assert seen == ["cc", "cc", "cc"]
    keys.close()


# ── roster page ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("count, width", [(1, 236), (2, 236), (4, 168), (5, 150),
                                          (8, 150)])
def test_cards_share_the_row_from_150_to_236(count, width):
    assert roster.card_width(820, count) == width


def test_more_cards_than_fit_scroll():
    assert not roster.overflows(820, 4)
    assert roster.overflows(820, 5)


@pytest.fixture
def page(qapp):
    parent = QWidget()
    parent.resize(820, 400)
    shelf = roster.ToonCardShelf(parent)
    shelf.setGeometry(0, 0, 820, 380)
    parent.show()
    qapp.processEvents()
    yield shelf
    parent.close()


def test_the_page_is_paper_with_the_sheets_lip(page):
    t = T.tokens(False)
    page.apply_theme(False)
    image = _grab(page, under=t.sheet)
    assert _near(image.pixelColor(410, 200), t.paper)
    assert _near(image.pixelColor(410, 377), t.lip)
    assert _near(image.pixelColor(1, 1), t.sheet)              # round corner


def test_the_plate_and_keys_sit_where_the_design_puts_them(page):
    plate = page.title
    box = plate.box_origin()
    assert (plate.x() + box.x(), plate.y() + box.y()) == (20, 16)
    assert plate.text() == "Choose your toons"
    keys = [page.clear_selection_link, page.clear_main_link, page.manage_link]
    assert [k.text() for k in keys] == ["Clear selection", "Clear main", "Accounts"]
    right = keys[-1].mapTo(page, QPoint(keys[-1].width(), 0)).x()
    assert right == 820 - 20
    assert keys[0].mapTo(page, QPoint(0, 0)).y() == 16 + 2


def test_the_links_still_emit_and_dim(page, qapp):
    seen = []
    page.manage_clicked.connect(lambda: seen.append("manage"))
    page.clear_main_clicked.connect(lambda: seen.append("main"))
    page.manage_link.click()
    page.clear_main_link.click()
    assert seen == ["manage", "main"]
    page.set_links_enabled(False, True)
    assert not page.clear_selection_link.isEnabled()
    assert page.clear_main_link.isEnabled()


def test_an_empty_game_says_so_beside_the_add_tile(page, qapp):
    page.set_game("cc")
    page.set_entries([])
    qapp.processEvents()
    assert page.empty.isVisible()
    assert page.empty.title() == "No Corporate Clash accounts yet"
    assert page.empty.body() == "Add one and its toons show up here."
    assert page.add_tile.isVisible() and page.add_tile.toolTip() == "Add account"
    assert page.add_tile.accessibleName() == "Add account"
    assert page.add_tile.width() == 60
    page.set_game("ttr")
    assert page.empty.title() == "No Toontown Rewritten accounts yet"


def test_the_fades_are_the_paper(page):
    t = T.tokens(True)
    page.apply_theme(True)
    outer, inner = page.fade_colours()
    assert outer == t.paper and inner.alpha() == 0


# ── who mounts it ───────────────────────────────────────────────────────

def test_the_view_builds_the_toon_pieces_only_when_asked(qapp):
    from utils.widgets.grandstand.card_shelf import CardShelf
    from utils.widgets.grandstand.game_selector import GameSelector
    from utils.widgets.grandstand.party import LaunchParty
    from utils.widgets.grandstand.view import GrandstandView

    class Settings:
        def __init__(self):
            self.data = {}

        def get(self, key, default=None):
            return self.data.get(key, default)

        def set(self, key, value):
            self.data[key] = value

    classic = GrandstandView(LaunchParty(Settings()))
    toon = GrandstandView(LaunchParty(Settings()), toon=True)
    assert isinstance(classic.selector, GameSelector)
    assert type(classic.shelf) is CardShelf
    assert isinstance(toon.selector, gk.ToonGameKeys)
    assert isinstance(toon.shelf, roster.ToonCardShelf)
    assert toon.layout().contentsMargins().left() == 0
    for view in (classic, toon):
        view.deleteLater()


# ── the toon card ───────────────────────────────────────────────────────

from utils.widgets.grandstand.model import RosterEntry  # noqa: E402
from utils.widgets.grandstand.toon import card as tc  # noqa: E402


def _entry(aid="a", *, toon="Flossbud", state="idle", message="", login_failed=False):
    e = RosterEntry(
        account_id=aid, game="ttr", label="Gag alt", username="flossbud",
        toon_name=toon, species="dog", dna="7400" if toon else "",
        accent="#4a8fe7", footer="Played today", portrait_mode="render",
        state=state, message=message, raw_error=message)
    if login_failed:
        e = RosterEntry(**{**e.__dict__, "login_failed": True})
    return e


@pytest.fixture
def hosted(qapp, render_cache):
    parent = QWidget()
    parent.resize(400, 400)
    card = tc.ToonRosterCard(parent)
    card.set_card_size(roster.QSize(168, 300))
    card.move(10, 10)
    park = QWidget(parent)
    park.setFocusPolicy(Qt.StrongFocus)
    parent.show()
    park.setFocus()
    card.set_entry(_entry())
    qapp.processEvents()
    yield card
    parent.close()


def test_the_cards_pieces_sit_where_the_design_puts_them():
    lay = tc.toon_card_layout(168, 300)
    assert lay.art.topLeft() == QPoint(10, 10) and lay.art.width() == 148
    assert (lay.star.x(), lay.star.y()) == (16, 16)
    assert lay.ribbon.x() + 26 == 168 - 16
    assert lay.pencil.x() == lay.art.x() + 6 and lay.gear.x() + 26 == lay.art.right() + 1 - 6
    assert lay.action.x() == lay.art.x() + 38 and lay.action.width() == 148 - 76
    assert lay.name.x() == 14 and lay.name.y() == lay.art.bottom() + 1 + 8
    # The footer ends 9 + 2 above the face's bottom (300 - the 4 px lip).
    assert lay.footer.bottom() + 1 == 300 - 4 - 2 - 9
    pressed = tc.toon_card_layout(168, 300, 3)
    assert pressed.art.y() == lay.art.y() + 3 and pressed.star.y() == lay.star.y() + 3


@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
def test_an_idle_card_is_a_key_and_a_picked_one_is_blue_and_pressed_in(hosted, qapp, dark):
    hosted.apply_theme(dark)
    t = T.tokens(dark)
    assert hosted.face_colours() == (t.kbg, t.kbd, t.kbd)
    image = _grab(hosted, under=t.paper)
    assert _near(image.pixelColor(84, 296 - 7), t.kbg)              # the face, under the footer
    assert _near(image.pixelColor(84, 298), t.kbd)                  # the lip
    hosted.set_selected(True)
    hosted.set_position(2)
    assert hosted.face_colours() == (t.sel, t.seld, t.seld)
    assert hosted.face_rect().top() == 3 and hosted.lip_height() == 1
    assert hosted.ribbon_text() == "2"
    image = _grab(hosted, under=t.paper)
    assert _near(image.pixelColor(84, 296 - 4), t.sel)
    assert hosted.ink()["name"] == QColor("#ffffff")


def test_running_shows_the_dot_and_a_red_stop_and_no_badge(hosted, qapp):
    hosted.set_state("running")
    qapp.processEvents()
    assert hosted.footer_text() == "Running"
    assert hosted.dot_visible() and not hosted.ribbon.isVisibleTo(hosted)
    assert hosted.action_label() == "Stop" and hosted.action.tone() == "danger"
    hosted.set_state("idle")
    assert hosted.action_label() == "Launch" and hosted.action.tone() == "play"
    assert hosted.ribbon.isVisibleTo(hosted)


def test_a_failed_sign_in_shows_the_reason_in_the_danger_text(hosted, qapp):
    hosted.set_state("failed", "No password is saved for flossbud.")
    t = T.tokens(False)
    assert "No password" in hosted.footer.toolTip()
    assert T.css(t.danger_text) in hosted.footer.styleSheet()
    assert hosted.action_visible() and hosted.action_label() == "Retry"
    assert hosted.action.tone() == "warn"


def test_a_card_with_no_toon_has_a_dashed_art_window(qapp, render_cache):
    card = tc.ToonRosterCard()
    card.set_card_size(roster.QSize(168, 300))
    card.set_entry(_entry(toon=None))
    t = T.tokens(False)
    card.apply_theme(False)
    image = _grab(card, under=t.paper)
    art = card.layout_rects().art
    middle = image.pixelColor(art.x() + 30, art.y() + 60)
    assert _near(middle, t.kbg)                                      # no backdrop
    assert not card.pencil.isEnabled()


def test_the_keyboard_ring_goes_round_the_face(hosted, qapp):
    from utils import toonkit as tk
    QTest.keyClick(hosted.parentWidget(), Qt.Key_Tab)
    hosted.setFocus(Qt.TabFocusReason)
    qapp.processEvents()
    assert tk.FocusRing.showing_for(hosted)
    rect, radius = hosted.focus_shape()
    assert radius == 20 and rect == hosted.face_rect()
    hosted.parentWidget().findChildren(QWidget)[-1].setFocus(Qt.MouseFocusReason)


def test_the_toon_shelf_builds_toon_cards(page, qapp, render_cache):
    page.set_entries([_entry("a"), _entry("b", toon="Hiro")])
    qapp.processEvents()
    assert all(isinstance(c, tc.ToonRosterCard) for c in page.cards())
    assert page.card_size().width() == 236          # two cards: the widest


def test_a_pressed_card_goes_down_two_and_a_drag_lifts_it(page, qapp, render_cache):
    page.resize(800, 340)
    page.set_entries([_entry("a"), _entry("b", toon="Hiro")])
    page.show()
    qapp.processEvents()
    card = page.cards()[0]
    art_y = card.layout_rects().art.y()
    QTest.mousePress(card, Qt.LeftButton, Qt.NoModifier, QPoint(40, 40))
    assert card.face_rect().top() == 2 and card.lip_height() == 2
    assert card.layout_rects().art.y() == art_y + 2
    QTest.mouseMove(card, QPoint(60, 40))
    QTest.mouseMove(card, QPoint(80, 40))
    qapp.processEvents()
    assert card.face_rect().top() == 0 and card.layout_rects().art.y() == art_y
    QTest.mouseRelease(card, Qt.LeftButton, Qt.NoModifier, QPoint(80, 40))
    assert card.face_rect().top() == 0


def test_the_2fa_key_fits_the_narrowest_card(qapp, render_cache):
    card = tc.ToonRosterCard()
    card.set_card_size(roster.QSize(150, 300))
    card.set_entry(_entry(state="need_2fa"))
    assert card.action_label() == "Enter 2FA"
    font = card.action.label_font()
    from utils.toonkit import paint as tkp
    assert tkp.text_width("Enter 2FA", font) <= card.action.width() - 2 * tc.GO_TEXT_PAD


def test_a_rejected_sign_in_is_the_danger_family(hosted, qapp):
    hosted.set_entry(_entry(login_failed=True))
    t = T.tokens(False)
    assert hosted.shows_fix_login()
    assert hosted.face_colours()[1] == t.danger_edge
    assert T.css(t.danger) in hosted.fix_pill.styleSheet()
