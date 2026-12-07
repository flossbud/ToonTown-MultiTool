"""Build the static fonts the app's toon look ships (assets/fonts/toon).

Fredoka for plates, titles and key labels, Inter for the interface, JetBrains
Mono for usernames, key caps, paths and logs. Each file is one weight cut from
the upstream variable font and given a family name of its own, the way the
Roll Call fonts are (scripts/build_rollcall_fonts.py), so no platform's weight
matching can pick a neighbouring file or synthesize a bold.

The character set is wider than the installer's, because the app shows names
players type: Basic Latin, Latin-1, Latin Extended-A, General Punctuation, the
arrows the key caps use and the few symbols the copy uses. A character outside
it falls back per glyph to a system face.

Usage (needs fonttools; the sources are the variable TTFs from
https://github.com/google/fonts, ofl/fredoka, ofl/inter, ofl/jetbrainsmono):

    python scripts/build_toon_fonts.py <dir with Fredoka.ttf Inter.ttf JetBrainsMono.ttf>
"""
from __future__ import annotations

import os
import sys

from fontTools import subset
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_rollcall_fonts import _rename  # noqa: E402  (same renaming rules)

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "assets", "fonts", "toon")

# source file, axes, family name, file name, usWeightClass
CUTS = (
    ("Fredoka.ttf", {"wght": 600, "wdth": 100}, "Toon Fredoka SemiBold", "ToonFredoka-SemiBold.ttf", 600),
    ("Fredoka.ttf", {"wght": 700, "wdth": 100}, "Toon Fredoka Bold", "ToonFredoka-Bold.ttf", 700),
    ("Inter.ttf", {"wght": 400, "opsz": 14}, "Toon Inter Regular", "ToonInter-Regular.ttf", 400),
    ("Inter.ttf", {"wght": 500, "opsz": 14}, "Toon Inter Medium", "ToonInter-Medium.ttf", 500),
    ("Inter.ttf", {"wght": 600, "opsz": 14}, "Toon Inter SemiBold", "ToonInter-SemiBold.ttf", 600),
    ("Inter.ttf", {"wght": 700, "opsz": 14}, "Toon Inter Bold", "ToonInter-Bold.ttf", 700),
    ("Inter.ttf", {"wght": 800, "opsz": 14}, "Toon Inter ExtraBold", "ToonInter-ExtraBold.ttf", 800),
    ("JetBrainsMono.ttf", {"wght": 400}, "Toon Mono Regular", "ToonMono-Regular.ttf", 400),
    ("JetBrainsMono.ttf", {"wght": 500}, "Toon Mono Medium", "ToonMono-Medium.ttf", 500),
    ("JetBrainsMono.ttf", {"wght": 700}, "Toon Mono Bold", "ToonMono-Bold.ttf", 700),
)

# Basic Latin, Latin-1, Latin Extended-A, General Punctuation, Arrows, and the
# symbols the copy uses (minus, multiplication dot, euro, trade mark, the
# keyboard symbols a key cap may show). A source that lacks a character simply
# leaves it out.
UNICODES = (
    list(range(0x20, 0x7F)) + list(range(0xA0, 0x180))
    + list(range(0x2000, 0x2070)) + list(range(0x2190, 0x2200))
    + [0x20AC, 0x2122, 0x2212, 0x2215, 0x2219, 0x221E, 0x2248, 0x2260, 0x2264, 0x2265,
       0x2318, 0x2325, 0x21E7, 0x232B, 0x2326, 0x23CE, 0x2423,
       0x25B2, 0x25B6, 0x25BC, 0x25C0, 0x25CF, 0x2605, 0x2713, 0x2715]
)


def build(source_dir: str) -> None:
    os.makedirs(OUT, exist_ok=True)
    for source, axes, family, filename, weight in CUTS:
        font = TTFont(os.path.join(source_dir, source))
        font = instancer.instantiateVariableFont(font, axes)
        for tag in ("STAT", "fvar", "avar", "gvar", "MVAR", "HVAR"):
            if tag in font:
                del font[tag]
        options = subset.Options()
        options.layout_features = ["kern", "liga", "calt", "tnum", "ccmp", "locl", "mark", "mkmk"]
        options.name_IDs = [0, 1, 2, 3, 4, 5, 6, 13, 14]
        options.notdef_outline = True
        options.hinting = False
        subsetter = subset.Subsetter(options)
        subsetter.populate(unicodes=UNICODES)
        subsetter.subset(font)
        _rename(font, family, weight)
        out = os.path.join(OUT, filename)
        font.save(out)
        covered = len(font.getBestCmap())
        print(f"{filename}: {os.path.getsize(out)} bytes, {covered} characters, family {family!r}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    build(sys.argv[1])
