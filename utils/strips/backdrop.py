"""What is drawn behind a strip's blocks: the float_strip_backdrop setting.

none    nothing, as the strips always were: each block casts its own drop
        shadow and the game shows between them.
shadow  a soft dark glow behind the whole row, so the row reads as one thing
        over a bright scene. Paint only: the gaps still pass clicks to the
        game.
solid   one rounded bar behind the row and the grip's room, a few px of
        padding round them, at the player's opacity. The bar takes the clicks
        on it and does nothing with them: a player cannot see what is behind
        it, so a click through it would land on something unseen in the game.
blur    not drawn anywhere yet; see available().

Everything is painted in the strip's row-local design px (the painter scaled
by the strip's scale and moved past its margin), inside the margin the strip
already leaves round its row for halos and shadows (strip_widget.MARGIN), so
no backdrop changes the strip's size or where its row sits.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap

from utils import settings_keys as sk
from utils.strips import paint, tokens

NONE = sk.FLOAT_STRIP_BACKDROP_NONE
SHADOW = sk.FLOAT_STRIP_BACKDROP_SHADOW
SOLID = sk.FLOAT_STRIP_BACKDROP_SOLID
BLUR = sk.FLOAT_STRIP_BACKDROP_BLUR

# The solid bar: this far round the row and the grip's room, its corners
# concentric with the blocks' (block radius + padding).
SOLID_PAD = 4.0
# Its colour per look: Neon near-black; Flat a step darker than the Flat
# neutral blocks (#2e2e2e: the Add block, the grip) so those still read on it.
SOLID_NEON = "#0b0c10"
SOLID_FLAT = "#1c1c1c"
# Neon outlines everything: the bar gets a faint one.
SOLID_NEON_EDGE = (255, 255, 255, 0.10)

# The shadow: a blurred dark box the size of the row (pulled in by INSET).
# Its 3 sigma tail (1.5 x blur) ends GLOW_REACH past the row, inside the
# strip's 14 px margin: nothing is cut off at the window's edge. At the
# row's edge it is half strength, so the row reads as one dark band.
GLOW_ALPHA = 0.50
GLOW_BLUR = 9.0
GLOW_INSET = 0.0
GLOW_REACH = 1.5 * GLOW_BLUR - GLOW_INSET


def available() -> tuple[str, ...]:
    """The backgrounds this platform can draw, in the order Settings shows
    them. Blur is in none of them yet. What each platform would need:

    - Windows 10/11: DWM blur behind the strip's own window
      (SetWindowCompositionAttribute ACCENT_ENABLE_BLURBEHIND, undocumented,
      or DwmSetWindowAttribute DWMWA_SYSTEMBACKDROP_TYPE on Windows 11 22H2+,
      which blurs the window's whole rectangle, not a rounded bar).
    - macOS: an NSVisualEffectView under the strip's content view, masked to
      the bar's shape (maskImage), in the panel the strip already is.
    - KWin: the _KDE_NET_WM_BLUR_BEHIND_REGION property on the strip's X
      window (a region list: the bar), honoured while KWin's blur effect is
      on; nothing under Xwayland on another compositor.
    - Mutter (GNOME): no client blur at all, X11 or Wayland.
    """
    return (NONE, SHADOW, SOLID)


def normalize(raw) -> str:
    return sk.normalize_float_strip_backdrop(raw, available())


def takes_input(kind: str) -> bool:
    """Does this background take the pointer where it is drawn?"""
    return kind == SOLID


def solid_colour(neon: bool, opacity: float) -> QColor:
    c = QColor(SOLID_NEON if neon else SOLID_FLAT)
    c.setAlphaF(max(0.0, min(1.0, opacity)))
    return c


def solid_rect(box: QRectF, ds: float) -> QRectF:
    """The bar round `box` (the row and the grip's room), design px, its
    padding a whole number of device pixels."""
    pad = tokens.snap(SOLID_PAD, ds)
    return box.adjusted(-pad, -pad, pad, pad)


def solid_radius(style, ds: float) -> float:
    return style.radius + tokens.snap(SOLID_PAD, ds)


def glow_rect(row: QRectF, box: QRectF, grip_opacity: float) -> QRectF:
    """What the shadow is cast by: the row, reaching over the grip's room
    (after a row, under a column) as far as the grip has faded in."""
    t = max(0.0, min(1.0, grip_opacity))
    right = row.right() + t * (box.right() - row.right())
    bottom = row.bottom() + t * (box.bottom() - row.bottom())
    return QRectF(row.left(), row.top(), right - row.left(), bottom - row.top())


_glow_tiles: dict[tuple, tuple] = {}


def _glow_tile(width: float, height: float, radius: float, ds: float) -> tuple:
    """(pixmap, pad): the blurred box `width` x `height` pulled in by
    GLOW_INSET, drawn once at device resolution; `pad` is the room round the
    box in design px. Kept, like the blocks' shadows: a strip repaints on
    every hover."""
    key = (round(width * ds), round(height * ds), round(radius * ds, 2), round(ds, 4))
    hit = _glow_tiles.get(key)
    if hit is not None:
        return hit
    pad = tokens.snap_up(GLOW_REACH + 1.0, ds)
    image = QImage(max(1, int(math.ceil((width + 2 * pad) * ds))),
                   max(1, int(math.ceil((height + 2 * pad) * ds))),
                   QImage.Format_ARGB32_Premultiplied)
    image.fill(0)
    core = QRectF(pad, pad, width, height).adjusted(GLOW_INSET, GLOW_INSET,
                                                    -GLOW_INSET, -GLOW_INSET)
    ip = QPainter(image)
    ip.setRenderHint(QPainter.Antialiasing, True)
    ip.scale(ds, ds)
    if core.width() > 0.0 and core.height() > 0.0:
        # A Gaussian-blurred box: the falloff from 3 sigma outside its edge
        # to 3 sigma inside, the middle left at full strength.
        paint._falloff(ip, core, max(0.0, radius - GLOW_INSET),
                       tokens.rgba(0, 0, 0, GLOW_ALPHA), GLOW_BLUR, 0.0,
                       1.5 * GLOW_BLUR)
    ip.end()
    pixmap = QPixmap.fromImage(image)
    pixmap.setDevicePixelRatio(ds)
    if len(_glow_tiles) > 64:
        _glow_tiles.clear()
    _glow_tiles[key] = (pixmap, pad)
    return pixmap, pad


def paint_backdrop(p: QPainter, kind: str, opacity: float, style, row: QRectF,
                   box: QRectF, grip_opacity: float) -> None:
    """Paint the background `kind` under the row (row-local design px; `box`
    is the row and the grip's room). Paint it before anything else."""
    if kind == SHADOW:
        rect = glow_rect(row, box, grip_opacity)
        if rect.width() <= 0.0 or rect.height() <= 0.0:
            return
        radius = min(min(rect.width(), rect.height()) / 2.0, style.radius + GLOW_INSET)
        tile, pad = _glow_tile(rect.width(), rect.height(), radius,
                               paint._device_scale(p))
        p.save()
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.drawPixmap(QPointF(rect.x() - pad, rect.y() - pad), tile)
        p.restore()
    elif kind == SOLID:
        ds = paint._device_scale(p)
        bar = solid_rect(box, ds)
        radius = solid_radius(style, ds)
        # The bar casts the blocks' shadow, as faint as the bar is.
        paint.paint_drop_shadow(p, bar, radius, opacity)
        p.save()
        p.setRenderHint(QPainter.Antialiasing, True)
        path = paint.rounded(bar, radius)
        p.fillPath(path, solid_colour(style.is_neon, opacity))
        if style.is_neon:
            r, g, b, a = SOLID_NEON_EDGE
            paint._border(p, paint.rounded, bar, radius, 1.0,
                          tokens.rgba(r, g, b, a * max(0.0, min(1.0, opacity))))
        p.restore()
