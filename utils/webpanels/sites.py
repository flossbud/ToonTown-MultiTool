"""The two sites a strip can open: ToonHQ and TTR Tracker.

Web panels handoff (docs/design/design_handoff_web_panels/README.md), the
overview and section 1. Strip order is the order of SITES.
"""
from __future__ import annotations

from dataclasses import dataclass

TOONHQ = "toonhq"
TTRTRACKER = "ttrtracker"


@dataclass(frozen=True)
class Site:
    id: str
    name: str
    host: str
    start_url: str
    emblem: str                  # file in assets/, 512 px, cropped to the circle
    games: tuple[str, ...]       # strips of these games draw the button

    def shows_for(self, game: str) -> bool:
        return game in self.games


SITES = (
    Site(TOONHQ, "ToonHQ", "toonhq.org", "https://toonhq.org/groups/",
         "toonhq.png", ("ttr", "cc")),
    # Toontown Rewritten only: not drawn on a Corporate Clash strip.
    Site(TTRTRACKER, "TTR Tracker", "ttrtracker.com", "https://ttrtracker.com/",
         "ttrtracker.png", ("ttr",)),
)
SITE_IDS = tuple(s.id for s in SITES)

_BY_ID = {s.id: s for s in SITES}


def site(site_id: str) -> Site:
    """The site with this id. KeyError for any other."""
    return _BY_ID[site_id]


def is_site(site_id) -> bool:
    return site_id in _BY_ID
