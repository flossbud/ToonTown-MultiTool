"""The launcher in the toon look (toon redesign handoff, "Launcher";
demo-launcher.css): the game keys and the roster page, mounted by the
launchpad window only. Construction checks, offscreen."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QColor, QCursor, QImage, QPainter, QRegion  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QWidget  # noqa: E402

from utils.widget_text import tooltip_words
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
    assert page.empty.body() == ""                      # the title stands alone
    assert page.add_tile.isVisible() and tooltip_words(page.add_tile) == "Add account"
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
    assert isinstance(toon.hero, th.ToonHeroStage)
    assert toon.hero.height() == th.HEIGHT + th.LIP
    assert type(classic.hero) is HeroStage
    assert toon.layout().contentsMargins().left() == 0
    for view in (classic, toon):
        view.deleteLater()


# ── the toon card ───────────────────────────────────────────────────────

from utils.widgets.grandstand.model import RosterEntry  # noqa: E402
from utils.widgets.grandstand.toon import card as tc  # noqa: E402


def _entry(aid="a", *, toon="Flossbud", state="idle", message="", login_failed=False):
    e = RosterEntry(
        account_id=aid, game="ttr", label="Gag alt", username="demouser",
        toon_name=toon, species="dog", dna="74000000" if toon else "",
        accent="#4a8fe7", footer="Played today", portrait_mode="render",
        state=state, message=message, raw_error=message)
    if login_failed:
        e = RosterEntry(**{**e.__dict__, "login_failed": True})
    return e


@pytest.fixture
def hosted(qapp, render_cache):
    # The cursor is the whole run's: a test before this one may have left it
    # where this card shows, and a hovered card has another face.
    QCursor.setPos(QPoint(-10000, -10000))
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
    card.apply_theme(False)            # not whatever an earlier test left the app in
    qapp.processEvents()
    assert not card._hover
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
    hosted.set_state("failed", "No password is saved for demouser.")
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


# ── the toon hero ───────────────────────────────────────────────────────

import utils.motion as app_motion  # noqa: E402
from utils.widgets.grandstand.hero_stage import HeroStage  # noqa: E402
from utils.widgets.grandstand.model import LineupEntry  # noqa: E402
from utils.widgets.grandstand.toon import hero as th  # noqa: E402


@pytest.fixture
def toon_hero(qapp, render_cache):
    host = QWidget()
    host.resize(852, 260)
    h = th.ToonHeroStage(host)
    h.setGeometry(16, 12, 820, th.HEIGHT + th.LIP)
    h.apply_theme(False)
    host.show()
    qapp.processEvents()
    yield h
    host.close()


@pytest.fixture
def instant(monkeypatch):
    monkeypatch.setattr(app_motion, "_TEST_DURATION_SCALE", 0.0)


def _lineup(*ids, pose="portrait", treatment="bust"):
    return [LineupEntry(account_id=i, game="ttr", toon_name=f"Toon {i}", treatment=treatment,
                        pose=pose, dna="", icon_stem=None, species="dog", accent="#4a8fe7",
                        initial=i[0].upper()) for i in ids]


def test_play_says_select_play_and_launching(toon_hero):
    h = toon_hero
    h.set_party([])
    assert h.play_label() == "Select a Toon" and not h.play_enabled()
    h.set_party(["Flossbud"])
    assert h.play_label() == "Play 1 Toon" and h.play_enabled()
    h.set_party(["Hector", "Flossbud", "Hiro"])
    assert h.play_label() == "Play 3 Toons"
    h.set_launching(True)
    assert h.play_label() == "Launching…" and not h.play_enabled()
    assert h.is_launching() and h.play_button._busy
    h.set_launching(False)
    assert h.play_label() == "Play 3 Toons" and h.play_enabled()
    assert not h.play_button._busy


def test_the_classic_hero_does_not_show_launching(qapp, render_cache):
    h = HeroStage()
    h.set_party(["Flossbud"])
    h.set_launching(True)
    assert h.play_label() == "PLAY 1 TOON" and h.play_enabled()
    assert not h.is_launching()


def test_the_greeting_names_the_main_on_a_plate(toon_hero):
    h = toon_hero
    h.set_main("Flossbud")
    assert h.greeting.isVisibleTo(h) and h.plate.text() == "Flossbud!"
    assert h.greeting_text() == "Welcome back, Flossbud!"
    h.set_main(None)
    assert not h.greeting.isVisibleTo(h) and h.plate.text() == "Ready to play?"


def test_blocked_swaps_the_copy_for_the_reason(toon_hero):
    h = toon_hero
    h.set_main("Flossbud")
    h.set_blocked("Your keyring is locked.", "Unlock", lambda: None)
    assert not h.plate.isVisibleTo(h) and not h.greeting.isVisibleTo(h)
    assert not h.play_button.isVisibleTo(h)
    assert h.blocked_label.isVisibleTo(h) and h.blocked_button.text() == "Unlock"
    h.set_blocked(None)
    assert h.plate.isVisibleTo(h) and h.play_button.isVisibleTo(h)


def test_the_copy_column_sits_where_the_design_puts_it(toon_hero, qapp):
    h = toon_hero
    h.set_main("Flossbud")
    h.set_party([])
    qapp.processEvents()
    plate_left = h.plate.mapTo(h, h.plate.box_origin()).x()
    assert plate_left == th.COPY_LEFT
    assert h.names.mapTo(h, QPoint(0, 0)).x() == th.COPY_LEFT
    play = h.play_button.geometry().translated(h.copy.pos())
    greet = h.greeting.geometry().translated(h.copy.pos())
    top_room = greet.top()
    bottom_room = th.HEIGHT - (play.bottom() + 1 - h.play_button.lip)
    assert abs(top_room - bottom_room) <= 1              # centred in the face
    key = h.official_button.geometry()
    assert key.top() == 14 and h.width() - key.right() - 1 == 14


@pytest.mark.parametrize("game,dark,token", [("ttr", False, "ttr_lip"), ("cc", False, "cc_lip"),
                                              ("ttr", True, "lip")])
def test_the_lip_is_the_games_colour(toon_hero, qapp, game, dark, token):
    h = toon_hero
    h.set_game(game)
    h.apply_theme(dark)
    image = _grab(h, under=QColor("#ff00ff"))
    want = getattr(T.tokens(dark), token)
    assert _near(image.pixelColor(h.width() // 2, th.HEIGHT + 3), want)


def test_party_lines_clamp_to_two_with_an_ellipsis(qapp):
    from utils import toonkit as tk
    text = " · ".join(["Professor Pickles Wigglebottom"] * 8)
    lines = th.party_lines(text, tk.fonts.ui(th.PARTY_PX), 330)
    assert len(lines) == 2 and lines[1].endswith("…")
    assert th.party_lines("Flossbud · Hiro", tk.fonts.ui(th.PARTY_PX), 330) == ["Flossbud · Hiro"]


def test_the_crew_stands_in_the_designs_places(toon_hero, instant, qapp):
    crew = toon_hero.crew_area
    assert crew.geometry().x() == th.CREW_LEFT and crew.height() == th.HEIGHT
    toon_hero.set_lineup(_lineup("a", "b", "c"))
    assert [s.target_right for s in crew.slots()] == [288.0, 160.0, 32.0]
    assert [s.rotation for s in crew.slots()] == [-3.0, 2.0, -2.0]
    fx = crew.figure("b")
    assert fx["a"] == 1.0 and fx["op"] == 1.0 and fx["right"] == 160.0
    box = crew.figure_box(crew.slot_for("a"))
    assert box.width() == 196 and box.bottom() == crew.height() + 14


def test_a_toon_springs_in_and_out(toon_hero, qapp):
    crew = toon_hero.crew_area
    toon_hero.set_lineup(_lineup("a"))
    fx = crew.figure("a")
    assert fx["a"] < 1.0 and fx["op"] < 1.0             # starts off
    QTest.qWait(th.MS_GONE + 200)
    assert crew.figure("a")["a"] == pytest.approx(1.0)
    toon_hero.set_lineup([])
    assert crew.leaving_count() == 1                     # still drawn on its way out
    QTest.qWait(th.MS_GONE + 200)
    assert crew.leaving_count() == 0 and crew.slots() == []


def test_a_pose_change_swaps_the_figure(toon_hero, instant, qapp):
    crew = toon_hero.crew_area
    toon_hero.set_lineup(_lineup("a", pose="portrait"))
    first = crew.slot_for("a")
    toon_hero.set_lineup(_lineup("a", pose="waving", treatment="standing"))
    assert crew.slot_for("a") is not first and crew.slot_for("a").pose == "waving"
    assert crew.leaving_count() == 0                     # instant: already gone


class _Settings:
    def __init__(self):
        self.data = {}

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value


def test_play_says_launching_while_the_party_is_on_its_way(qapp, render_cache):
    from utils.widgets.grandstand.party import LaunchParty
    from utils.widgets.grandstand.view import GrandstandView
    view = GrandstandView(LaunchParty(_Settings()), toon=True)
    view.set_accounts("ttr", [_entry("a"), _entry("b", toon="Hiro")])
    for aid in ("a", "b"):
        view.party().toggle("ttr", aid)
    view.refresh("ttr")
    assert view.hero.play_label() == "Play 2 Toons"
    view.set_staged_launches({"b"})                    # b waits its turn
    view.set_account_state("ttr", "a", "logging_in")
    assert view.party_launching("ttr") and view.hero.play_label() == "Launching…"
    view.set_staged_launches(set())
    view.set_account_state("ttr", "b", "queued", "#3 (~20s)")
    assert view.hero.play_label() == "Launching…"
    view.set_account_state("ttr", "a", "running")
    view.set_account_state("ttr", "b", "running")
    assert not view.party_launching("ttr")
    assert view.hero.play_label() == "Play 2 Toons"
    view.deleteLater()


def test_the_toon_crew_stands_in_each_toons_saved_pose():
    from utils.widgets.grandstand.model import RosterEntry, lineup_entries
    entries = [RosterEntry(**{**_entry("a").__dict__, "pose": "portrait-surprise"}),
               RosterEntry(**{**_entry("b").__dict__, "pose": "waving"})]
    toon = lineup_entries(entries, ["a", "b"], saved_pose=True)
    assert [(e.pose, e.treatment) for e in toon] == [("portrait-surprise", "bust"),
                                                     ("waving", "standing")]
    classic = lineup_entries(entries, ["a", "b"])
    assert [(e.pose, e.treatment) for e in classic] == [("portrait", "bust"), ("portrait", "bust")]


def test_the_empty_party_line_speaks_of_the_game(toon_hero):
    h = toon_hero
    h.set_game("cc")
    h.set_roster_counts(0, 0)
    assert h.names_text() == "Add a Corporate Clash account to get started."
    h.set_roster_counts(2, 1)
    assert h.names_text() == "1 toon is playing."
    h.set_roster_counts(3, 2)
    assert h.names_text() == "2 toons are playing."
    h.set_roster_counts(3, 0)
    assert h.names_text() == "Choose one or more toons below."
    h.set_party(["Hiro"])
    assert h.names_text() == "Hiro"


def test_the_classic_hint_never_changes(qapp, render_cache):
    h = HeroStage()
    h.set_roster_counts(0, 0)
    assert h.names_text() == "Choose one or more toons below to build your launch party."


# ── edge auto-scroll while a card is dragged ────────────────────────────

from PySide6.QtCore import QEvent, QPointF  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from utils.widgets.grandstand import card_shelf as cs  # noqa: E402


def _send(widget, kind, glob, buttons=Qt.LeftButton):
    glob = QPointF(glob)
    ev = QMouseEvent(kind, QPointF(widget.mapFromGlobal(glob.toPoint())), glob,
                     Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton,
                     buttons, Qt.NoModifier)
    QApplication.sendEvent(widget, ev)


def _wide_shelf(cls, qapp):
    s = cls()
    s.resize(600, 340)
    s.set_entries([_entry(a, toon=f"T{a}") for a in "abcdefgh"])
    s.show()
    qapp.processEvents()
    return s


def test_edge_speed_grows_toward_the_edge(qapp, render_cache):
    s = _wide_shelf(roster.ToonCardShelf, qapp)
    w = s.scroll.viewport().width()
    assert s.edge_speed(w / 2) == 0
    assert s.edge_speed(w - 1) == pytest.approx(cs.EDGE_STEP, abs=0.5)
    assert 0 < s.edge_speed(w - cs.EDGE_ZONE + 2) < s.edge_speed(w - 4)
    assert s.edge_speed(1) < 0 and s.edge_speed(1) == pytest.approx(-cs.EDGE_STEP, abs=0.5)
    s.close()


def test_a_card_dragged_to_the_edge_scrolls_the_shelf_and_lands_off_screen(qapp, render_cache):
    s = _wide_shelf(roster.ToonCardShelf, qapp)
    bar = s.scroll.horizontalScrollBar()
    assert bar.maximum() > 0 and bar.value() == 0
    card = s.card_for("a")
    start = card.mapToGlobal(QPoint(card.width() // 2, card.height() // 2))
    vp = s.scroll.viewport()
    edge = vp.mapToGlobal(QPoint(vp.width() - 6, card.height() // 2))
    _send(card, QEvent.MouseButtonPress, start)
    for i in range(1, 7):
        _send(card, QEvent.MouseMove, start + (edge - start) * i / 6)
    QTest.qWait(400)
    assert bar.value() > 0                                   # the shelf scrolled
    # The card stays under the pointer while the strip moves.
    under = vp.mapFromGlobal(edge).x()
    left = card.mapTo(vp, QPoint(0, 0)).x()
    assert left <= under <= left + card.width()
    _send(card, QEvent.MouseButtonRelease, edge, buttons=Qt.NoButton)
    qapp.processEvents()
    assert not s._edge_timer.isActive()
    assert s.order().index("a") >= 4                         # beyond the first screen
    s.close()


def test_the_classic_shelf_does_not_scroll_on_a_drag(qapp, render_cache):
    s = _wide_shelf(cs.CardShelf, qapp)
    bar = s.scroll.horizontalScrollBar()
    card = s.card_for("a")
    start = card.mapToGlobal(QPoint(card.width() // 2, card.height() // 2))
    vp = s.scroll.viewport()
    edge = vp.mapToGlobal(QPoint(vp.width() - 6, card.height() // 2))
    _send(card, QEvent.MouseButtonPress, start)
    for i in range(1, 7):
        _send(card, QEvent.MouseMove, start + (edge - start) * i / 6)
    QTest.qWait(200)
    assert bar.value() == 0 and not s._edge_timer.isActive()
    _send(card, QEvent.MouseButtonRelease, edge, buttons=Qt.NoButton)
    s.close()


# ── the shelf's motion: pick, star, run, drop, deal (slice 5) ───────────

from utils.widgets.grandstand.toon import motion as tfx  # noqa: E402


@pytest.fixture
def moving(monkeypatch):
    """Real-time motion, whatever the machine's reduced-motion setting."""
    monkeypatch.setattr(app_motion, "is_reduced", lambda: False)
    monkeypatch.setattr(app_motion, "_TEST_DURATION_SCALE", 1.0)


