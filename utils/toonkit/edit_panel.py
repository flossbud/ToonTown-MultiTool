"""EditPanel: the tinted panel that opens under a list row to edit it (an
account's sign-in, a keyset's keys). A pointer on its top edge points at the
row's number.

    panel = EditPanel("#0070f0")
    panel.set_body(form)                    any widget; it gets the panel's inner width
    panel.set_foot_text("Passwords are kept in your system keyring.")
    done = panel.add_foot_widget(tk.SoftKey("Done", "primary", display=True))
    panel.open(focus=form.first_field)      pops in
    panel.close(on_done=remove_it)          shrinks away, then calls on_done

The widget is EDIT_POINTER_H taller than the panel at the top (the pointer)
and 3 px at the bottom (the lip): height_for(width) counts both.
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

from utils.toonkit import fonts, motion, paint
from utils.toonkit import tokens as T
from utils.toonkit.base import ToonWidget

FOOT_GAP = 12                       # body to the rule; the foot's text to its widgets
FOOT_PAD = 10                       # the rule to the foot
FOOT_KEY_GAP = 8
FOOT_TEXT_MIN = 200                 # narrower than this, the text takes its own line
FOOT_STACK_GAP = 10                 # that line to the widgets under it


class EditPanel(ToonWidget):
    opened = Signal()
    closed = Signal()
    lip = T.LIP_KEY

    def __init__(self, accent=T.NUM_ACCENT, parent=None, is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._accent = QColor(accent)
        self._content = QWidget(self)           # body and foot widgets, hidden as one
        # The app's stylesheet gives every plain QWidget its window colour;
        # this one lies over the whole panel. A page's viewport already says
        # this for what is in it; said here, the panel is right anywhere.
        self._content.setStyleSheet("background: transparent;")
        self._body: QWidget | None = None
        self._foot_text = paint.Wrapped("", fonts.ui(11.5, 400), 1.4)
        self._foot_widgets: list[QWidget] = []
        self._foot_rect = QRect()
        self._rule_y = 0
        self._phase = ""                        # "", "wait", "fly", "gone"
        self._pm: QPixmap | None = None
        self._state = dict(opacity=1.0, dy=0.0, scale=1.0)
        self._focus_after: QWidget | None = None
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    # ── what it holds ───────────────────────────────────────────────────
    def accent(self) -> QColor:
        return QColor(self._accent)

    def set_accent(self, color) -> None:
        self._accent = QColor(color)
        self.update()

    def colors(self) -> dict:
        """face, and edge (also the lip, the pointer's edges and the rule)."""
        k = self._accent
        if self._dark:
            paper = self.t.paper
            return dict(face=T.mix(k, paper, 0.86), edge=T.mix(k, paper, 0.45))
        return dict(face=T.mix(k, "#ffffff", 0.90), edge=T.mix(k, "#ffffff", 0.58))

    def body(self) -> QWidget | None:
        return self._body

    def set_body(self, widget: QWidget | None) -> None:
        if self._body is not None and self._body is not widget:
            self._body.setParent(None)
        self._body = widget
        if widget is not None:
            widget.setParent(self._content)
            if hasattr(widget, "apply_theme"):
                widget.apply_theme(self._dark)
            widget.show()
        self._relayout()

    def foot_text(self) -> str:
        return self._foot_text.text

    def set_foot_text(self, text: str) -> None:
        self._foot_text.set_text(text or "")
        self._relayout()

    def add_foot_widget(self, widget: QWidget) -> QWidget:
        """A key (or a switch with its label) on the foot's right, in the
        order added, left to right."""
        widget.setParent(self._content)
        if hasattr(widget, "apply_theme"):
            widget.apply_theme(self._dark)
        widget.show()
        self._foot_widgets.append(widget)
        self._relayout()
        return widget

    def foot_widgets(self) -> list[QWidget]:
        return list(self._foot_widgets)

    def has_foot(self) -> bool:
        return bool(self._foot_text.text or self._foot_widgets)

    # ── geometry ────────────────────────────────────────────────────────
    def panel_rect(self) -> QRectF:
        """The panel itself: under the pointer, above the lip."""
        return QRectF(0, T.EDIT_POINTER_H, self.width(),
                      max(0, self.height() - T.EDIT_POINTER_H - self.lip))

    def _inner(self, width: int) -> int:
        return max(1, width - 2 * (T.BORDER + T.EDIT_PAD[0]))

    @staticmethod
    def _want(widget: QWidget, width: int) -> int:
        if hasattr(widget, "height_for"):
            return widget.height_for(width)
        if widget.hasHeightForWidth():
            return widget.heightForWidth(width)
        return max(widget.sizeHint().height(), widget.minimumHeight())

    def _foot_metrics(self, inner: int) -> tuple[int, int, int]:
        """(widgets' width, text width, foot height)."""
        keys_w, text_w, foot_h, _stacked, _text_h = self._foot_shape(inner)
        return keys_w, text_w, foot_h

    def foot_stacked(self) -> bool:
        """True when the foot's text is on its own line over the widgets
        (they leave it less than FOOT_TEXT_MIN beside them)."""
        return self._foot_shape(self._inner(max(1, self.width())))[3]

    def _foot_shape(self, inner: int) -> tuple[int, int, int, bool, int]:
        """(widgets' width, text width, foot height, stacked, text height).
        The text sits left of the widgets; when they leave it less than
        FOOT_TEXT_MIN it takes the full width on a line of its own and the
        widgets go under it, still on the right."""
        shown = [w for w in self._foot_widgets if not w.isHidden()]
        keys_w = sum(w.sizeHint().width() for w in shown) + FOOT_KEY_GAP * max(0, len(shown) - 1)
        keys_h = max((w.sizeHint().height() for w in shown), default=0)
        has_text = bool(self._foot_text.text)
        text_w = max(1, inner - keys_w - (FOOT_GAP if shown else 0))
        if has_text and shown and text_w < FOOT_TEXT_MIN:
            text_h = self._foot_text.layout(inner)
            return keys_w, inner, text_h + FOOT_STACK_GAP + keys_h, True, text_h
        text_h = self._foot_text.layout(text_w) if has_text else 0
        return keys_w, text_w, max(text_h, keys_h), False, text_h

    def height_for(self, width: int) -> int:
        inner = self._inner(width)
        h = T.EDIT_POINTER_H + T.BORDER + T.EDIT_PAD[1]
        if self._body is not None:
            h += self._want(self._body, inner)
        if self.has_foot():
            if self._body is not None:
                h += FOOT_GAP
            h += T.BORDER + FOOT_PAD + self._foot_metrics(inner)[2]
        return h + T.EDIT_PAD[1] + T.BORDER + self.lip

    def hasHeightForWidth(self) -> bool:               # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:       # noqa: N802
        return self.height_for(width)

    def sizeHint(self) -> QSize:                       # noqa: N802
        w = self.width() if self.width() > 0 else 460
        return QSize(w, self.height_for(w))

    def minimumSizeHint(self) -> QSize:                # noqa: N802
        return QSize(160, self.height_for(max(160, self.width())))

    def _relayout(self) -> None:
        self._place()
        self.updateGeometry()
        self.update()

    def _place(self) -> None:
        w = self.width()
        if w <= 0:
            return
        self._content.setGeometry(0, 0, w, self.height())
        inner = self._inner(w)
        x = T.BORDER + T.EDIT_PAD[0]
        y = T.EDIT_POINTER_H + T.BORDER + T.EDIT_PAD[1]
        if self._body is not None:
            h = self._want(self._body, inner)
            self._body.setGeometry(QRect(x, y, inner, h))
            y += h
        if self.has_foot():
            if self._body is not None:
                y += FOOT_GAP
            self._rule_y = y
            y += T.BORDER + FOOT_PAD
            _keys_w, text_w, foot_h, stacked, text_h = self._foot_shape(inner)
            if stacked:
                self._foot_rect = QRect(x, y, text_w, text_h)
                keys_top, keys_h = y + text_h + FOOT_STACK_GAP, foot_h - text_h - FOOT_STACK_GAP
            else:
                self._foot_rect = QRect(x, y, text_w, foot_h)
                keys_top, keys_h = y, foot_h
            right = x + inner
            for widget in reversed([f for f in self._foot_widgets if not f.isHidden()]):
                hint = widget.sizeHint()
                right -= hint.width()
                widget.setGeometry(QRect(right, keys_top + (keys_h - hint.height()) // 2,
                                         hint.width(), hint.height()))
                right -= FOOT_KEY_GAP

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._place()

    # ── motion ──────────────────────────────────────────────────────────
    def is_open(self) -> bool:
        return self._phase != "gone"

    def open(self, focus: QWidget | None = None) -> None:
        """Pop in from 10 px up at 94 %, about the pointer. `focus` gets the
        keyboard focus when the panel has landed. Call it once the panel is
        in its place (it waits for the layout pass that sizes it)."""
        self._focus_after = focus
        self._content.hide()
        self._phase = "wait"
        self.update()
        QTimer.singleShot(0, self, self._fly_in)     # not once the panel is gone

    def _picture(self) -> QPixmap:
        self._phase = ""
        self._content.show()
        self._place()
        pm = self.grab()
        self._content.hide()
        return pm

    def _fly_in(self) -> None:
        if self._phase != "wait":
            return
        if motion.reduced() or not self.isVisible():
            self._landed()
            return
        self._pm = self._picture()
        self._phase = "fly"
        dy, scale = T.EDIT_RISE

        def frame(v: float) -> None:
            self._state = dict(opacity=min(1.0, max(0.0, v)), dy=dy * (1.0 - v),
                               scale=min(1.0, scale + (1.0 - scale) * v))
            self.update()

        motion.plate(self, "panel", T.MS_EDITOR_IN, frame, on_done=self._landed)

    def _landed(self) -> None:
        if self._phase == "gone":
            return
        self._phase, self._pm = "", None
        self._state = dict(opacity=1.0, dy=0.0, scale=1.0)
        self._content.show()
        self._place()
        self.update()
        focus, self._focus_after = self._focus_after, None
        if focus is not None:
            try:
                focus.setFocus(Qt.OtherFocusReason)
            except RuntimeError:
                pass
        self.opened.emit()

    def close(self, on_done=None) -> bool:             # noqa: A003 (replaces QWidget.close)
        """Shrink away (8 px up, to 95 %), then call on_done: the list takes
        the panel out then. Nothing in it answers while it goes."""
        if self._phase == "gone":
            return False
        motion.stop(self, "panel")

        def gone() -> None:
            self._phase, self._pm = "gone", None
            self.update()
            self.closed.emit()
            if on_done is not None:
                on_done()

        if motion.reduced() or not self.isVisible():
            self._content.hide()
            gone()
            return True
        self._pm = self._picture()
        self._phase = "fly"
        dy, scale = T.EDIT_SINK

        def frame(v: float) -> None:
            self._state = dict(opacity=1.0 - v, dy=dy * v, scale=1.0 - (1.0 - scale) * v)
            self.update()

        motion.run(self, "panel", T.MS_EDITOR_OUT, T.ease_css_in(), frame, on_done=gone)
        return True

    # ── paint ───────────────────────────────────────────────────────────
    def paintEvent(self, _e) -> None:
        if self._phase in ("wait", "gone"):
            return
        if self._phase == "fly" and self._pm is not None:
            s = self._state
            p = QPainter(self)
            p.setRenderHint(QPainter.SmoothPixmapTransform, True)
            p.setOpacity(s["opacity"])
            origin = QPointF(T.EDIT_ORIGIN_X, T.EDIT_POINTER_H)
            p.translate(origin.x(), origin.y() + s["dy"])
            p.scale(s["scale"], s["scale"])
            p.translate(-origin)
            p.drawPixmap(0, 0, self._pm)
            p.end()
            return
        c = self.colors()
        p = self.painter()
        box = self.panel_rect()
        paint.slab(p, box, T.R_EDIT, c["face"], edge=c["edge"], border=T.BORDER,
                   lip=self.lip, lip_color=c["edge"])
        # The pointer: the top half of a turned square, standing on the top
        # edge. Its two edges are stroked; the fill hides the panel's edge
        # under it.
        x, top = float(T.EDIT_POINTER_X), box.y()
        mid = T.BORDER / 2.0
        apex = top - T.EDIT_POINTER_H + mid * 1.4142       # the stroke's centre line
        reach = (top + mid) - apex                           # 45 degrees: run = rise
        p.setBrush(c["face"])
        p.setPen(Qt.NoPen)
        p.drawPolygon(QPolygonF([QPointF(x, apex), QPointF(x + reach + mid, top + T.BORDER + 0.5),
                                 QPointF(x - reach - mid, top + T.BORDER + 0.5)]))
        pen = QPen(c["edge"], T.BORDER)
        pen.setJoinStyle(Qt.MiterJoin)
        pen.setCapStyle(Qt.FlatCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        edge = QPainterPath(QPointF(x - reach, top + mid))
        edge.lineTo(QPointF(x, apex))
        edge.lineTo(QPointF(x + reach, top + mid))
        p.drawPath(edge)
        p.setPen(Qt.NoPen)
        if self.has_foot():
            x = T.BORDER + T.EDIT_PAD[0]
            paint.dashed_rule(p, x, self.width() - x, self._rule_y, c["edge"])
            if self._foot_text.text:
                r = self._foot_rect
                h = self._foot_text.layout(r.width())
                self._foot_text.draw(p, r.x(), r.y() + (r.height() - h) / 2.0, self.t.tx2)
        p.end()
