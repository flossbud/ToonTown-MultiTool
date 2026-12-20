"""Key caps: a keyboard key drawn as a small key.

KeyCap is the read-only cap in a list row (a keyset's W A S D Space).
BindKey is the tall cap with its action's name under it in an editor: click
it (or press Enter on it), then press the key it should become; Esc cancels.
Grip is the six-dot handle a row is dragged by.
"""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QSizePolicy

from utils.widget_text import qt_text
from utils.toonkit import a11y, fonts, icons, motion, paint
from utils.toonkit import tokens as T
from utils.toonkit.base import FocusRing, ToonWidget

TONES = ("plain", "conflict", "warn")
BIND_BLEED = 10                     # room the cap's pop and entry take
LISTEN_TEXT = "…"
LISTEN_LABEL = "Press a key"


def _tone_edge(t: T.Tokens, tone: str) -> QColor | None:
    """The edge a cap takes when its key clashes: red when two actions of
    one set share it, amber when another set gives it another meaning."""
    if tone == "conflict":
        return QColor(t.field_bad)
    if tone == "warn":
        return QColor(t.warn)
    return None


class KeyCap(ToonWidget):
    """A 26 px cap with a 2 px lip, as wide as its text (28 at least).
    Not a control: a screen reader reads it as text ("Forward: W")."""

    lip = T.LIP_CAP
    a11y_role = a11y.Role.StaticText

    def __init__(self, text: str = "", tooltip: str = "", parent=None,
                 is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._text = text
        self._tone = "plain"
        self._font = fonts.mono(11, 600)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setFocusPolicy(Qt.NoFocus)
        if tooltip:
            self.setToolTip(qt_text(tooltip))
        self._tip = tooltip
        self._name()

    def _name(self) -> None:
        self.setAccessibleName(f"{self._tip}: {self._text}" if self._tip else self._text)

    def text(self) -> str:
        return self._text

    def set_text(self, text: str) -> None:
        if text != self._text:
            self._text = text
            self._name()
            self.updateGeometry()
            self.update()

    def tone(self) -> str:
        return self._tone

    def set_tone(self, tone: str) -> None:
        if tone not in TONES:
            raise ValueError(f"unknown tone {tone!r}")
        self._tone = tone
        self.update()

    def colors(self) -> dict:
        t = self.t
        edge = _tone_edge(t, self._tone) or QColor(t.kbd)
        ink = QColor(t.danger_text) if self._tone == "conflict" else QColor(t.ktx)
        return dict(face=QColor(t.kbg), edge=edge, ink=ink)

    def sizeHint(self) -> QSize:                       # noqa: N802
        w = round(paint.text_width(self._text, self._font)) + 2 * (T.CAP_PAD + T.BORDER)
        return QSize(max(T.CAP_MIN_W, w), T.H_CAP + self.lip)

    minimumSizeHint = sizeHint                         # noqa: N815

    def paintEvent(self, _e) -> None:
        c = self.colors()
        p = self.painter()
        box = self.box()
        piece = QRectF(box.x(), box.y(), box.width(), box.height() - self.lip)
        paint.slab(p, piece, T.R_CAP, c["face"], edge=c["edge"], border=T.BORDER,
                   lip=self.lip, lip_color=c["edge"])
        paint.text_line(p, piece, self._text, self._font, c["ink"], Qt.AlignCenter, elide=False)
        p.end()


class BindKey(ToonWidget):
    """A 40 px cap over its action's name. clicked asks to listen;
    set_listening(True) makes it the blue pulsing "Press a key" cap that
    takes the keyboard: the next key press is read by `reader` (a function
    from the QKeyEvent to the stored key name, None for a key that cannot be
    bound) and sent as captured(name); Esc, or losing the focus, sends
    cancelled. A locked key shows its binding and does neither."""

    clicked = Signal()
    captured = Signal(str)
    cancelled = Signal()
    lip = T.LIP_KEY
    # Its name says the action and the binding ("Jump: Space. Click to
    # rebind"); busy while it waits for a key.
    a11y_role = a11y.Role.Button

    def a11y_value(self) -> str:
        return self.shown_text()

    def a11y_state(self, state) -> None:
        if self._listening:
            state.busy = True

    def __init__(self, label: str, text: str = "", reader=None, parent=None,
                 is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._label = label
        self._text = text
        self._reader = reader
        self._tone = "plain"
        self._listening = False
        self._locked = False
        self._hover = False
        self._pressed = False
        self._pulse = 0.0                       # 0..1: how far the listening cap is down
        self._state = dict(scale=1.0, dy=0.0)
        self._cap_font = fonts.mono(13, 600)
        self._label_font = fonts.ui(10.5, 600)
        self._listen_font = fonts.ui(10.5, 700)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self._name()

    # ── state ───────────────────────────────────────────────────────────
    def label(self) -> str:
        return self._label

    def text(self) -> str:
        return self._text

    def set_text(self, text: str) -> None:
        self._text = text
        self._name()
        self.update()

    def shown_text(self) -> str:
        return LISTEN_TEXT if self._listening else self._text

    def shown_label(self) -> str:
        return LISTEN_LABEL if self._listening else self._label

    def tone(self) -> str:
        return self._tone

    def set_tone(self, tone: str) -> None:
        if tone not in TONES:
            raise ValueError(f"unknown tone {tone!r}")
        self._tone = tone
        self.update()

    def set_reader(self, reader) -> None:
        self._reader = reader

    def is_locked(self) -> bool:
        return self._locked

    def set_locked(self, locked: bool, tooltip: str = "") -> None:
        self._locked = bool(locked)
        if self._locked:
            self.set_listening(False)
        self.setCursor(Qt.ArrowCursor if self._locked else Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus if self._locked else Qt.StrongFocus)
        self.setToolTip(qt_text(tooltip))
        self._name()
        self.update()

    def is_listening(self) -> bool:
        return self._listening

    def set_listening(self, on: bool) -> None:
        on = bool(on) and not self._locked
        if on == self._listening:
            return
        self._listening = on
        a11y.refresh(self)
        motion.stop(self, "listen")
        self._pulse = 0.0
        if on:
            self.setFocus(Qt.OtherFocusReason)
            self._beat()
        self._name()
        self.update()

    def _name(self) -> None:
        if self._listening:
            self.setAccessibleName(f"{self._label}: press a key")
        elif self._locked:
            self.setAccessibleName(f"{self._label}: {self._text}")
        else:
            self.setAccessibleName(f"{self._label}: {self._text}. Click to rebind")

    def _beat(self) -> None:
        """The listening cap dips 2 px and back, every 900 ms."""
        if not self._listening or motion.reduced():
            return
        starting = [True]
        curve = T.ease_css_in_out()             # down by half time, and back

        def frame(v: float) -> None:
            self._pulse = curve.valueForProgress(1.0 - abs(2.0 * v - 1.0))
            self.update()

        def again() -> None:
            if not starting[0]:                 # not when it ended inside run()
                self._beat()

        motion.run(self, "listen", T.MS_LISTEN, None, frame, on_done=again)
        starting[0] = False

    def colors(self) -> dict:
        t = self.t
        if self._listening:
            return dict(face=QColor(t.sel), edge=QColor(t.seld), ink=QColor(t.sel_ink),
                        label=QColor(t.link if self._dark else t.seld))
        face = QColor(t.field)
        edge = QColor(t.edge if self._dark else t.kbd)
        toned = _tone_edge(t, self._tone)
        if toned is not None:
            edge = toned
        elif (self._hover or self._pressed) and not self._locked:
            edge = QColor(t.field_focus)
        ink = QColor(t.tx if self._dark else t.ktx)
        if self._tone == "conflict":
            ink = QColor(t.danger_text)
        return dict(face=face, edge=edge, ink=ink, label=QColor(t.tx2))

    # ── geometry ────────────────────────────────────────────────────────
    def sizeHint(self) -> QSize:                       # noqa: N802
        # The lip hangs into the gap, as a key's lip hangs into a row's padding.
        return QSize(T.BIND_W, T.H_BIND + T.BIND_LABEL_GAP + T.BIND_LABEL_H)

    def minimumSizeHint(self) -> QSize:                # noqa: N802
        return QSize(40, self.sizeHint().height())

    def cap_rect(self) -> QRectF:
        box = self.box()
        return QRectF(box.x(), box.y(), box.width(), T.H_BIND)

    def focus_shape(self):
        return self.cap_rect(), T.R_BIND

    # ── motion ──────────────────────────────────────────────────────────
    def pop(self) -> None:
        """A quick swell to 110 %: the key was just bound."""
        if motion.reduced():
            return
        self.bleed(BIND_BLEED)

        def frame(v: float) -> None:
            self._state = dict(scale=1.0 + (T.KEY_POP_SCALE - 1.0) * (1.0 - abs(2.0 * v - 1.0)),
                               dy=0.0)
            self.update()

        motion.run(self, "pop", T.MS_EDITOR_KEY, None, frame, on_done=self._rest)

    def play_in(self, index: int = 0) -> None:
        """Rise 8 px from 80 % and fade in, `index` places down the stagger."""
        if motion.reduced():
            return
        self.set_fade(0.0)

        def frame(v: float) -> None:
            self.set_fade(min(1.0, max(0.0, v)))
            self._state = dict(scale=T.BIND_IN_SCALE + (1.0 - T.BIND_IN_SCALE) * v,
                               dy=T.BIND_IN_RISE * (1.0 - v))
            self.update()

        def done() -> None:
            self.set_fade(1.0)
            self._rest()

        motion.pop(self, "in", T.MS_EDITOR_KEY, frame,
                   delay=T.MS_EDITOR_KEY_DELAY + index * T.MS_EDITOR_STAGGER, on_done=done)

    def _rest(self) -> None:
        self._state = dict(scale=1.0, dy=0.0)
        self.end_bleed()
        self.update()

    # ── paint ───────────────────────────────────────────────────────────
    def paintEvent(self, _e) -> None:
        c = self.colors()
        p = self.painter()
        box = self.box()
        s = self._state
        if s["scale"] != 1.0 or s["dy"] != 0.0:
            centre = QRectF(box).center()
            p.translate(centre.x(), centre.y() + s["dy"])
            p.scale(s["scale"], s["scale"])
            p.translate(-centre)
        cap = self.cap_rect()
        down = 2.0 * self._pulse if self._listening else (2.0 if self._pressed else 0.0)
        lip = self.lip - down * (self.lip - T.LIP_PRESSED) / 2.0
        paint.slab(p, cap, T.R_BIND, c["face"], edge=c["edge"], border=T.BORDER,
                   lip=lip, lip_color=c["edge"], drop=down)
        text_box = cap.translated(0, down).adjusted(6, 0, -6, 0)
        paint.text_line(p, text_box, self.shown_text(), self._cap_font, c["ink"], Qt.AlignCenter)
        label = QRectF(box.x(), cap.bottom() + T.BIND_LABEL_GAP, box.width(), T.BIND_LABEL_H)
        paint.text_line(p, label, self.shown_label(),
                        self._listen_font if self._listening else self._label_font,
                        c["label"], Qt.AlignCenter)
        p.end()

    # ── input ───────────────────────────────────────────────────────────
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
        if e.button() == Qt.LeftButton and not self._locked:
            self._pressed = True
            self.update()
            e.accept()
            return
        e.ignore()

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.LeftButton and self._pressed:
            self._pressed = False
            self.update()
            if self.rect().contains(e.position().toPoint()):
                self.clicked.emit()
            e.accept()
            return
        e.ignore()

    def click(self) -> None:
        if not self._locked:
            self.clicked.emit()

    def keyPressEvent(self, e) -> None:
        if self._listening:
            e.accept()                          # nothing leaks to the sheet (Esc)
            if e.isAutoRepeat():
                return
            if e.key() == Qt.Key_Escape:
                self.set_listening(False)
                self.cancelled.emit()
                return
            name = self._reader(e) if self._reader is not None else (e.text() or None)
            if name:
                self.set_listening(False)
                self.captured.emit(name)
            return
        FocusRing.keyboard_used()
        if e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space) and not e.isAutoRepeat() \
                and not self._locked:
            self.clicked.emit()
            e.accept()
        else:
            e.ignore()

    def focusOutEvent(self, e) -> None:
        super().focusOutEvent(e)
        if self._listening:
            self.set_listening(False)
            self.cancelled.emit()


class Grip(ToonWidget):
    """The six dots a row is dragged by. Reports the drag in global
    coordinates; a grip that is not `active` is an empty slot of the same
    size, so rows line up."""

    pressed = Signal(QPoint)
    moved = Signal(QPoint)
    released = Signal(QPoint)
    # Pointer only, on purpose: the row's own Alt + Up / Down moves it from
    # the keyboard. Named by its tooltip.
    a11y_role = a11y.Role.Grip

    def __init__(self, active: bool = True, tooltip: str = "", parent=None,
                 is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._active = bool(active)
        self._held = False
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setFocusPolicy(Qt.NoFocus)
        if self._active:
            self.setCursor(Qt.OpenHandCursor)
        if tooltip:
            self.setToolTip(qt_text(tooltip))

    def is_active(self) -> bool:
        return self._active

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(T.GRIP, T.H_KEY)

    minimumSizeHint = sizeHint                         # noqa: N815

    def paintEvent(self, _e) -> None:
        if not self._active:
            return
        p = self.painter()
        box = self.box()
        icons.paint(p, "grip", QRectF(box.x(), box.center().y() - T.GRIP / 2.0, T.GRIP, T.GRIP),
                    self.t.tx2 if self._dark else self.t.offd)
        p.end()

    def mousePressEvent(self, e) -> None:
        if self._active and e.button() == Qt.LeftButton:
            self._held = True
            self.setCursor(Qt.ClosedHandCursor)
            self.pressed.emit(e.globalPosition().toPoint())
            e.accept()
            return
        e.ignore()

    def mouseMoveEvent(self, e) -> None:
        if self._held:
            self.moved.emit(e.globalPosition().toPoint())
            e.accept()
            return
        e.ignore()

    def mouseReleaseEvent(self, e) -> None:
        if self._held and e.button() == Qt.LeftButton:
            self._held = False
            self.setCursor(Qt.OpenHandCursor)
            self.released.emit(e.globalPosition().toPoint())
            e.accept()
            return
        e.ignore()
