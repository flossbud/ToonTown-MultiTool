"""DropKey: a soft key that shows the picked item and opens a menu of them.

It answers to the QComboBox calls the Settings rows make (clear, addItem,
findData, setCurrentIndex, currentData, currentIndexChanged), so a builder
written for a combo box can fill it.

    key = DropKey(width=200)
    key.addItem("(none)", None)
    key.addItem("Flossbud (TTR)", "acct-1")
    key.currentIndexChanged.connect(...)
"""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRectF, QSize, Qt, Signal
from PySide6.QtWidgets import QMenu

from utils.toonkit import fonts, icons, paint
from utils.toonkit import tokens as T
from utils.toonkit.soft_key import SoftKey

CHEVRON = 12
PAD_LEFT = 13
PAD_RIGHT = 11


def menu_qss(t: T.Tokens) -> str:
    """The toon look for a QMenu: a paper card with a 2 px edge."""
    face = t.kbg if t.is_dark else t.paper
    return (
        f"QMenu {{ background: {T.css(face)}; border: 2px solid {T.css(t.kbd)};"
        " border-radius: 12px; padding: 5px; }"
        f"QMenu::item {{ color: {T.css(t.tx)}; padding: 6px 14px 6px 12px;"
        " border-radius: 8px; margin: 1px 0; }"
        f"QMenu::item:selected {{ background: {T.css(t.sel)}; color: {T.css(t.sel_ink)}; }}"
        f"QMenu::item:checked {{ font-weight: 700; }}"
        f"QMenu::item:disabled {{ color: {T.css(t.tx2)}; }}")


class DropKey(SoftKey):
    currentIndexChanged = Signal(int)                  # noqa: N815 (QComboBox's name)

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
        self.currentIndexChanged.emit(index)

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

    def menu(self) -> QMenu:
        """The menu of items, the picked one checked."""
        menu = QMenu(self)
        menu.setWindowFlag(Qt.FramelessWindowHint, True)
        menu.setWindowFlag(Qt.NoDropShadowWindowHint, True)
        menu.setAttribute(Qt.WA_TranslucentBackground, True)
        menu.setStyleSheet(menu_qss(self.t))
        menu.setFont(fonts.ui(12.5, 600))
        menu.setMinimumWidth(self.width())
        for i, (text, _data) in enumerate(self._items):
            action = menu.addAction(text)
            action.setCheckable(True)
            action.setChecked(i == self._index)
            action.triggered.connect(lambda _=False, i=i: self.setCurrentIndex(i))
        return menu

    def open_menu(self) -> None:
        if not self._items:
            return
        menu = self.menu()
        menu.exec(self.mapToGlobal(QPoint(0, self.height() + 2)))
        menu.deleteLater()

    def keyPressEvent(self, e) -> None:
        if e.key() in (Qt.Key_Down, Qt.Key_Up) and self._items:
            step = 1 if e.key() == Qt.Key_Down else -1
            self.setCurrentIndex(min(len(self._items) - 1, max(0, self._index + step)))
            e.accept()
            return
        super().keyPressEvent(e)