@pytest.fixture
def stage(qapp, render_cache):
    host = QWidget()
    host.resize(900, 420)
    s = roster.ToonCardShelf(host)
    s.setGeometry(0, 0, 900, 400)
    s.set_entries([_entry(a, toon=f"T{a}") for a in "abc"])
    s.set_selection([], None)
    s.set_game("ttr")
    s.apply_theme(False)
    host.show()
    qapp.processEvents()
    yield s
    host.close()


def _settle(card, ms=700):
    QTest.qWait(ms)
    assert not tfx.moving(card) and card.graphicsEffect() is None


def _held_at(widget, key, ms):
    """Pause the widget's `key` move and set its own clock to `ms`: its
    frame is computed there and then. A wall-clock wait reads a moment like
    cdIn's squash (about 16 ms of its 260 ms are under 0.97) too late: the
    wait starts after the test's own setup, the animation timer starts a
    new move up to one tick early, and under load the wait overshoots.
    Resume the returned animation to let it finish."""
    from utils.toonkit import motion as km
    anim = getattr(widget, km._STORE)["fx:" + key]
    anim.pause()
    anim.setCurrentTime(int(ms))
    return anim


def test_a_click_that_picks_a_card_squashes_it_and_pops_its_badge(stage, moving):
    card = stage.card_for("b")
    stage.card_clicked.emit("b")
    stage.set_selection(["b"], None)                     # as the view answers it
    layer = tfx.layer_of(card)
    assert layer is not None and {"pick", "num", "head"} <= layer.keys
    assert layer.before is not None                      # fading from the unpicked card
    assert layer.geometry().contains(card.geometry())
    anim = _held_at(card, "pick", T.MS_CARD_IN * 0.55)  # cdIn's 55 %: squashed
    assert layer.sy < 0.97 and layer.dy > 3
    anim.resume()
    _settle(card)
    assert card.fx("head_sy", 1.0) == 1.0 and card.fx("num_scale", 1.0) == 1.0


