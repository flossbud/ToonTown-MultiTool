"""Switch and Slider: the pill controls.

Switch: a 52 x 30 pill with a 2 px edge and a 2 px lip; off in the off
tokens, on in its accent with an edge of 78 % accent and 22 % black. The
22 px knob stretches as it slides.

Slider is not in the design; it is the switch's language at a slider's job:
the same pill track with its lip, filled in the accent up to the switch's
knob, the value after it.
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QSizePolicy

from utils.toonkit import fonts, motion, paint
from utils.toonkit import tokens as T
from utils.toonkit.base import FocusRing, ToonWidget

KNOB_INSET = 4                       # the 2 px edge plus the knob's 2 px
KNOB_TRAVEL = T.SWITCH_W - 2 * KNOB_INSET - T.SWITCH_KNOB       # 22
SW_ON = motion.Keyframes([(0.0, dict(x=0.0, sx=1.0)), (0.45, dict(x=13.0, sx=1.28)),
                          (1.0, dict(x=float(KNOB_TRAVEL), sx=1.0))])
SW_OFF = motion.Keyframes([(0.0, dict(x=float(KNOB_TRAVEL), sx=1.0)),
                           (0.45, dict(x=9.0, sx=1.28)), (1.0, dict(x=0.0, sx=1.0))])


class Switch(ToonWidget):
    toggled = Signal(bool)
    lip = T.LIP_SWITCH

    def __init__(self, checked: bool = False, accent=T.CATEGORY["about"], parent=None,
                 is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._on = bool(checked)
        self._accent = QColor(accent)
        self._track = 1.0 if self._on else 0.0       # 0 off colours .. 1 accent
        self._knob = dict(x=float(KNOB_TRAVEL) if self._on else 0.0, sx=1.0)
        self._pressed = False
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)

    # ── state ───────────────────────────────────────────────────────────
    def isChecked(self) -> bool:                       # noqa: N802 (Qt naming)
        return self._on

    def setChecked(self, on: bool, animate: bool | None = None) -> None:   # noqa: N802
        """Set the state; emits toggled when it changes (block signals for a
        silent set). Animated when the switch is on screen."""
        on = bool(on)
        if on == self._on:
            return
        self._on = on
        if animate is None:
            animate = self.isVisible()
        if animate:
            motion.track(self, "knob", T.MS_SWITCH_KNOB, SW_ON if on else SW_OFF,
                         T.ease_pop(), self._knob_to)
            motion.ease(self, "track", T.MS_SWITCH_TRACK, self._track_to,
                        start=self._track, end=1.0 if on else 0.0)
        else:
            motion.stop(self, "knob")
            motion.stop(self, "track")
            self._knob = dict(x=float(KNOB_TRAVEL) if on else 0.0, sx=1.0)
            self._track = 1.0 if on else 0.0
            self.update()
        self.toggled.emit(on)

    def set_guard(self, guard) -> None:
        """Ask before the player's click or key press changes the switch:
        guard(new_state) -> bool, False leaves it where it is. For a setting
        that needs a question answered first; setChecked() is not asked."""
        self._guard = guard

    def toggle(self) -> None:
        """Flip it, as a click does."""
        guard = getattr(self, "_guard", None)
        if guard is not None:
            wanted = not self._on
            if not guard(wanted) or self._on == wanted:
                return
        self.setChecked(not self._on, animate=True)

    def accent(self) -> QColor:
        return QColor(self._accent)

    def set_accent(self, accent, *_ignored) -> None:
        self._accent = QColor(accent)
        self.update()

    def _knob_to(self, values: dict) -> None:
        self._knob = values
        self.update()

    def _track_to(self, v: float) -> None:
        self._track = v
        self.update()

    # ── geometry ────────────────────────────────────────────────────────
    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(T.SWITCH_W, T.SWITCH_H + T.LIP_SWITCH)

    minimumSizeHint = sizeHint                         # noqa: N815

    def focus_shape(self):
        return self.box().adjusted(0, 0, 0, -self.lip), T.SWITCH_H / 2.0

    # ── paint ───────────────────────────────────────────────────────────
    def paintEvent(self, _e) -> None:
        t = self.t
        p = self.painter()
        if not self.isEnabled() and self._dim >= 1.0:
            p.setOpacity(p.opacity() * T.DISABLED)
        box = self.box()
        k = min(1.0, max(0.0, self._track))
        face = T.mix(t.off, self._accent, k)
        edge = T.mix(t.offd, T.switch_edge(self._accent), k)
        drop = 1.0 if self._pressed else 0.0
        pill = QRectF(box.x(), box.y(), T.SWITCH_W, T.SWITCH_H)
        inner = paint.slab(p, pill, T.SWITCH_H / 2.0, face, edge=edge, border=T.BORDER,
                           lip=T.LIP_SWITCH - drop, lip_color=edge, drop=drop)
        d = T.SWITCH_KNOB
        gap = (inner.height() - d) / 2.0
        cx = inner.x() + gap + d / 2.0 + self._knob["x"]
        cy = inner.y() + gap + d / 2.0
        rx = d / 2.0 * self._knob["sx"]
        p.setBrush(t.knob_lip)
        p.drawEllipse(QPointF(cx, cy + 2), rx, d / 2.0)
        p.setBrush(t.knob)
        p.drawEllipse(QPointF(cx, cy), rx, d / 2.0)
        p.end()

    # ── events ──────────────────────────────────────────────────────────
    def mousePressEvent(self, e) -> None:
        FocusRing.pointer_used()
        if e.button() == Qt.LeftButton and self.isEnabled():
            self._pressed = True
            self.update()
            e.accept()
            return
        e.ignore()

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.LeftButton and self._pressed:
            self._pressed = False
            self.update()
            if self.box().contains(QPointF(e.position())):
                self.toggle()
            e.accept()
            return
        e.ignore()

    def keyPressEvent(self, e) -> None:
        FocusRing.keyboard_used()
        if e.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter) and not e.isAutoRepeat():
            self.toggle()
            e.accept()
        else:
            e.ignore()


class Slider(ToonWidget):
    """A value from `minimum` to `maximum` in `step`s. Drag or click the
    track, or use the arrow, Page and Home / End keys.

    value_changed fires at every step while it moves (a live preview);
    value_committed fires once the value is let go (mouse release, each key
    press), for whatever is expensive to write."""

    value_changed = Signal(int)
    value_committed = Signal(int)

    TRACK_W = 150
    TRACK_H = 14
    LABEL_GAP = 10
    LABEL_W = 40
    H = T.SWITCH_H + T.LIP_SWITCH

    def __init__(self, value: int, minimum: int = 0, maximum: int = 100, step: int = 5,
                 accent=T.CATEGORY["strips"], suffix: str = " %", parent=None,
                 is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._min, self._max, self._step = int(minimum), int(maximum), max(1, int(step))
        self._value = self._clamp(value)
        self._accent = QColor(accent)
        self._suffix = suffix
        self._dragging = False
        self._font = fonts.ui(12, 700)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName("Slider")

    def _clamp(self, v) -> int:
        try:
            v = int(round(float(v)))
        except (TypeError, ValueError, OverflowError):
            v = self._min
        return max(self._min, min(self._max, v))

    def value(self) -> int:
        return self._value

    def setValue(self, value: int) -> None:            # noqa: N802
        """Set without emitting anything (a stored value read back)."""
        self._value = self._clamp(value)
        self.update()

    def set_accent(self, accent) -> None:
        self._accent = QColor(accent)
        self.update()

    def _move_to(self, value: int) -> bool:
        value = self._clamp(value)
        if value == self._value:
            return False
        self._value = value
        self.update()
        self.value_changed.emit(value)
        return True

    def sizeHint(self) -> QSize:                       # noqa: N802
        label = self.LABEL_GAP + self.LABEL_W if self._suffix is not None else 0
        return QSize(self.TRACK_W + label, self.H)

    minimumSizeHint = sizeHint                         # noqa: N815

    def _track_rect(self) -> QRectF:
        b = self.box()
        return QRectF(b.x(), b.y() + (T.SWITCH_H - self.TRACK_H) / 2.0, self.TRACK_W, self.TRACK_H)

    def _span(self) -> tuple[float, float]:
        """x of the knob's centre at the minimum and at the maximum."""
        tr = self._track_rect()
        r = T.SWITCH_KNOB / 2.0
        return tr.left() + r, tr.right() - r

    def _fraction(self) -> float:
        return (self._value - self._min) / float(max(1, self._max - self._min))

    def focus_shape(self):
        b = self.box()
        return QRectF(b.x(), b.y(), self.TRACK_W, T.SWITCH_H), T.SWITCH_H / 2.0

    def paintEvent(self, _e) -> None:
        t = self.t
        p = self.painter()
        if not self.isEnabled() and self._dim >= 1.0:
            p.setOpacity(p.opacity() * T.DISABLED)
        tr = self._track_rect()
        inner = paint.slab(p, tr, self.TRACK_H / 2.0, t.off, edge=t.offd, border=T.BORDER,
                           lip=T.LIP_SWITCH, lip_color=t.offd)
        x0, x1 = self._span()
        cx = x0 + (x1 - x0) * self._fraction()
        cy = tr.center().y()
        filled = QRectF(inner.left(), inner.top(), max(inner.height(), cx - inner.left()),
                        inner.height())
        paint.fill(p, filled, inner.height() / 2.0, self._accent)
        d = T.SWITCH_KNOB
        p.setBrush(t.knob_lip if not t.is_dark else T.rgba(0, 0, 0, 0.45))
        p.drawEllipse(QPointF(cx, cy + 2), d / 2.0, d / 2.0)
        p.setBrush(t.offd)
        p.drawEllipse(QPointF(cx, cy), d / 2.0, d / 2.0)
        p.setBrush(t.knob)
        p.drawEllipse(QPointF(cx, cy), d / 2.0 - 2, d / 2.0 - 2)
        if self._suffix is not None:
            label = QRectF(tr.right() + self.LABEL_GAP, self.box().y(), self.LABEL_W, T.SWITCH_H)
            paint.text_line(p, label, f"{self._value}{self._suffix}", self._font, t.tx,
                            Qt.AlignRight | Qt.AlignVCenter, elide=False)
        p.end()

    def _value_at(self, x: float) -> int:
        x0, x1 = self._span()
        f = min(1.0, max(0.0, (x - x0) / max(1.0, x1 - x0)))
        raw = self._min + f * (self._max - self._min)
        return self._clamp(self._min + round((raw - self._min) / self._step) * self._step)

    def mousePressEvent(self, e) -> None:
        FocusRing.pointer_used()
        if e.button() == Qt.LeftButton and self.isEnabled():
            self._dragging = True
            self._move_to(self._value_at(e.position().x()))
            e.accept()
            return
        e.ignore()

    def mouseMoveEvent(self, e) -> None:
        if self._dragging:
            self._move_to(self._value_at(e.position().x()))
            e.accept()

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.LeftButton and self._dragging:
            self._dragging = False
            self.value_committed.emit(self._value)
            e.accept()

    def keyPressEvent(self, e) -> None:
        FocusRing.keyboard_used()
        big = max(self._step, (self._max - self._min) // 5)
        target = {
            Qt.Key_Left: self._value - self._step, Qt.Key_Down: self._value - self._step,
            Qt.Key_Right: self._value + self._step, Qt.Key_Up: self._value + self._step,
            Qt.Key_PageDown: self._value - big, Qt.Key_PageUp: self._value + big,
            Qt.Key_Home: self._min, Qt.Key_End: self._max,
        }.get(e.key())
        if target is None:
            e.ignore()
            return
        if self._move_to(target):
            self.value_committed.emit(self._value)
        e.accept()
