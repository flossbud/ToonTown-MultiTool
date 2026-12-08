"""The toon look's line icons: the design's own SVG drawings, painted as
vectors through QtSvg at any size and colour.

    icons.paint(p, "pencil", QRectF(x, y, 15, 15), t.ktx)
    icons.names()
"""
from __future__ import annotations

from PySide6.QtCore import QByteArray, QRectF
from PySide6.QtGui import QColor, QPainter

_EYE = ('<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7-10-7-10-7z"/>'
        '<circle cx="12" cy="12" r="3"/>')

# name -> (body, stroke width; 0 means filled)
_ICONS = {
    "x": ('<path d="M6 6l12 12M18 6L6 18"/>', 3.0),
    "plus": ('<path d="M12 5v14M5 12h14"/>', 2.4),
    "pencil": ('<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/>', 2.4),
    "eye": (_EYE, 2.4),
    "eye_off": (_EYE + '<path d="M4 4l16 16"/>', 2.4),
    "trash": ('<path d="M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14"/>', 2.4),
    "gear": ('<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3'
             'M4.9 4.9 7 7M17 17l2.1 2.1M4.9 19.1 7 17M17 7l2.1-2.1"/>', 2.2),
    "user": ('<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>', 2.2),
    "keys": ('<path d="M9 3h6v6h6v6h-6v6H9v-6H3V9h6z"/>', 2.2),
    "help": ('<circle cx="12" cy="12" r="9"/>'
             '<path d="M9.6 9.4a2.5 2.5 0 1 1 3.6 2.3c-.8.4-1.2 1-1.2 1.8"/>'
             '<path d="M12 17h.01"/>', 2.2),
    "external": ('<path d="M14 4h6v6"/><path d="M20 4 10 14"/>'
                 '<path d="M18 14v4a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4"/>', 2.2),
    "star_outline": ('<path d="m12 2.8 2.9 5.9 6.5.9-4.7 4.6 1.1 6.4-5.8-3-5.8 3 1.1-6.4'
                     'L2.6 9.6l6.5-.9z"/>', 2.2),
    "copy": ('<rect x="9" y="9" width="13" height="13" rx="2"/>'
             '<path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>', 2.0),
    "arrow_down": ('<path d="M12 4v16M5 13l7 7 7-7"/>', 3.0),
    "chevron_down": ('<path d="M5 9l7 7 7-7"/>', 3.0),
    "chevron_up": ('<path d="M5 15l7-7 7 7"/>', 3.0),
    "check": ('<path d="M5 12.5l4.5 4.5L19 7.5"/>', 2.6),
    "swap": ('<path d="M4 8h16M17 5l3 3-3 3"/><path d="M20 16H4M7 13l-3 3 3 3"/>', 2.4),
    "search": ('<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.8-3.8"/>', 2.4),
    "star": ('<path d="m12 2 3.1 6.3 7 1-5 4.9 1.2 6.9-6.3-3.3-6.3 3.3L6.9 14.2l-5-4.9 7-1z"/>', 0),
    "play": ('<path d="M7 4.5 20 12 7 19.5z"/>', 0),
    "pause": ('<rect x="5" y="4" width="5" height="16" rx="1.5"/>'
              '<rect x="14" y="4" width="5" height="16" rx="1.5"/>', 0),
    "grip": ('<circle cx="9" cy="6" r="1.7"/><circle cx="15" cy="6" r="1.7"/>'
             '<circle cx="9" cy="12" r="1.7"/><circle cx="15" cy="12" r="1.7"/>'
             '<circle cx="9" cy="18" r="1.7"/><circle cx="15" cy="18" r="1.7"/>', 0),
}

_renderers: dict = {}


def names() -> list[str]:
    return sorted(_ICONS)


def _renderer(name: str, color: QColor):
    key = (name, color.rgba())
    r = _renderers.get(key)
    if r is None:
        from PySide6.QtSvg import QSvgRenderer
        body, width = _ICONS[name]
        rgb = color.name()
        paint = (f'fill="{rgb}" stroke="none"' if not width else
                 f'fill="none" stroke="{rgb}" stroke-width="{width}"'
                 ' stroke-linecap="round" stroke-linejoin="round"')
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" {paint}>'
               f'{body}</svg>')
        r = QSvgRenderer(QByteArray(svg.encode("utf-8")))
        _renderers[key] = r
    return r


def paint(p: QPainter, name: str, rect: QRectF, color) -> None:
    """Draw icon `name` in `rect` (square), in `color`; alpha is honoured."""
    color = QColor(color)
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    if color.alpha() < 255:
        p.setOpacity(p.opacity() * color.alphaF())
    _renderer(name, color).render(p, QRectF(rect))
    p.restore()
