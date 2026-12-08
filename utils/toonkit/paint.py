"""Painting for the toon look: hard lips, the dot grid, dashed rules, plates,
stickers.

Nothing here blurs. A lip is the same shape painted again lower down, never a
shadow effect. Straight edges are snapped to device pixels, so a 3 px lip or a
2 px rule is the same crisp band at every scale factor (0.8 on the ThinkPad,
1.25 and 1.5 on Windows); curves and tilted pieces are antialiased.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, QSizeF, Qt
from PySide6.QtGui import (
    QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen, QPixmap,
    QTextLayout, QTextOption,
)

from utils.toonkit import tokens as T


# ── Device-pixel snapping ───────────────────────────────────────────────
def _axes(p: QPainter):
    """(sx, dx, sy, dy) of the painter's logical-to-device mapping, or None
    when it rotates or shears (nothing to snap to then)."""
    t = p.deviceTransform()
    if abs(t.m12()) > 1e-6 or abs(t.m21()) > 1e-6 or t.m11() <= 0 or t.m22() <= 0:
        return None
    return t.m11(), t.dx(), t.m22(), t.dy()


def snap_len(p: QPainter, length: float) -> float:
    """`length` as a whole number of device pixels (at least one)."""
    a = _axes(p)
    if a is None or length <= 0:
        return length
    return max(1.0, round(length * a[2])) / a[2]


def snap_x(p: QPainter, x: float) -> float:
    a = _axes(p)
    return x if a is None else (round(x * a[0] + a[1]) - a[1]) / a[0]


def snap_y(p: QPainter, y: float) -> float:
    a = _axes(p)
    return y if a is None else (round(y * a[2] + a[3]) - a[3]) / a[2]


def snap_rect(p: QPainter, rect: QRectF) -> QRectF:
    """`rect` with its four edges on device pixels."""
    a = _axes(p)
    if a is None:
        return QRectF(rect)
    sx, dx, sy, dy = a
    left = (round(rect.left() * sx + dx) - dx) / sx
    right = (round(rect.right() * sx + dx) - dx) / sx
    top = (round(rect.top() * sy + dy) - dy) / sy
    bottom = (round(rect.bottom() * sy + dy) - dy) / sy
    return QRectF(QPointF(left, top), QPointF(right, bottom))


# ── Shapes ──────────────────────────────────────────────────────────────
def _radii(radius) -> tuple[float, float, float, float]:
    if isinstance(radius, (tuple, list)):
        tl, tr, br, bl = radius
        return float(tl), float(tr), float(br), float(bl)
    r = float(radius)
    return r, r, r, r


def shape(rect: QRectF, radius) -> QPainterPath:
    """A rounded rectangle; `radius` is one number or (top-left, top-right,
    bottom-right, bottom-left)."""
    tl, tr, br, bl = _radii(radius)
    limit = min(rect.width(), rect.height()) / 2.0
    tl, tr, br, bl = (max(0.0, min(r, limit)) for r in (tl, tr, br, bl))
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    path = QPainterPath()
    path.moveTo(x + tl, y)
    path.lineTo(x + w - tr, y)
    if tr:
        path.arcTo(x + w - 2 * tr, y, 2 * tr, 2 * tr, 90, -90)
    path.lineTo(x + w, y + h - br)
    if br:
        path.arcTo(x + w - 2 * br, y + h - 2 * br, 2 * br, 2 * br, 0, -90)
    path.lineTo(x + bl, y + h)
    if bl:
        path.arcTo(x, y + h - 2 * bl, 2 * bl, 2 * bl, 270, -90)
    path.lineTo(x, y + tl)
    if tl:
        path.arcTo(x, y, 2 * tl, 2 * tl, 180, -90)
    path.closeSubpath()
    return path


def _inset(radius, by: float):
    return tuple(max(0.0, r - by) for r in _radii(radius))


def fill(p: QPainter, rect: QRectF, radius, color) -> None:
    p.setRenderHint(QPainter.Antialiasing, True)
    p.fillPath(shape(rect, radius), QColor(color))


def slab(p: QPainter, rect: QRectF, radius, face, *, edge=None, border: float = 0.0,
         lip: float = 0.0, lip_color=None, drop: float = 0.0) -> QRectF:
    """A piece with a hard lip. `rect` is the piece itself, border included;
    the lip hangs `lip` px below it in `lip_color` (the edge colour when not
    given); `drop` moves the piece down, as a pressed key does. Returns the
    face rectangle (inside the border), for the caller's content."""
    piece = snap_rect(p, QRectF(rect).translated(0, drop))
    lip = snap_len(p, lip) if lip > 0 else 0.0
    border = snap_len(p, border) if border > 0 else 0.0
    p.setRenderHint(QPainter.Antialiasing, True)
    if lip > 0:
        p.fillPath(shape(piece.translated(0, lip), radius),
                   QColor(lip_color if lip_color is not None else (edge or face)))
    if border > 0 and edge is not None:
        p.fillPath(shape(piece, radius), QColor(edge))
        inner = piece.adjusted(border, border, -border, -border)
        p.fillPath(shape(inner, _inset(radius, border)), QColor(face))
        return inner
    p.fillPath(shape(piece, radius), QColor(face))
    return piece


