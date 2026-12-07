"""Field: a one-line text input in the toon look (the Logs filter).

A QLineEdit, so typing, selection, the clipboard and input methods are
Qt's; only its box is the kit's: 34 px, a 2 px edge, 12 px corners, the
edge turning blue with the keyboard focus.

    field = Field("Filter…", mono=True)
    field.textChanged.connect(...)
"""
from __future__ import annotations

from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QLineEdit, QSizePolicy

from utils.theme_manager import is_dark_palette
from utils.toonkit import fonts
from utils.toonkit import tokens as T
from utils.toonkit.base import _nearest_toon

PAD_X = 11


class Field(QLineEdit):
    lip = 0

    def __init__(self, placeholder: str = "", mono: bool = False, parent=None,
                 is_dark: bool | None = None):
        super().__init__(parent)
        if is_dark is None:
            inherited = _nearest_toon(parent)
            is_dark = inherited.is_dark if inherited is not None else is_dark_palette()
        self._dark = bool(is_dark)
        self.t = T.tokens(self._dark)
        self.setPlaceholderText(placeholder)
        self.setFont(fonts.mono(12, 400) if mono else fonts.ui(12.5, 500))
        self.setFixedHeight(T.H_KEY)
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
        self._restyle()

    def _restyle(self) -> None:
        t = self.t
        self.setStyleSheet(
            "QLineEdit {"
            f" background: {T.css(t.field)}; border: {T.BORDER}px solid {T.css(t.field_edge)};"
            f" border-radius: {T.R_KEY}px; color: {T.css(t.tx)};"
            f" padding: 0 {PAD_X - T.BORDER}px;"
            f" selection-background-color: {T.css(t.sel)};"
            f" selection-color: {T.css(t.sel_ink)}; }}"
            f"QLineEdit:focus {{ border-color: {T.css(t.field_focus)}; }}")
        pal = self.palette()
        pal.setColor(QPalette.PlaceholderText, t.tx2)
        self.setPalette(pal)
