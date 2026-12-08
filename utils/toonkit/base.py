"""ToonWidget, the base of every kit widget, and the keyboard-focus ring.

A ToonWidget is custom-painted from the tokens of its theme. It carries:

- the theme: apply_theme(is_dark) sets it on the widget and on every
  ToonWidget below it, so a surface themes itself with one call;
- a paint opacity, which reaches its ToonWidget children too: set_dim for
  state (the 42 % of sub-rows whose parent is off) and set_fade for motion
  (rows fading in); the two multiply;
- `lip`, the px at its bottom that are the hard lip, not the piece: rows
  centre a control on its face, not on face plus lip;
- box() and bleed(): a move that leaves the widget's rectangle (a key
  springing up 2 px, a pop to 110 %) borrows room around it for as long as
  it runs, instead of every widget carrying empty margins all the time.

The focus ring is not painted by the focused widget (its 2 px ring sits 2 px
outside it, where a widget cannot paint): one small overlay per window
follows the focused kit widget.
"""
from __future__ import annotations

import math

import shiboken6
from PySide6.QtCore import QEvent, QObject, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QImage, QPainter, QTransform
from PySide6.QtWidgets import QApplication, QWidget

from utils.theme_manager import is_dark_palette
from utils.toonkit import a11y, paint
from utils.toonkit import tokens as T

FOCUS_HOST = "toonFocusHost"        # dynamic property: rings are parented here


class ToonWidget(QWidget):
    lip = 0

    def __init__(self, parent: QWidget | None = None, is_dark: bool | None = None):
        super().__init__(parent)
        if is_dark is None:
            inherited = _nearest_toon(parent)
            is_dark = inherited._dark if inherited is not None else is_dark_palette()
        self._dark = bool(is_dark)
        self.t = T.tokens(self._dark)
        self._fx = 1.0          # the motion's opacity
        self._dim = 1.0         # the state's opacity (a parent that is off)
        self._fade = 1.0        # their product: what is painted
        self._bleed = 0
        self._bled: QRect | None = None

    def event(self, e) -> bool:
        # What a screen reader hears is pushed onto the widget (see a11y.py),
        # again on every paint, so it follows what is drawn.
        a11y.on_event(self, e)
        return super().event(e)

    # ── theme ───────────────────────────────────────────────────────────
    @property
    def is_dark(self) -> bool:
        return self._dark

    def apply_theme(self, is_dark: bool) -> None:
        """Theme this widget and every kit widget inside it."""
        self._set_theme(bool(is_dark))
        for child in self.findChildren(ToonWidget):
            child._set_theme(bool(is_dark))

    def _set_theme(self, is_dark: bool) -> None:
        self._dark = is_dark
        self.t = T.tokens(is_dark)
        self._theme_changed()
        self.update()

    def _theme_changed(self) -> None:
        """Hook: caches that depend on the theme are dropped here."""

    # ── fade ────────────────────────────────────────────────────────────
    def fade(self) -> float:
        """The opacity this widget paints at."""
        return self._fade

    def set_fade(self, value: float) -> None:
        """Motion's opacity for this widget and the kit widgets inside it.
        A widget that is not a ToonWidget is left alone."""
        value = min(1.0, max(0.0, float(value)))
        for w in (self, *self.findChildren(ToonWidget)):
            if w._fx != value:
                w._fx = value
                w._refade()

    def set_dim(self, value: float) -> None:
        """State's opacity (T.DIM for rows whose parent is off), for this
        widget and the kit widgets inside it; multiplies with set_fade."""
        value = min(1.0, max(0.0, float(value)))
        for w in (self, *self.findChildren(ToonWidget)):
            if w._dim != value:
                w._dim = value
                w._refade()

    def _refade(self) -> None:
        self._fade = self._fx * self._dim
        self.update()

    def painter(self) -> QPainter:
        """A painter on this widget: antialiased, at the widget's fade. A
        faded widget is painted whole and then shown at its opacity (as CSS
        opacity does), so a face over its own lip does not show the lip
        through. End it with p.end()."""
        p = _LayerPainter(self, self._fade) if self._fade < 1.0 else QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        p.setPen(Qt.NoPen)
        return p

    # ── bleed ───────────────────────────────────────────────────────────
    def box(self) -> QRectF:
        """The widget's own rectangle. Paint against this, not rect():
        during a bleed the widget is larger and box() sits inside it."""
        b = self._bleed
        return QRectF(b, b, self.width() - 2 * b, self.height() - 2 * b)

    def bleed(self, margin: int) -> None:
        """Grow by `margin` px on every side, above its siblings, for a move
        that leaves the widget's rectangle (a key springing up, a card
        popping). box() stays where the widget was. end_bleed() puts the
        geometry back; a layout pass in between simply ends it early."""
        if margin == self._bleed:
            return
        self.end_bleed()
        if margin <= 0 or self.parentWidget() is None or not self.isVisible():
            return
        self._bleed = int(margin)
        self._bled = self.geometry().adjusted(-margin, -margin, margin, margin)
        self.raise_()
        self.setGeometry(self._bled)
        if self.geometry() != self._bled:      # a size limit refused it
            self._bleed, self._bled = 0, None

    def end_bleed(self) -> None:
        if not self._bleed:
            return
        b, bled = self._bleed, self._bled
        self._bleed, self._bled = 0, None
        if self.geometry() == bled:
            self.setGeometry(bled.adjusted(b, b, -b, -b))
        self.update()

    def _check_bleed(self) -> None:
        if self._bleed and self.geometry() != self._bled:
            self._bleed, self._bled = 0, None     # a layout placed us again

    def resizeEvent(self, e) -> None:
        self._check_bleed()
        super().resizeEvent(e)

    def moveEvent(self, e) -> None:
        self._check_bleed()
        super().moveEvent(e)

    # ── focus ───────────────────────────────────────────────────────────
    def focus_shape(self) -> tuple[QRectF, object]:
        """The rectangle and corner radius the focus ring goes round."""
        return self.box().adjusted(0, 0, 0, -self.lip), T.R_KEY

    def focusInEvent(self, e) -> None:
        super().focusInEvent(e)
        FocusRing.focus_in(self, e.reason())
        self.update()

    def focusOutEvent(self, e) -> None:
        super().focusOutEvent(e)
        FocusRing.focus_out(self)
        self.update()

    def mousePressEvent(self, e) -> None:
        FocusRing.pointer_used()
        super().mousePressEvent(e)

    def keyPressEvent(self, e) -> None:
        FocusRing.keyboard_used()
        super().keyPressEvent(e)