def dashed_outline(p: QPainter, rect: QRectF, radius, color, width: float = T.BORDER) -> None:
    """A 2 px dashed outline (the add key, an empty art window)."""
    w = snap_len(p, width)
    r = snap_rect(p, rect).adjusted(w / 2, w / 2, -w / 2, -w / 2)
    pen = QPen(QColor(color), w)
    pen.setDashPattern([T.DASH[0] / width, T.DASH[1] / width])
    pen.setCapStyle(Qt.FlatCap)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawPath(shape(r, _inset(radius, w / 2)))
    p.setPen(Qt.NoPen)


def focus_ring(p: QPainter, rect: QRectF, radius, color) -> None:
    """The 2 px keyboard-focus ring, 2 px clear of `rect`."""
    out = T.FOCUS_OFFSET + T.FOCUS_WIDTH / 2.0
    r = QRectF(rect).adjusted(-out, -out, out, out)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(QPen(QColor(color), T.FOCUS_WIDTH))
    p.setBrush(Qt.NoBrush)
    p.drawPath(shape(r, tuple(x + out if x else out for x in _radii(radius))))
    p.setPen(Qt.NoPen)


# ── The sheet's dot grid ────────────────────────────────────────────────
_dot_tiles: dict = {}


def _dot_tile(color: QColor, scale: float) -> QPixmap | None:
    size = T.DOT_GRID * scale
    if abs(size - round(size)) > 1e-6:
        return None
    key = (color.rgba(), round(scale * 1000))
    tile = _dot_tiles.get(key)
    if tile is None:
        n = int(round(size))
        img = QImage(n, n, QImage.Format_ARGB32_Premultiplied)
        img.fill(Qt.transparent)
        q = QPainter(img)
        q.setRenderHint(QPainter.Antialiasing, True)
        q.scale(scale, scale)
        _dot(q, T.DOT_GRID / 2.0, T.DOT_GRID / 2.0, color)
        q.end()
        tile = QPixmap.fromImage(img)
        tile.setDevicePixelRatio(scale)      # one cell is 20 logical px again
        _dot_tiles[key] = tile
    return tile


def _dot(p: QPainter, cx: float, cy: float, color: QColor) -> None:
    # The mock's dot is solid to 2 px and gone by 2.6 px; a disc at the
    # midpoint with its antialiased rim covers the same pixels.
    r = (T.DOT_RADIUS + T.DOT_FADE) / 2.0
    p.setPen(Qt.NoPen)
    p.setBrush(color)
    p.drawEllipse(QPointF(cx, cy), r, r)


