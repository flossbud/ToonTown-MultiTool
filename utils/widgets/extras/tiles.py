"""The chooser's tiles: one switch per extra, the dashed reminder tile, and
the grid that lays them out (README section 4).

Each tile is a checkable button (the whole tile is the click target; Space
toggles it, Tab moves between them). It paints its card inside a MARGIN on
every side so the gold New ring and the focus ring can sit outside the card;
the grid positions tiles so the cards, not the widgets, are 8 px apart.
"""
from __future__ import annotations

import math

from PySide6.QtCore import (
    Property, QEasingCurve, QPropertyAnimation, QRectF, QSize, Qt, Signal,
)
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QAbstractButton, QSizePolicy, QWidget

from utils import motion
from utils.extras import plan as P
from utils.extras.plan import Plan, Tile
from utils.rollcall.paint import TextBlock
from utils.widgets.extras import paint as X

MARGIN = 4            # the focus ring: 2 px wide, 2 px out
GAP = 8               # between cards
NEW_TAG_RISE = 8      # the New tag sits on the card's top edge, 8 px above it
RADIUS = 14.0
PAD_L, PAD_R, INNER_GAP = 11.0, 12.0, 11.0
BADGE = 44
SWITCH_MS = 160
MIN_ROW = 58          # below this the grid scrolls (a short window)
# Question 9: cap the rows at about 120 px and centre the grid. Off (None):
# at 880 x 860 the cap leaves a wide empty band above and below the grid,
# which reads emptier than the design's full-height tiles do.
TILE_MAX_H: int | None = None
MAX_ROWS_SHOWN = 4    # past eight tiles the grid scrolls (section 10)

NAME_PX, NOTE_PX = 14.0, 11.0


