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


# -- instances ----------------------------------------------------------------
# Every toon has its own copy of a site: its own page, as a tab of one
# browser. The sign-in and storage are the site's, shared by every copy.
# An instance is (site, session slot) and travels as one string, "toonhq@0".
# A bare site id reads as that site's first instance.
KEY_SEP = "@"


def instance_key(site_id: str, slot: int = 0) -> str:
    return f"{site_id}{KEY_SEP}{max(0, int(slot))}"


def site_of(key) -> str:
    return str(key).split(KEY_SEP, 1)[0]


def slot_of(key) -> int:
    try:
        return max(0, int(str(key).split(KEY_SEP, 1)[1]))
    except (IndexError, ValueError):
        return 0
