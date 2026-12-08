"""A widget moved as one picture: scaled, slid and faded with its children
(the reference's whole-element CSS transforms: rowNew, rowOut, a card's
squash and pop).

Child widgets cannot be scaled, so while a move runs the widget is made
invisible (an opacity effect at 0: it keeps its place, its focus and its
input) and a layer raised over it paints it under the move's transform.
The layer paints the widget as it is now, frame by frame (`paint_widget`),
and can fade from a picture taken before a change into it. Reduced motion
never makes a layer: play() declines and the change is shown at once.

Several moves can share one layer (a card squashes while its badge pops):
each holds the layer under its own key, and the layer goes when the last
lets go.

    tk.fx.play(widget, "row", 360, None, None, frame)   frame(layer, values, t)
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QPainter, QPixmap, QRegion
from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget

from utils.toonkit import motion

_LAYER = "_toon_fx_layer"
MARGIN = 24                # room round the widget for a spring past its edge


def paint_widget(widget: QWidget, p: QPainter) -> None:
    """Paint `widget` and its shown children at the painter's origin. The
    widget paints itself through paint_body(p); a child with paint_into(p)
    paints itself unclipped (a chip popping past its box); any other child
    is rendered."""
    body = getattr(widget, "paint_body", None)
    if body is not None:
        p.save()
        body(p)
        p.restore()
    for child in widget.children():
        if not isinstance(child, QWidget) or child.isWindow() or child.isHidden():
            continue
        p.save()
        own = getattr(child, "paint_into", None)
        if own is not None:
            p.translate(QPointF(child.pos()))
            own(p)
        else:
            child.render(p, child.pos(), QRegion(), QWidget.RenderFlag.DrawChildren)
        p.restore()


class FxLayer(QWidget):
    """Paints `target` while it moves; see the module docstring."""

    def __init__(self, target: QWidget):
        super().__init__(target.parentWidget())
        self.target = target
        self.keys: set[str] = set()
        self.before: Optional[QPixmap] = None
        self.mix = 1.0                 # 0: the picture before, 1: the widget now
        self.before_dy = 0.0           # where each picture rests on the move's dy
        self.live_dy = 0.0
        self.alpha = 1.0
        self.dx = 0.0
        self.dy = 0.0
        self.sx = 1.0
        self.sy = 1.0
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.NoFocus)
        target.installEventFilter(self)
        self.place()
        self.setVisible(target.isVisible())
        self.raise_()

    def place(self) -> None:
        self.setGeometry(self.target.geometry().adjusted(-MARGIN, -MARGIN, MARGIN, MARGIN))

    def eventFilter(self, obj, event) -> bool:
        kind = event.type()
        if kind in (QEvent.Move, QEvent.Resize):
            self.place()
        elif kind == QEvent.Hide:
            self.hide()
        elif kind == QEvent.Show:
            self.show()
            self.raise_()
        return False

    def paintEvent(self, _e) -> None:
        target = self.target
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.translate(MARGIN + self.dx, MARGIN)
        origin = QPointF(target.width() / 2.0, target.height() / 2.0)
        p.translate(origin)
        p.scale(self.sx, self.sy)
        p.translate(-origin)
        mix = max(0.0, min(1.0, self.mix))
        # Overlapping fades: one of the two is always whole, so the card
        # never goes see-through on the way.
        if self.before is not None and mix < 1.0:
            p.save()
            p.setOpacity(self.alpha * min(1.0, 2.0 * (1.0 - mix)))
            p.translate(0, self.dy - self.before_dy)
            p.drawPixmap(0, 0, self.before)
            p.restore()
        if mix > 0.0:
            p.save()
            p.setOpacity(self.alpha * min(1.0, 2.0 * mix))
            p.translate(0, self.dy - self.live_dy)
            paint_widget(target, p)
            p.restore()
        p.end()


def layer_of(widget: QWidget) -> Optional[FxLayer]:
    return getattr(widget, _LAYER, None)


def moving(widget: QWidget) -> bool:
    return layer_of(widget) is not None


def picture(widget: QWidget) -> QPixmap:
    """The widget as it looks now, its children included."""
    ratio = widget.devicePixelRatioF()
    pm = QPixmap(widget.size() * ratio)
    pm.setDevicePixelRatio(ratio)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    paint_widget(widget, p)
    p.end()
    return pm


def hold(widget: QWidget, key: str) -> FxLayer:
    """The widget's layer, made if it has none, held under `key`."""
    layer = layer_of(widget)
    if layer is None:
        layer = FxLayer(widget)
        effect = QGraphicsOpacityEffect(widget)
        effect.setOpacity(0.0)
        widget.setGraphicsEffect(effect)
        setattr(widget, _LAYER, layer)
    layer.keys.add(key)
    return layer


def release(widget: QWidget, key: str) -> None:
    """Let go of the layer; the last key to go ends it."""
    layer = layer_of(widget)
    if layer is None:
        return
    layer.keys.discard(key)
    if not layer.keys:
        end(widget)


def end(widget: QWidget) -> None:
    """Stop every move on the widget and show it as it is."""
    layer = layer_of(widget)
    if layer is None:
        return
    setattr(widget, _LAYER, None)
    for key in list(layer.keys):
        motion.stop(widget, "fx:" + key)
    layer.keys.clear()
    settle = getattr(widget, "settle_fx", None)
    if settle is not None:
        settle()
    widget.removeEventFilter(layer)
    layer.hide()
    layer.deleteLater()
    widget.setGraphicsEffect(None)
    widget.update()


def refresh(widget: QWidget) -> None:
    """Repaint the layer of a widget that changed while it moves."""
    layer = layer_of(widget)
    if layer is not None:
        layer.update()


def can_move(widget: QWidget) -> bool:
    return (not motion.reduced() and widget.isVisible()
            and widget.parentWidget() is not None)


def play(widget: QWidget, key: str, ms: int, frames, curve, on_frame, *, delay: int = 0,
         before: Optional[QPixmap] = None, before_dy: float = 0.0,
         live_dy: float = 0.0, on_done=None) -> bool:
    """Run a keyframe track (or a plain 0 .. 1 when frames is None) under
    the widget's layer. on_frame(layer, values, t) sets the layer's values
    for each frame; on_done runs when it has finished. Returns whether a
    move started: reduced motion and a hidden widget decline (and on_done
    is not called)."""
    if not can_move(widget):
        return False
    layer = hold(widget, key)
    if before is not None:
        layer.before = before
        layer.before_dy = before_dy
        layer.live_dy = live_dy
        layer.mix = 0.0

    def frame(t: float) -> None:
        lay = layer_of(widget)
        if lay is None:
            return
        on_frame(lay, frames.at(t, curve) if frames is not None else {}, t)
        lay.update()

    def done() -> None:
        lay = layer_of(widget)
        if lay is not None and before is not None and lay.before is before:
            lay.before = None
            lay.mix = 1.0
        release(widget, key)
        if on_done is not None:
            on_done()

    frame(0.0)
    motion.run(widget, "fx:" + key, ms, None, frame, delay=delay, on_done=done)
    return True
