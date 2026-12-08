"""Segmented and OptionPicker: pick one of a few.

Segmented is a wrap of soft keys 6 px apart, one of them pressed in. Picking
another squashes the new key in while the old one springs back.

OptionPicker is a two-column grid of tall keys, each a title over a one-line
description (Chat handling).

Both keep the method names of the controls they replace on the Settings rows
(setCurrentIndex / currentIndex / index_changed, set_value / value /
value_changed), and both set silently: only a pick by the player emits.
"""
from __future__ import annotations

from PySide6.QtCore import QRect, QRectF, QSize, Qt, Signal
from PySide6.QtWidgets import QSizePolicy

from utils.toonkit import a11y, fonts, paint
from utils.toonkit import tokens as T
from utils.toonkit.base import ToonWidget
from utils.toonkit.soft_key import SoftKey

GAP = 6                              # between keys, both ways (face to face)
FULL_ROW_CHARS = 34                  # longer than this in all: its own line


class Segmented(ToonWidget):
    index_changed = Signal(int)
    # A group of radio buttons: the row it sits on names it.
    a11y_role = a11y.Role.Grouping

    def __init__(self, options: list[str], current: int = 0, size: str = "sheet",
                 parent=None, is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._size = size
        self._keys: list[SoftKey] = []
        self._index = -1
        policy = QSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.set_options(options, current)

    # ── options ─────────────────────────────────────────────────────────
    def options(self) -> list[str]:
        return [k.text() for k in self._keys]

    def keys(self) -> list[SoftKey]:
        return list(self._keys)

    def set_options(self, options: list[str], current: int = 0) -> None:
        for key in self._keys:
            key.setParent(None)
            key.deleteLater()
        self._keys = []
        for i, label in enumerate(options):
            key = SoftKey(label, size=self._size, parent=self, is_dark=self._dark)
            key.a11y_role = a11y.Role.RadioButton
            key.clicked.connect(lambda i=i: self._pick(i))
            key.show()
            self._keys.append(key)
        self._index = -1
        self.setCurrentIndex(current)
        self.updateGeometry()
        self._place(self.width())

    def currentIndex(self) -> int:                     # noqa: N802 (Qt naming)
        return self._index

    def setCurrentIndex(self, index: int, animate: bool = False) -> None:   # noqa: N802
        """Select silently."""
        if not self._keys:
            self._index = -1
            return
        index = max(0, min(len(self._keys) - 1, int(index)))
        old, self._index = self._index, index
        for i, key in enumerate(self._keys):
            key.set_on(i == index, animate=animate and i in (old, index))

    def set_guard(self, guard) -> None:
        """Ask before the player's pick takes: guard(index) -> bool, False
        leaves the selection where it is. setCurrentIndex() is not asked."""
        self._guard = guard

    def _pick(self, index: int) -> None:
        if index == self._index:
            return
        guard = getattr(self, "_guard", None)
        if guard is not None and (not guard(index) or index == self._index):
            return
        self.setCurrentIndex(index, animate=True)
        self.index_changed.emit(index)

    def prefers_full_row(self) -> bool:
        """True when the keys belong on a line of their own under the row's
        text (the design's rule: more than 34 characters of labels)."""
        return sum(len(k.text()) for k in self._keys) > FULL_ROW_CHARS

    # ── layout ──────────────────────────────────────────────────────────
    def natural_width(self) -> int:
        """Every key on one line."""
        if not self._keys:
            return 0
        return sum(k.sizeHint().width() for k in self._keys) + GAP * (len(self._keys) - 1)

    def _lines(self, width: int) -> list[list[SoftKey]]:
        lines: list[list[SoftKey]] = [[]]
        used = 0
        for key in self._keys:
            w = key.sizeHint().width()
            if lines[-1] and used + GAP + w > width:
                lines.append([])
                used = 0
            used += (GAP if lines[-1] else 0) + w
            lines[-1].append(key)
        return lines

    def _line_height(self) -> int:
        return self._keys[0].sizeHint().height() if self._keys else 0

    def hasHeightForWidth(self) -> bool:               # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:       # noqa: N802
        if not self._keys:
            return 0
        n = len(self._lines(width))
        lip = self._keys[0].lip
        return n * self._line_height() + (n - 1) * (GAP - lip)

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(self.natural_width(), self._line_height())

    def minimumSizeHint(self) -> QSize:                # noqa: N802
        widest = max((k.sizeHint().width() for k in self._keys), default=0)
        return QSize(widest, self._line_height())

    def _place(self, width: int) -> None:
        if not self._keys:
            return
        lip = self._keys[0].lip
        y = 0
        for line in self._lines(width):
            x = 0
            for key in line:
                hint = key.sizeHint()
                key.setGeometry(QRect(x, y, hint.width(), hint.height()))
                x += hint.width() + GAP
            y += self._line_height() + GAP - lip

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._place(self.width())


class _OptionKey(SoftKey):
    """A tall key: a 13 px title over a wrapped 11.5 px description."""

    a11y_role = a11y.Role.RadioButton

    PAD_X, PAD_Y = 14, 11            # the 2 px edge included
    double_clicked = Signal()

    def __init__(self, title: str, description: str, parent=None, is_dark=None):
        super().__init__(title, parent=parent, is_dark=is_dark)
        self._m["radius"] = T.R_OPT
        self._title_font = fonts.ui(13, 700)
        self._desc = paint.Wrapped(description, fonts.ui(11.5, 500), 1.35)
        self.setAccessibleDescription(description)
        self._title_h = 16
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def title(self) -> str:
        return self.text()

    def description(self) -> str:
        return self._desc.text

    def height_for(self, width: int) -> int:
        inner = max(1, width - 2 * self.PAD_X)
        return 2 * self.PAD_Y + self._title_h + 1 + self._desc.layout(inner) + self.lip

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(200, self.height_for(200))

    minimumSizeHint = sizeHint                         # noqa: N815

    def mouseDoubleClickEvent(self, e) -> None:        # noqa: N802
        if e.button() == Qt.LeftButton and self.isEnabled():
            self.double_clicked.emit()
            e.accept()
            return
        super().mouseDoubleClickEvent(e)

    def _paint_content(self, p, inner: QRectF, c: dict) -> None:
        x = inner.x() + self.PAD_X - T.BORDER
        w = inner.width() - 2 * (self.PAD_X - T.BORDER)
        height = self._title_h + 1 + self._desc.layout(w)
        y = inner.center().y() - height / 2.0
        paint.text_line(p, QRectF(x, y, w, self._title_h), self._text, self._title_font,
                        c["ink"])
        sub = T.mix(self.t.tx2, self.t.sel_sub, self._mix)
        self._desc.draw(p, x, y + self._title_h + 1, sub)


class OptionPicker(ToonWidget):
    """Tall keys, one of them on: a title over a line of description each.
    Two columns on a settings row; one column for a list of choices in a
    popup (columns=1)."""

    value_changed = Signal(str)
    activated = Signal(str)          # an option was double-clicked: take it and go
    a11y_role = a11y.Role.Grouping

    COLUMNS = 2
    GAP_X, GAP_Y = 8, 9

    def __init__(self, items: list[tuple[str, str, str]], value: str | None = None,
                 parent=None, is_dark: bool | None = None, columns: int | None = None):
        """`items`: (value, title, description) per option. `value` "" (with
        no option of that value) starts with nothing picked."""
        super().__init__(parent, is_dark)
        if columns is not None:
            self.COLUMNS = max(1, int(columns))
        self._values = [v for v, _t, _d in items]
        self._keys = [_OptionKey(title, desc, parent=self, is_dark=self._dark)
                      for _v, title, desc in items]
        for i, key in enumerate(self._keys):
            key.clicked.connect(lambda i=i: self._pick(i))
            key.double_clicked.connect(lambda i=i: self._activate(i))
        self._index = -1
        policy = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.set_value(value if value is not None else (self._values[0] if items else ""))

    def keys(self) -> list[SoftKey]:
        return list(self._keys)

    def value(self) -> str:
        return self._values[self._index] if 0 <= self._index < len(self._values) else ""

    def set_value(self, value: str, animate: bool = False) -> None:
        """Select silently. An unknown value selects nothing new."""
        if value not in self._values:
            return
        old, self._index = self._index, self._values.index(value)
        for i, key in enumerate(self._keys):
            key.set_on(i == self._index, animate=animate and i in (old, self._index))

    def set_option_enabled(self, value: str, enabled: bool) -> None:
        """An option that cannot be picked: greyed, skipped by Tab."""
        if value in self._values:
            self._keys[self._values.index(value)].setEnabled(bool(enabled))

    def _pick(self, index: int) -> None:
        if index == self._index or not self._keys[index].isEnabled():
            return
        self.set_value(self._values[index], animate=True)
        self.value_changed.emit(self._values[index])

    def _activate(self, index: int) -> None:
        if self._keys[index].isEnabled():
            self._pick(index)
            self.activated.emit(self._values[index])

    def _column_width(self, width: int) -> int:
        return max(1, (width - self.GAP_X * (self.COLUMNS - 1)) // self.COLUMNS)

    def _row_heights(self, width: int) -> list[int]:
        col = self._column_width(width)
        rows = []
        for i in range(0, len(self._keys), self.COLUMNS):
            rows.append(max(k.height_for(col) for k in self._keys[i:i + self.COLUMNS]))
        return rows

    def hasHeightForWidth(self) -> bool:               # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:       # noqa: N802
        rows = self._row_heights(width)
        return sum(rows) + (self.GAP_Y - T.LIP_KEY) * max(0, len(rows) - 1)

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(420, self.heightForWidth(420))

    def minimumSizeHint(self) -> QSize:                # noqa: N802
        return QSize(240, self.heightForWidth(240))

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        col = self._column_width(self.width())
        y = 0
        for r, h in enumerate(self._row_heights(self.width())):
            for c, key in enumerate(self._keys[r * self.COLUMNS:(r + 1) * self.COLUMNS]):
                key.setGeometry(QRect(c * (col + self.GAP_X), y, col, h))
            y += h + self.GAP_Y - T.LIP_KEY