def dot_grid(p: QPainter, rect: QRectF, color, origin: QPointF | None = None) -> None:
    """The white dot grid of the sheet: a dot at the centre of every 20 px
    cell, cells counted from `origin` (the surface's top-left)."""
    color = QColor(color)
    origin = origin or QPointF(0, 0)
    a = _axes(p)
    tile = _dot_tile(color, a[0]) if a is not None and abs(a[0] - a[2]) < 1e-6 else None
    p.save()
    p.setClipRect(rect, Qt.IntersectClip)
    if tile is not None:
        # Whole cells from the snapped origin: each tile lands on device
        # pixels, so it is copied, not resampled.
        g = T.DOT_GRID
        ox, oy = snap_x(p, origin.x()), snap_y(p, origin.y())
        i0 = math.floor((rect.left() - ox) / g)
        j0 = math.floor((rect.top() - oy) / g)
        i1 = math.ceil((rect.right() - ox) / g)
        j1 = math.ceil((rect.bottom() - oy) / g)
        p.drawTiledPixmap(QRectF(ox + i0 * g, oy + j0 * g, (i1 - i0) * g, (j1 - j0) * g), tile)
    else:
        p.setRenderHint(QPainter.Antialiasing, True)
        g = T.DOT_GRID
        i0 = math.floor((rect.left() - origin.x()) / g)
        i1 = math.ceil((rect.right() - origin.x()) / g)
        j0 = math.floor((rect.top() - origin.y()) / g)
        j1 = math.ceil((rect.bottom() - origin.y()) / g)
        for j in range(j0, j1 + 1):
            for i in range(i0, i1 + 1):
                _dot(p, origin.x() + i * g + g / 2.0, origin.y() + j * g + g / 2.0, color)
    p.restore()


# ── Rules ───────────────────────────────────────────────────────────────
def dashed_rule(p: QPainter, x1: float, x2: float, y: float, color,
                width: float = T.BORDER) -> None:
    """A horizontal 2 px dashed rule whose top edge is at `y`. Dashes and
    gaps are whole device pixels and the rule starts and ends on a dash."""
    color = QColor(color)
    a = _axes(p)
    dash, gap = T.DASH
    if a is None:
        pen = QPen(color, width)
        pen.setDashPattern([dash / width, gap / width])
        pen.setCapStyle(Qt.FlatCap)
        p.setPen(pen)
        p.drawLine(QPointF(x1, y + width / 2), QPointF(x2, y + width / 2))
        p.setPen(Qt.NoPen)
        return
    sx, dx, sy, dy = a
    left, right = round(x1 * sx + dx), round(x2 * sx + dx)
    top = round(y * sy + dy)
    thick = max(1, round(width * sy))
    d = max(1, round(dash * sx))
    span = right - left
    if span <= 0:
        return
    count = max(1, round((span + gap * sx) / ((dash + gap) * sx)))
    step = (span - d) / (count - 1) if count > 1 else 0.0
    if count == 1:
        d = span
    p.save()
    p.setRenderHint(QPainter.Antialiasing, False)
    y0, h = (top - dy) / sy, thick / sy
    for i in range(count):
        # Device pixels, mapped back: every dash is the same whole width.
        x0 = left + round(i * step)
        p.fillRect(QRectF((x0 - dx) / sx, y0, d / sx, h), color)
    p.restore()