class ExtraTile(QAbstractButton):
    """One extra: badge, name (and its Rewritten only tag), note, switch."""

    pointed = Signal(str)        # under the pointer, or keyboard focus
    flipped = Signal(str, bool)  # the player toggled it

    def __init__(self, plan: Plan, tile: Tile, on: bool, is_dark: bool,
                 parent: QWidget | None = None):
        super().__init__(parent)
        self._plan = plan
        self._tile = tile
        self._dark = bool(is_dark)
        self._th = X.theme(self._dark)
        self._hover = False
        self._focus_ring = False
        self._t = 1.0 if on else 0.0
        self.setCheckable(True)
        self.setChecked(bool(on))
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.setObjectName(f"extra_tile_{tile.key}")
        self.setAccessibleName(tile.extra.name)
        self.setAccessibleDescription(tile.extra.line)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._anim = QPropertyAnimation(self, b"onness", self)
        self._anim.setDuration(SWITCH_MS)
        # cubic-bezier(.22, 1, .36, 1): a quick start that settles softly.
        self._anim.setEasingCurve(QEasingCurve.OutQuint)
        self.toggled.connect(self._on_toggled)
        self.clicked.connect(lambda: self.flipped.emit(self.key, self.isChecked()))
        self._layout_cache: tuple | None = None

    # -- state ---------------------------------------------------------------

    @property
    def key(self) -> str:
        return self._tile.key

    @property
    def tile(self) -> Tile:
        return self._tile

    def _get_onness(self) -> float:
        return self._t

    def _set_onness(self, value: float) -> None:
        self._t = float(value)
        self.update()

    onness = Property(float, _get_onness, _set_onness)

    def _on_toggled(self, on: bool) -> None:
        self._layout_cache = None
        self._anim.stop()
        target = 1.0 if on else 0.0
        if motion.is_reduced() or not self.isVisible():
            self._set_onness(target)
            return
        self._anim.setStartValue(self._t)
        self._anim.setEndValue(target)
        self._anim.start()

    def set_dark(self, is_dark: bool) -> None:
        self._dark = bool(is_dark)
        self._th = X.theme(self._dark)
        self._layout_cache = None
        self.update()

    def note(self) -> tuple[str, str]:
        return P.note_for(self._plan, self._tile, self.isChecked())

    # -- events --------------------------------------------------------------

    def enterEvent(self, event) -> None:
        self._hover = True
        self.update()
        self.pointed.emit(self.key)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def focusInEvent(self, event) -> None:
        # Visible focus for the keyboard only (focus-visible): a click
        # focuses the tile too, without a ring.
        self._focus_ring = event.reason() in (
            Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason,
            Qt.OtherFocusReason)
        self.pointed.emit(self.key)
        self.update()
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:
        self._focus_ring = False
        self.update()
        super().focusOutEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            event.ignore()               # the chooser's Continue
            return
        if event.key() == Qt.Key_Space and not event.isAutoRepeat():
            self._focus_ring = True
        super().keyPressEvent(event)

    def hitButton(self, pos) -> bool:
        return self.card_rect().contains(pos)

    def sizeHint(self) -> QSize:
        return QSize(300, 120)

    def minimumSizeHint(self) -> QSize:
        return QSize(200, MIN_ROW + 2 * MARGIN)

    # -- geometry ------------------------------------------------------------

    def card_rect(self) -> QRectF:
        return QRectF(self.rect()).adjusted(MARGIN, MARGIN, -MARGIN, -MARGIN)

    def _text_layout(self, width: float):
        """(name block, tag rect relative to the text column or None,
        note block or None, note kind, total height)."""
        key = (round(width, 1), self.isChecked(), self._dark)
        if self._layout_cache and self._layout_cache[0] == key:
            return self._layout_cache[1]
        th = self._th
        name_font = X.ui(NAME_PX, 700)
        name = TextBlock(self._tile.extra.name, name_font, th["text"], width, NAME_PX * 1.22)
        tag = None
        if self._tile.extra.ttr_only:
            tw, tag_h = X.tag_size("Rewritten only")
            last_w = name._layout.lineAt(name.lines - 1).naturalTextWidth() if name.lines else 0
            if last_w + 6 + tw <= width:
                tag = QRectF(last_w + 6, (name.lines - 1) * name.line_height
                             + (name.line_height - tag_h) / 2, tw, tag_h)
                height = name.height
            else:
                tag = QRectF(0, name.height + 3, tw, tag_h)
                height = name.height + 3 + tag_h
        else:
            height = name.height
        text, kind = self.note()
        note = None
        if text:
            weight = 500 if kind == P.NOTE_KEPT else 600
            color = th["muted"] if kind == P.NOTE_KEPT else th["note"]
            note = TextBlock(text, X.ui(NOTE_PX, weight), color, max(10.0, width - 12.0),
                             NOTE_PX * 1.3)
            height += 2 + note.height
        out = (name, tag, note, kind, height)
        self._layout_cache = (key, out)
        return out

    def content_height(self, width: float) -> float:
        text_w = width - PAD_L - PAD_R - BADGE - X.SWITCH_W - 2 * INNER_GAP
        return max(BADGE, self._text_layout(max(40.0, text_w))[4])

    # -- painting ------------------------------------------------------------

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        th = self._th
        card = self.card_rect()
        t = self._t
        colour = QColor(self._tile.extra.colour)
        path = QPainterPath()
        path.addRoundedRect(card.adjusted(0.5, 0.5, -0.5, -0.5), RADIUS, RADIUS)

        # Fill: the card, and over it the on gradient (100deg: left to right,
        # slightly downward) fading in with the switch.
        p.fillPath(path, th["card"])
        if t > 0.0:
            a = math.radians(100 - 90)
            cx, cy = card.center().x(), card.center().y()
            half = (abs(card.width() * math.cos(a)) + abs(card.height() * math.sin(a))) / 2
            grad = QLinearGradient(cx - math.cos(a) * half, cy - math.sin(a) * half,
                                   cx + math.cos(a) * half, cy + math.sin(a) * half)
            grad.setColorAt(0.0, X.with_alpha(colour, th["on_amount"]))
            grad.setColorAt(1.0, th["on_end"])
            p.save()
            p.setOpacity(t)
            p.fillPath(path, QBrush(grad))
            p.restore()

        # Border: the theme's, lighter under the pointer, the extra's colour
        # (mixed 70 % with white) when on.
        base = th["border_hover"] if self._hover else th["border"]
        border = X.mix(X.mix(colour, "#ffffff", 0.70), base, t) if t > 0 else base
        p.setPen(QPen(border, 1.0))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)

        if self._tile.new:
            p.setPen(QPen(X.GOLD_LIGHT, 2.0))
            p.drawRoundedRect(card.adjusted(-1, -1, 1, 1), RADIUS + 1, RADIUS + 1)
        if self._focus_ring and self.hasFocus():
            p.setPen(QPen(X.FOCUS, 2.0))
            p.drawRoundedRect(card.adjusted(-3, -3, 3, 3), RADIUS + 3, RADIUS + 3)

        # Badge, text, switch, centred on the card's height.
        mid = card.center().y()
        dpr = self.devicePixelRatioF()
        badge = X.badge_image(self._tile.extra.glyph, self._tile.extra.colour, BADGE, dpr,
                              self.isChecked())
        bx = card.x() + PAD_L
        p.drawImage(QRectF(bx, mid - BADGE / 2, BADGE, BADGE), badge)

        sw = QRectF(card.right() - PAD_R - X.SWITCH_W, mid - X.SWITCH_H / 2,
                    X.SWITCH_W, X.SWITCH_H)
        X.paint_switch(p, sw, t, colour, th)

        tx = bx + BADGE + INNER_GAP
        tw = max(40.0, sw.x() - INNER_GAP - tx)
        name, tag, note, kind, height = self._text_layout(tw)
        ty = mid - height / 2
        name.draw(p, tx, ty)
        if tag is not None:
            X.paint_tag(p, tx + tag.x(), ty + tag.y(), "Rewritten only",
                        th["ttr_fill"], th["ttr_text"])
            below = max(name.height, tag.bottom())
        else:
            below = name.height
        if note is not None:
            ny = ty + below + 2
            dot = th["muted"] if kind == P.NOTE_KEPT else th["note"]
            if kind != P.NOTE_KEPT:
                X.paint_note_dot(p, tx, ny + note.line_height / 2, dot)
                note.draw(p, tx + 12, ny)
            else:
                note.draw(p, tx, ny)
        p.end()


