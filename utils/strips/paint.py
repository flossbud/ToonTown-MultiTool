"""Painters for the strip's blocks, one set per look.

Everything is drawn in logical px at scale 1.0; the widget scales the
painter. A `tone` callable maps every colour on its way to the painter: the
identity normally, the dim filter for a disabled toon's Neon blocks.
"""
from __future__ import annotations

import math
from typing import Callable

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QImage,
                           QLinearGradient, QPainter, QPainterPath, QPen,
                           QPixmap, QPolygonF)

from utils import cc_race_assets
from utils.strips import glyphs, tokens
from utils.strips.tokens import StripStyle, dk, lt, tr

Tone = Callable[[QColor], QColor]


def identity(c: QColor) -> QColor:
    return c


WHITE = QColor("#ffffff")
HOVER_VEIL = tokens.rgba(255, 255, 255, 0.14)


# -- fonts ------------------------------------------------------------------

def strip_font(px: float, weight: int, families=tokens.FONT_FAMILIES) -> QFont:
    """A pixel-sized font. The strip paints its own text, so the app
    stylesheet's point size never applies to it."""
    f = QFont()
    f.setFamilies(list(families))
    f.setPixelSize(max(1, int(round(px))))
    f.setWeight(QFont.Weight(int(weight)))
    try:
        # A variable font (Inter ships as one) picks its weight from this
        # axis; a static family ignores it.
        f.setVariableAxis(QFont.Tag("wght"), float(weight))
    except (AttributeError, TypeError):
        pass
    # The painter is scaled to keep the strip true-size on the game window;
    # hinted metrics would not scale with it.
    f.setHintingPreference(QFont.PreferNoHinting)
    return f


def name_font(style: StripStyle) -> QFont:
    return strip_font(style.font_name_px, 700)


def measure_name(style: StripStyle, text: str) -> float:
    return QFontMetricsF(name_font(style)).horizontalAdvance(text or "")


# -- shapes -----------------------------------------------------------------

def rounded(rect: QRectF, radius: float) -> QPainterPath:
    path = QPainterPath()
    r = max(0.0, min(radius, rect.width() / 2.0, rect.height() / 2.0))
    path.addRoundedRect(rect, r, r)
    return path


def right_rounded(rect: QRectF, radius: float) -> QPainterPath:
    """Square on the left, rounded on the right: the name plate."""
    r = max(0.0, min(radius, rect.width() / 2.0, rect.height() / 2.0))
    path = QPainterPath()
    path.moveTo(rect.left(), rect.top())
    path.lineTo(rect.right() - r, rect.top())
    if r > 0:
        path.arcTo(QRectF(rect.right() - 2 * r, rect.top(), 2 * r, 2 * r), 90, -90)
    path.lineTo(rect.right(), rect.bottom() - r)
    if r > 0:
        path.arcTo(QRectF(rect.right() - 2 * r, rect.bottom() - 2 * r, 2 * r, 2 * r), 0, -90)
    path.lineTo(rect.left(), rect.bottom())
    path.closeSubpath()
    return path


def _toned_gradient(g: QLinearGradient, tone: Tone) -> QLinearGradient:
    out = QLinearGradient(g.start(), g.finalStop())
    for pos, colour in g.stops():
        out.setColorAt(pos, tone(colour))
    return out


def _border(p: QPainter, shape: Callable[[QRectF, float], QPainterPath],
            rect: QRectF, radius: float, width: float, colour: QColor,
            dashed: bool = False) -> None:
    """A CSS border: `width` px, entirely inside `rect`. The width is a
    whole number of device pixels, so on a scaled strip the inner edge is
    as sharp as the outer one."""
    width = tokens.snap(width, _device_scale(p))
    half = width / 2.0
    pen = QPen(colour, width)
    pen.setJoinStyle(Qt.MiterJoin)
    if dashed:
        pen.setCapStyle(Qt.FlatCap)
        pen.setDashPattern([2.0, 2.0])   # in pen widths
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawPath(shape(rect.adjusted(half, half, -half, -half), radius - half))


# Where a card sits against its anchor (popovers/placement.py has the same
# names); the caret is on the edge that faces the anchor.
CARD_BELOW, CARD_ABOVE, CARD_RIGHT_OF, CARD_LEFT_OF = "below", "above", "right-of", "left-of"
CARD_BESIDE = (CARD_RIGHT_OF, CARD_LEFT_OF)


def card_side(flipped: bool) -> str:
    return CARD_ABOVE if flipped else CARD_BELOW


def card_pads(side: str, margin: float, rise: float) -> tuple[float, float, float, float]:
    """(left, top, right, bottom) room around a card: `rise` (the caret's)
    on the edge facing the anchor, `margin` (the halo's) everywhere else."""
    return (rise if side == CARD_RIGHT_OF else margin,
            rise if side == CARD_BELOW else margin,
            rise if side == CARD_LEFT_OF else margin,
            rise if side == CARD_ABOVE else margin)


def caret_along(card: QRectF, at: float | None, side: str, inset: float,
                start_default: float | None = None) -> float:
    """Where along its edge the caret sits: `at` (the anchor's centre, from
    the widget's top-left) kept `inset` inside the card's corners; with no
    anchor yet, the edge's middle (or `start_default` px from its start)."""
    beside = side in CARD_BESIDE
    lo, hi = (card.top(), card.bottom()) if beside else (card.left(), card.right())
    if at is None:
        at = lo + start_default if start_default is not None else (lo + hi) / 2.0
    return max(lo + inset, min(at, hi - inset))