def dotted_rule_v(p: QPainter, x: float, y1: float, y2: float, color,
                  width: float = 3.0) -> None:
    """A vertical dotted rule (the sub-rows' 3 px indent line): round dots
    one dot apart, the first at `y1`."""
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(color))
    w = snap_len(p, width)
    cx = snap_x(p, x) + w / 2.0
    span = y2 - y1
    if span < w:
        return
    count = max(1, int((span + w) // (2 * w)))
    step = (span - w) / (count - 1) if count > 1 else 0.0
    for i in range(count):
        cy = snap_y(p, y1 + i * step) + w / 2.0
        p.drawEllipse(QPointF(cx, cy), w / 2.0, w / 2.0)


# ── Text ────────────────────────────────────────────────────────────────
class Wrapped:
    """A paragraph laid out to a width with a fixed line height (the design
    gives line-height as a multiple of the size). Lay out, read `height`,
    then draw."""

    def __init__(self, text: str, font: QFont, line_height: float = 1.4,
                 max_lines: int = 0, anywhere: bool = False, center: bool = False):
        self.text = text or ""
        self.anywhere = anywhere            # break inside a word (a path)
        self.center = center                # each line centred in the width
        self.font = QFont(font)
        self.line_px = math.ceil(font.pixelSize() * line_height)
        self.max_lines = max_lines
        self._width = -1.0
        self._layout: QTextLayout | None = None
        self.height = 0
        self.natural_width = 0.0

    def set_text(self, text: str) -> None:
        self.text = text or ""
        self._width = -1.0

    def layout(self, width: float) -> int:
        """Break into lines for `width`; returns the height."""
        width = max(1.0, float(width))
        if width == self._width and self._layout is not None:
            return self.height
        self._width = width
        lay = QTextLayout(self.text, self.font)
        opt = QTextOption()
        opt.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere if self.anywhere
                        else QTextOption.WordWrap)
        if self.center:
            opt.setAlignment(Qt.AlignHCenter)
        lay.setTextOption(opt)
        lay.beginLayout()
        lines = 0
        widest = 0.0
        while True:
            line = lay.createLine()
            if not line.isValid():
                break
            line.setLineWidth(width)
            fm_gap = (self.line_px - line.height()) / 2.0
            line.setPosition(QPointF(0, lines * self.line_px + fm_gap))
            widest = max(widest, line.naturalTextWidth())
            lines += 1
            if self.max_lines and lines >= self.max_lines:
                break
        lay.endLayout()
        self._layout = lay
        self.height = lines * self.line_px if self.text else 0
        self.natural_width = widest
        return self.height

    def width_hint(self) -> float:
        """The text's width on one line."""
        return QFontMetricsF(self.font).horizontalAdvance(self.text)

    def draw(self, p: QPainter, x: float, y: float, color) -> None:
        if self._layout is None or not self.text:
            return
        p.setPen(QColor(color))
        self._layout.draw(p, QPointF(x, y))
        p.setPen(Qt.NoPen)


def text_line(p: QPainter, rect: QRectF, text: str, font: QFont, color,
              align=Qt.AlignLeft | Qt.AlignVCenter, elide: bool = True) -> None:
    """One line of text in `rect`, elided on the right when it does not fit."""
    p.setFont(font)
    p.setPen(QColor(color))
    if elide:
        fm = QFontMetricsF(font)
        if fm.horizontalAdvance(text) > rect.width():
            text = fm.elidedText(text, Qt.ElideRight, rect.width())
    p.drawText(rect, int(align) | Qt.TextSingleLine, text)
    p.setPen(Qt.NoPen)


def text_width(text: str, font: QFont) -> float:
    return QFontMetricsF(font).horizontalAdvance(text)


# ── Plates ──────────────────────────────────────────────────────────────
PLATE_PAD = (14, 3, 14, 5)          # left, top, right, bottom
PLATE_LINE = 1.15


def plate_size(text: str, font: QFont, pad=PLATE_PAD) -> QSizeF:
    """The untilted plate box for `text`."""
    w = text_width(text, font) + pad[0] + pad[2]
    h = math.ceil(font.pixelSize() * PLATE_LINE) + pad[1] + pad[3]
    return QSizeF(math.ceil(w), h)


def plate(p: QPainter, box: QRectF, text: str, font: QFont, bg, ink, lip_color, *,
          tilt: float = T.PLATE_TILT, scale: float = 1.0, opacity: float = 1.0,
          radius: float = T.R_PLATE, lip: float = T.LIP_PLATE, pad=PLATE_PAD) -> None:
    """A tilted title plate. `box` is where the untilted plate sits; the lip
    hangs below it and turns with it. `scale` and `tilt` are what the pop
    animation drives."""
    if opacity <= 0.0 or scale <= 0.0:
        return
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)
    p.setOpacity(p.opacity() * opacity)
    c = box.center()
    p.translate(c)
    p.rotate(tilt)
    p.scale(scale, scale)
    p.translate(-c)
    p.fillPath(shape(box.translated(0, lip), radius), QColor(lip_color))
    p.fillPath(shape(box, radius), QColor(bg))
    inner = box.adjusted(pad[0], pad[1], -pad[2], -pad[3])
    fm = QFontMetricsF(font)
    if fm.horizontalAdvance(text) > inner.width() + 0.5:
        text = fm.elidedText(text, Qt.ElideRight, inner.width())
    p.setFont(font)
    p.setPen(QColor(ink))
    p.drawText(inner, int(Qt.AlignLeft | Qt.AlignVCenter) | Qt.TextSingleLine, text)
    p.restore()