class NewTag(QWidget):
    """The New tag on a new tile's top edge. A sibling drawn over the tiles
    (a tile cannot paint above its own top); it takes no input."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        w, h = X.tag_size("New")
        self.setFixedSize(math.ceil(w) + 1, math.ceil(h) + 1)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        X.paint_tag(p, 0.5, 0.5, "New", X.GOLD, X.GOLD_INK)
        p.end()


class ReminderTile(QWidget):
    """The spare cell with an odd number of extras: dashed, a 26 px gear,
    'Change your mind later in Settings > ...'."""

    def __init__(self, html_runs: list, is_dark: bool, parent: QWidget | None = None):
        super().__init__(parent)
        self._runs = html_runs
        self._dark = bool(is_dark)
        self.setObjectName("extras_reminder_tile")

    def set_dark(self, is_dark: bool) -> None:
        self._dark = bool(is_dark)
        self.update()

    def paintEvent(self, _event) -> None:
        th = X.theme(self._dark)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        card = QRectF(self.rect()).adjusted(MARGIN + 0.5, MARGIN + 0.5,
                                            -MARGIN - 0.5, -MARGIN - 0.5)
        pen = QPen(th["border"], 1.0, Qt.CustomDashLine)
        pen.setDashPattern([4, 3])
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(card, RADIUS, RADIUS)
        gx = card.x() + PAD_L
        X.paint_glyph(p, "gear", QRectF(gx, card.center().y() - 13, 26, 26), X.GEAR_GREEN)
        tx = gx + 26 + INNER_GAP
        width = max(40.0, card.right() - PAD_R - tx)
        runs = [(text, X.ui(13, 600 if bold else 400),
                 th["text"] if bold else th["text2"]) for text, bold in self._runs]
        block = TextBlock(runs, X.ui(13), th["text2"], width, 13 * 1.45)
        block.draw(p, tx, card.center().y() - block.height / 2)
        p.end()


def path_runs(plan: Plan, lead: str, tail: str = "") -> list[tuple[str, bool]]:
    """'lead' then the Settings path(s) in bold: Settings > Features,
    Game windows and Integrations."""
    parts = P.sections(plan)
    runs = [(lead, False)]
    if not parts:
        return runs + [("Settings", True), (tail, False)]
    runs.append((f"Settings › {parts[0]}", True))
    for i, name in enumerate(parts[1:], start=1):
        runs.append((" and " if i == len(parts) - 1 else ", ", False))
        runs.append((name, True))
    if tail:
        runs.append((tail, False))
    return runs


class TileGrid(QWidget):
    """Two columns, cards 8 px apart, rows sharing the height (capped at
    TILE_MAX_H and centred, question 9). Its own top margin leaves room for
    the New tags that rise above the first row."""

    pointed = Signal(str)
    flipped = Signal(str, bool)

    TOP = NEW_TAG_RISE + 1     # above the first row of cards

    def __init__(self, plan: Plan, values: dict, is_dark: bool,
                 parent: QWidget | None = None):
        super().__init__(parent)
        self._plan = plan
        self._dark = bool(is_dark)
        self.tiles: list[ExtraTile] = []
        self._tags: dict[str, NewTag] = {}
        for tile in plan.tiles:
            w = ExtraTile(plan, tile, values.get(tile.key, tile.start), is_dark, self)
            w.pointed.connect(self.pointed)
            w.flipped.connect(self.flipped)
            w.toggled.connect(lambda _on: self.update_notes())
            self.tiles.append(w)
            if tile.new:
                self._tags[tile.key] = NewTag(self)
        self.reminder = None
        if len(plan.tiles) % 2:
            self.reminder = ReminderTile(path_runs(plan, "Change your mind later in "),
                                         is_dark, self)
        self.row_height = 0.0
        self.cap = TILE_MAX_H

    def rows(self) -> int:
        return math.ceil((len(self.tiles) + (1 if self.reminder else 0)) / 2) or 1

    def values(self) -> dict[str, bool]:
        return {w.key: w.isChecked() for w in self.tiles}

    def tile(self, key: str) -> ExtraTile | None:
        return next((w for w in self.tiles if w.key == key), None)

    def set_dark(self, is_dark: bool) -> None:
        self._dark = bool(is_dark)
        for w in self.tiles:
            w.set_dark(is_dark)
        if self.reminder is not None:
            self.reminder.set_dark(is_dark)

    def update_notes(self) -> None:
        for w in self.tiles:
            w._layout_cache = None
            w.update()

    def min_row(self, width: float) -> float:
        """The shortest row every tile's text still fits in, 6 px clear above
        and below, at a `width` wide grid."""
        col = (width - GAP) / 2.0
        tallest = max((t.content_height(col) for t in self.tiles), default=0.0)
        return max(float(MIN_ROW), tallest + 12.0)

    def height_for(self, rows_room: float, width: float | None = None
                   ) -> tuple[float, float, bool]:
        """(row height, content height, scrolls) for a viewport of height
        `rows_room` (cards only, excluding TOP and the bottom margin)."""
        rows = self.rows()
        shown = min(rows, MAX_ROWS_SHOWN)
        row = (rows_room - GAP * (shown - 1)) / shown
        floor = self.min_row(width) if width else float(MIN_ROW)
        scrolls = rows > MAX_ROWS_SHOWN or row < floor
        row = max(floor, row)
        if self.cap is not None and not scrolls:
            row = min(row, float(self.cap))
        content = rows * row + GAP * (rows - 1)
        return row, content, scrolls

    def place(self, width: float, row: float, top_offset: float = 0.0) -> None:
        """Lay out the cards in a `width` wide area, rows `row` tall, the
        first card row at TOP + top_offset."""
        self.row_height = row
        col = (width - GAP) / 2.0
        cells = list(self.tiles) + ([self.reminder] if self.reminder else [])
        for i, w in enumerate(cells):
            r, c = divmod(i, 2)
            x = MARGIN + c * (col + GAP)
            y = self.TOP + top_offset + r * (row + GAP)
            w.setGeometry(int(round(x - MARGIN)), int(round(y - MARGIN)),
                          int(round(col + 2 * MARGIN)), int(round(row + 2 * MARGIN)))
            tag = self._tags.get(getattr(w, "key", ""))
            if tag is not None:
                tag.move(int(round(x + col - 10 - tag.width())), int(round(y - NEW_TAG_RISE)))
                tag.raise_()