class _LayerPainter(QPainter):
    """Paints into a layer of the widget's own device pixels; end() puts the
    layer on the widget at one opacity. The layer sits on the widget's pixel
    grid, so what is snapped to device pixels stays snapped."""

    def __init__(self, widget: QWidget, opacity: float):
        super().__init__()
        self._target = QPainter(widget)
        self._device = self._target.deviceTransform()
        origin = self._device.map(QPointF(0.0, 0.0))
        sx, sy = self._device.m11() or 1.0, self._device.m22() or 1.0
        left, top = math.floor(origin.x()), math.floor(origin.y())
        fx, fy = origin.x() - left, origin.y() - top
        self._origin = QPointF(left, top)
        self._opacity = opacity
        self._layer = QImage(max(1, math.ceil(widget.width() * sx + fx)),
                             max(1, math.ceil(widget.height() * sy + fy)),
                             QImage.Format_ARGB32_Premultiplied)
        self._layer.fill(Qt.transparent)
        self.begin(self._layer)
        self.translate(fx, fy)
        self.scale(sx, sy)

    def end(self) -> bool:
        ok = super().end()
        target = self._target
        inverse, invertible = self._device.inverted()
        if invertible:
            # Device pixel for device pixel: the layer is not resampled.
            target.setWorldTransform(
                QTransform.fromTranslate(self._origin.x(), self._origin.y()) * inverse)
            target.setOpacity(self._opacity)
            target.drawImage(QPointF(0.0, 0.0), self._layer)
        target.end()
        return ok


def _nearest_toon(widget: QWidget | None) -> ToonWidget | None:
    while widget is not None:
        if isinstance(widget, ToonWidget):
            return widget
        widget = widget.parentWidget()
    return None


