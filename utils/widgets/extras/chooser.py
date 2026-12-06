"""The "Pick your extras" screen (README sections 2-7): the host column on
the stage with its speech bubble, the chooser column (title, body, tiles),
and the footer with Continue.

It only shows and collects: utils/extras/flow.py decides when it shows and
writes the settings on Continue.
"""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QImage, QPainter, QPainterPath
from PySide6.QtWidgets import QAbstractScrollArea, QFrame, QScrollArea, QWidget

from utils.extras import catalogue as C
from utils.extras import plan as P
from utils.extras.plan import Plan
from utils.rollcall.paint import TextBlock, box_shadow
from utils.widgets.extras import paint as X
from utils.widgets.extras.parts import (
    FOOTER_H, FooterBar, GoldButton, stage_pixmap, toon_with_shadow,
)
from utils.widgets.extras.pictures import BubblePicture
from utils.widgets.extras.tiles import MARGIN, TileGrid, path_runs

HOST_W = 300
TOON_BOX = 340
TOON_SINK = 34          # the toon's box ends 34 px below the column
BUBBLE_INSET = 14
BUBBLE_PAD = (10.0, 10.0, 12.0)     # top / sides / bottom
BUBBLE_RADIUS = 16.0
TAIL = 18.0
COL_PAD_TOP, COL_PAD_X, COL_PAD_BOTTOM = 18, 14, 14
BLOCK_GAP = 12


class HostColumn(QWidget):
    """300 wide: the stage, the waving toon, and the speech bubble showing
    the extra the player is pointing at."""

    def __init__(self, plan: Plan, values: dict, parent: QWidget | None = None):
        super().__init__(parent)
        self.setFixedWidth(HOST_W)
        self._plan = plan
        self._values = dict(values)
        self._key = plan.focus or ""
        self._toon = QImage()
        self.picture = BubblePicture(self)
        self._bubble_rect = QRectF()
        self._show_key(self._key)

    # -- state ---------------------------------------------------------------

    def key(self) -> str:
        return self._key

    def set_toon(self, image: QImage | None) -> None:
        self._toon = image if image is not None else QImage()
        self.update()

    def toon_image(self) -> QImage:
        if not self._toon.isNull():
            return self._toon
        return X.asset_image(X.extras_asset("default-toon-waving.png"))

    def point_at(self, key: str) -> None:
        if key != self._key:
            self._show_key(key)

    def set_value(self, key: str, on: bool) -> None:
        self._values[key] = bool(on)
        self._show_key(key)

    def _show_key(self, key: str) -> None:
        self._key = key
        tile = self._plan.tile(key)
        if tile is not None:
            self.picture.set(tile.extra.picture, self._values.get(key, tile.start))
        self._layout_bubble()
        self.update()

    # -- layout --------------------------------------------------------------

    def _texts(self, width: float):
        tile = self._plan.tile(self._key)
        if tile is None:
            return None
        on = self._values.get(self._key, tile.start)
        name = TextBlock(tile.extra.name, X.display(18), X.rgba(26, 26, 26, 1), width - 4, 18 * 1.2)
        line = TextBlock(tile.extra.line, X.ui(12.5), X.rgba(51, 51, 51, 1), width - 4, 12.5 * 1.4)
        text, kind = P.note_for(self._plan, tile, on)
        note = None
        if text:
            kept = kind == P.NOTE_KEPT
            colour = X.rgba(102, 102, 102, 1) if kept else X.rgba(138, 90, 0, 1)
            note = TextBlock(text, X.ui(11, 500 if kept else 600), colour,
                             width - 4 - (0 if kept else 12), 11 * 1.3)
        return name, line, note, kind

    def _layout_bubble(self) -> None:
        width = self.width() - 2 * BUBBLE_INSET
        top, side, bottom = BUBBLE_PAD
        inner = width - 2 * side
        texts = self._texts(inner)
        height = top + self.picture.height()
        if texts is not None:
            name, line, note, _kind = texts
            height += 9 + name.height + 3 + line.height
            if note is not None:
                height += 5 + note.height
        height += bottom
        self._bubble_rect = QRectF(BUBBLE_INSET, BUBBLE_INSET, width, height)
        self.picture.setGeometry(int(BUBBLE_INSET + side), int(BUBBLE_INSET + top),
                                 int(inner), self.picture.height())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._layout_bubble()

    # -- painting ------------------------------------------------------------

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        dpr = self.devicePixelRatioF()
        w, h = self.width(), self.height()
        p.drawPixmap(0, 0, stage_pixmap(w, h, dpr, ("v", 0.5, 0.2)))

        image = self.toon_image()
        if not image.isNull():
            toon, pad = toon_with_shadow(image, TOON_BOX, dpr)
            x = (w - TOON_BOX) / 2
            y = h + TOON_SINK - TOON_BOX
            p.drawImage(QRectF(x - pad, y - pad, TOON_BOX + 2 * pad, TOON_BOX + 2 * pad), toon)

        b = self._bubble_rect
        if b.isEmpty():
            p.end()
            return
        # Shadow 0 10px 24px black 35 %, then the bubble and its tail: an
        # 18 px square turned 45 degrees, radius 3, 8 px below the bottom.
        shadow, margin = box_shadow(int(b.width()), int(b.height()), BUBBLE_RADIUS, 24,
                                    0.35, dpr)
        p.drawPixmap(int(b.x() - margin), int(b.y() - margin + 10), shadow)
        bubble = QPainterPath()
        bubble.addRoundedRect(b, BUBBLE_RADIUS, BUBBLE_RADIUS)
        tail = QPainterPath()
        tail.addRoundedRect(QRectF(-TAIL / 2, -TAIL / 2, TAIL, TAIL), 3, 3)
        from PySide6.QtGui import QTransform
        turn = QTransform()
        turn.translate(b.center().x(), b.bottom() + 8 - TAIL / 2)
        turn.rotate(45)
        bubble = bubble.united(turn.map(tail))
        p.fillPath(bubble, X.rgba(255, 255, 255, 1))

        texts = self._texts(b.width() - 2 * BUBBLE_PAD[1])
        if texts is not None:
            name, line, note, kind = texts
            x = b.x() + BUBBLE_PAD[1] + 2
            y = b.y() + BUBBLE_PAD[0] + self.picture.height() + 9
            name.draw(p, x, y)
            y += name.height + 3
            line.draw(p, x, y)
            y += line.height
            if note is not None:
                y += 5
                if kind == P.NOTE_KEPT:
                    note.draw(p, x, y)
                else:
                    X.paint_note_dot(p, x, y + note.line_height / 2, X.rgba(138, 90, 0, 1))
                    note.draw(p, x + 12, y)
        p.end()


