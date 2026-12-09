"""The web windows' glyphs: the handoff's 24-unit stroke paths
(web-panels.reference.jsx, G.*), drawn as vectors at any size."""
from __future__ import annotations

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap

X = '<line x1="6" y1="6" x2="18" y2="18"/><line x1="18" y1="6" x2="6" y2="18"/>'
POP = ('<path d="M14 4h6v6"/><line x1="20" y1="4" x2="11" y2="13"/>'
       '<path d="M19 14v4a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2h4"/>')
GLOBE = ('<circle cx="12" cy="12" r="9"/>'
         '<path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>')
DOCK = ('<rect x="3" y="4" width="18" height="16" rx="2"/><line x1="3" y1="9" x2="21" y2="9"/>'
        '<path d="M12 12v5M9.5 14.5 12 17l2.5-2.5"/>')
# Expand over the whole game window, and back.
EXPAND = ('<path d="M15 3h6v6M9 21H3v-6"/>'
          '<line x1="21" y1="3" x2="14" y2="10"/><line x1="3" y1="21" x2="10" y2="14"/>')
SHRINK = ('<path d="M4 14h6v6M20 10h-6V4"/>'
          '<line x1="14" y1="10" x2="21" y2="3"/><line x1="3" y1="21" x2="10" y2="14"/>')
BACK = '<line x1="19" y1="12" x2="5" y2="12"/><path d="M12 19 5 12l7-7"/>'
LINK = ('<path d="M10 13a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-1 1"/>'
        '<path d="M14 11a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l1-1"/>')

_renderers: dict[tuple, object] = {}


def _renderer(paths: str, colour: str, stroke: float):
    from PySide6.QtSvg import QSvgRenderer
    key = (paths, colour, stroke)
    hit = _renderers.get(key)
    if hit is None:
        svg = QByteArray((
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none"'
            f' stroke="{colour}" stroke-width="{stroke}" stroke-linecap="round"'
            f' stroke-linejoin="round">{paths}</svg>').encode())
        hit = QSvgRenderer(svg)
        if len(_renderers) > 64:
            _renderers.clear()
        _renderers[key] = hit
    return hit


def paint(p: QPainter, rect: QRectF, paths: str, colour, stroke: float = 2.3) -> None:
    """Draw a glyph into `rect` (a square) in `colour`."""
    name = QColor(colour).name()
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    _renderer(paths, name, stroke).render(p, QRectF(rect))
    p.restore()


def icon(paths: str, size: int, colour: str = "#ffffff", stroke: float = 2.3) -> QIcon:
    pm = QPixmap(size * 2, size * 2)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    paint(p, QRectF(0, 0, size, size), paths, colour, stroke)
    p.end()
    return QIcon(pm)
