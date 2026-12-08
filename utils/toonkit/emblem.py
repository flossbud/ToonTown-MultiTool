"""Emblem: a round picture with a 2 px ring (a site's icon on the Sites
page). set_grey(True) drains it (a site that is not connected)."""
from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QSizePolicy

from utils.toonkit import a11y
from utils.toonkit import tokens as T
from utils.toonkit.base import ToonWidget

SIZE = 38
RING = 2
GREY_DARKEN = 0.30                  # grayscale, then 70 % brightness


def greyed(image: QImage) -> QImage:
    """`image` in greys at 70 % brightness, its alpha kept."""
    src = image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
    out = src.convertToFormat(QImage.Format_Grayscale8).convertToFormat(
        QImage.Format_ARGB32_Premultiplied)
    p = QPainter(out)
    p.setCompositionMode(QPainter.CompositionMode_SourceAtop)
    p.fillRect(out.rect(), QColor(0, 0, 0, round(255 * GREY_DARKEN)))
    p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
    p.drawImage(0, 0, src)
    p.end()
    return out


class Emblem(ToonWidget):
    a11y_role = a11y.Role.Graphic          # a picture; its owner names it
    def __init__(self, picture, size: int = SIZE, parent=None, is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._size = int(size)
        self._image = picture.toImage() if isinstance(picture, QPixmap) else QImage(picture)
        self._grey = False
        self._cache: dict[tuple, QPixmap] = {}
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def is_grey(self) -> bool:
        return self._grey

    def set_grey(self, grey: bool) -> None:
        if bool(grey) != self._grey:
            self._grey = bool(grey)
            self.update()

    def sizeHint(self) -> QSize:                       # noqa: N802
        side = self._size + 2 * RING
        return QSize(side, side)

    minimumSizeHint = sizeHint                         # noqa: N815

    def _pixmap(self, device_px: int) -> QPixmap | None:
        if self._image.isNull():
            return None
        key = (device_px, self._grey)
        hit = self._cache.get(key)
        if hit is None:
            image = self._image.scaled(device_px, device_px, Qt.KeepAspectRatioByExpanding,
                                       Qt.SmoothTransformation)
            hit = QPixmap.fromImage(greyed(image) if self._grey else image)
            self._cache[key] = hit
        return hit

    def paintEvent(self, _e) -> None:
        p = self.painter()
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        t = self.t
        side = self._size + 2 * RING
        p.setBrush(t.kbd)
        p.drawEllipse(QRectF(0, 0, side, side))
        p.setBrush(Qt.NoBrush)
        face = QRectF(RING, RING, self._size, self._size)
        clip = QPainterPath()
        clip.addEllipse(face)
        p.setClipPath(clip)
        pm = self._pixmap(round(self._size * (self.devicePixelRatioF() or 1.0)))
        if pm is not None:
            p.drawPixmap(face, pm, QRectF(pm.rect()))
        else:
            p.fillPath(clip, T.tokens(self.is_dark).off)
        p.end()
