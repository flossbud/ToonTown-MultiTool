"""Painting for the extras chooser: colours, the badge, glyphs, tags, the
switch, and greying a picture for an extra that is off.

Values from docs/design/design_handoff_feature_chooser (README sections 3-7).
The glyphs are drawn on a 24-unit grid like the strips' (utils/strips/glyphs),
whose stopwatch and bolt the badges reuse.
"""
from __future__ import annotations

import os
from functools import lru_cache

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import (
    QBrush, QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen,
    QPixmap,
)

from utils.rollcall import fonts as F
from utils.rollcall.fonts import asset_path
from utils.strips import glyphs as strip_glyphs
from utils.theme_manager import get_theme_colors

GOLD = QColor("#d4a017")
GOLD_LIGHT = QColor("#e8c14d")
GOLD_INK = QColor("#231a04")
FOCUS = QColor("#3399ff")
GEAR_GREEN = QColor("#3da343")
STAGE_BLUE = QColor("#1d4a7a")
PICTURE_BG = QColor("#0b0d12")


def rgba(r: int, g: int, b: int, a: float) -> QColor:
    c = QColor(r, g, b)
    c.setAlphaF(max(0.0, min(1.0, a)))
    return c


def mix(a, b, amount_a: float) -> QColor:
    """CSS color-mix(in srgb, a amount_a, b)."""
    a, b = QColor(a), QColor(b)
    t = max(0.0, min(1.0, amount_a))
    return QColor.fromRgbF(a.redF() * t + b.redF() * (1 - t),
                           a.greenF() * t + b.greenF() * (1 - t),
                           a.blueF() * t + b.blueF() * (1 - t),
                           a.alphaF() * t + b.alphaF() * (1 - t))


def with_alpha(color, alpha: float) -> QColor:
    c = QColor(color)
    c.setAlphaF(max(0.0, min(1.0, alpha)))
    return c


def css_color(value: str) -> QColor:
    """'#rrggbb' or 'rgba(r,g,b,a)' from the theme tables."""
    value = value.strip()
    if value.startswith("rgba"):
        parts = [p.strip() for p in value[value.index("(") + 1:value.index(")")].split(",")]
        return rgba(int(parts[0]), int(parts[1]), int(parts[2]), float(parts[3]))
    return QColor(value)


# ── Theme ──────────────────────────────────────────────────────────────────

def theme(is_dark: bool) -> dict:
    """The chooser column's and footer's colours (README section 4, 7; the
    host column is the stage in both themes)."""
    pal = get_theme_colors(is_dark)
    t = {
        "bg": css_color(pal["bg_app"]),
        "card": css_color(pal["bg_card"]),
        "border": css_color(pal["border_card"]),
        "border_hover": css_color(pal["border_light"]),
        "text": css_color(pal["text_primary"]),
        "text2": css_color(pal["text_secondary"]),
        "muted": css_color(pal["text_muted"]),
        "deep": QColor("#111111") if is_dark else css_color(pal["sidebar_bg"]),
        "deep_border": css_color(pal["border_muted"]),
        "border_light": css_color(pal["border_light"]),
    }
    if is_dark:
        t.update(note=GOLD_LIGHT, ttr_fill=rgba(74, 143, 231, 0.22),
                 ttr_text=QColor("#9fc9f5"), off_fill=rgba(0, 0, 0, 0.35),
                 off_border=rgba(255, 255, 255, 0.16), on_end=rgba(0, 0, 0, 0.20),
                 on_amount=0.28, ghost_hover=rgba(255, 255, 255, 0.06))
    else:
        # The dark values on a white card: the gold note and pale blue tag
        # read at about 1.5:1, so the bubble's own darker gold and a deeper
        # blue stand in; the off switch is a slate tint.
        t.update(note=QColor("#8a5a00"), ttr_fill=rgba(74, 143, 231, 0.16),
                 ttr_text=QColor("#1f5fb8"), off_fill=rgba(15, 23, 42, 0.16),
                 off_border=rgba(15, 23, 42, 0.14), on_end=rgba(255, 255, 255, 0.0),
                 on_amount=0.22, ghost_hover=rgba(15, 23, 42, 0.06))
    return t


# ── Fonts (the Roll Call faces: Fredoka for display, Inter for UI) ─────────