def plate_margins(box: QSizeF, tilt: float = T.PLATE_TILT, lip: float = T.LIP_PLATE,
                  overshoot: float = 1.06) -> tuple[int, int]:
    """Room a plate needs around its box (x, y on each side) so the tilt, the
    lip and the pop's overshoot stay inside its widget."""
    a = math.radians(abs(tilt) + 1.0)
    w, h = box.width() * overshoot, (box.height() + lip) * overshoot
    bw = w * math.cos(a) + h * math.sin(a)
    bh = w * math.sin(a) + h * math.cos(a)
    return (math.ceil((bw - box.width()) / 2.0) + 1,
            math.ceil((bh - box.height()) / 2.0) + lip + 1)


# ── Stickers ────────────────────────────────────────────────────────────
STICKER_BOX = (100, 104)
STICKER_EDGE = 2.5
STICKER_DROP = 3.0
STICKER_PAD = 4                     # room the edge takes around the head
STICKER_ORIGIN = (0.5, 0.92)        # the point a sticker turns and squashes about


def _tinted(image: QImage, color: QColor) -> QImage:
    out = QImage(image.size(), QImage.Format_ARGB32_Premultiplied)
    out.fill(Qt.transparent)
    q = QPainter(out)
    q.drawImage(0, 0, image)
    q.setCompositionMode(QPainter.CompositionMode_SourceIn)
    q.fillRect(out.rect(), color)
    q.end()
    return out


def silhouette(image: QImage, color) -> QImage:
    """`image`'s shape filled with one colour (a CC species mask as a head)."""
    return _tinted(image.convertToFormat(QImage.Format_ARGB32_Premultiplied), QColor(color))