class ChooserColumn(QWidget):
    """Title, body and the tile grid (scrolling past eight tiles or in a
    window too short for its rows)."""

    def __init__(self, plan: Plan, values: dict, is_dark: bool,
                 parent: QWidget | None = None):
        super().__init__(parent)
        self._plan = plan
        self._dark = bool(is_dark)
        self.grid = TileGrid(plan, values, is_dark)
        self.scroll = QScrollArea(self)
        self.scroll.setObjectName("extras_scroll")
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setSizeAdjustPolicy(QAbstractScrollArea.AdjustIgnored)
        self.scroll.setWidgetResizable(False)
        self.scroll.setWidget(self.grid)
        self.scroll.setStyleSheet("QScrollArea#extras_scroll { background: transparent; }")
        self.scroll.viewport().setAutoFillBackground(False)
        self.grid.setAutoFillBackground(False)
        self._grid_top = 0.0
        self.scrolls = False

    def set_dark(self, is_dark: bool) -> None:
        self._dark = bool(is_dark)
        self.grid.set_dark(is_dark)
        self.update()

    def _title(self, width: float):
        th = X.theme(self._dark)
        title = TextBlock(self._plan.title, X.display(28), th["text"], width - 8, 28 * 1.1)
        body = TextBlock(self._plan.body, X.ui(13), th["text2"], width - 8, 13 * 1.5)
        return title, body

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place()

    def _place(self) -> None:
        width = self.width() - 2 * COL_PAD_X
        title, body = self._title(width)
        top = COL_PAD_TOP + title.height + (BLOCK_GAP - 6) + body.height + BLOCK_GAP
        self._grid_top = top
        room = self.height() - COL_PAD_BOTTOM - top
        row, content, scrolls = self.grid.height_for(room, width)
        self.scrolls = scrolls
        # The scroll area reaches MARGIN past the cards (the rings) and
        # TileGrid.TOP above them (the New tags).
        sx = COL_PAD_X - MARGIN
        sy = int(top - TileGrid.TOP)
        sw = width + 2 * MARGIN
        sh = int(self.height() - sy - COL_PAD_BOTTOM + MARGIN)
        self.scroll.setGeometry(int(sx), sy, int(sw), sh)
        self.scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarAsNeeded if scrolls else Qt.ScrollBarAlwaysOff)
        bar = self.scroll.verticalScrollBar().sizeHint().width() if scrolls else 0
        offset = 0.0 if scrolls else max(0.0, (room - content) / 2)
        self.grid.place(width - bar, row, offset)
        grid_h = TileGrid.TOP + offset + content + MARGIN
        self.grid.resize(int(sw - bar), int(max(grid_h, sh if not scrolls else grid_h)))

    def paintEvent(self, _event) -> None:
        th = X.theme(self._dark)
        p = QPainter(self)
        p.fillRect(self.rect(), th["bg"])
        width = self.width() - 2 * COL_PAD_X
        title, body = self._title(width)
        x = COL_PAD_X + 4
        title.draw(p, x, COL_PAD_TOP)
        body.draw(p, x, COL_PAD_TOP + title.height + (BLOCK_GAP - 6))
        p.end()