def test_an_unpick_springs_the_card_up(stage, moving):
    card = stage.card_for("b")
    stage.set_selection(["b"], None)
    stage.card_clicked.emit("b")
    stage.set_selection([], None)
    layer = tfx.layer_of(card)
    assert layer is not None and "pick" in layer.keys and "head" not in layer.keys
    QTest.qWait(170)
    assert layer.dy < 0 and layer.sx > 1.0              # cdOut: up and over
    _settle(card)


def test_a_selection_nobody_clicked_does_not_move(stage, moving):
    stage.set_selection(["a", "b"], "a")                 # a refresh, Clear, a load
    assert not any(tfx.moving(stage.card_for(a)) for a in "abc")
    stage.card_clicked.emit("c")                         # a click the view refused
    QTest.qWait(10)
    stage.set_selection([], "a")
    assert not tfx.moving(stage.card_for("c"))


def test_a_clicked_star_pops_and_the_one_that_lost_it_does_not(stage, moving):
    stage.set_selection([], "a")
    stage.star_clicked.emit("b")
    stage.set_selection([], "b")
    assert "star" in tfx.layer_of(stage.card_for("b")).keys
    assert not tfx.moving(stage.card_for("a"))
    QTest.qWait(170)
    assert stage.card_for("b").fx("star_scale", 1.0) > 1.3
    _settle(stage.card_for("b"))