def display(px: float):
    return F.display(px)


def ui(px: float, weight: int = 400, spacing: float = 0.0):
    return F.ui(px, weight, spacing)


def mono(px: float, weight: int = 500):
    return F.mono(px, weight)


# ── Images ─────────────────────────────────────────────────────────────────

def extras_asset(name: str) -> str:
    return asset_path(os.path.join("extras", name))


@lru_cache(maxsize=32)
def asset_image(path: str) -> QImage:
    return QImage(path)


def greyed(image: QImage, saturation: float, brightness: float) -> QImage:
    """CSS saturate(s) brightness(b): the image mixed toward its own grey by
    1 - s, then darkened. Alpha is kept."""
    if image.isNull():
        return image
    src = image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
    grey = src.convertToFormat(QImage.Format_Grayscale8).convertToFormat(
        QImage.Format_ARGB32_Premultiplied)
    out = QImage(src.size(), QImage.Format_ARGB32_Premultiplied)
    out.setDevicePixelRatio(image.devicePixelRatio())
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.drawImage(0, 0, grey)
    p.setOpacity(max(0.0, min(1.0, saturation)))
    p.drawImage(0, 0, src)
    p.setOpacity(1.0)
    # Keep the source's alpha: grey has none of its own.
    p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
    p.drawImage(0, 0, src)
    p.setCompositionMode(QPainter.CompositionMode_SourceAtop)
    p.fillRect(out.rect(), rgba(0, 0, 0, 1.0 - brightness))
    p.end()
    return out


# ── Glyphs (24-unit grid, white, stroke 2.2) ───────────────────────────────

# The design's own glyphs (index.html), drawn through QtSvg at any size.
_SVG = {
    "pointer": '<path d="M5 3l14 7-6 2-2 6z"/>',
    "tiles": ('<rect x="3" y="4" width="8" height="16" rx="1.5"/>'
              '<rect x="13" y="4" width="8" height="7" rx="1.5"/>'
              '<rect x="13" y="13" width="8" height="7" rx="1.5"/>'),
    "gear": ('<circle cx="12" cy="12" r="3.1"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 '
             '1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 '
             '1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 '
             '0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-'
             '1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 '
             '1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06A1.65 1.65 0 0 0 9 '
             '4.6a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 '
             '1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06A1.65 1.65 0 '
             '0 0 19.4 9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 '
             '0-1.51 1z"/>'),
    "lock": '<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
}


@lru_cache(maxsize=32)
def _svg_renderer(name: str, color: str):
    from PySide6.QtCore import QByteArray
    from PySide6.QtSvg import QSvgRenderer
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
           f'stroke="{color}" stroke-width="2.2" stroke-linecap="round" '
           f'stroke-linejoin="round">{_SVG[name]}</svg>')
    return QSvgRenderer(QByteArray(svg.encode()))


def paint_svg(p: QPainter, name: str, rect: QRectF, color) -> None:
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    _svg_renderer(name, QColor(color).name(QColor.HexRgb)).render(p, rect)
    p.restore()


def paint_glyph(p: QPainter, name: str, rect: QRectF, color) -> None:
    if name == "stopwatch":
        strip_glyphs.paint_stopwatch(p, rect, color)
    elif name == "bolt":
        strip_glyphs.paint_bolt(p, rect, color)
    elif name in _SVG:
        paint_svg(p, name, rect, color)
    elif name == "plus":
        strip_glyphs.paint_plus(p, rect, color)


# ── The badge (README section 4: the Settings v2 portrait badge) ──────────

def badge_image(glyph: str, colour: str, size: int, dpr: float, on: bool) -> QImage:
    """A 44 px circle: 3 px rgba(0,0,0,.28) ring, a 145 degree gradient from
    the colour mixed 88 % with white to the colour mixed 72 % with black, a
    20 px white glyph; a site's emblem fills the circle. Off: saturation 15 %,
    brightness 75 %."""
    return _badge(glyph, colour, size, round(dpr, 3), bool(on))


