"""The roster page in the toon look (toon redesign handoff: "Roster page";
demo-launcher.css .page .ph .lk .shw .shelf .add .empty).

A paper page (radius 24, the sheet's 6 px lip) under the hero: the "Choose
your toons" plate and three launcher keys (Clear selection, Clear main,
Accounts) over a sideways shelf of cards, 12 apart, padded 8 20 12, with
34 px fades at an edge that has cards beyond it and an 8 px thumb. Cards
grow to share the row (150 to 236 wide, flex 1 0 150px) and take its full
height. The add tile ends the row; a game with no accounts says so.

Everything else (entries, selection, states, drag and Alt + arrow reorder)
is CardShelf's.
"""
from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, QTimer
from PySide6.QtWidgets import QHBoxLayout, QWidget

from utils.widget_text import qt_text
from utils import toonkit as tk
from utils.toonkit import tokens as T
from utils.widgets.grandstand.card_shelf import ADD_TOOLTIP, CardShelf
from utils.widgets.grandstand.toon import motion as fx
from utils.widgets.grandstand.toon.card import ToonRosterCard
from utils.widgets.grandstand.toon.game_keys import NAME

PAGE_RADIUS = 24
PAGE_LIP = 6
HEAD_TOP = 16
HEAD_SIDE = 20
PLATE_PX = 20
PLATE_PAD = (12, 3, 12, 4)
KEYS_TOP = 2
KEY_GAP = 6
CARD_MIN_W = 150
CARD_MAX_W = 236
CARD_MIN_H = 216
BAR_MARGIN = PAGE_RADIUS          # the thumb stays clear of the round corners
FADE_BOTTOM = 10                  # the fades stop above the thumb
TITLE = "Choose your toons"
EMPTY_TITLE_PX = 18
EMPTY_BODY_PX = 13
EMPTY_BODY = ""          # the title stands alone
QWIDGETSIZE_MAX = 16777215


