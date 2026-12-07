"""The title band's update chip, in the toon look. It sits where the
session status sits and replaces it while it has something to say: an update
is ready, it is downloading, a restart will finish it, a manual check is
running or just answered, or What's new can be reopened.

A paper piece on the blue sheet, like the nav keys beside it: the launcher
key's size (30 high, radius 11, Inter 12 / 700) with the sheet's 3 px lip.
Its tone is in its lead mark and ink: yellow (an update: a pulsing dot),
green (ready to restart, up to date: a check), red (paused, the check
failed). A check in progress is quiet: the sheet's flat chip with a spinner,
not clickable, no lip.
"""
from __future__ import annotations

import time

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QWidget

from utils import toonkit as tk
from utils import update_flow
from utils.toonkit import tokens as T
from utils.toonkit.base import app_is_dark

HEIGHT = T.H_LKEY
RADIUS = T.R_LKEY
LIP = T.LIP_KEY
PAD_X = 12
GAP = 6
FOCUS_PAD = 4                 # room around the piece for the focus ring
ENTER_MS = 260
RISE_PX = 7

_YELLOW, _GREEN, _RED, _QUIET = "yellow", "green", "red", "quiet"

_TONE_OF = {
    update_flow.CHIP_UPDATE: _YELLOW,
    update_flow.CHIP_DOWNLOADING: _YELLOW,
    update_flow.CHIP_WHATS_NEW: _YELLOW,
    update_flow.CHIP_RESTART: _GREEN,
    update_flow.CHIP_UP_TO_DATE: _GREEN,
    update_flow.CHIP_PAUSED: _RED,
    update_flow.CHIP_CHECK_FAILED: _RED,
    update_flow.CHIP_CHECKING: _QUIET,
}


def _font():
    return tk.fonts.ui(12, 700)


def _mono():
    return tk.fonts.mono(12, 700)


