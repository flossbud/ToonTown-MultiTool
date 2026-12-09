"""The extras the chooser offers, in display order (handoff section 5).

Adding an extra is one entry here (section 10) plus its binding in
utils/extras/bindings.py. Its key goes into EXTRAS_PRESENTED once the player
has answered for it, so a later version that adds one shows the screen again
with only that tile marked New (see plan.SHOW_FOR_NEW_EXTRA).
"""
from __future__ import annotations

from dataclasses import dataclass

# Where each extra lives in the launchpad's Settings: the tab the chooser's
# footer and the setup step name (Arrange is the Game windows section of the
# Games tab; the sites are the Sites tab).
FEATURES = "Features"
GAME_WINDOWS = "Games"
INTEGRATIONS = "Sites"

KEEP_ALIVE = "keep_alive"
CLICK_SYNC = "click_sync"
INSTANT_ACTION = "instant_action"
ARRANGE_WINDOWS = "arrange_windows"
TOONHQ = "toonhq"
TTRTRACKER = "ttrtracker"
BIGBRAINTOWN = "bigbraintown"

# The sites, in order: each tile is its button on the strips. A site you sign
# in to gets a setup step after Continue (section 8); Big Brain Town has no
# sign-in, so it never does (it is always connected: utils/webpanels/sites.py).
SITES = (TOONHQ, TTRTRACKER, BIGBRAINTOWN)


@dataclass(frozen=True)
class Extra:
    key: str
    name: str
    line: str                 # the bubble's plain line
    note: str = ""            # an honest note, where one applies
    ttr_only: bool = False    # tagged "Rewritten only"
    default: bool = False     # a new player's suggested setting
    colour: str = "#666666"
    glyph: str = ""           # utils/widgets/extras/glyphs.py, or "emblem:<asset>"
    picture: str = ""         # "footage:<file>" (assets/extras) or "drawn:<kind>"
    section: str = FEATURES   # its Settings card


EXTRAS: tuple[Extra, ...] = (
    Extra(KEEP_ALIVE, "Keep-alive",
          "Stops your toons being logged out for idling.",
          note="Sends input to the game in the background.",
          default=False, colour="#ff9500", glyph="stopwatch",
          picture="footage:keep_alive.webp"),
    Extra(CLICK_SYNC, "Click sync",
          "A click in one game window is repeated in the others.",
          note="Sends input to the other games.",
          default=False, colour="#b03064", glyph="pointer",
          picture="footage:click_sync.webp"),
    # The app's teal bolt (the strip's block), not the design's gold keycap.
    Extra(INSTANT_ACTION, "Instant action",
          "Sends the action key as a quick tap, never held.",
          ttr_only=True, default=True, colour="#2ec4c6", glyph="bolt",
          picture="footage:instant_action.webp"),
    Extra(ARRANGE_WINDOWS, "Arrange game windows",
          "Tiles the game windows as toons launch: one fills the screen, "
          "two split it, and so on.",
          default=True, colour="#43b862", glyph="tiles",
          picture="drawn:arrange", section=GAME_WINDOWS),
    Extra(TOONHQ, "ToonHQ",
          "Opens toonhq.org in a small window from the strip.",
          note="Third-party site.",
          default=False, colour="#4a8fe7", glyph="emblem:toonhq.png",
          picture="drawn:site:toonhq.png", section=INTEGRATIONS),
    Extra(TTRTRACKER, "TTR Tracker",
          "Opens ttrtracker.com in a small window from the strip.",
          note="Third-party site.", ttr_only=True,
          default=False, colour="#8749e0", glyph="emblem:ttrtracker.png",
          picture="drawn:site:ttrtracker.png", section=INTEGRATIONS),
    Extra(BIGBRAINTOWN, "Big Brain Town",
          "Opens the big.brain.town gag calculator in a small window from the strip.",
          note="Third-party site.", ttr_only=True,
          default=False, colour="#e8352f", glyph="emblem:bigbraintown.png",
          picture="drawn:site:bigbraintown.png", section=INTEGRATIONS),
)

KEEP_ALIVE_CONFIRM_NOTE = ("Sends input to the game in the background. "
                           "You will be asked to confirm before it starts.")
KEPT_NOTE = "Kept as you had it."

SITE_NAMES = {TOONHQ: "ToonHQ", TTRTRACKER: "TTR Tracker", BIGBRAINTOWN: "Big Brain Town"}


def by_key(key: str) -> Extra | None:
    return next((e for e in EXTRAS if e.key == key), None)


def signs_in(key: str) -> bool:
    """A site you sign in to (a setup step can follow Continue for it)."""
    from utils.webpanels.sites import is_site, site
    return is_site(key) and site(key).sign_in
