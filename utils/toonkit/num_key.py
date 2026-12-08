"""NumKey: the numbered badge at the head of a list row (an account's launch
place, a keyset's number). Not a button: it says which, in the row's accent.
"""
from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QSizePolicy

from utils.toonkit import a11y, fonts, motion, paint
from utils.toonkit import tokens as T
from utils.toonkit.base import ToonWidget

POP_BLEED = 8                       # room the pop's turn and overshoot take


class NumKey(ToonWidget):
    """A 34 x 34 badge with a 3 px lip. `hidden` is the faint look of a row
    that is switched off. Not a control: read as text (its row's name
    says the number too)."""

    lip = T.LIP_KEY
    a11y_role = a11y.Role.StaticText

    def __init__(self, number: int | str = "", accent=T.NUM_ACCENT, parent=None,
                 is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._text = str(number)
        self._accent = QColor(accent)
        self._hidden = False
        self._state = dict(scale=1.0, tilt=0.0)
        self._font = fonts.display(18, 700)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAccessibleName(self._text)

    # ── state ───────────────────────────────────────────────────────────
    def number(self) -> str:
        return self._text

    def set_number(self, number: int | str) -> None:
        self._text = str(number)
        self.setAccessibleName(self._text)
        self.update()

    def accent(self) -> QColor:
        return QColor(self._accent)

    def set_accent(self, color) -> None:
        self._accent = QColor(color)
        self.update()

    def is_hidden_look(self) -> bool:
        return self._hidden

    def set_hidden(self, hidden: bool) -> None:
        """The faint look, for a row that is off. (The widget stays shown.)"""
        self._hidden = bool(hidden)
        self.update()

    def colors(self) -> dict:
        """face, edge (also the lip) and ink, for the state it is in."""
        k = self._accent
        if not self._hidden:
            edge = T.mix(k, "#000000", 0.24)
            return dict(face=QColor(k), edge=edge, ink=QColor("#ffffff"))
        if self._dark:
            paper = self.t.paper
            return dict(face=T.mix(k, paper, 0.78), edge=T.mix(k, paper, 0.55),
                        ink=T.mix(k, "#ffffff", 0.45))
        return dict(face=T.mix(k, "#ffffff", 0.84), edge=T.mix(k, "#ffffff", 0.55),
                    ink=T.mix(k, "#000000", 0.45))

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(T.H_KEY, T.H_KEY + self.lip)

    minimumSizeHint = sizeHint                         # noqa: N815

    # ── motion ──────────────────────────────────────────────────────────
    def pop(self, delay: int = 0) -> None:
        """Pop in from 60 % and -14 degrees, past the mark, to rest: the
        number changed (a drop renumbered the list)."""
        if motion.reduced():
            return
        self.bleed(POP_BLEED)

        def frame(v: float) -> None:
            self._state = dict(scale=T.NUM_POP_SCALE + (1.0 - T.NUM_POP_SCALE) * v,
                               tilt=T.NUM_POP_TILT * (1.0 - v))
            self.update()

        def done() -> None:
            self._state = dict(scale=1.0, tilt=0.0)
            self.end_bleed()
            self.update()

        motion.pop(self, "pop", T.MS_NUMBER, frame, delay=delay, on_done=done)

    # ── paint ───────────────────────────────────────────────────────────
    def paintEvent(self, _e) -> None:
        c = self.colors()
        p = self.painter()
        box = self.box()
        piece = QRectF(box.x(), box.y(), box.width(), box.height() - self.lip)
        s = self._state
        if s["scale"] != 1.0 or s["tilt"] != 0.0:
            centre = QRectF(box).center()
            p.translate(centre)
            p.rotate(s["tilt"])
            p.scale(s["scale"], s["scale"])
            p.translate(-centre)
        paint.slab(p, piece, T.R_NUM, c["face"], edge=c["edge"], border=T.BORDER,
                   lip=self.lip, lip_color=c["edge"])
        paint.text_line(p, piece, self._text, self._font, c["ink"], Qt.AlignCenter, elide=False)
        p.end()