class UpdateChip(QAbstractButton):
    """Shows one ``update_flow.Chip``; hidden when given None."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._chip: update_flow.Chip | None = None
        self._dark = app_is_dark()
        self.t = T.tokens(self._dark)
        self._enter = 1.0
        self._t0 = time.monotonic()
        self._keyboard_focus = False
        self.setFocusPolicy(Qt.TabFocus)
        self.setAttribute(Qt.WA_Hover, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self._ticker = QTimer(self)
        self._ticker.setInterval(33)
        self._ticker.timeout.connect(self.update)
        self.hide()

    def chip(self) -> update_flow.Chip | None:
        return self._chip

    def tone(self) -> str:
        return _TONE_OF.get(self._chip.kind, _YELLOW) if self._chip else ""

    def set_dark(self, is_dark: bool) -> None:
        if bool(is_dark) != self._dark:
            self._dark = bool(is_dark)
            self.t = T.tokens(self._dark)
            self.update()

    def set_chip(self, chip: update_flow.Chip | None) -> None:
        previous = self._chip
        self._chip = chip
        if chip is None:
            self._ticker.stop()
            tk.motion.stop(self, "enter")
            self.hide()
            return
        if previous is None or previous.kind != chip.kind:
            # A new thing to say enters: fades in and rises 7 px.
            self._t0 = time.monotonic()
            tk.motion.out(self, "enter", ENTER_MS, self._set_enter, start=0.0, end=1.0)
        self.setCursor(Qt.PointingHandCursor if chip.clickable else Qt.ArrowCursor)
        self.setAccessibleName(self._text())
        self.setFixedSize(self.sizeHint())
        if chip.kind in (update_flow.CHIP_UPDATE, update_flow.CHIP_CHECKING) \
                and not tk.motion.reduced():
            self._ticker.start()
        else:
            self._ticker.stop()
        self.show()
        self.update()

    def _set_enter(self, value: float) -> None:
        self._enter = value
        self.update()

    def _text(self) -> str:
        chip = self._chip
        if chip is None:
            return ""
        if chip.kind == update_flow.CHIP_DOWNLOADING and chip.percent >= 0:
            return f"{chip.label} {chip.percent}%"
        return chip.label

    def _lead_width(self) -> float:
        kind = self._chip.kind if self._chip else ""
        if kind == update_flow.CHIP_UPDATE:
            return 8 + GAP
        if kind in (update_flow.CHIP_CHECKING, update_flow.CHIP_UP_TO_DATE,
                    update_flow.CHIP_RESTART):
            return 12 + GAP
        return 0.0

    def _content_width(self) -> float:
        chip = self._chip
        if chip is None:
            return 0.0
        width = self._lead_width() + tk.paint.text_width(chip.label, _font())
        if chip.kind == update_flow.CHIP_DOWNLOADING and chip.percent >= 0:
            # Room for three digits so the chip does not twitch as it counts.
            width += GAP + tk.paint.text_width("100%", _mono())
        return width

    def sizeHint(self) -> QSize:
        return QSize(int(self._content_width() + 2 * PAD_X + 0.999) + 2 * FOCUS_PAD,
                     HEIGHT + LIP + 2 * FOCUS_PAD)

    def visual_width(self) -> int:
        return self.width() - 2 * FOCUS_PAD

    @staticmethod
    def face_height() -> int:
        return HEIGHT

    def mousePressEvent(self, event) -> None:
        if self._chip is not None and not self._chip.clickable:
            event.ignore()
            return
        super().mousePressEvent(event)

    def focusInEvent(self, event) -> None:
        self._keyboard_focus = event.reason() in (
            Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason)
        super().focusInEvent(event)

    def _colours(self, tone: str) -> dict:
        """face, ink, mark (the lead dot or icon), lip (None: flat)."""
        t = self.t
        hover = self._chip is not None and self._chip.clickable and self.underMouse()
        if tone == _QUIET:
            return dict(face=t.chip, ink=QColor("#ffffff"), mark=QColor("#ffffff"), lip=None)
        face = (t.key_hover if hover else t.kbg) if self._dark else \
            (t.kbg if hover else t.paper)
        if tone == _GREEN:
            return dict(face=face, ink=t.ok_text, mark=t.ok_text, lip=t.lip)
        if tone == _RED:
            return dict(face=face, ink=t.danger_text, mark=t.danger_text, lip=t.lip)
        mark = t.play if self._dark else t.play_edge
        return dict(face=face, ink=t.tx, mark=mark, lip=t.lip)

    def paintEvent(self, _event) -> None:
        chip = self._chip
        if chip is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        p.setPen(Qt.NoPen)
        enter = max(0.0, min(1.0, self._enter))
        p.setOpacity(enter)
        p.translate(0, (1.0 - enter) * RISE_PX)
        tone = _TONE_OF.get(chip.kind, _YELLOW)
        c = self._colours(tone)
        rect = QRectF(FOCUS_PAD, FOCUS_PAD, self.width() - 2 * FOCUS_PAD, HEIGHT)
        pressed = self.isDown() and chip.clickable
        face = tk.paint.slab(p, rect, RADIUS, c["face"],
                             lip=(T.LIP_PRESSED if pressed else LIP) if c["lip"] else 0,
                             lip_color=c["lip"], drop=T.PRESS_DROP if pressed else 0)

        x = face.x() + PAD_X
        cy = face.center().y()
        elapsed = (time.monotonic() - self._t0) * 1000.0
        if chip.kind == update_flow.CHIP_UPDATE:
            # An 8 px dot pulsing down to 30 % and back, every 1.9 s.
            phase = (elapsed % 1900.0) / 1900.0
            pulse = 1.0 if tk.motion.reduced() else \
                1.0 - 0.7 * (1.0 - abs(2.0 * phase - 1.0))
            dot = QColor(c["mark"])
            dot.setAlphaF(max(0.0, min(1.0, pulse)))
            p.setBrush(dot)
            p.drawEllipse(QPointF(x + 4, cy), 4, 4)
            p.setBrush(Qt.NoBrush)
            x += 8 + GAP
        elif chip.kind == update_flow.CHIP_CHECKING:
            ring = QRectF(x + 1.5, cy - 4.5, 9, 9)
            track = QColor(c["mark"])
            track.setAlphaF(0.3)
            p.setPen(QPen(track, 2.0))
            p.drawEllipse(ring)
            pen = QPen(c["mark"], 2.0)
            pen.setCapStyle(Qt.FlatCap)
            p.setPen(pen)
            angle = 0.0 if tk.motion.reduced() else (elapsed % 800.0) / 800.0 * 360.0
            p.drawArc(ring, int((90 - angle) * 16), int(-90 * 16))
            p.setPen(Qt.NoPen)
            x += 12 + GAP
        elif chip.kind in (update_flow.CHIP_UP_TO_DATE, update_flow.CHIP_RESTART):
            tk.icons.paint(p, "check", QRectF(x, cy - 6, 12, 12), c["mark"])
            x += 12 + GAP
        font = _font()
        label_w = tk.paint.text_width(chip.label, font)
        tk.paint.text_line(p, QRectF(x, face.y(), label_w + 2, face.height()),
                           chip.label, font, c["ink"], elide=False)
        if chip.kind == update_flow.CHIP_DOWNLOADING and chip.percent >= 0:
            mono = _mono()
            tk.paint.text_line(p, QRectF(x + label_w + GAP, face.y(),
                                         tk.paint.text_width("100%", mono) + 2, face.height()),
                               f"{chip.percent}%", mono, c["ink"], elide=False)
        if self.hasFocus() and self._keyboard_focus:
            tk.paint.focus_ring(p, rect, RADIUS, self.t.focus)
        p.end()