def caret_triangle(card: QRectF, at: float, half: float, side: str,
                   tip_in: float = 0.0, base_in: float = 0.0) -> QPolygonF:
    """The caret's outline, [tip, base end, base start]: the tip `half -
    tip_in` out from the card's edge at `at`, the base `base_in` inside
    the edge."""
    if side == CARD_ABOVE:
        e, d = card.bottom(), 1.0
    elif side == CARD_RIGHT_OF:
        e, d = card.left(), -1.0
    elif side == CARD_LEFT_OF:
        e, d = card.right(), 1.0
    else:
        e, d = card.top(), -1.0
    tip, base = e + d * (half - tip_in), e - d * base_in
    if side in CARD_BESIDE:
        return QPolygonF([QPointF(tip, at), QPointF(base, at + half), QPointF(base, at - half)])
    return QPolygonF([QPointF(at, tip), QPointF(at + half, base), QPointF(at - half, base)])


def paint_card_caret(p, card: QRectF, cx: float, colour, fill, size: float,
                     border: float, flipped) -> None:
    """The little rotated square that points from a card at its anchor: up
    from the top edge, down from the bottom edge when the card had to open
    above, or sideways from a side edge when it opened beside (`flipped` may
    be a side name; `cx` is then the caret's place along that edge)."""
    side = flipped if isinstance(flipped, str) else card_side(bool(flipped))
    half = size * 0.7071
    p.setPen(Qt.NoPen)
    p.setBrush(fill)
    p.drawPolygon(caret_triangle(card, cx, half, side, border * 0.5, border))
    ends = caret_triangle(card, cx, half, side, border * 0.5, border * 0.25)
    tip = ends[0]
    pen = QPen(QColor(colour), border)
    pen.setJoinStyle(Qt.MiterJoin)
    p.setPen(pen)
    p.drawLine(ends[2], tip)
    p.drawLine(tip, ends[1])


def path_region(path: QPainterPath, scale: float = 1.0):
    """The pixels a filled path covers, as a region (for window shapes)."""
    from PySide6.QtGui import QRegion, QTransform
    polygon = path.toFillPolygon(QTransform().scale(scale, scale)).toPolygon()
    return QRegion(polygon) if not polygon.isEmpty() else QRegion()


# -- glow -------------------------------------------------------------------

_GLOW_STEP = 0.5


def paint_glow(p: QPainter, rect: QRectF, radius: float, colour: QColor,
               blur: float, spread: float = 0.0) -> None:
    """The halo of `box-shadow: 0 0 <blur>px <colour>` around a rounded box.

    A CSS shadow is the box blurred by a Gaussian of sigma blur/2, so along a
    straight edge its strength d px outside the box is half the complementary
    error function of d/sigma. Painted as nested fills from the outside in,
    each adding just enough alpha to reach that profile: no blur pass, no
    cache, and the same pixels on every platform. The box itself is opaque
    and is painted afterwards, so nothing is drawn under it.
    """
    _falloff(p, rect, radius, colour, blur, spread, 0.0)


def _falloff(p: QPainter, rect: QRectF, radius: float, colour: QColor,
             blur: float, spread: float, inside: float) -> None:
    """The blurred edge of a rounded box, from 3 sigma outside it to
    `inside` px within it."""
    alpha = colour.alphaF()
    if alpha <= 0.0 or blur <= 0.0:
        return
    sigma = blur / 2.0
    reach = 3.0 * sigma
    steps = int(math.ceil(reach / _GLOW_STEP))
    inner = int(math.ceil(max(0.0, inside) / _GLOW_STEP))
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(Qt.NoPen)
    base = QColor(colour)
    covered = 0.0
    for i in range(steps, -inner, -1):
        d = i * _GLOW_STEP
        mid = d - _GLOW_STEP / 2.0
        target = alpha * 0.5 * math.erfc(mid / (sigma * math.sqrt(2.0)))
        if target <= covered:
            continue
        layer = 1.0 - (1.0 - target) / (1.0 - covered)
        covered = target
        if layer < 0.002:
            continue
        grow = d + spread
        box = rect.adjusted(-grow, -grow, grow, grow)
        if box.width() <= 0.0 or box.height() <= 0.0:
            break
        base.setAlphaF(layer)
        p.setBrush(base)
        p.drawPath(rounded(box, radius + grow))
    p.restore()


# -- drop shadow --------------------------------------------------------------
# So a block reads over any game background, bright sky included, each one
# casts `box-shadow: 0 2px 6px rgba(0,0,0,.45)`. It lies under the Neon halo,
# which is painted over it.

SHADOW_DY = 2.0
SHADOW_BLUR = 6.0
SHADOW_ALPHA = 0.45
# The thin separators cast less: `0 1px 2px`.
HAIRLINE_SHADOW = (1.0, 2.0, 0.40)
# A disabled toon's blocks keep their shadow, weaker.
SHADOW_DIMMED = 0.55
# The corner handle's square (strip_widget.HANDLE_SIZE) is rounded this much.
HANDLE_RADIUS = 3.0
# How far past a block a shadow reaches (3 sigma, plus the drop): the room a
# surface must leave around what it paints.
SHADOW_REACH = SHADOW_DY + 1.5 * SHADOW_BLUR