def test_a_toon_that_goes_in_pops_its_card_but_a_card_built_running_does_not(stage, moving):
    card = stage.card_for("a")
    card.set_state("running")
    assert {"pop", "head"} <= tfx.layer_of(card).keys
    _settle(card)
    card.set_state("running")                            # no change, no pop
    assert not tfx.moving(card)
    stage.set_entries([_entry(a, toon=f"T{a}", state="running") for a in "xy"])
    assert not any(tfx.moving(c) for c in stage.findChildren(tc.ToonRosterCard))


def test_a_dropped_card_pops(stage, moving):
    card = stage.card_for("c")
    stage._on_drop(card)
    assert "pop" in tfx.layer_of(card).keys
    _settle(card, 400)


def test_a_game_switch_deals_the_cards_and_the_add_key_in_turn(stage, moving):
    stage.set_game("ttr")                                # the same game: no deal
    assert not tfx.moving(stage.add_tile)
    stage.set_game("cc")
    cards = [stage.card_for(a) for a in "abc"]
    assert all(tfx.moving(w) for w in cards + [stage.add_tile])
    QTest.qWait(30)
    layers = [tfx.layer_of(w) for w in cards]
    assert all(lay.alpha == 0.0 for lay in layers)       # held until their turn
    QTest.qWait(150)                                     # a's turn (60 ms) came first
    assert layers[0].alpha > layers[2].alpha
    QTest.qWait(700)
    assert not any(tfx.moving(w) for w in cards + [stage.add_tile])
    assert all(w.graphicsEffect() is None for w in cards + [stage.add_tile])


