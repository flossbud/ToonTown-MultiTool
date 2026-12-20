"""Field: a one-line text input in the toon look.

A QLineEdit, so typing, selection, the clipboard and input methods are
Qt's; only its box is the kit's: a 2 px edge that turns blue with the
keyboard focus and red when the value is refused.

    field = Field("Filter…", mono=True)             34 px, 12 px corners (the Logs filter)
    field = Field("Username", size="editor")        38 px, 11 px corners, Inter 13 / 600
    field.set_bad(True)                              the red edge
    eye = field.set_trailing("eye", "Show password") an icon key inside, on the right
    eye.clicked.connect(...); eye.set_icon("eye_off")
"""
from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QLineEdit, QSizePolicy

from utils.widget_text import qt_text
from utils.theme_manager import is_dark_palette
from utils.toonkit import a11y, fonts, icons, paint
from utils.toonkit import tokens as T
from utils.toonkit.base import FocusRing, ToonWidget, _nearest_toon

SIZES = {
    "sheet": dict(h=T.H_KEY, radius=T.R_KEY, pad=11, font=("ui", 12.5, 500)),
    "editor": dict(h=T.H_EDIT_FIELD, radius=T.R_EDIT_FIELD, pad=10, font=("ui", 13, 600)),
}
TRAIL = 28                          # the icon key inside a field
TRAIL_INSET = 5
TRAIL_ICON = 16


class FieldKey(ToonWidget):
    """The 28 px icon key inside a field (show / hide a password): no face
    until the pointer is on it."""

    clicked = Signal()
    a11y_role = a11y.Role.Button

    def __init__(self, icon: str, tooltip: str = "", parent=None, is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._icon = icon
        self._hover = False
        self._pressed = False
        self.setFixedSize(TRAIL, TRAIL)
        self.setCursor(Qt.ArrowCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.set_tooltip(tooltip)

    def icon(self) -> str:
        return self._icon

    def set_icon(self, icon: str) -> None:
        self._icon = icon
        self.update()

    def set_tooltip(self, text: str) -> None:
        self.setToolTip(qt_text(text))
        self.setAccessibleName(text)

    def click(self) -> None:
        """Press it from code, as SoftKey.click() does."""
        if self.isEnabled():
            self.clicked.emit()

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(TRAIL, TRAIL)

    def focus_shape(self):
        return QRectF(0, 0, self.width(), self.height()), T.R_FIELD_KEY

    def paintEvent(self, _e) -> None:
        t = self.t
        p = self.painter()
        if self._hover or self._pressed:
            paint.fill(p, QRectF(0, 0, self.width(), self.height()), T.R_FIELD_KEY, t.kbg)
        side = TRAIL_ICON
        icons.paint(p, self._icon, QRectF((self.width() - side) / 2.0,
                                          (self.height() - side) / 2.0, side, side), t.ktx)
        p.end()

    def enterEvent(self, e) -> None:
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def mousePressEvent(self, e) -> None:
        FocusRing.pointer_used()
        if e.button() == Qt.LeftButton:
            self._pressed = True
            self.update()
            e.accept()

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.LeftButton and self._pressed:
            self._pressed = False
            self.update()
            if self.rect().contains(e.position().toPoint()):
                self.clicked.emit()
            e.accept()

    def keyPressEvent(self, e) -> None:
        FocusRing.keyboard_used()
        if e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.clicked.emit()
            e.accept()
            return
        e.ignore()


class Field(QLineEdit):
    lip = 0

    def __init__(self, placeholder: str = "", mono: bool = False, size: str = "sheet",
                 parent=None, is_dark: bool | None = None):
        super().__init__(parent)
        if size not in SIZES:
            raise ValueError(f"unknown field size {size!r}")
        if is_dark is None:
            inherited = _nearest_toon(parent)
            is_dark = inherited.is_dark if inherited is not None else is_dark_palette()
        self._dark = bool(is_dark)
        self.t = T.tokens(self._dark)
        self._m = SIZES[size]
        self._bad = False
        self._trailing: FieldKey | None = None
        self.setPlaceholderText(placeholder)
        family, px, weight = self._m["font"]
        self._face = fonts.mono(12, 400) if mono else getattr(fonts, family)(px, weight)
        self.setFont(self._face)
        self.setFixedHeight(self._m["h"])
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFrame(False)
        self.setClearButtonEnabled(False)
        if placeholder:
            self.setAccessibleName(placeholder.rstrip("…. "))
        self._restyle()

    @property
    def is_dark(self) -> bool:
        return self._dark

    def apply_theme(self, is_dark: bool) -> None:
        self._dark = bool(is_dark)
        self.t = T.tokens(self._dark)
        if self._trailing is not None:
            self._trailing.apply_theme(self._dark)
        self._restyle()

    # ── state ───────────────────────────────────────────────────────────
    def is_bad(self) -> bool:
        return self._bad

    def set_bad(self, bad: bool) -> None:
        """The red edge of a value that is refused; it stays red with the
        focus, until set_bad(False)."""
        if bool(bad) != self._bad:
            self._bad = bool(bad)
            self._restyle()

    def trailing(self) -> FieldKey | None:
        return self._trailing

    def set_trailing(self, icon: str | None, tooltip: str = "") -> FieldKey | None:
        """An icon key inside the field, on the right; the text keeps clear
        of it. None takes it away. Returns the key: connect its `clicked`."""
        if icon is None:
            if self._trailing is not None:
                self._trailing.deleteLater()
                self._trailing = None
                self._restyle()
            return None
        if self._trailing is None:
            self._trailing = FieldKey(icon, tooltip, parent=self, is_dark=self._dark)
            self._trailing.show()
            self._place_trailing()
            self._restyle()
        else:
            self._trailing.set_icon(icon)
            self._trailing.set_tooltip(tooltip)
        return self._trailing

    # ── internals ───────────────────────────────────────────────────────
    def _place_trailing(self) -> None:
        if self._trailing is not None:
            self._trailing.move(self.width() - TRAIL_INSET - TRAIL, (self.height() - TRAIL) // 2)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._place_trailing()

    def _restyle(self) -> None:
        t, m = self.t, self._m
        left = m["pad"] - T.BORDER
        right = (TRAIL_INSET + TRAIL + 7 - T.BORDER) if self._trailing is not None else left
        edge = t.field_bad if self._bad else t.field_edge
        focus = t.field_bad if self._bad else t.field_focus
        self.setStyleSheet(
            "QLineEdit {"
            f" background: {T.css(t.field)}; border: {T.BORDER}px solid {T.css(edge)};"
            f" border-radius: {m['radius']}px; color: {T.css(t.tx)};"
            f" padding: 0 {right}px 0 {left}px;"
            # A widget with a stylesheet takes its font from the cascade, so
            # the app's "QWidget { font-family; font-size }" would win over
            # setFont(): the face is said here, where this rule wins.
            f" font-family: \"{self._face.family()}\";"
            f" font-size: {self._face.pixelSize()}px;"
            f" font-weight: {int(self._face.weight())};"
            f" selection-background-color: {T.css(t.sel)};"
            f" selection-color: {T.css(t.sel_ink)}; }}"
            f"QLineEdit:focus {{ border-color: {T.css(focus)}; }}")
        pal = self.palette()
        pal.setColor(QPalette.PlaceholderText, t.tx2)
        self.setPalette(pal)