_shadow_tiles: dict[tuple, tuple] = {}


def _shadow_tile(width: float, height: float, radius: float, square_left: bool,
                 dy: float, blur: float, alpha: float, ds: float) -> tuple:
    """(pixmap, pad): the shadow of a `width` x `height` box, drawn once at
    device resolution with the box itself cut out; `pad` is the room around
    the box in design px."""
    key = (round(width * ds), round(height * ds), round(radius * ds, 2),
           square_left, dy, blur, round(alpha, 3), round(ds, 4))
    hit = _shadow_tiles.get(key)
    if hit is not None:
        return hit
    pad = tokens.snap_up(1.5 * blur + abs(dy) + 1.0, ds)
    image = QImage(max(1, int(math.ceil((width + 2 * pad) * ds))),
                   max(1, int(math.ceil((height + 2 * pad) * ds))),
                   QImage.Format_ARGB32_Premultiplied)
    image.fill(0)
    box = QRectF(pad, pad, width, height)
    shape = right_rounded(box, radius) if square_left else rounded(box, radius)
    outside = QPainterPath()
    outside.addRect(QRectF(0.0, 0.0, width + 2 * pad, height + 2 * pad))
    ip = QPainter(image)
    ip.setRenderHint(QPainter.Antialiasing, True)
    ip.scale(ds, ds)
    ip.setClipPath(outside.subtracted(shape))
    _falloff(ip, box.translated(0.0, dy), radius, tokens.rgba(0, 0, 0, alpha),
             blur, 0.0, abs(dy) + 1.0)
    ip.end()
    pixmap = QPixmap.fromImage(image)
    pixmap.setDevicePixelRatio(ds)
    if len(_shadow_tiles) > 128:
        _shadow_tiles.clear()
    _shadow_tiles[key] = (pixmap, pad)
    return pixmap, pad


def paint_drop_shadow(p: QPainter, rect: QRectF, radius: float,
                      strength: float = 1.0, dy: float = SHADOW_DY,
                      blur: float = SHADOW_BLUR, alpha: float = SHADOW_ALPHA,
                      square_left: bool = False) -> None:
    """The soft dark shadow of the rounded box `rect`, dropped `dy` px
    (`square_left` for the name plate's shape; a radius of half the width
    makes a disc).

    Like a CSS box-shadow it is never drawn under the box itself: the box's
    own outline is cut out of it, so a translucent block (the dashed "+", a
    dimmed Flat group) does not go muddy. Paint it before the block, and
    before the block's halo.

    The blur is built once per box size and scale and kept: a strip repaints
    on every hover and through every cross-fade, and a dozen blurs a frame
    would be most of the cost of painting it."""
    alpha *= max(0.0, min(1.0, strength))
    if alpha <= 0.0 or rect.width() <= 0.0 or rect.height() <= 0.0:
        return
    tile, pad = _shadow_tile(rect.width(), rect.height(), radius, square_left,
                             dy, blur, alpha, _device_scale(p))
    p.save()
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    p.drawPixmap(QPointF(rect.x() - pad, rect.y() - pad), tile)
    p.restore()


def _round_kind(kind: str) -> bool:
    """Blocks that are circles: the portrait, the home block, the emblems."""
    return kind in ("portrait", "home") or kind.startswith("web:")


def block_path(style: StripStyle, kind: str, rect: QRectF) -> QPainterPath:
    """The outline a strip block is filled to."""
    if _round_kind(kind):
        path = QPainterPath()
        path.addEllipse(rect)
        return path
    if kind == "name":
        return right_rounded(rect, style.radius)
    if kind == "sep":
        return rounded(rect, 1.0)
    return rounded(rect, style.radius)


def block_radius(style: StripStyle, kind: str, rect: QRectF) -> float:
    if _round_kind(kind):
        return rect.width() / 2.0
    return 1.0 if kind == "sep" else style.radius


# -- text -------------------------------------------------------------------

def _text(p: QPainter, rect: QRectF, text: str, font: QFont, colour: QColor,
          flags=Qt.AlignCenter) -> None:
    p.setFont(font)
    p.setPen(colour)
    p.drawText(rect, int(flags) | int(Qt.TextSingleLine), text)


def _text_shadow(p: QPainter, rect: QRectF, text: str, font: QFont, flags) -> None:
    """`text-shadow: 0 1px 3px rgba(0,0,0,.35)`: a soft dark copy one pixel
    down, built from a few faint offsets."""
    shade = tokens.rgba(0, 0, 0, 0.09)
    for dx, dy in ((0, 1), (-1, 1), (1, 1), (0, 0), (0, 2), (-1, 2), (1, 2)):
        _text(p, rect.translated(dx, dy), text, font, shade, flags)


# -- portrait content ---------------------------------------------------------

_silhouette_cache: dict[tuple, QPixmap] = {}


