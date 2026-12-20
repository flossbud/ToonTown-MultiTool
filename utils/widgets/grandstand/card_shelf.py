"""The roster shelf (handoff §4.1c): head row, scrolling cards, Add tile.

Tall cards (2026-12-06): the panel takes the window's height under the hero
and the cards stretch to fill its row (roster_card.card_size_for: 164x216 at
the least, 248x450 at the most, the width following the height at the
mockup's proportions). Two limits stop the growth, and past either the panel
stops growing and the page below takes the rest of the window:
  - the largest card;
  - the panel's width: while every account can fit side by side, the cards
    stop at the tallest size that still fits them all, so a tall but narrow
    window never pushes an account off the row.
When even the smallest cards cannot all fit, the cards keep their full size
and the row scrolls sideways, with the edge fades. The Add tile is a slim
dashed tile as tall as the cards.

The shelf owns presentation only. It is told which accounts exist and which are
selected; it never decides either. That keeps the cap rule in LaunchParty,
where it is testable without a widget.

Reorder (toon redesign handoff, "card order is launch order"): drag a card
sideways - past a 6 px threshold it follows the pointer and its neighbours
slide into the gap - or press Alt + Left / Right on a focused card. The
shelf reorders its own cards and says so with `order_changed`; the owner
stores the order, and a render of the same accounts in that order reuses
the cards, so focus and the dropped card stay where they are.
"""
from __future__ import annotations

import math
from typing import Optional

from PySide6.QtCore import (
    QEasingCurve, QEvent, QPoint, QPointF, QPropertyAnimation, Qt, QTimer, Signal,
)
from PySide6.QtGui import QLinearGradient, QPainter
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QFrame, QHBoxLayout, QLayout, QPushButton, QScrollArea,
    QToolButton, QVBoxLayout, QWidget,
)

import utils.motion as motion
from utils.widget_text import plain_label, qt_text
from utils.toonkit.tokens import ease_out
from utils.widgets.grandstand import palette as gp
from utils.widgets.grandstand.roster_card import (
    CARD_ASPECT, CARD_H, CARD_MAX_H, CARD_W, RosterCard, card_size_for,
)

SHELF_GAP = 11
FADE_W = 36
HEAD_H = 34
ADD_W = 60
ADD_TOOLTIP = "Add account"
# The scrolling row's margins inside the scroll area. The bottom one leaves
# the cards clear of the 6 px scrollbar; the bar's own height is reserved
# whether or not it shows, so the cards never resize when it comes and goes.
ROW_MARGINS = (2, 6, 2, 12)
BAR_H = 6
PANEL_MARGIN = 12

TITLE = "CHOOSE YOUR TOONS"

# Reorder. A press that moves this far sideways is a drag, not a pick.
DRAG_THRESHOLD = 6
# Edge auto-scroll: a card dragged within EDGE_ZONE of the shelf's edge
# scrolls it, up to EDGE_STEP px a tick at the very edge, so a mouse-only
# player can reach a slot that is off screen.
EDGE_ZONE = 48
EDGE_STEP = 14
EDGE_MIN_STEP = 2
EDGE_TICK_MS = 16
SLIDE_MS = 320


def moved(order: list, account_id: str, step: int) -> list:
    """`order` with `account_id` moved `step` places (-1 left, +1 right),
    clamped to the ends. The same list when it cannot move."""
    if account_id not in order:
        return list(order)
    i = order.index(account_id)
    j = max(0, min(len(order) - 1, i + step))
    out = list(order)
    out.insert(j, out.pop(i))
    return out


def drop_index(card_x: float, first_x: float, pitch: float, count: int) -> int:
    """The slot a dragged card at `card_x` (its left edge) would drop into:
    the nearest of `count` slots `pitch` apart starting at `first_x`."""
    if count <= 1 or pitch <= 0:
        return 0
    return max(0, min(count - 1, round((card_x - first_x) / pitch)))