class FocusRing(QWidget):
    """The 2 px #ffcc33 ring, 2 px clear of the focused kit widget. Shown for
    keyboard focus only (Tab, Shift+Tab, a shortcut, or focus moved by code
    while the keyboard is what the player is using), as :focus-visible does.

    The ring is a child of the nearest ancestor marked as a focus host
    (mark_focus_host), so the page it belongs to clips it and scrolls it;
    without one, of the window."""

    _keyboard = False
    _rings: dict = {}

    def __init__(self, host: QWidget):
        super().__init__(host)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.NoFocus)
        self._target: ToonWidget | None = None
        self._watched: list[QObject] = []
        self.hide()

    # ── what the kit calls ──────────────────────────────────────────────
    @classmethod
    def keyboard_used(cls) -> None:
        cls._keyboard = True

    @classmethod
    def pointer_used(cls) -> None:
        cls._keyboard = False
        for ring in list(cls._rings.values()):
            ring._release()

    @classmethod
    def focus_in(cls, widget: ToonWidget, reason) -> None:
        if reason in (Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason):
            cls._keyboard = True
        elif reason == Qt.MouseFocusReason:
            cls._keyboard = False
        if not cls._keyboard:
            return
        host = focus_host(widget)
        ring = cls._rings.get(id(host))
        if ring is None:
            ring = FocusRing(host)
            cls._rings[id(host)] = ring
            host.destroyed.connect(lambda _=None, k=id(host): cls._rings.pop(k, None))
        ring._follow(widget)

    @classmethod
    def focus_out(cls, widget: ToonWidget) -> None:
        for ring in list(cls._rings.values()):
            if ring._target is widget:
                ring._release()

    @classmethod
    def showing_for(cls, widget: QWidget) -> bool:
        """True while a ring is drawn round `widget` (tests, renders)."""
        return any(r._target is widget and r.isVisible() for r in cls._rings.values())

    # ── internals ───────────────────────────────────────────────────────
    def _follow(self, widget: ToonWidget) -> None:
        self._release()
        self._target = widget
        w: QWidget | None = widget
        host = self.parentWidget()
        while w is not None and w is not host:
            w.installEventFilter(self)
            self._watched.append(w)
            w = w.parentWidget()
        self._place()
        self.show()
        self.raise_()

    def _release(self) -> None:
        for w in self._watched:
            try:
                w.removeEventFilter(self)
            except RuntimeError:
                pass
        self._watched = []
        self._target = None
        self.hide()

    def _place(self) -> None:
        t = self._target
        if t is None:
            return
        rect, _radius = t.focus_shape()
        out = T.FOCUS_OFFSET + T.FOCUS_WIDTH + 1
        top_left = t.mapTo(self.parentWidget(), rect.topLeft().toPoint())
        self.setGeometry(QRect(top_left.x() - out, top_left.y() - out,
                               round(rect.width()) + 2 * out, round(rect.height()) + 2 * out))
        self.update()

    def eventFilter(self, obj, event) -> bool:
        if event.type() in (QEvent.Move, QEvent.Resize, QEvent.Show):
            self._place()
        elif event.type() == QEvent.Hide and obj is self._target:
            self._release()
        return False

    def paintEvent(self, _e) -> None:
        t = self._target
        if t is None:
            return
        rect, radius = t.focus_shape()
        out = T.FOCUS_OFFSET + T.FOCUS_WIDTH + 1
        p = QPainter(self)
        paint.focus_ring(p, QRectF(out, out, rect.width(), rect.height()), radius, t.t.focus)
        p.end()


def mark_focus_host(widget: QWidget) -> None:
    """Rings of the kit widgets inside `widget` are drawn as its children:
    inside its clip, moving when it scrolls."""
    widget.setProperty(FOCUS_HOST, True)


def focus_chain_step(widget: QWidget, forward: bool = True) -> QWidget:
    """The widget after (or before) `widget` in its window's focus chain.

    Use this, never nextInFocusChain() / previousInFocusChain() themselves.
    PySide makes the Python handle of the widget they return a child of the
    widget they were asked of, so one walk leaves the handles of the whole
    chain hanging off one another in walk order, the window's own included
    (it stops being Python's). When any widget of that chain is deleted
    afterwards, every handle below it that Qt itself made (a scroll bar, a
    viewport) is dropped though the object lives. So each handle goes home
    at once: under its real parent, where it is dropped only when that
    parent really goes. Qt's setParent() returns at once for the parent a
    widget already has, so nothing moves on screen."""
    nxt = widget.nextInFocusChain() if forward else widget.previousInFocusChain()
    parent = nxt.parentWidget()
    if parent is not None:
        nxt.setParent(parent)
    elif shiboken6.createdByPython(nxt):
        nxt.setParent(None)                     # a window of ours: its own again
    return nxt


def focus_host(widget: QWidget) -> QWidget:
    w = widget.parentWidget()
    while w is not None:
        if w.property(FOCUS_HOST):
            return w
        if w.isWindow():
            return w
        w = w.parentWidget()
    return widget.window()


def app_is_dark() -> bool:
    return is_dark_palette()


def device_ratio(widget: QWidget) -> float:
    """The scale a pixmap for `widget` should be made at."""
    try:
        return float(widget.devicePixelRatioF())
    except Exception:
        app = QApplication.instance()
        return float(app.devicePixelRatio()) if app is not None else 1.0
