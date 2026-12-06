"""The strip's glyphs, painted alone: shape checks in the 24-unit glyph box."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter

from utils.strips import glyphs, paint, tokens

INK = QColor("#ffffff")
SIZE = 96                 # 4 px per glyph unit


def _glyph(painter_fn, size=SIZE) -> QImage:
    img = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    painter_fn(p, QRectF(0, 0, size, size), INK)
    p.end()
    return img


def _ink(img, ux, uy, size=SIZE) -> bool:
    """Is there ink at glyph unit (ux, uy)?"""
    k = size / 24.0
    return img.pixelColor(int(ux * k), int(uy * k)).alpha() > 160


# ── Keep-Alive is a stopwatch (2026-12-06): the bolt went to Instant action ──

def test_the_stopwatch_has_a_ring_a_crown_and_a_hand(qapp):
    img = _glyph(glyphs.paint_stopwatch)
    for point in ((12.0, 21.8), (4.2, 14.0), (19.8, 14.0),     # ring
                  (6.5, 8.5), (17.5, 19.5)):
        assert _ink(img, *point), point
    assert _ink(img, 12.0, 2.6)                               # crown
    assert _ink(img, 14.0, 12.0)                              # the hand
    for hollow in ((8.5, 16.5), (12.0, 18.0), (15.5, 16.5)):   # inside the case
        assert not _ink(img, *hollow), hollow


def test_the_stopwatch_is_not_the_bolt(qapp):
    """Where the stopwatch's ring runs, the old Keep-Alive bolt had no ink."""
    bolt = _glyph(glyphs.paint_bolt)
    watch = _glyph(glyphs.paint_stopwatch)
    for point in ((6.5, 8.5), (12.0, 21.8), (17.5, 19.5)):
        assert _ink(watch, *point) and not _ink(bolt, *point), point


@pytest.mark.parametrize("style", [tokens.NEON_STYLE, tokens.FLAT_STYLE])
@pytest.mark.parametrize("scale", [0.8, 1.0, 1.25])
def test_the_stopwatch_stays_open_at_the_smallest_size(qapp, style, scale):
    """At 0.8x the glyph is under 13 px: the case must still show a hole,
    or it reads as a blob."""
    size = round(style.glyph_stopwatch * scale)
    img = _glyph(glyphs.paint_stopwatch, size * 4)
    big = img.scaled(size, size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    centre_below_hand = big.pixelColor(round(size * 10.0 / 24), round(size * 17.0 / 24))
    ring_left = big.pixelColor(round(size * 4.2 / 24), round(size * 14.0 / 24))
    assert ring_left.alpha() > centre_below_hand.alpha() + 80


def test_keep_alive_paints_the_stopwatch_and_nothing_paints_its_bolt(qapp, monkeypatch):
    calls = []
    monkeypatch.setattr(glyphs, "paint_stopwatch",
                        lambda p, rect, colour: calls.append(("watch", rect.width())))
    monkeypatch.setattr(glyphs, "paint_bolt",
                        lambda p, rect, colour: calls.append(("bolt", rect.width())))
    img = QImage(40, 40, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    for painter in (paint.painter_for(tokens.NEON_STYLE),
                    paint.painter_for(tokens.FLAT_STYLE)):
        p = QPainter(img)
        painter.tool(p, QRectF(4, 4, 28, 28), "keep_alive", True)
        painter.tool(p, QRectF(4, 4, 28, 28), "keep_alive", False)
        p.end()
    assert [c[0] for c in calls] == ["watch"] * 4
    assert {c[1] for c in calls} == {tokens.NEON_STYLE.glyph_stopwatch,
                                     tokens.FLAT_STYLE.glyph_stopwatch}
