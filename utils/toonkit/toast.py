"""Toast: a paper pill at the bottom centre of the window, 26 px up, with a
4 px lip. It rises 14 px with a little overshoot, stays a moment, and fades.

    Toast.show_in(window_central_widget, "Hover hints are off.")
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QRect, QRectF, QTimer, Qt
from PySide6.QtWidgets import QWidget

from utils.toonkit import a11y, fonts, motion, paint
from utils.toonkit import tokens as T
from utils.toonkit.base import ToonWidget

BOTTOM = 26
PAD_X, PAD_Y = 16, 9
MAX_W = 560
RISE = 14
HOLD_MS = 2400


class Toast(ToonWidget):
    _toasts: dict = {}
    # An alert: a screen reader reads the words out as they appear.
    a11y_role = a11y.Role.AlertMessage

    def __init__(self, parent: QWidget, is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._text = ""
        self._font = fonts.ui(13, 700)
        self._t = 0.0                # 0 hidden .. 1 shown (the rise)
        self._opacity = 0.0
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.dismiss)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAccessibleName("Notice")
        parent.installEventFilter(self)
        self.hide()

    @classmethod
    def show_in(cls, parent: QWidget, text: str, ms: int = HOLD_MS,
                is_dark: bool | None = None) -> "Toast":
        """Show `text` on `parent`'s toast (one per parent), replacing what
        it was showing."""
        toast = cls._toasts.get(id(parent))
        if toast is None:
            toast = cls(parent, is_dark)
            cls._toasts[id(parent)] = toast
            parent.destroyed.connect(lambda _=None, k=id(parent): cls._toasts.pop(k, None))
        elif is_dark is not None:
            toast.apply_theme(is_dark)
        toast.show_message(text, ms)
        return toast

    def text(self) -> str:
        return self._text

    def show_message(self, text: str, ms: int = HOLD_MS) -> None:
        self._text = text
        self.setAccessibleDescription(text)
        self._place()
        self.show()
        self.raise_()
        a11y.alert(self)
        motion.pop(self, "rise", T.MS_TOAST, self._rise_to, start=0.0, end=1.0)
        motion.ease(self, "fade", T.MS_TOAST_FADE, self._fade_to, start=self._opacity, end=1.0)
        self._timer.start(ms)

    def dismiss(self) -> None:
        self._timer.stop()
        motion.ease(self, "rise", T.MS_TOAST, self._rise_to, start=self._t, end=0.0)
        motion.ease(self, "fade", T.MS_TOAST_FADE, self._fade_to, start=self._opacity,
                    end=0.0, on_done=self.hide)

    def clear(self) -> None:
        """Gone at once, no fade (a picture or a window that is going)."""
        self._timer.stop()
        motion.stop(self)
        self._t = self._opacity = 0.0
        self.hide()

    def _rise_to(self, v: float) -> None:
        self._t = v
        self.update()

    def _fade_to(self, v: float) -> None:
        self._opacity = v
        self.update()

    def _pill(self) -> QRectF:
        w = min(MAX_W, paint.text_width(self._text, self._font) + 2 * PAD_X)
        h = 17 + 2 * PAD_Y
        return QRectF((self.width() - w) / 2.0, RISE + 2, w, h)

    def _place(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        h = 17 + 2 * PAD_Y + T.LIP_TOAST + 2 * RISE + 4
        w = min(MAX_W + 8, parent.width())
        # The pill's own bottom edge sits BOTTOM px up; its lip hangs below.
        self.setGeometry(QRect((parent.width() - w) // 2,
                               parent.height() - BOTTOM - (RISE + 2 + 17 + 2 * PAD_Y), w, h))

    def eventFilter(self, obj, e) -> bool:
        if obj is self.parentWidget() and e.type() == QEvent.Resize:
            self._place()
        return False

    def paintEvent(self, _e) -> None:
        t = self.t
        p = self.painter()
        p.setOpacity(p.opacity() * self._opacity)
        pill = self._pill()
        c = pill.center()
        scale = 0.94 + 0.06 * self._t
        p.translate(c.x(), c.y() + RISE * (1.0 - self._t))
        p.scale(scale, scale)
        p.translate(-c.x(), -c.y())
        if t.toast_ring.alpha() > 0:
            paint.fill(p, pill.adjusted(-2, -2, 2, 2).translated(0, T.LIP_TOAST),
                       T.R_TOAST + 2, t.toast_lip)
            paint.fill(p, pill.adjusted(-2, -2, 2, 2), T.R_TOAST + 2, t.toast_ring)
            paint.fill(p, pill, T.R_TOAST, t.toast_bg)
        else:
            paint.slab(p, pill, T.R_TOAST, t.toast_bg, lip=T.LIP_TOAST, lip_color=t.toast_lip)
        paint.text_line(p, pill.adjusted(PAD_X, 0, -PAD_X, 0), self._text, self._font,
                        t.toast_ink, Qt.AlignCenter)
        p.end()
