"""DropKey: a soft key that shows the picked item and opens a list of them
(KeyMenu, a small paper card under the key).

It answers to the QComboBox calls the Settings rows make (clear, addItem,
findData, setCurrentIndex, currentData, currentIndexChanged), so a builder
written for a combo box can fill it.

    key = DropKey(width=200)
    key.addItem("(none)", None)
    key.addItem("Flossbud (TTR)", "acct-1")
    key.currentIndexChanged.connect(...)
"""
from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtWidgets import QWidget

from utils.toonkit import a11y, fonts, icons, paint
from utils.toonkit import tokens as T
from utils.toonkit.base import ToonWidget
from utils.toonkit.soft_key import SoftKey

CHEVRON = 12
PAD_LEFT = 13
PAD_RIGHT = 11


class KeyMenu(ToonWidget):
    """The list a DropKey opens: a paper card with a hard lip, one line per
    item, the picked one ticked. A popup window: a click outside or Esc
    closes it; Up / Down / Home / End move, Enter or Space picks.

        menu = KeyMenu(["(none)", "Flossbud (TTR)"], current=1, parent=key)
        menu.picked.connect(...)
        menu.popup_under(key)
    """

    picked = Signal(int)
    closed = Signal()
    # A list whose value is the line the keys are on ("Flossbud (TTR), 2 of 3").
    a11y_role = a11y.Role.List

    ITEM_H = 30
    PAD = 5
    ITEM_PAD_X = 10
    TICK = 13
    LIP = 4
    MAX_ITEMS = 10                       # taller lists scroll with the wheel and the keys

    def __init__(self, items: list[str], current: int = -1, min_width: int = 0,
                 parent: QWidget | None = None, is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self.setWindowFlags(Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self._items = list(items)
        self._current = current
        self._hot = current if 0 <= current < len(items) else (0 if items else -1)
        self._first = 0
        self._font = fonts.ui(12.5, 600)
        self._font_on = fonts.ui(12.5, 700)
        widest = max((paint.text_width(text, self._font_on) for text in self._items),
                     default=0.0)
        width = max(int(min_width), round(widest) + 2 * (self.PAD + self.ITEM_PAD_X)
                    + self.TICK + 10 + 2 * T.BORDER)
        self._size = QSize(width,
                           self._shown() * self.ITEM_H + 2 * (self.PAD + T.BORDER) + self.LIP)
        self.resize(self._size)
        self._scroll_to_hot()
        self.setAccessibleName("Choices")

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(self._size)

    # ── state ───────────────────────────────────────────────────────────
    def items(self) -> list[str]:
        return list(self._items)

    def current(self) -> int:
        return self._current

    def highlighted(self) -> int:
        return self._hot

    def _shown(self) -> int:
        return max(1, min(len(self._items), self.MAX_ITEMS))

    def _scroll_to_hot(self) -> None:
        if self._hot < self._first:
            self._first = max(0, self._hot)
        elif self._hot >= self._first + self._shown():
            self._first = self._hot - self._shown() + 1
        self._first = max(0, min(self._first, len(self._items) - self._shown()))

    def item_rect(self, index: int) -> QRectF:
        inset = self.PAD + T.BORDER
        return QRectF(inset, inset + (index - self._first) * self.ITEM_H,
                      self.width() - 2 * inset, self.ITEM_H)

    def _index_at(self, pos) -> int:
        inset = self.PAD + T.BORDER
        row = int((pos.y() - inset) // self.ITEM_H)
        if not (inset <= pos.x() <= self.width() - inset) or not 0 <= row < self._shown():
            return -1
        index = self._first + row
        return index if index < len(self._items) else -1

    def pick(self, index: int) -> None:
        if 0 <= index < len(self._items):
            self.picked.emit(index)
        self.close()

    # ── showing ─────────────────────────────────────────────────────────
    def popup_under(self, anchor: QWidget, gap: int = 2) -> None:
        """Open under `anchor`, or above it when the screen has no room."""
        below = anchor.mapToGlobal(QPoint(0, anchor.height() + gap))
        pos = QPoint(below)
        screen = anchor.screen()
        if screen is not None:
            area = screen.availableGeometry()
            if pos.y() + self.height() > area.bottom():
                pos.setY(anchor.mapToGlobal(QPoint(0, 0)).y() - gap - self.height())
            pos.setX(max(area.left(), min(pos.x(), area.right() - self.width())))
        self.move(pos)
        self.show()
        self.setFocus(Qt.PopupFocusReason)

    def closeEvent(self, e) -> None:
        super().closeEvent(e)
        self.closed.emit()

    # ── paint ───────────────────────────────────────────────────────────
    def paintEvent(self, _e) -> None:
        t = self.t
        p = self.painter()
        card = QRectF(0, 0, self.width(), self.height() - self.LIP)
        paint.slab(p, card, T.R_MENU, t.kbg if t.is_dark else t.paper, edge=t.kbd,
                   border=T.BORDER, lip=self.LIP, lip_color=t.menu_shadow)
        for index in range(self._first, min(len(self._items), self._first + self._shown())):
            rect = self.item_rect(index)
            hot = index == self._hot
            if hot:
                paint.fill(p, rect, T.R_PATH, t.sel)
            ink = t.sel_ink if hot else t.tx
            text = rect.adjusted(self.ITEM_PAD_X, 0, -(self.ITEM_PAD_X + self.TICK + 6), 0)
            paint.text_line(p, text, self._items[index],
                            self._font_on if index == self._current else self._font, ink)
            if index == self._current:
                icons.paint(p, "check", QRectF(rect.right() - self.ITEM_PAD_X - self.TICK,
                                               rect.center().y() - self.TICK / 2.0,
                                               self.TICK, self.TICK), ink)
        p.end()

    # ── events ──────────────────────────────────────────────────────────
    def a11y_value(self) -> str:
        if not 0 <= self._hot < len(self._items):
            return ""
        return f"{self._items[self._hot]}, {self._hot + 1} of {len(self._items)}"

    def mouseMoveEvent(self, e) -> None:
        index = self._index_at(QPointF(e.position()))
        if index >= 0 and index != self._hot:
            self._hot = index
            self.update()

    def mouseReleaseEvent(self, e) -> None:
        if not QRect(0, 0, self.width(), self.height()).contains(e.position().toPoint()):
            self.close()                              # let go outside the list
            return
        index = self._index_at(QPointF(e.position()))
        if index >= 0 and e.button() == Qt.LeftButton:
            self.pick(index)

    def wheelEvent(self, e) -> None:
        step = -1 if e.angleDelta().y() > 0 else 1
        self._first = max(0, min(self._first + step, len(self._items) - self._shown()))
        self.update()
        e.accept()

    def keyPressEvent(self, e) -> None:
        key, last = e.key(), len(self._items) - 1
        if key == Qt.Key_Escape:
            self.close()
        elif key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.pick(self._hot)
        elif key in (Qt.Key_Down, Qt.Key_Up, Qt.Key_Home, Qt.Key_End) and last >= 0:
            self._hot = {Qt.Key_Down: min(last, self._hot + 1), Qt.Key_Up: max(0, self._hot - 1),
                         Qt.Key_Home: 0, Qt.Key_End: last}[key]
            self._scroll_to_hot()
            a11y.value_changed(self, self.a11y_value())
            self.update()
        else:
            super().keyPressEvent(e)
            return
        e.accept()


class DropKey(SoftKey):
    """A key that opens a KeyMenu, with QComboBox's calls. A screen reader
    hears a combo box: its name is its label (the row it sits on, or one the
    owner sets), its value the item it shows."""

    currentIndexChanged = Signal(int)                  # noqa: N815 (QComboBox's name)
    a11y_role = a11y.Role.ComboBox

    def __init__(self, width: int = 200, parent=None, is_dark: bool | None = None):
        super().__init__("", "plain", "sheet", parent=parent, is_dark=is_dark)
        self._items: list[tuple[str, object]] = []
        self._index = -1
        self._width = int(width)
        self.clicked.connect(self.open_menu)

    # ── the combo box calls ─────────────────────────────────────────────
    def clear(self) -> None:
        self._items, self._index = [], -1
        self.setText("")

    def addItem(self, text: str, data=None) -> None:   # noqa: N802
        self._items.append((text, data))
        if self._index < 0:
            self.setCurrentIndex(0)

    def count(self) -> int:
        return len(self._items)

    def itemText(self, index: int) -> str:             # noqa: N802
        return self._items[index][0] if 0 <= index < len(self._items) else ""

    def itemData(self, index: int):                    # noqa: N802
        return self._items[index][1] if 0 <= index < len(self._items) else None

    def findData(self, data) -> int:                   # noqa: N802
        return next((i for i, (_t, d) in enumerate(self._items) if d == data), -1)

    def currentIndex(self) -> int:                     # noqa: N802
        return self._index

    def currentData(self):                             # noqa: N802
        return self.itemData(self._index)

    def currentText(self) -> str:                      # noqa: N802
        return self.itemText(self._index)

    def setCurrentIndex(self, index: int) -> None:     # noqa: N802
        if not 0 <= index < len(self._items) or index == self._index:
            return
        self._index = index
        self.setText(self._items[index][0])
        a11y.value_changed(self, self.currentText())
        self.currentIndexChanged.emit(index)

    def setText(self, text: str) -> None:              # noqa: N802
        """The item shown; the accessible name stays the key's label."""
        name = self.accessibleName()
        super().setText(text)
        self.setAccessibleName(name)

    def a11y_value(self) -> str:
        return self.currentText()

    def a11y_state(self, state) -> None:
        super().a11y_state(state)
        state.hasPopup = True

    def setFixedWidth(self, width: int) -> None:       # noqa: N802
        self._width = int(width)
        self.updateGeometry()

    # ── the key ─────────────────────────────────────────────────────────
    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(self._width, self._m["h"] + self._m["lip"])

    minimumSizeHint = sizeHint                         # noqa: N815

    def _paint_content(self, p, inner: QRectF, c: dict) -> None:
        chevron = QRectF(inner.right() - PAD_RIGHT - CHEVRON + 2,
                         inner.center().y() - CHEVRON / 2.0, CHEVRON, CHEVRON)
        icons.paint(p, "chevron_down", chevron, c["ink"])
        text = QRectF(inner.x() + PAD_LEFT - 2, inner.y(),
                      chevron.left() - 6 - inner.x() - PAD_LEFT + 2, inner.height())
        paint.text_line(p, text, self._text, self._font, c["ink"])

    def menu(self) -> KeyMenu:
        """A new list of the items, the picked one ticked; picking one sets
        it. Not shown yet: open_menu() shows it under the key."""
        menu = KeyMenu([text for text, _data in self._items], self._index,
                       min_width=self.width(), parent=self, is_dark=self.is_dark)
        menu.setAccessibleName(a11y.name_of(self) or "Choices")
        menu.picked.connect(self.setCurrentIndex)
        return menu

    def open_menu(self) -> KeyMenu | None:
        if not self._items:
            return None
        menu = self.menu()
        menu.closed.connect(self.setFocus)            # the keyboard is back on the key
        menu.popup_under(self)
        return menu

    def keyPressEvent(self, e) -> None:
        if e.key() in (Qt.Key_Down, Qt.Key_Up) and self._items:
            step = 1 if e.key() == Qt.Key_Down else -1
            self.setCurrentIndex(min(len(self._items) - 1, max(0, self._index + step)))
            e.accept()
            return
        super().keyPressEvent(e)
