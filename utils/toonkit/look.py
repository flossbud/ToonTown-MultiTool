"""The start-up line that proves which look is running.

    [Look] toon fonts=ok theme=dark motion=on surfaces=settings,keysets

Every surface converted to the toon look registers its name when its module
is imported; the launchpad window prints the line once at start. A live
check begins with reading it: `fonts=missing:...` means the bundled faces
did not load and the system face is standing in, and a surface that is not
listed is still the old one.
"""
from __future__ import annotations

from utils.toonkit import fonts, motion

_surfaces: list[str] = []


def register(surface: str) -> None:
    """Name a surface that is drawn in the toon look."""
    if surface not in _surfaces:
        _surfaces.append(surface)


def surfaces() -> list[str]:
    return list(_surfaces)


def stamp(is_dark: bool) -> str:
    missing = fonts.missing()
    font_state = "ok" if not missing else "missing:" + "+".join(missing)
    return ("[Look] toon"
            f" fonts={font_state}"
            f" theme={'dark' if is_dark else 'light'}"
            f" motion={'reduced' if motion.reduced() else 'on'}"
            f" surfaces={','.join(_surfaces) if _surfaces else 'none'}")


def print_stamp(is_dark: bool) -> str:
    line = stamp(is_dark)
    print(line, flush=True)
    return line