def tinted_silhouette(species: str | None, colour: str, device_px: int) -> QPixmap | None:
    """The race silhouette filled with `colour`, `device_px` square."""
    stem = cc_race_assets.asset_stem_for_species(species)
    if not stem or device_px <= 0:
        return None
    key = (stem, QColor(colour).name(), device_px)
    hit = _silhouette_cache.get(key)
    if hit is not None:
        return hit
    mask = cc_race_assets.load_race_pixmap(stem)
    if mask is None or mask.isNull():
        return None
    img = QImage(device_px, device_px, QImage.Format_ARGB32_Premultiplied)
    img.fill(0)
    ip = QPainter(img)
    ip.setRenderHint(QPainter.SmoothPixmapTransform, True)
    scaled = mask.scaled(device_px, device_px, Qt.KeepAspectRatio,
                         Qt.SmoothTransformation)
    ip.drawPixmap((device_px - scaled.width()) // 2,
                  (device_px - scaled.height()) // 2, scaled)
    ip.setCompositionMode(QPainter.CompositionMode_SourceIn)
    ip.fillRect(img.rect(), QColor(colour))
    ip.end()
    pm = QPixmap.fromImage(img)
    if len(_silhouette_cache) > 256:
        _silhouette_cache.clear()
    _silhouette_cache[key] = pm
    return pm


_dimmed_cache: dict[tuple, QPixmap] = {}


def dimmed_pixmap(pixmap: QPixmap, saturation: float, brightness: float) -> QPixmap:
    """A desaturated, darkened copy (the card dim filter), remembered per
    source pixmap: the filter walks every pixel and must not run per paint."""
    from utils.card_dim import dim_pixmap
    key = (pixmap.cacheKey(), round(saturation, 3), round(brightness, 3))
    hit = _dimmed_cache.get(key)
    if hit is None:
        hit = dim_pixmap(pixmap, saturation, brightness)
        if len(_dimmed_cache) > 64:
            _dimmed_cache.clear()
        _dimmed_cache[key] = hit
    return hit


def _device_scale(p: QPainter) -> float:
    t = p.deviceTransform()
    return max(0.1, math.hypot(t.m11(), t.m12()))


def _paint_portrait_content(p: QPainter, circle: QRectF, border: float,
                            species: str | None, sil_colour: str,
                            portrait: QPixmap | None, dimmed: bool,
                            frame: tuple = (1.0, 0.0, 0.0, 0.0)) -> None:
    if portrait is not None and not portrait.isNull():
        # The launcher's disc painter frames the render (zoom, offset,
        # rotation) exactly as the looks editor previews it. It works in
        # whole pixels of whatever space it is given, so it is handed device
        # pixels: the render stays sharp on a scaled or high-density strip.
        from utils.widgets.grandstand.look_paint import paint_look_disc
        zoom, off_x, off_y, rotate = (tuple(frame) + (1.0, 0.0, 0.0, 0.0))[:4]
        entry = {"portrait": {"transform": {
            "zoom": zoom, "offset_x": off_x, "offset_y": off_y, "rotate": rotate}}}
        ds = _device_scale(p)
        inner = circle.adjusted(border, border, -border, -border)
        if dimmed:
            # A disabled toon's identity goes neutral: grey and darker.
            portrait = dimmed_pixmap(portrait, 0.0, 0.6)
        p.save()
        p.scale(1.0 / ds, 1.0 / ds)
        paint_look_disc(
            p, QRectF(inner.x() * ds, inner.y() * ds, inner.width() * ds, inner.height() * ds),
            entry, fill_fallback=QColor(0, 0, 0, 0), accent_fallback=QColor(0, 0, 0, 0),
            ring_width=0, art=portrait, framed=True)
        p.restore()
        return
    size = float(round(circle.width() * 0.62))
    px = int(round(size * _device_scale(p)))
    pm = tinted_silhouette(species, sil_colour, px)
    if pm is None:
        return
    target = glyphs.centred_square(circle, size)
    p.save()
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    p.drawPixmap(target, pm, QRectF(pm.rect()))
    p.restore()


# -- the two looks ----------------------------------------------------------

class StripPainter:
    """Shared structure; the two subclasses hold the look."""

    style: StripStyle

    # Blocks whose halo is painted in a first pass, under every block.
    def glow_tool(self, p, rect, c, on, tone=identity): ...
    def glow_identity(self, p, portrait_rect, name_rect, accent, dimmed): ...
    def glow_separator(self, p, rect): ...
    def glow_home(self, p, rect, is_open): ...

    def tool(self, p, rect, kind, on, tone=identity, hover=False): ...
    def keyset(self, p, rect, number, active, tone=identity, hover=False): ...
    def add(self, p, rect, hidden_sets, tone=identity, hover=False): ...
    def portrait(self, p, rect, accent, species, pixmap, dimmed, frame=(1.0, 0.0, 0.0, 0.0)): ...
    def name(self, p, rect, text, accent, dimmed): ...
    def separator(self, p, rect): ...

    # -- shared pieces --

    def shadow(self, p: QPainter, kind: str, rect: QRectF,
               strength: float = 1.0) -> None:
        """The block's drop shadow: the same in both looks."""
        s = self.style
        if kind == "sep":
            dy, blur, alpha = HAIRLINE_SHADOW
            paint_drop_shadow(p, rect, 1.0, strength, dy, blur, alpha)
        else:
            paint_drop_shadow(p, rect, block_radius(s, kind, rect), strength,
                              square_left=kind == "name")

    def _glyph(self, p: QPainter, rect: QRectF, kind: str, colour: QColor) -> None:
        s = self.style
        if kind == "keep_alive":
            glyphs.paint_stopwatch(p, glyphs.centred_square(rect, s.glyph_stopwatch),
                                   colour)
        elif kind == "click_sync":
            glyphs.paint_mouse(p, glyphs.centred_square(rect, s.glyph_mouse), colour)
        elif kind == "instant_action":
            glyphs.paint_bolt(p, glyphs.centred_square(rect, s.glyph_bolt), colour)
        elif kind == "chat":
            glyphs.paint_bubble(p, glyphs.centred_square(rect, s.glyph_bubble), colour)
        elif kind == "add":
            glyphs.paint_plus(p, glyphs.centred_square(rect, s.glyph_plus), colour)

    def _number(self, p: QPainter, rect: QRectF, number: int, colour: QColor) -> None:
        _text(p, rect, str(number), strip_font(self.style.font_set_px, 800), colour)

    def _veil(self, p: QPainter, path: QPainterPath, hover: bool) -> None:
        if hover:
            p.fillPath(path, HOVER_VEIL)

    def _dot(self, p: QPainter, rect: QRectF, colour: QColor, tone: Tone) -> None:
        """6 px dot with a 1.5 px dark ring, 2 px in from the top right."""
        dot = QRectF(rect.right() - 2.0 - 6.0, rect.top() + 2.0, 6.0, 6.0)
        p.setPen(Qt.NoPen)
        p.setBrush(tone(tokens.rgba(0, 0, 0, 0.6)))
        p.drawEllipse(dot.adjusted(-1.5, -1.5, 1.5, 1.5))
        p.setBrush(tone(colour))
        p.drawEllipse(dot)

    def _hidden_dot(self, p: QPainter, rect: QRectF, tone: Tone) -> None:
        self._dot(p, rect, WHITE, tone)

    # -- the move grip --

    GRIP_DOT = 3.0
    GRIP_PITCH = 6.0        # dot to dot, both ways: 2 columns x 3 rows
    GRIP_DOTS = (0.62, 0.85)  # white, idle and under the pointer

    def grip_fill(self, p: QPainter, rect: QRectF) -> None:
        """The grip's pill: the strip's neutral control (the Add block's
        fill), without the Add block's dashed edge."""

    def grip(self, p: QPainter, rect: QRectF, hover: bool = False) -> None:
        """The move grip: a pill with six dots, casting the blocks' shadow."""
        p.save()
        p.setRenderHint(QPainter.Antialiasing, True)
        self.shadow(p, "grip", rect)
        self.grip_fill(p, rect)
        p.setPen(Qt.NoPen)
        p.setBrush(tokens.rgba(255, 255, 255, self.GRIP_DOTS[1 if hover else 0]))
        d, pitch = self.GRIP_DOT, self.GRIP_PITCH
        # Two across and three down in the upright pill; three across and
        # two down in the pill turned across (under a column).
        cols, rows = (3, 2) if rect.width() > rect.height() else (2, 3)
        left = rect.center().x() - ((cols - 1) * pitch + d) / 2.0
        top = rect.center().y() - ((rows - 1) * pitch + d) / 2.0
        for col in range(cols):
            for row in range(rows):
                p.drawEllipse(QRectF(left + col * pitch, top + row * pitch, d, d))
        p.restore()

    # -- the corner handle --

    HANDLE_DOT = 2.0
    HANDLE_PITCH = 3.0

    def resize_handle(self, p: QPainter, rect: QRectF, hover: bool = False) -> None:
        """The corner handle: a small square in the grip's fill with three
        dots in an L pointing at the corner it drags, casting the
        separators' light shadow (it sits in the strip's margin)."""
        p.save()
        p.setRenderHint(QPainter.Antialiasing, True)
        dy, blur, alpha = HAIRLINE_SHADOW
        paint_drop_shadow(p, rect, HANDLE_RADIUS, 1.0, dy, blur, alpha)
        self.handle_fill(p, rect)
        p.setPen(Qt.NoPen)
        p.setBrush(tokens.rgba(255, 255, 255, self.GRIP_DOTS[1 if hover else 0]))
        d, pitch = self.HANDLE_DOT, self.HANDLE_PITCH
        right = rect.center().x() + (pitch + d) / 2.0
        bottom = rect.center().y() + (pitch + d) / 2.0
        for dx, dy_ in ((0, 0), (1, 0), (0, 1)):
            p.drawEllipse(QRectF(right - d - dx * pitch, bottom - d - dy_ * pitch, d, d))
        p.restore()

    def handle_fill(self, p: QPainter, rect: QRectF) -> None:
        """The handle's square: the grip's fill, at the handle's radius."""

    def warning_dot(self, p: QPainter, rect: QRectF, tone: Tone = identity) -> None:
        """Marks a block whose feature is switched on but not working."""
        self._dot(p, rect, QColor(tokens.WARNING), tone)

    def home(self, p: QPainter, rect: QRectF, icon: QPixmap | None,
             is_open: bool, stopped: bool) -> None:
        """The app icon clipped to a circle: no border, no backing fill."""
        p.save()
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        if icon is not None and not icon.isNull():
            if stopped:
                icon = dimmed_pixmap(icon, 0.5, 0.7)    # grayscale(.5) brightness(.7)
            clip = QPainterPath()
            clip.addEllipse(rect)
            p.setClipPath(clip, Qt.IntersectClip)
            p.drawPixmap(rect, icon, QRectF(icon.rect()))
        p.restore()

    # -- web panel emblems (web panels handoff, section 1) --

    def glow_emblem(self, p, rect, is_open): ...

    def emblem_ring(self, p: QPainter, rect: QRectF) -> None:
        """The Open ring: 2 px outside the circle (a box-shadow spread)."""

    def emblem(self, p: QPainter, rect: QRectF, icon: QPixmap | None,
               state: str, hover: bool = False, spin: float = 0.0,
               open_: bool = False, grey: bool = False) -> None:
        """A site's emblem clipped to a circle, no border and no backing
        fill: its look (utils/webpanels/state.py B_*), grey while the site is
        not connected, and the Open ring while the docked window hangs under
        it, whatever the look. `spin` is the loading spinner's angle."""
        p.save()
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        circle = QPainterPath()
        circle.addEllipse(rect)
        if icon is not None and not icon.isNull():
            if grey or state == "not_connected":
                icon = dimmed_pixmap(icon, 0.0, 0.62)      # grayscale(1) brightness(.62)
            elif state == "loading":
                icon = dimmed_pixmap(icon, 1.0, 0.5)       # brightness(.5)
            p.save()
            p.setClipPath(circle, Qt.IntersectClip)
            p.drawPixmap(rect, icon, QRectF(icon.rect()))
            p.restore()
        else:
            p.fillPath(circle, QColor("#2e2e2e"))          # no image: still a button
        self._veil(p, circle, hover)
        if open_:
            self.emblem_ring(p, rect)
        if state == "loading":
            self._spinner(p, rect, spin)
        elif state == "needs_you":
            # 9 px amber dot, 2 px dark ring, 2 px past the top right.
            self._badge(p, QRectF(rect.right() + 2.0 - 9.0, rect.top() - 2.0, 9.0, 9.0),
                        QColor(tokens.WARNING))
        elif state == "popped_out":
            # 13 px brand-blue disc with an 8 px up-right arrow, 4 px past.
            badge = QRectF(rect.right() + 4.0 - 13.0, rect.top() - 4.0, 13.0, 13.0)
            self._badge(p, badge, QColor(tokens.BRAND_BLUE))
            self._out_arrow(p, glyphs.centred_square(badge, 8.0))
        p.restore()

    @staticmethod
    def _spinner(p: QPainter, rect: QRectF, angle: float) -> None:
        """A 2 px ring just inside the circle, white at 25 %, its top
        quarter solid white, turned `angle` degrees clockwise."""
        ring = rect.adjusted(1.0, 1.0, -1.0, -1.0)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(tokens.rgba(255, 255, 255, 0.25), 2.0))
        p.drawEllipse(ring)
        pen = QPen(WHITE, 2.0)
        pen.setCapStyle(Qt.FlatCap)
        p.setPen(pen)
        # Qt counts sixteenths of a degree, anticlockwise from three o'clock.
        p.drawArc(ring, int(round((45.0 - angle) * 16)), 90 * 16)

    @staticmethod
    def _badge(p: QPainter, dot: QRectF, colour: QColor) -> None:
        p.setPen(Qt.NoPen)
        p.setBrush(tokens.rgba(0, 0, 0, 0.75))
        p.drawEllipse(dot.adjusted(-2.0, -2.0, 2.0, 2.0))
        p.setBrush(colour)
        p.drawEllipse(dot)

    @staticmethod
    def _out_arrow(p: QPainter, box: QRectF) -> None:
        """The arrow leaving up and to the right: M9 5h10v10, 19,5 to 6,18
        in a 24 box, 2.3 stroke."""
        k = box.width() / 24.0
        pen = QPen(WHITE, 2.3 * k)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)

        def at(x, y):
            return QPointF(box.x() + x * k, box.y() + y * k)

        p.drawPolyline(QPolygonF([at(9, 5), at(19, 5), at(19, 15)]))
        p.drawLine(at(19, 5), at(6, 18))

    @staticmethod
    def tool_colour(kind: str) -> str:
        if kind == "keep_alive":
            return tokens.KEEP_ALIVE
        if kind == "click_sync":
            return tokens.CLICK_SYNC
        if kind == "chat":
            return tokens.CHAT
        return tokens.INSTANT_ACTION