def test_reduced_motion_moves_nothing(stage, monkeypatch):
    monkeypatch.setattr(app_motion, "is_reduced", lambda: True)
    stage.card_clicked.emit("a")
    stage.set_selection(["a"], None)
    stage.set_game("cc")
    stage._on_drop(stage.card_for("b"))
    stage.card_for("c").set_state("running")
    assert not any(tfx.moving(w) for w in
                   [stage.card_for(a) for a in "abc"] + [stage.add_tile])
    assert stage.card_for("a").is_selected()


def test_the_layer_paints_the_card_where_it_stands(stage, moving):
    """Mid-move the card is the layer's: the window shows the card (not a
    hole), and the card itself is see-through behind it."""
    card = stage.card_for("b")
    host = stage.parentWidget()
    origin = card.mapTo(host, QPoint(0, 0))
    spot = origin + QPoint(card.width() // 2, card.height() - 30)   # the footer
    still = host.grab().toImage().pixelColor(spot)
    stage._on_drop(card)
    QTest.qWait(10)
    moving_img = host.grab().toImage()
    assert tfx.layer_of(card) is not None
    assert moving_img.pixelColor(spot) == still          # the face, painted by the layer
    _settle(card, 400)


def test_the_play_key_pops_when_its_words_change(toon_hero, moving):
    h = toon_hero
    h.set_party(["Flossbud"])
    popped = []
    h.play_button.pop = lambda: popped.append(h.play_button.text())
    h.set_party(["Flossbud"])                            # the same words
    h.set_party(["Flossbud", "Hiro"])
    assert popped == ["Play 2 Toons"]


def test_the_keyring_advisory_is_the_kits_warn_strip(qapp, render_cache):
    from utils.widgets.grandstand.party import LaunchParty
    from utils.widgets.grandstand.view import GrandstandView, KEYRING_WARNING_COPY
    from utils.widgets.launchpad.shell import NoticeStrip
    view = GrandstandView(LaunchParty(_Settings()), toon=True)
    view.resize(820, 700)
    view.show()
    assert isinstance(view.advisory, NoticeStrip) and view.advisory_label is view.advisory
    view.set_credential_state("advisory")
    qapp.processEvents()
    assert view.advisory.isVisibleTo(view)
    assert view.advisory.full_text() == KEYRING_WARNING_COPY.advisory_reason()
    assert tooltip_words(view.advisory) == KEYRING_WARNING_COPY.body
    long_copy = "Your keyring answered slowly " * 12
    view.set_credential_state("advisory", long_copy)
    qapp.processEvents()
    assert view.advisory.text().endswith("…") and tooltip_words(view.advisory) == long_copy
    view.set_credential_state("blocked", "No keyring")
    assert not view.advisory.isVisibleTo(view)
    view.close()


def test_the_card_its_star_and_its_key_carry_the_references_hints(hosted):
    """Hover hints in the reference's words. A tooltip never names a piece:
    each keeps the accessible name it had."""
    card = hosted
    assert tooltip_words(card) == "Add Flossbud to this launch"
    assert tooltip_words(card.star) == "Make main toon" and card.star.isEnabled()
    assert card.action.text() == "Launch"
    assert tooltip_words(card.action) == "Launch only Flossbud"
    card.set_selected(True)
    card.set_position(2)
    assert tooltip_words(card) == "In this launch, position 2"
    card.set_starred(True)
    assert tooltip_words(card.star) == "Current main toon"
    card.set_state("running")
    assert tooltip_words(card) == "Flossbud is playing"
    assert card.action.text() == "Stop" and tooltip_words(card.action) == "Close this toon’s game"
    card.set_state("need_2fa")
    assert card.action.toolTip() == ""                  # no words of the reference's
    assert card.star.accessibleName() == "Main toon"
    assert card.ribbon.accessibleName() == "Number 2 in the launch"
    assert card.a11y_name() == "Flossbud"


def test_with_no_toon_yet_the_star_waits(hosted, qapp):
    card = hosted
    picks, stars = [], []
    card.clicked.connect(lambda *a: picks.append(a))
    card.star_clicked.connect(lambda *a: stars.append(a))
    card.set_entry(_entry(toon=None))
    assert not card.star.isEnabled()
    assert card.star.toolTip() == ""                    # dimmed, and says nothing
    assert card.pencil.toolTip() == ""
    assert card.star.accessibleName() == "Make main toon"
    top = card.window()                                 # routed as a pointer's click is
    at = card.star.mapTo(top, card.star.rect().center())
    QTest.mouseClick(top.windowHandle(), Qt.LeftButton, Qt.NoModifier, at)
    qapp.processEvents()
    assert stars == [] and picks == []                  # a disabled star is no click at all
    card.set_starred(True)                              # a main one can still be let go
    assert card.star.isEnabled() and tooltip_words(card.star) == "Current main toon"
    QTest.mouseClick(top.windowHandle(), Qt.LeftButton, Qt.NoModifier, at)
    qapp.processEvents()
    assert stars == [("a",)] and picks == []