def fit_limit(row_w: int, count: int) -> int:
    """The tallest card at which `count` cards and the Add tile fit side by
    side in a row `row_w` wide. CARD_MAX_H when there is no such limit: no
    cards, or so many that even the smallest cannot all fit (the row scrolls
    then, and the cards may as well use the height). Depends on the width
    and the count only, never on the panel's height, so it cannot feed back
    into the height it limits."""
    if count <= 0:
        return CARD_MAX_H
    room = (row_w - ROW_MARGINS[0] - ROW_MARGINS[2] - ADD_W
            - count * SHELF_GAP)
    per = room // count
    if per < CARD_W:
        return CARD_MAX_H
    # The largest h whose width, round(h * CARD_ASPECT), is at most `per`.
    h = math.ceil((per + 0.5) / CARD_ASPECT) - 1
    while h > CARD_H and card_size_for(h).width() > per:
        h -= 1
    return max(CARD_H, min(h, CARD_MAX_H))


def shelf_card_size(row_h: int, row_w: int, count: int):
    """Every card's size on a shelf whose row is `row_h` x `row_w`."""
    return card_size_for(min(row_h, fit_limit(row_w, count)))


class _AddTile(QToolButton):
    """The slim dashed tile that always ends the row: a "+" as tall as the
    cards. Its words are its tooltip and its accessible name."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setFixedSize(ADD_W, CARD_H)
        self.setCursor(Qt.PointingHandCursor)
        self.setText("+")
        self.setToolTip(qt_text(ADD_TOOLTIP))
        self.setAccessibleName(ADD_TOOLTIP)


class _EdgeFades(QWidget):
    """The 36px masks from handoff §4.1c, drawn ABOVE the scrolling strip.

    A parent paints before its children, so the shelf cannot draw these itself —
    the cards would cover them. This sits over the viewport instead and is
    transparent to mouse and wheel events, so the strip underneath still
    scrolls normally.
    """

    def __init__(self, shelf: "CardShelf") -> None:
        super().__init__(shelf)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._shelf = shelf

    def paintEvent(self, event) -> None:
        sides = self._shelf.fade_sides()
        if not sides:
            return
        fade_in, fade_out = self._shelf.fade_colours()
        fade_w = self._shelf.FADE_W
        p = QPainter(self)
        h = self.height()
        if "left" in sides:
            g = QLinearGradient(QPointF(0.0, 0.0), QPointF(float(fade_w), 0.0))
            g.setColorAt(0.0, fade_in)
            g.setColorAt(1.0, fade_out)
            p.fillRect(0, 0, fade_w, h, g)
        if "right" in sides:
            g = QLinearGradient(QPointF(float(self.width() - fade_w), 0.0),
                                QPointF(float(self.width()), 0.0))
            g.setColorAt(0.0, fade_out)
            g.setColorAt(1.0, fade_in)
            p.fillRect(self.width() - fade_w, 0, fade_w, h, g)
        p.end()


class CardShelf(QWidget):
    card_clicked = Signal(str)
    star_clicked = Signal(str)
    edit_clicked = Signal(str)
    gear_clicked = Signal(str)
    launch_clicked = Signal(str)
    cancel_clicked = Signal(str)
    quit_clicked = Signal(str)
    enter_2fa_clicked = Signal(str)
    retry_clicked = Signal(str)
    fix_login_clicked = Signal(str)
    add_account_clicked = Signal()
    manage_clicked = Signal()
    clear_selection_clicked = Signal()
    clear_main_clicked = Signal()
    order_changed = Signal(list)          # every account id, new card order

    # Metrics and pieces a subclass may change (the toon look's roster page,
    # grandstand/toon/roster.py, does); the values here are the classic ones.
    CARD_CLASS = RosterCard
    # Edge auto-scroll while a card is dragged (off in the classic look).
    EDGE_SCROLL = False
    # The scroll area is a Tab stop of its own (arrow keys scroll it); the
    # toon shelf leaves Tab to its cards and keys.
    SCROLL_TAKES_FOCUS = True
    PANEL_MARGINS = (PANEL_MARGIN,) * 4
    HEAD_H = HEAD_H
    HEAD_SPACING = 14
    ROW_MARGINS = ROW_MARGINS
    SHELF_GAP = SHELF_GAP
    ADD_W = ADD_W
    BAR_H = BAR_H
    FADE_W = FADE_W

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("gs_shelf")
        # A plain QWidget subclass paints its stylesheet background only as a
        # top-level window. Embedded in the view it painted nothing, so the
        # chooser panel and its border never appeared and the edge fades drew
        # a panel-coloured stripe over the bare app background.
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._is_dark = True
        self._cards: dict[str, RosterCard] = {}
        self._order: list[str] = []
        self._shake_anim: Optional[QPropertyAnimation] = None
        # Reorder: the press that may become a drag, the drag in progress,
        # and the slide animations it runs (held so they are not collected).
        # (account id, global x, card x, scroll value) at the press
        self._press: Optional[tuple] = None
        self._edge_speed = 0.0
        self._edge_gx = 0.0
        self._edge_timer = QTimer(self)
        self._edge_timer.setInterval(EDGE_TICK_MS)
        self._edge_timer.timeout.connect(self._edge_tick)
        self._drag: Optional[dict] = None
        self._slides: dict[str, QPropertyAnimation] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(*self.PANEL_MARGINS)
        root.setSpacing(0)

        # The head row is a fixed 34px (handoff §4.1c). The shelf is the only
        # band that stretches inside the 688px content area, so letting this
        # row size itself would eat the cards' height.
        self.head = QWidget(self)
        self.head.setObjectName("gs_shelf_head")
        self.head.setStyleSheet(
            "#gs_shelf_head { background: transparent; }")
        self.head.setFixedHeight(self.HEAD_H)
        head = QHBoxLayout(self.head)
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(self.HEAD_SPACING)
        self._build_head(head)
        root.addWidget(self.head)

        self.scroll = QScrollArea(self)
        self.scroll.setAccessibleName("Accounts")
        if not self.SCROLL_TAKES_FOCUS:
            self.scroll.setFocusPolicy(Qt.NoFocus)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)

        self._strip = QWidget()
        self._strip.setObjectName("gs_shelf_strip")
        self._strip.setStyleSheet(
            "#gs_shelf_strip { background: transparent; }")
        self._row = QHBoxLayout(self._strip)
        self._row.setContentsMargins(*self.ROW_MARGINS)
        self._row.setSpacing(self.SHELF_GAP)
        # The strip must never be squeezed below its cards. QScrollArea with
        # widgetResizable=True otherwise resizes the strip down to the viewport
        # and the fixed 148px cards overlap instead of overflowing, so nothing
        # ever scrolls and the edge fades never appear.
        self._row.setSizeConstraint(QLayout.SetMinimumSize)
        self._row.addStretch()
        self.scroll.setWidget(self._strip)

        root.addWidget(self.scroll, 1)

        self._fades = _EdgeFades(self)

        # The fades depend on scroll position and on how much there is to
        # scroll, so both have to repaint the overlay.
        bar = self.scroll.horizontalScrollBar()
        bar.valueChanged.connect(self._fades.update)
        bar.rangeChanged.connect(lambda *_: self._fades.update())
        # The bar's height comes and goes with its range, and the strip's
        # floor must include it.
        bar.rangeChanged.connect(self._fit_strip)

        self.add_tile = self._make_add_tile()
        self.add_tile.clicked.connect(self.add_account_clicked.emit)
        self._row.insertWidget(self._row.count() - 1, self.add_tile, 0, Qt.AlignTop)
        self._card_size = card_size_for(CARD_H)
        # Past the largest card the panel stops growing; the page below it
        # takes the rest of the window. _size_cards lowers this cap while the
        # accounts need narrower cards to fit side by side.
        self.setMaximumHeight(self._chrome_h() + CARD_MAX_H)

        self.apply_theme(True)
        self._fit_strip()
        self._fades.setGeometry(self.scroll.geometry())
        self._fades.raise_()

    # ── pieces (a subclass's own look) ─────────────────────────────────────

    def _build_head(self, head: QHBoxLayout) -> None:
        """The title on the left, the three links on the right."""
        self.title = plain_label(TITLE, self)
        head.addWidget(self.title, 1, Qt.AlignVCenter)
        self.clear_selection_link = QPushButton("Clear selection", self)
        self.clear_main_link = QPushButton("Clear main", self)
        self.manage_link = QPushButton("Manage", self)
        for btn, sig in ((self.clear_selection_link, self.clear_selection_clicked),
                         (self.clear_main_link, self.clear_main_clicked),
                         (self.manage_link, self.manage_clicked)):
            btn.setFlat(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(sig.emit)
            head.addWidget(btn, 0, Qt.AlignVCenter)

    def _make_add_tile(self):
        return _AddTile(self._strip)

    def fade_colours(self) -> tuple:
        """The edge fades' (outer, inner) colours."""
        d = gp.shelf_scroll(self._is_dark)
        return d["fade_in"], d["fade_out"]

    # ── inbound ────────────────────────────────────────────────────────────

    def cards(self) -> list[RosterCard]:
        return [self._cards[aid] for aid in self._order if aid in self._cards]

    def card_for(self, account_id: str) -> Optional[RosterCard]:
        return self._cards.get(account_id)

    def is_dark(self) -> bool:
        return self._is_dark

    def strip_widgets(self) -> list:
        """Left-to-right contents of the scrolling strip: each card as its
        account id, then the Add tile. Test surface for shelf ordering."""
        out = []
        for i in range(self._row.count()):
            w = self._row.itemAt(i).widget()
            if w is self.add_tile:
                out.append(w)
            elif isinstance(w, RosterCard):
                out.append(w.account_id())
        return out

    def set_entries(self, entries: list) -> None:
        """Show these accounts' cards, in this order. The same accounts as
        now (a state, a look or the order changed) keep their cards: each is
        given its new entry and the row is put in the new order, so a
        focused or just-dropped card is the same widget afterwards. Other
        accounts rebuild the strip; cards are cheap and identity changes
        are rare."""
        ids = [e.account_id for e in entries]
        if ids and len(set(ids)) == len(ids) and set(ids) == set(self._cards):
            for entry in entries:
                self._cards[entry.account_id].set_entry(entry)
            if ids != self._order and self._drag is None:
                self._put_in_order(ids)
            return
        self._cancel_drag()
        # A focused card (or one of its chips) gives the focus up while it
        # is still whole, and old cards are hidden, never detached: a card
        # taken out with setParent(None) became a hidden window of its own
        # that kept the focus (and the app's active window), and its chip's
        # focus-out later ran on a card already deleted.
        focused = QApplication.focusWidget()
        if focused is not None and any(
                card is focused or card.isAncestorOf(focused)
                for card in self._cards.values()):
            focused.clearFocus()
        for card in self._cards.values():
            self._row.removeWidget(card)
            card.hide()
            card.deleteLater()
        self._cards.clear()
        self._order = []

        for index, entry in enumerate(entries):
            card = self.CARD_CLASS(self._strip)
            # Drag and Alt + arrows. Its chips too, for the keys only: a
            # button takes plain arrows for moving focus, and the card is
            # "focused" while one of its own chips has the focus.
            card.installEventFilter(self)
            for button in card.findChildren(QAbstractButton):
                button.installEventFilter(self)
            card.set_entry(entry)
            card.clicked.connect(self.card_clicked.emit)
            card.star_clicked.connect(self.star_clicked.emit)
            card.edit_clicked.connect(self.edit_clicked.emit)
            card.gear_clicked.connect(self.gear_clicked.emit)
            card.launch_clicked.connect(self.launch_clicked.emit)
            card.cancel_clicked.connect(self.cancel_clicked.emit)
            card.quit_clicked.connect(self.quit_clicked.emit)
            card.enter_2fa_clicked.connect(self.enter_2fa_clicked.emit)
            card.retry_clicked.connect(self.retry_clicked.emit)
            card.fix_login_clicked.connect(self.fix_login_clicked.emit)
            card.apply_theme(self._is_dark)
            card.set_card_size(self._card_size)
            self._row.insertWidget(index, card, 0, Qt.AlignTop)
            self._cards[entry.account_id] = card
            self._order.append(entry.account_id)
        self._size_cards()

    def set_empty(self, empty: bool) -> None:
        """Clear roster cards for an explicitly empty account source.

        The Add tile is permanent, including for populated rosters, so leaving
        empty mode needs no reconstruction; the next ``set_entries`` call owns
        that transition.
        """
        if empty:
            self.set_entries([])
        self.add_tile.setVisible(True)

    def set_state(self, account_id: str, state: str, message: str = "",
                  raw: str = "") -> None:
        card = self._cards.get(account_id)
        if card is not None:
            card.set_state(state, message, raw)

    def set_notice(self, account_id: str, text: str) -> None:
        card = self._cards.get(account_id)
        if card is not None:
            card.set_notice(text)

    def set_selection(self, selected_ids: list, star_id: Optional[str]) -> None:
        """Paint membership and stage position. Position is 1-based and follows
        `selected_ids` as given — the caller passes the stage order (the
        party's launch order, star first); the shelf never reorders it."""
        for aid, card in self._cards.items():
            selected = aid in selected_ids
            card.set_selected(selected)
            card.set_position(selected_ids.index(aid) + 1 if selected else None)
            card.set_starred(aid == star_id)

    def set_links_enabled(self, clear_selection: bool, clear_main: bool) -> None:
        self.clear_selection_link.setEnabled(bool(clear_selection))
        self.clear_main_link.setEnabled(bool(clear_main))
        self._restyle_links()

    def shake(self, account_id: str) -> bool:
        """Refuse feedback for a rejected fifth selection. The cap is a stage
        fact, not an error worth a modal (spec §7). Returns whether an
        animation actually started — an unknown id and reduced motion both
        decline, and callers must not care which."""
        card = self._cards.get(account_id)
        if card is None or motion.is_reduced():
            return False
        anim = QPropertyAnimation(card, b"pos", self)
        start = card.pos()
        anim.setDuration(220)
        anim.setEasingCurve(QEasingCurve.OutQuad)
        anim.setKeyValueAt(0.0, start)
        anim.setKeyValueAt(0.25, start + QPoint(6, 0))
        anim.setKeyValueAt(0.55, start + QPoint(-5, 0))
        anim.setKeyValueAt(0.8, start + QPoint(3, 0))
        anim.setKeyValueAt(1.0, start)
        # Held only so the animation is not garbage-collected mid-run; cleared
        # on finish so the attribute never points at a deleted C++ object.
        anim.finished.connect(lambda: setattr(self, "_shake_anim", None))
        anim.start(QPropertyAnimation.DeleteWhenStopped)
        self._shake_anim = anim
        return True

    # ── reorder ────────────────────────────────────────────────────────────

    def order(self) -> list[str]:
        """The account ids in the order their cards stand."""
        return list(self._order)

    def is_dragging(self) -> bool:
        return self._drag is not None

    def move_card(self, account_id: str, step: int) -> bool:
        """Alt + Left / Right: move one card `step` places. True when it
        moved; the focused card keeps the focus."""
        new = moved(self._order, account_id, step)
        if new == self._order or self._drag is not None:
            return False
        self._commit(new)
        card = self._cards.get(account_id)
        if card is not None:
            self.scroll.ensureWidgetVisible(card, 0, 0)
        return True

    def eventFilter(self, obj, event) -> bool:
        kind = event.type()
        if kind == QEvent.KeyPress and event.modifiers() & Qt.AltModifier \
                and event.key() in (Qt.Key_Left, Qt.Key_Right):
            card = obj
            while card is not None and not isinstance(card, RosterCard):
                card = card.parentWidget()
            if card is not None:
                self.move_card(card.account_id(),
                               -1 if event.key() == Qt.Key_Left else 1)
                return True
        if not isinstance(obj, RosterCard):
            return super().eventFilter(obj, event)
        if kind == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            self._press = (obj.account_id(), event.globalPosition().x(), obj.x(),
                           self.scroll.horizontalScrollBar().value())
            return False
        if kind == QEvent.MouseMove and event.buttons() & Qt.LeftButton \
                and self._press is not None and self._press[0] == obj.account_id():
            dx = event.globalPosition().x() - self._press[1]
            if self._drag is None and abs(dx) >= DRAG_THRESHOLD:
                self._start_drag(obj)
            if self._drag is not None:
                self._edge_gx = event.globalPosition().x()
                self._follow_pointer()
                self._edge_check()
                return True
            return False
        if kind == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
            self._stop_edge_scroll()
            if self._drag is not None and self._press is not None:
                self._edge_gx = event.globalPosition().x()
                self._follow_pointer()
            self._press = None
            if self._drag is not None:
                self._drop()
                return True                # a drag is not a pick
        return super().eventFilter(obj, event)

    # ── edge auto-scroll ───────────────────────────────────────────────────

    def _follow_pointer(self) -> None:
        """The dragged card under the pointer: where it was pressed, moved
        by the pointer and by any scrolling since."""
        aid, gx, card_x, scroll_at_press = self._press
        shift = self.scroll.horizontalScrollBar().value() - scroll_at_press
        self._drag_to(card_x + (self._edge_gx - gx) + shift)

    def edge_speed(self, x: float) -> float:
        """Scroll px per tick for a pointer at viewport x (negative: left)."""
        width = self.scroll.viewport().width()
        if x < EDGE_ZONE:
            depth = (EDGE_ZONE - max(0.0, x)) / EDGE_ZONE
            return -max(EDGE_MIN_STEP, EDGE_STEP * depth)
        if x > width - EDGE_ZONE:
            depth = (min(float(width), x) - (width - EDGE_ZONE)) / EDGE_ZONE
            return max(EDGE_MIN_STEP, EDGE_STEP * depth)
        return 0.0

    def _edge_check(self) -> None:
        if not self.EDGE_SCROLL or self._drag is None:
            return
        x = self.scroll.viewport().mapFromGlobal(QPoint(round(self._edge_gx), 0)).x()
        self._edge_speed = self.edge_speed(x)
        if self._edge_speed and not self._edge_timer.isActive():
            self._edge_timer.start()
        elif not self._edge_speed:
            self._edge_timer.stop()

    def _edge_tick(self) -> None:
        bar = self.scroll.horizontalScrollBar()
        if self._drag is None or self._press is None or not self._edge_speed:
            self._stop_edge_scroll()
            return
        before = bar.value()
        bar.setValue(before + round(self._edge_speed))
        if bar.value() == before:
            return                              # at the end: nothing to reach
        self._follow_pointer()

    def _stop_edge_scroll(self) -> None:
        self._edge_timer.stop()
        self._edge_speed = 0.0

    def _start_drag(self, card: RosterCard) -> None:
        self._row.activate()
        slots = [self._cards[aid].x() for aid in self._order]
        pitch = (slots[1] - slots[0]) if len(slots) > 1 else card.width() + self.SHELF_GAP
        self._drag = {"id": card.account_id(), "slots": slots, "pitch": pitch,
                      "index": self._order.index(card.account_id()),
                      "y": card.y()}
        card.raise_()
        self._on_lift(card)

    def _drag_to(self, x: float) -> None:
        d = self._drag
        slots = d["slots"]
        card = self._cards[d["id"]]
        x = max(slots[0], min(slots[-1], x))
        card.move(int(round(x)), d["y"])
        index = drop_index(x, slots[0], d["pitch"], len(slots))
        if index == d["index"]:
            return
        d["index"] = index
        others = [aid for aid in self._order if aid != d["id"]]
        others.insert(index, d["id"])
        for slot, aid in enumerate(others):
            if aid != d["id"]:
                self._slide(aid, QPoint(slots[slot], d["y"]))

    def _drop(self) -> None:
        d, self._drag = self._drag, None
        others = [aid for aid in self._order if aid != d["id"]]
        others.insert(d["index"], d["id"])
        self._commit(others)
        card = self._cards.get(d["id"])
        if card is not None:
            self._on_drop(card)

    # Motion hooks: the classic shelf has none; the toon shelf lifts the card
    # out of its pressed look and pops it where it lands.
    def _on_lift(self, card) -> None:
        pass

    def _on_drop(self, card) -> None:
        pass

    def _cancel_drag(self) -> None:
        """A rebuild or a theme change mid-drag: forget it, nothing moves."""
        self._press = None
        self._stop_edge_scroll()
        if self._drag is not None:
            self._drag = None
            self._stop_slides()
            self._row.invalidate()

    def _slide(self, account_id: str, target: QPoint, start: QPoint | None = None) -> None:
        card = self._cards.get(account_id)
        if card is None:
            return
        old = self._slides.pop(account_id, None)
        if old is not None:
            old.stop()
        if motion.is_reduced():
            card.move(target)
            return
        anim = QPropertyAnimation(card, b"pos", self)
        anim.setDuration(SLIDE_MS)
        anim.setEasingCurve(ease_out())        # the handoff's out easing
        anim.setStartValue(start if start is not None else card.pos())
        anim.setEndValue(target)
        anim.finished.connect(lambda a=account_id, x=anim: self._slide_done(a, x))
        self._slides[account_id] = anim
        anim.start()

    def _slide_done(self, account_id: str, anim) -> None:
        if self._slides.get(account_id) is anim:
            del self._slides[account_id]

    def _stop_slides(self) -> None:
        for anim in list(self._slides.values()):
            anim.stop()
        self._slides.clear()

    def _commit(self, new_order: list) -> None:
        """Put the cards in `new_order` and say so. Each card that changes
        place slides from where it is drawn now to its new slot."""
        before = {aid: self._cards[aid].pos() for aid in self._order}
        self._stop_slides()
        changed = new_order != self._order
        self._put_in_order(new_order)
        for aid in new_order:
            card = self._cards[aid]
            if card.pos() != before[aid]:
                self._slide(aid, card.pos(), start=before[aid])
        if changed:
            self.order_changed.emit(list(new_order))

    def _put_in_order(self, new_order: list) -> None:
        for aid in new_order:
            self._row.removeWidget(self._cards[aid])
        for index, aid in enumerate(new_order):
            self._row.insertWidget(index, self._cards[aid], 0, Qt.AlignTop)
        self._order = list(new_order)
        self._row.activate()

    def _chrome_h(self) -> int:
        """Everything in the panel's height that is not a card."""
        m = self.PANEL_MARGINS
        return (m[1] + m[3] + self.HEAD_H + self.ROW_MARGINS[1]
                + self.ROW_MARGINS[3] + self.BAR_H)

    def card_size(self):
        """The size every card on the shelf has now."""
        return self._card_size

    def row_height_for(self, scroll_h: int) -> int:
        """The card height a scroll area `scroll_h` tall holds. Above the
        smallest card the bar's room is kept whether or not the bar shows;
        at the floor there is none to keep (the floor adds the bar when it
        shows), and card_size_for never goes below the smallest card."""
        return scroll_h - self.ROW_MARGINS[1] - self.ROW_MARGINS[3] - self.BAR_H

    def _size_cards(self) -> None:
        count = len(self._cards)
        row_w = self.scroll.width()
        limit = fit_limit(row_w, count)
        self.setMaximumHeight(self._chrome_h() + limit)
        size = shelf_card_size(self.row_height_for(self.scroll.height()),
                               row_w, count)
        if size == self._card_size and all(
                c.size() == size for c in self._cards.values()):
            return
        self._card_size = size
        for card in self._cards.values():
            card.set_card_size(size)
        self.add_tile.setFixedSize(self.ADD_W, size.height())

    def _fit_strip(self, *_) -> None:
        """The scroll area is never shorter than the smallest card's row. Its
        own minimum size hint is a few rows of nothing (its vertical bar is
        off), so a short window would squeeze the viewport below the cards
        and cut their bottoms; with this floor the launch tab's outer scroll
        area scrolls instead. The horizontal bar, when it shows, sits inside
        the area's height, so it counts. The floor is the SMALLEST card's,
        not the current one's: the cards grow with the panel, and a floor
        that grew with them would stop the window from getting shorter."""
        bar = self.scroll.horizontalScrollBar()
        bar_h = bar.sizeHint().height() if bar.maximum() > bar.minimum() else 0
        self.scroll.setMinimumHeight(
            CARD_H + self.ROW_MARGINS[1] + self.ROW_MARGINS[3] + bar_h)

    # ── edge fades ─────────────────────────────────────────────────────────

    def fade_sides(self) -> tuple:
        """Which 36px masks are showing (handoff §4.1c: 'when content is
        off-screen either side'). Empty when everything already fits."""
        bar = self.scroll.horizontalScrollBar()
        sides = []
        if bar.value() > bar.minimum():
            sides.append("left")
        if bar.value() < bar.maximum():
            sides.append("right")
        return tuple(sides)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fades.setGeometry(self.scroll.geometry())
        self._fades.raise_()
        self._size_cards()

    # ── theme ──────────────────────────────────────────────────────────────

    def apply_theme(self, is_dark: bool) -> None:
        self._is_dark = is_dark
        p = gp.panel(is_dark)
        self.setStyleSheet(
            f"QWidget#gs_shelf {{ background: {p['bg'].name()};"
            f" border: 1px solid {p['border'].name()}; border-radius: 9px; }}")
        head = gp.shelf_head_ink(is_dark)
        self.title.setStyleSheet(
            f"color: {head['title'].name()}; font-size: 10px; font-weight: 800;"
            " letter-spacing: 0.8px; background: transparent;")
        # Handoff §4.1c: 6px thumb in --border-light, no arrows, no trough.
        scroll = gp.shelf_scroll(is_dark)
        self.scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
            " QScrollArea > QWidget#qt_scrollarea_viewport {"
            " background: transparent; }"
            " QScrollBar:horizontal { height: 6px; background: transparent;"
            " margin: 0; }"
            " QScrollBar::handle:horizontal { border-radius: 3px;"
            f" background: {scroll['thumb'].name()}; }}"
            " QScrollBar::add-line:horizontal,"
            " QScrollBar::sub-line:horizontal { width: 0; }"
            " QScrollBar::add-page:horizontal,"
            " QScrollBar::sub-page:horizontal { background: transparent; }")
        tile = gp.add_tile(is_dark)
        self.add_tile.setStyleSheet(
            "QToolButton { background: transparent;"
            f" color: {tile['ink'].name()};"
            f" border: 1px dashed {tile['border'].name()};"
            " border-radius: 14px; font-size: 20px; font-weight: 300; }")
        self._restyle_links()
        for card in self._cards.values():
            card.apply_theme(is_dark)

    def _restyle_links(self) -> None:
        for btn, gold in ((self.clear_selection_link, False),
                          (self.clear_main_link, True),
                          (self.manage_link, False)):
            colour = gp.head_link(btn.isEnabled(), gold, self._is_dark)
            btn.setStyleSheet(
                "QPushButton { background: transparent; border: none;"
                " padding: 0; min-height: 0;"
                f" color: {colour.name()}; font-size: 11px; font-weight: 500; }}")