class NeonPainter(StripPainter):
    """Every block is a sign that is lit or unlit."""

    style = tokens.NEON_STYLE

    # -- glows --

    def glow_tool(self, p, rect, c, on, tone=identity):
        if on:
            paint_glow(p, rect, self.style.radius, tone(tr(c, 45)), 8.0)

    def glow_identity(self, p, portrait_rect, name_rect, accent, dimmed):
        if dimmed:
            return
        if name_rect is not None:
            paint_glow(p, name_rect, self.style.radius, tr(accent, 40), 8.0)
        paint_glow(p, portrait_rect, portrait_rect.width() / 2.0, tr(accent, 50), 9.0)

    def glow_separator(self, p, rect):
        paint_glow(p, rect, 1.0, tokens.rgba(255, 255, 255, 0.4), 4.0)

    def glow_home(self, p, rect, is_open):
        r = rect.width() / 2.0
        if is_open:
            paint_glow(p, rect, r, tr(tokens.BRAND_BLUE, 55), 10.0)
        else:
            paint_glow(p, rect, r, tr(tokens.BRAND_BLUE, 45), 8.0)

    def glow_emblem(self, p, rect, is_open):
        # Open: `0 0 10px rgba(0,119,255,.55)` under the ring. Idle: none.
        if is_open:
            paint_glow(p, rect, rect.width() / 2.0, tr(tokens.BRAND_BLUE, 55), 10.0)

    def emblem_ring(self, p, rect):
        p.setPen(QPen(QColor(lt(tokens.BRAND_BLUE, 62)), 2.0))   # #61abff
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(rect.adjusted(-1.0, -1.0, 1.0, 1.0))

    # -- blocks --

    def _sign(self, p: QPainter, rect: QRectF, c: str, lit: bool, tone: Tone) -> QColor:
        """Fill and border of a lit or unlit sign; returns the glyph colour."""
        s = self.style
        path = rounded(rect, s.radius)
        p.setRenderHint(QPainter.Antialiasing, True)
        if lit:
            p.fillPath(path, tone(QColor(c)))
            _border(p, rounded, rect, s.radius, 2.0, tone(QColor(lt(c, 62))))
            return tone(WHITE)
        p.fillPath(path, QBrush(_toned_gradient(tokens.body_gradient(rect, c), tone)))
        _border(p, rounded, rect, s.radius, 2.0, tone(tr(c, 60)))
        return tone(QColor(lt(c, 55)))

    def tool(self, p, rect, kind, on, tone=identity, hover=False):
        ink = self._sign(p, rect, self.tool_colour(kind), on, tone)
        self._veil(p, rounded(rect, self.style.radius), hover)
        self._glyph(p, rect, kind, ink)

    def keyset(self, p, rect, number, active, tone=identity, hover=False):
        ink = self._sign(p, rect, tokens.set_color(number), active, tone)
        self._veil(p, rounded(rect, self.style.radius), hover)
        self._number(p, rect, number, ink)

    def grip_fill(self, p, rect):
        s = self.style
        p.fillPath(rounded(rect, s.radius), tokens.rgba(0, 0, 0, 0.45))
        _border(p, rounded, rect, s.radius, 1.5, tokens.rgba(255, 255, 255, 0.45))

    def handle_fill(self, p, rect):
        p.fillPath(rounded(rect, HANDLE_RADIUS), tokens.rgba(0, 0, 0, 0.55))
        _border(p, rounded, rect, HANDLE_RADIUS, 1.0, tokens.rgba(255, 255, 255, 0.45))

    def add(self, p, rect, hidden_sets, tone=identity, hover=False):
        s = self.style
        path = rounded(rect, s.radius)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.fillPath(path, tone(tokens.rgba(0, 0, 0, 0.45)))
        _border(p, rounded, rect, s.radius, 1.5,
                tone(tokens.rgba(255, 255, 255, 0.45)), dashed=True)
        self._veil(p, path, hover)
        self._glyph(p, rect, "add", tone(WHITE))
        if hidden_sets:
            self._hidden_dot(p, rect, tone)

    def portrait(self, p, rect, accent, species, pixmap, dimmed,
                 frame=(1.0, 0.0, 0.0, 0.0)):
        s = self.style
        p.setRenderHint(QPainter.Antialiasing, True)
        circle = QPainterPath()
        circle.addEllipse(rect)
        if dimmed:
            p.fillPath(circle, QColor("#222222"))
            edge, sil = QColor("#555555"), "#777777"
        else:
            p.fillPath(circle, QBrush(tokens.body_gradient(rect, accent)))
            edge, sil = QColor(accent), lt(accent, 50)
        _paint_portrait_content(p, rect, s.portrait_border, species, sil, pixmap,
                                dimmed, frame)
        half = s.portrait_border / 2.0
        p.setPen(QPen(edge, s.portrait_border))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(rect.adjusted(half, half, -half, -half))

    def name(self, p, rect, text, accent, dimmed):
        s = self.style
        p.setRenderHint(QPainter.Antialiasing, True)
        path = right_rounded(rect, s.radius)
        if dimmed:
            p.fillPath(path, QColor("#222222"))
            edge = QColor("#555555")
        else:
            p.fillPath(path, QBrush(tokens.body_gradient(rect, accent)))
            edge = QColor(accent)
        _border(p, right_rounded, rect, s.radius, s.name_border, edge)
        area = rect.adjusted(s.name_border + s.name_pad_left, 0,
                             -(s.name_border + s.name_pad_right), 0)
        flags = Qt.AlignLeft | Qt.AlignVCenter
        font = name_font(s)
        _text_shadow(p, area, text, font, flags)
        _text(p, area, text, font, WHITE, flags)

    def separator(self, p, rect):
        p.setRenderHint(QPainter.Antialiasing, True)
        p.fillPath(rounded(rect, 1.0), WHITE)

    def home(self, p, rect, icon, is_open, stopped):
        super().home(p, rect, icon, is_open, stopped)
        if is_open:
            # box-shadow spread: a 2 px ring OUTSIDE the circle.
            p.save()
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setPen(QPen(QColor(lt(tokens.BRAND_BLUE, 62)), 2.0))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(rect.adjusted(-1.0, -1.0, 1.0, 1.0))
            p.restore()