def sticker_pixmap(head: QImage, edge, drop, dpr: float = 1.0, *,
                   crop: tuple[int, int, int, int] | None = None,
                   box: tuple[int, int] = STICKER_BOX) -> tuple[QPixmap, QSizeF]:
    """A toon head as a sticker: the head, a white edge all round it (its
    silhouette grown by 2.5 px) and a hard 3 px drop below. `crop` is the
    head's bounds in the source render (x, y, w, h); the head is scaled to
    fit `box`. Returns the pixmap, which carries STICKER_PAD px of room on
    every side, and the head's size in logical px."""
    if crop is not None:
        head = head.copy(*crop)
    head = head.convertToFormat(QImage.Format_ARGB32_Premultiplied)
    if head.isNull() or head.width() == 0 or head.height() == 0:
        return QPixmap(), QSizeF(0, 0)
    s = min(box[0] / head.width(), box[1] / head.height())
    w, h = head.width() * s, head.height() * s
    dw, dh = max(1, round(w * dpr)), max(1, round(h * dpr))
    scaled = head.scaled(dw, dh, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    pad = round(STICKER_PAD * dpr)
    drop_px = STICKER_DROP * dpr
    canvas = QImage(dw + 2 * pad, dh + 2 * pad + math.ceil(drop_px),
                    QImage.Format_ARGB32_Premultiplied)
    canvas.fill(Qt.transparent)
    q = QPainter(canvas)
    q.setRenderHint(QPainter.SmoothPixmapTransform, True)
    white = _tinted(scaled, QColor(edge))
    r = STICKER_EDGE * dpr
    steps = 24
    for i in range(steps):
        a = 2 * math.pi * i / steps
        q.drawImage(QPointF(pad + r * math.cos(a), pad + r * math.sin(a)), white)
    q.drawImage(QPointF(pad, pad), white)
    q.drawImage(QPointF(pad, pad), scaled)
    q.end()
    out = QImage(canvas.size(), QImage.Format_ARGB32_Premultiplied)
    out.fill(Qt.transparent)
    q = QPainter(out)
    q.drawImage(QPointF(0, drop_px), _tinted(canvas, QColor(drop)))
    q.drawImage(0, 0, canvas)
    q.end()
    pm = QPixmap.fromImage(out)
    pm.setDevicePixelRatio(dpr)
    return pm, QSizeF(w, h)


def sticker(p: QPainter, pm: QPixmap, head: QRectF, *, tilt: float = T.STICKER_TILT,
            sx: float = 1.0, sy: float = 1.0, dy: float = 0.0,
            opacity: float = 1.0) -> None:
    """Paint a sticker pixmap (from sticker_pixmap) with its head at `head`,
    turned about the point 50 % across and 92 % down the head."""
    if pm.isNull() or opacity <= 0.0:
        return
    p.save()
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    p.setOpacity(p.opacity() * opacity)
    ox = head.x() + head.width() * STICKER_ORIGIN[0]
    oy = head.y() + head.height() * STICKER_ORIGIN[1]
    p.translate(ox, oy)
    p.rotate(tilt)
    p.translate(0, dy)
    p.scale(sx, sy)
    p.translate(-ox, -oy)
    p.drawPixmap(QPointF(head.x() - STICKER_PAD, head.y() - STICKER_PAD), pm)
    p.restore()


WARNING_BOX = (104, 100)


def warning_sticker(p: QPainter, rect: QRectF, t: T.Tokens, *, tilt: float = T.STICKER_TILT,
                    sx: float = 1.0, sy: float = 1.0, dy: float = 0.0,
                    opacity: float = 1.0) -> None:
    """The Keep-Alive popup's warning triangle, in a 104 x 100 box at `rect`:
    orange over a 6 px lower lip, a white bar and dot."""
    if opacity <= 0.0:
        return
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setOpacity(p.opacity() * opacity)
    ox = rect.x() + rect.width() * STICKER_ORIGIN[0]
    oy = rect.y() + rect.height() * STICKER_ORIGIN[1]
    p.translate(ox, oy)
    p.rotate(tilt)
    p.translate(0, dy)
    p.scale(sx, sy)
    p.translate(-ox, -oy)
    p.translate(rect.topLeft())
    p.scale(rect.width() / WARNING_BOX[0], rect.height() / WARNING_BOX[1])
    tri = QPainterPath()
    tri.moveTo(52, 16)
    tri.lineTo(91, 82)
    tri.lineTo(13, 82)
    tri.closeSubpath()
    for offset, color in ((6, t.warn_edge), (0, t.warn)):
        pen = QPen(color, 14)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(color)
        p.drawPath(tri.translated(0, offset))
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#ffffff"))
    p.drawRoundedRect(QRectF(46.5, 33, 11, 29), 5.5, 5.5)
    p.drawEllipse(QPointF(52, 74), 6.5, 6.5)
    p.restore()
