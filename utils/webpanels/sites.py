"""The sites a strip can open: ToonHQ, TTR Tracker and Big Brain Town.

Web panels handoff (docs/design/design_handoff_web_panels/README.md), the
overview and section 1. Strip order is the order of SITES.

A site with no sign-in (Big Brain Town, a gag calculator) has nothing to
connect: it is always connected, its switch on the strips is the player's
whole opt-in, and it has no Connect card, Connect key or setup step.
"""
from __future__ import annotations

from dataclasses import dataclass

TOONHQ = "toonhq"
TTRTRACKER = "ttrtracker"
BIGBRAINTOWN = "bigbraintown"


@dataclass(frozen=True)
class Site:
    id: str
    name: str
    host: str
    start_url: str
    emblem: str                  # file in assets/, 512 px, cropped to the circle
    games: tuple[str, ...]       # strips of these games draw the button
    sign_in: bool = True         # False: nothing to connect (see the top)
    about: str = ""              # what it is, for a site with no sign-in
    panel_size: tuple[int, int] | None = None   # its popped-out page at first; None:
                                                # the web panels' default (state.py)

    def shows_for(self, game: str) -> bool:
        return game in self.games

    def ttr_only(self) -> bool:
        return self.games == ("ttr",)


SITES = (
    Site(TOONHQ, "ToonHQ", "toonhq.org", "https://toonhq.org/groups/",
         "toonhq.png", ("ttr", "cc")),
    # Toontown Rewritten only: not drawn on a Corporate Clash strip.
    Site(TTRTRACKER, "TTR Tracker", "ttrtracker.com", "https://ttrtracker.com/",
         "ttrtracker.png", ("ttr",)),
    # Toontown Rewritten only: its damage numbers are Rewritten's. The whole
    # calculator (seven gag columns, no scrollbars of its own) needs a view of
    # about 530 x 640: its popped-out window opens that big. Docked, it is the
    # size every site is there (state.docked_card_size); Expand shows it all.
    Site(BIGBRAINTOWN, "Big Brain Town", "big.brain.town", "https://big.brain.town/",
         "bigbraintown.png", ("ttr",), sign_in=False, about="Gag calculator",
         panel_size=(540, 648)),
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