@lru_cache(maxsize=64)
def _badge(glyph: str, colour: str, size: int, dpr: float, on: bool) -> QImage:
    side = max(1, int(round(size * dpr)))
    img = QImage(side, side, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    img.setDevicePixelRatio(dpr)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    s = float(size)
    circle = QPainterPath()
    circle.addEllipse(QRectF(0, 0, s, s))
    p.setClipPath(circle)
    if glyph.startswith("emblem:"):
        emblem = asset_image(asset_path(glyph.split(":", 1)[1]))
        p.fillRect(QRectF(0, 0, s, s), QColor(colour))
        if not emblem.isNull():
            p.drawImage(QRectF(0, 0, s, s), emblem)
    else:
        # 145deg: towards the bottom right, a little past the diagonal.
        import math
        a = math.radians(145 - 90)
        dx, dy = math.cos(a) * s / 2, math.sin(a) * s / 2
        grad = QLinearGradient(s / 2 - dx, s / 2 - dy, s / 2 + dx, s / 2 + dy)
        grad.setColorAt(0.0, mix(colour, "#ffffff", 0.88))
        grad.setColorAt(1.0, mix(colour, "#000000", 0.72))
        p.fillRect(QRectF(0, 0, s, s), QBrush(grad))
        g = s * 20.0 / 44.0
        paint_glyph(p, glyph, QRectF((s - g) / 2, (s - g) / 2, g, g), QColor("#ffffff"))
    p.setClipping(False)
    ring = 3.0 * s / 44.0
    p.setPen(QPen(rgba(0, 0, 0, 0.28), ring))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(QRectF(ring / 2, ring / 2, s - ring, s - ring))
    p.end()
    return img if on else greyed(img, 0.15, 0.75)


# ── Tags (Inter 800 9.5 px, uppercase, .06em, padding 2/6, radius 99) ─────

TAG_FONT_PX = 9.5


def tag_font():
    return ui(TAG_FONT_PX, 800, TAG_FONT_PX * 0.06)


def tag_size(text: str) -> tuple[float, float]:
    from PySide6.QtGui import QFontMetricsF
    fm = QFontMetricsF(tag_font())
    return fm.horizontalAdvance(text.upper()) + 12.0, fm.height() + 4.0


def paint_tag(p: QPainter, x: float, y: float, text: str, fill, ink) -> QRectF:
    w, h = tag_size(text)
    rect = QRectF(x, y, w, h)
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(fill))
    p.drawRoundedRect(rect, h / 2, h / 2)
    p.setFont(tag_font())
    p.setPen(QColor(ink))
    p.drawText(rect, int(Qt.AlignCenter), text.upper())
    p.restore()
    return rect


# ── The switch (44 x 24, knob 18 at 2 px inset) ────────────────────────────

SWITCH_W, SWITCH_H, KNOB = 44.0, 24.0, 18.0


def paint_switch(p: QPainter, rect: QRectF, t: float, colour, th: dict) -> None:
    """t: 0 off .. 1 on (the 160 ms slide)."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    on = QColor(colour)
    fill = mix(on, th["off_fill"], t) if t > 0 else th["off_fill"]
    border = mix(mix(on, "#ffffff", 0.60), th["off_border"], t)
    if t > 0.01:
        # The soft glow: 0 0 12px colour at 40 %.
        glow = with_alpha(on, 0.40 * t)
        for i, a in enumerate((0.10, 0.07, 0.04)):
            p.setPen(Qt.NoPen)
            p.setBrush(with_alpha(glow, a * t * 2.5))
            grow = 3.0 * (i + 1)
            r = rect.adjusted(-grow, -grow, grow, grow)
            p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
    p.setBrush(fill)
    p.setPen(QPen(border, 1.0))
    inner = rect.adjusted(0.5, 0.5, -0.5, -0.5)
    p.drawRoundedRect(inner, inner.height() / 2, inner.height() / 2)
    x = rect.x() + 2.0 + 20.0 * t
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#ffffff"))
    p.drawEllipse(QRectF(x, rect.y() + (rect.height() - KNOB) / 2, KNOB, KNOB))
    p.restore()


def paint_note_dot(p: QPainter, x: float, cy: float, color) -> None:
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(color))
    p.drawEllipse(QRectF(x, cy - 3.0, 6.0, 6.0))
    p.restore()


def pixmap_from(image: QImage) -> QPixmap:
    pm = QPixmap.fromImage(image)
    pm.setDevicePixelRatio(image.devicePixelRatio())
    return pm
