"""The three faces of the toon look, and where their files are.

    display(px, weight)   Fredoka 600 / 700: plates, titles, key labels, names
    ui(px, weight)        Inter 400 .. 800: the interface
    mono(px, weight)      JetBrains Mono 400 / 500 / 700: usernames, key caps,
                          paths, logs

Each file is its own family (scripts/build_toon_fonts.py), asked for by its
exact name, so no platform picks a neighbouring weight or fakes a bold. The
files cover Latin-1, Latin Extended-A, general punctuation and arrows; a
character Fredoka lacks comes from Inter at the same weight, and anything
beyond that from the system, glyph by glyph.

Sizes are whole pixels: the design's half sizes (12.5, 13.5, 10.5) round half
up, because a pixel size is the only one Qt renders the same on every
platform and paint device.
"""
from __future__ import annotations

import math
import os

from PySide6.QtGui import QFont, QFontDatabase

from utils.asset_paths import asset_path

FONT_DIR = os.path.join("fonts", "toon")

_DISPLAY = {
    600: ("ToonFredoka-SemiBold.ttf", "Toon Fredoka SemiBold"),
    700: ("ToonFredoka-Bold.ttf", "Toon Fredoka Bold"),
}
_UI = {
    400: ("ToonInter-Regular.ttf", "Toon Inter Regular"),
    500: ("ToonInter-Medium.ttf", "Toon Inter Medium"),
    600: ("ToonInter-SemiBold.ttf", "Toon Inter SemiBold"),
    700: ("ToonInter-Bold.ttf", "Toon Inter Bold"),
    800: ("ToonInter-ExtraBold.ttf", "Toon Inter ExtraBold"),
}
_MONO = {
    400: ("ToonMono-Regular.ttf", "Toon Mono Regular"),
    500: ("ToonMono-Medium.ttf", "Toon Mono Medium"),
    700: ("ToonMono-Bold.ttf", "Toon Mono Bold"),
}

_loaded: bool | None = None
_missing: list[str] = []


def files() -> list[str]:
    """Every font file the look needs, by file name."""
    return [f for table in (_DISPLAY, _UI, _MONO) for f, _family in table.values()]


def ensure_loaded() -> bool:
    """Register the font files with Qt, once. True when every file loaded."""
    global _loaded
    if _loaded is not None:
        return _loaded
    for filename in files():
        path = asset_path(os.path.join(FONT_DIR, filename))
        if not os.path.exists(path) or QFontDatabase.addApplicationFont(path) < 0:
            _missing.append(filename)
    _loaded = not _missing
    return _loaded


def missing() -> list[str]:
    ensure_loaded()
    return list(_missing)


def px(size: float) -> int:
    """A design size as whole pixels, half rounding up (12.5 -> 13)."""
    return max(1, math.floor(size + 0.5))


def _nearest(table: dict, weight: int) -> int:
    return weight if weight in table else min(table, key=lambda w: (abs(w - weight), -w))


def _make(families: list[str], weight: int, size: float, spacing: float = 0.0) -> QFont:
    ensure_loaded()
    font = QFont()
    font.setFamilies(families)
    font.setPixelSize(px(size))
    font.setWeight(QFont.Weight(weight))
    font.setStyleStrategy(QFont.PreferAntialias)
    font.setHintingPreference(QFont.PreferNoHinting)
    if spacing:
        font.setLetterSpacing(QFont.AbsoluteSpacing, spacing)
    return font


def display(size: float, weight: int = 600) -> QFont:
    """Fredoka, 600 or 700."""
    w = _nearest(_DISPLAY, weight)
    return _make([_DISPLAY[w][1], _UI[w][1]], w, size)


def ui(size: float, weight: int = 400, spacing: float = 0.0) -> QFont:
    """Inter at one of its five weights. `spacing` is letter-spacing in px
    (the design's 0.08em group labels: 0.08 * size)."""
    w = _nearest(_UI, weight)
    return _make([_UI[w][1]], w, size, spacing)


def mono(size: float, weight: int = 400, spacing: float = 0.0) -> QFont:
    """JetBrains Mono, 400, 500 or 700."""
    w = _nearest(_MONO, weight)
    return _make([_MONO[w][1], _UI[_nearest(_UI, w)][1]], w, size, spacing)