class FlatPainter(StripPainter):
    """Solid fills. No borders or glows anywhere; the drop shadow every
    block casts is the one thing drawn outside a block."""

    style = tokens.FLAT_STYLE

    def glow_tool(self, p, rect, c, on, tone=identity):
        return

    def glow_identity(self, p, portrait_rect, name_rect, accent, dimmed):
        return

    def glow_separator(self, p, rect):
        return

    def glow_home(self, p, rect, is_open):
        return

    def glow_emblem(self, p, rect, is_open):
        return

    def emblem_ring(self, p, rect):
        p.setPen(QPen(WHITE, 2.0))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(rect.adjusted(-1.0, -1.0, 1.0, 1.0))

    def tool(self, p, rect, kind, on, tone=identity, hover=False):
        c = self.tool_colour(kind)
        path = rounded(rect, self.style.radius)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.fillPath(path, QColor(c if on else dk(c, 30)))
        self._veil(p, path, hover)
        if on and kind == "chat":
            # The neutral grey is light: white would barely show on it.
            ink = QColor(tokens.POPOVER_BASE)
        else:
            ink = WHITE if on else tokens.rgba(255, 255, 255, 0.5)
        self._glyph(p, rect, kind, ink)

    def keyset(self, p, rect, number, active, tone=identity, hover=False):
        c = tokens.set_color(number)
        s = self.style
        path = rounded(rect, s.radius)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.fillPath(path, QColor(c if active else dk(c, 46)))
        self._veil(p, path, hover)
        if active:
            _border(p, rounded, rect, s.radius, 2.0, WHITE)   # inset ring
        self._number(p, rect, number,
                     WHITE if active else tokens.rgba(255, 255, 255, 0.72))

    def grip_fill(self, p, rect):
        p.fillPath(rounded(rect, self.style.radius), QColor("#2e2e2e"))

    def handle_fill(self, p, rect):
        p.fillPath(rounded(rect, HANDLE_RADIUS), QColor("#2e2e2e"))

    def add(self, p, rect, hidden_sets, tone=identity, hover=False):
        path = rounded(rect, self.style.radius)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.fillPath(path, QColor("#2e2e2e"))
        self._veil(p, path, hover)
        self._glyph(p, rect, "add", WHITE)
        if hidden_sets:
            self._hidden_dot(p, rect, identity)

    def portrait(self, p, rect, accent, species, pixmap, dimmed,
                 frame=(1.0, 0.0, 0.0, 0.0)):
        s = self.style
        p.setRenderHint(QPainter.Antialiasing, True)
        circle = QPainterPath()
        circle.addEllipse(rect)
        if dimmed:
            p.fillPath(circle, QColor("#777777"))
            edge, sil = QColor("#4a4a4a"), "#2a2a2a"
        else:
            p.fillPath(circle, QColor(lt(accent, 55)))
            edge, sil = QColor(accent), dk(accent, 42)
        _paint_portrait_content(p, rect, s.portrait_border, species, sil, pixmap,
                                dimmed, frame)
        half = s.portrait_border / 2.0
        p.setPen(QPen(edge, s.portrait_border))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(rect.adjusted(half, half, -half, -half))

    def name(self, p, rect, text, accent, dimmed):
        s = self.style
        p.setRenderHint(QPainter.Antialiasing, True)
        p.fillPath(right_rounded(rect, s.radius),
                   QColor("#4a4a4a" if dimmed else accent))
        area = rect.adjusted(s.name_pad_left, 0, -s.name_pad_right, 0)
        _text(p, area, text, name_font(s), WHITE, Qt.AlignLeft | Qt.AlignVCenter)

    def separator(self, p, rect):
        p.setRenderHint(QPainter.Antialiasing, True)
        p.fillPath(rounded(rect, 1.0), tokens.rgba(255, 255, 255, 0.8))

    def home(self, p, rect, icon, is_open, stopped):
        super().home(p, rect, icon, is_open, stopped)
        if is_open:
            p.save()
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setPen(QPen(WHITE, 2.0))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(rect.adjusted(-1.0, -1.0, 1.0, 1.0))
            p.restore()


def painter_for(style: StripStyle) -> StripPainter:
    """The painter of a look. `style` may be that look's metrics snapped to
    a device grid (tokens.snapped_style): the painter draws with what it is
    given."""
    painter = NeonPainter() if style.is_neon else FlatPainter()
    painter.style = style
    return painter


def paint_number_block(p: QPainter, rect: QRectF, number: int, lit: bool,
                       look: str = tokens.NEON, glow: bool = True,
                       hover: bool = False, shadow: bool = False) -> None:
    """One numbered keyset block on its own, for anything that shows keysets
    the way the strip does (no StripWidget needed).

    `rect` is the block (28 px square in Neon, 26 in Flat, in the painter's
    units). `lit` is the active state. Neon draws a halo around a lit block
    unless `glow` is False; leave about 12 px free around the block for it.
    `shadow` adds the drop shadow a block casts on a strip, for a block
    drawn over something other than a panel of its own.
    """
    painter = painter_for(tokens.style_for(look))
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)
    if shadow:
        painter.shadow(p, "keyset", rect)
    if glow:
        painter.glow_tool(p, rect, tokens.set_color(number), lit)
    painter.keyset(p, rect, number, lit, identity, hover)
    p.restore()