class ExtrasChooser(QWidget):
    """The whole screen. continued(values) when Continue is pressed (or
    Enter); the flow writes the settings."""

    continued = Signal(dict)
    values_changed = Signal(dict)

    def __init__(self, plan: Plan, is_dark: bool = True, values: dict | None = None,
                 parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("extras_chooser")
        self.plan = plan
        self._dark = bool(is_dark)
        start = plan.starting_values()
        if values:
            start.update({k: bool(v) for k, v in values.items() if k in start})
        self.host = HostColumn(plan, start, self)
        self.column = ChooserColumn(plan, start, is_dark, self)
        self.footer = FooterBar(is_dark, self)
        self.continue_button = GoldButton("Continue")
        self.continue_button.setObjectName("extras_continue")
        self.footer.add_button(self.continue_button)
        self.continue_button.clicked.connect(self._continue)
        grid = self.column.grid
        grid.pointed.connect(self.host.point_at)
        grid.flipped.connect(self._flipped)
        self._refresh_footer()
        self.setFocusPolicy(Qt.StrongFocus)
        self.setTabOrder(grid.tiles[0] if grid.tiles else self.continue_button,
                         self.continue_button)
        for a, b in zip(grid.tiles, grid.tiles[1:]):
            self.setTabOrder(a, b)
        if grid.tiles:
            self.setTabOrder(grid.tiles[-1], self.continue_button)

    # -- reading -------------------------------------------------------------

    def values(self) -> dict[str, bool]:
        return self.column.grid.values()

    def tile(self, key: str):
        return self.column.grid.tile(key)

    def bubble_key(self) -> str:
        return self.host.key()

    def footer_text(self) -> str:
        return self.footer.text()

    # -- theme, toon -----------------------------------------------------------

    def set_dark(self, is_dark: bool) -> None:
        self._dark = bool(is_dark)
        self.column.set_dark(is_dark)
        self.footer.set_dark(is_dark)

    def set_toon(self, image: QImage | None) -> None:
        self.host.set_toon(image)

    # -- events --------------------------------------------------------------

    def _flipped(self, key: str, on: bool) -> None:
        self.host.set_value(key, on)
        self._refresh_footer()
        self.values_changed.emit(self.values())

    def _refresh_footer(self) -> None:
        values = self.values()
        sites = [C.SITE_NAMES[k] for k in P.sites_on(self.plan, values)]
        lead = f"Next you’ll sign in to {' and '.join(sites)}. " if sites else ""
        self.footer.set_runs(path_runs(self.plan, lead + "Change these any time in ", "."))

    def _continue(self) -> None:
        self.continued.emit(self.values())

    def press_continue(self) -> None:
        self._continue()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self._continue()
            return
        super().keyPressEvent(event)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        # Enter continues at once; Tab reaches the tiles.
        self.continue_button.setFocus(Qt.OtherFocusReason)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        w, h = self.width(), self.height()
        main_h = max(0, h - FOOTER_H)
        self.host.setGeometry(0, 0, HOST_W, main_h)
        self.column.setGeometry(HOST_W, 0, max(0, w - HOST_W), main_h)
        self.footer.setGeometry(0, main_h, w, FOOTER_H)