def card_width(row_w: int, count: int) -> int:
    """Each card's width in a row `row_w` wide holding `count` cards and the
    add tile: an equal share, from 150 to 236 (more than fit: 150 and the
    row scrolls)."""
    if count <= 0:
        return CARD_MIN_W
    room = (row_w - ToonCardShelf.ROW_MARGINS[0] - ToonCardShelf.ROW_MARGINS[2]
            - ToonCardShelf.ADD_W - count * ToonCardShelf.SHELF_GAP)
    return max(CARD_MIN_W, min(CARD_MAX_W, room // count))


def overflows(row_w: int, count: int) -> bool:
    """Whether `count` cards at their narrowest and the add tile need more
    than `row_w`: the row scrolls and the thumb takes its 8 px."""
    need = (ToonCardShelf.ROW_MARGINS[0] + ToonCardShelf.ROW_MARGINS[2]
            + count * (CARD_MIN_W + ToonCardShelf.SHELF_GAP) + ToonCardShelf.ADD_W)
    return count > 0 and need > row_w


class EmptyGame(tk.ToonWidget):
    """"No Corporate Clash accounts yet", centred in the row's free width.
    A second line under it is drawn only when EMPTY_BODY has words."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._game = "cc"
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def set_game(self, game: str) -> None:
        self._game = game if game in NAME else "cc"
        self.update()

    def title(self) -> str:
        return f"No {NAME[self._game]} accounts yet"

    def body(self) -> str:
        return EMPTY_BODY

    def paintEvent(self, _e) -> None:
        t = self.t
        p = self.painter()
        b = self.box()
        body = self.body()
        title_h = round(EMPTY_TITLE_PX * 1.25)
        body_h = round(EMPTY_BODY_PX * 1.4) if body else 0
        top = b.center().y() - (title_h + (4 + body_h if body else 0)) / 2
        tk.paint.text_line(p, QRectF(b.x(), top, b.width(), title_h), self.title(),
                           tk.fonts.display(EMPTY_TITLE_PX, 600), t.tx, Qt.AlignCenter)
        if body:
            tk.paint.text_line(p, QRectF(b.x(), top + title_h + 4, b.width(), body_h),
                               body, tk.fonts.ui(EMPTY_BODY_PX), t.tx2, Qt.AlignCenter)
        p.end()


class ToonCardShelf(CardShelf):
    CARD_CLASS = ToonRosterCard
    EDGE_SCROLL = True
    SCROLL_TAKES_FOCUS = False
    PANEL_MARGINS = (0, HEAD_TOP, 0, PAGE_LIP)
    HEAD_H = KEYS_TOP + 30 + 3                       # the keys and their lip
    HEAD_SPACING = KEY_GAP
    ROW_MARGINS = (HEAD_SIDE, 8, HEAD_SIDE, 12)
    SHELF_GAP = 12
    ADD_W = 60
    BAR_H = 8
    FADE_W = 34

    def __init__(self, parent: QWidget | None = None) -> None:
        self._game = "ttr"
        self._dealt_game = None
        # The card a click or a key just picked (or starred): the next
        # selection plays its motion. Connected before anyone else, so it
        # is noted before the view answers the click.
        self._fx_pick = None
        self._fx_star = None
        super().__init__(parent)
        self.card_clicked.connect(lambda aid: self._note("_fx_pick", aid))
        self.star_clicked.connect(lambda aid: self._note("_fx_star", aid))
        # The page paints itself (rounded, with a lip); the window's QWidget
        # rule must not fill the square behind it.
        self.setAttribute(Qt.WA_StyledBackground, False)
        self.setStyleSheet("#gs_shelf { background: transparent; }")
        self.setMaximumHeight(QWIDGETSIZE_MAX)
        tk.mark_focus_host(self._strip)      # a card's focus ring scrolls with it
        self.empty = EmptyGame(self._strip)
        self.empty.hide()
        self._row.insertWidget(self._row.indexOf(self.add_tile), self.empty, 1)
        self.apply_theme(tk.base.app_is_dark())

    # ── pieces ──────────────────────────────────────────────────────────
    def _build_head(self, head: QHBoxLayout) -> None:
        head.setContentsMargins(HEAD_SIDE, 0, HEAD_SIDE, 0)
        # The plate's widget is larger than its box (room for the tilt, the
        # lip and the pop), so it is placed by hand: its box 20 in, 16 down,
        # over the head row rather than in it.
        self.title = tk.Plate(TITLE, px=PLATE_PX, tone="page", pad=PLATE_PAD)
        self.title.setParent(self)
        self.title.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        head.addStretch(1)
        keys = QHBoxLayout()
        keys.setContentsMargins(0, KEYS_TOP, 0, 0)
        keys.setSpacing(KEY_GAP)
        self.clear_selection_link = tk.SoftKey("Clear selection", size="launcher")
        self.clear_main_link = tk.SoftKey("Clear main", size="launcher")
        self.manage_link = tk.SoftKey("Accounts", size="launcher")
        for key, sig in ((self.clear_selection_link, self.clear_selection_clicked),
                         (self.clear_main_link, self.clear_main_clicked),
                         (self.manage_link, self.manage_clicked)):
            key.setParent(self)
            key.clicked.connect(sig.emit)
            keys.addWidget(key, 0, Qt.AlignTop)
        head.addLayout(keys)
        self.manage_link.setToolTip("Open the Accounts sheet")

    def _make_add_tile(self):
        tile = tk.AddKey("", icon="plus", radius=20, vertical=True)
        tile.setParent(self._strip)
        tile.setToolTip(qt_text(ADD_TOOLTIP))
        tile.setAccessibleName(ADD_TOOLTIP)
        return tile

    def fade_colours(self) -> tuple:
        paper = tk.tokens(self._is_dark).paper
        return paper, T.with_alpha(paper, 0.0)

    # ── the game this page shows ────────────────────────────────────────
    def set_game(self, game: str) -> None:
        self._game = game
        self.empty.set_game(game)
        if self._dealt_game is not None and game != self._dealt_game:
            self.deal_in()
        self._dealt_game = game

    # ── motion ──────────────────────────────────────────────────────────
    def _note(self, attr: str, account_id: str) -> None:
        setattr(self, attr, account_id)
        # A click the view answers without a new selection (a failed
        # sign-in opens its fix) must not leave the next one to animate.
        QTimer.singleShot(0, self, lambda: setattr(self, attr, None))

    def deal_in(self) -> None:
        """rowIn: the game's cards, then the add key, slide in one after
        another (.dl)."""
        for place, aid in enumerate(self._order):
            fx.deal_in(self._cards[aid], place)
        fx.deal_in(self.add_tile, len(self._order))

    def set_selection(self, selected_ids: list, star_id) -> None:
        picked = self._cards.get(self._fx_pick) if self._fx_pick else None
        starred = self._cards.get(self._fx_star) if self._fx_star else None
        self._fx_pick = self._fx_star = None
        before = was_picked = was_starred = None
        if picked is not None and fx.can_move(picked):
            was_picked = picked.is_selected()
            before = fx.picture(picked)
        if starred is not None:
            was_starred = starred.is_starred()
        super().set_selection(selected_ids, star_id)
        if before is not None and picked.is_selected() != was_picked:
            picked.play_pick(before)
        if starred is not None and starred.is_starred() != was_starred:
            starred.star_pop()

    def set_entries(self, entries: list) -> None:
        super().set_entries(entries)
        self.empty.setVisible(not entries)

    # ── sizes ───────────────────────────────────────────────────────────
    def _size_cards(self) -> None:
        count = len(self._cards)
        row_w = self.scroll.width()
        bar = self.BAR_H if overflows(row_w, count) else 0
        height = max(CARD_MIN_H, self.scroll.height() - self.ROW_MARGINS[1]
                     - self.ROW_MARGINS[3] - bar)
        size = QSize(card_width(row_w, count), height)
        if size != self._card_size or any(c.size() != size for c in self._cards.values()):
            self._card_size = size
            for card in self._cards.values():
                card.set_card_size(size)
        self.add_tile.setFixedSize(self.ADD_W, height)

    def _fit_strip(self, *_) -> None:
        bar = self.scroll.horizontalScrollBar()
        bar_h = self.BAR_H if bar.maximum() > bar.minimum() else 0
        self.scroll.setMinimumHeight(
            CARD_MIN_H + self.ROW_MARGINS[1] + self.ROW_MARGINS[3] + bar_h)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fades.setGeometry(self.scroll.geometry().adjusted(0, 0, 0, -FADE_BOTTOM))
        self._place_plate()

    def _place_plate(self) -> None:
        origin = self.title.box_origin()
        self.title.resize(self.title.sizeHint())
        self.title.move(HEAD_SIDE - origin.x(), HEAD_TOP - origin.y())
        self.title.raise_()

    # ── look ────────────────────────────────────────────────────────────
    def page_rect(self) -> QRectF:
        return QRectF(0, 0, self.width(), self.height() - PAGE_LIP)

    def paintEvent(self, _e) -> None:
        t = tk.tokens(self._is_dark)
        p = _painter(self)
        tk.paint.slab(p, self.page_rect(), PAGE_RADIUS, t.paper,
                      lip=PAGE_LIP, lip_color=t.lip)
        p.end()

    def apply_theme(self, is_dark: bool) -> None:
        self._is_dark = is_dark
        t = tk.tokens(is_dark)
        thumb = t.edge if is_dark else t.kbd
        self.scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
            " QScrollArea > QWidget#qt_scrollarea_viewport { background: transparent; }"
            f" QScrollBar:horizontal {{ height: {self.BAR_H}px; background: transparent;"
            f" margin: 0 {BAR_MARGIN}px; }}"
            " QScrollBar::handle:horizontal { border-radius: 4px; min-width: 40px;"
            f" background: {T.css(thumb)}; }}"
            " QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }"
            " QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal"
            " { background: transparent; }")
        for piece in (self.title, self.clear_selection_link, self.clear_main_link,
                      self.manage_link, self.add_tile, getattr(self, "empty", None)):
            if piece is not None:
                piece.apply_theme(is_dark)
        for card in self._cards.values():
            card.apply_theme(is_dark)
        self.update()

    def _on_lift(self, card) -> None:
        # The drag swallows the release: the card's pressed look ends here.
        card._set_pressed(False)

    def _on_drop(self, card) -> None:
        fx.key_pop(card)                    # .cd.drop: keyPop 260 ms

    def _restyle_links(self) -> None:
        pass                       # the keys dim themselves when disabled


def _painter(widget):
    from PySide6.QtGui import QPainter
    p = QPainter(widget)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(Qt.NoPen)
    return p
