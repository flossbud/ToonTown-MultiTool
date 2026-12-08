"""Display values for the Grandstand launcher, resolved once for both surfaces.

The hero stage and the card shelf must agree about which toon an account shows,
in what pose, and drawn how. They do because they read the same two value
objects built here, from the four stores that own the truth.

Widget-free, not Qt-free: QColor is a value type that needs no QApplication, and
utils.toon_customization_resolve — whose rules this module delegates to — deals
in QColor. This module must never reimplement one of those rules (spec §5); a
second copy of hex validation or pose validation that drifts is exactly the
failure this architecture exists to prevent.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Optional

from PySide6.QtGui import QColor

from utils.cc_race_assets import asset_stem_for_species
from utils.toon_customization_resolve import resolve_accent, resolve_pose
from utils.widgets.grandstand.palette import game_accent

# Portrait capability is a property of the *game*, not the account: Toontown
# Rewritten publishes a render service and Corporate Clash does not (handoff
# §4.6). 'waiting' is the TTR account that has not discovered a toon yet.
PORTRAIT_RENDER = "render"
PORTRAIT_SPECIES = "species"
PORTRAIT_WAITING = "waiting"

_GAME_PORTRAITS = {"ttr": "rendition", "cc": "species"}

# Poses that draw a whole toon standing on the hero floor; everything else is a
# bust that sits lower and smaller (handoff §8).
FULL_BODY_POSES = frozenset({"waving", "crying", "cake-topper"})

# The small portraits outside the shelf (the account sheet's toon row) draw
# one pose for every toon. The shelf's tall cards do not: each draws its
# toon's saved pose on its saved backdrop (tall cards, 2026-12-06), so an
# Appearance edit shows where toons are picked.
CARD_POSE = "head"

# The hero stage likewise draws one pose for every toon, so the crew reads as
# one group rather than a mix of each toon's saved customizer pose. A pose in
# FULL_BODY_POSES would stand the crew on the floor; a bust sits lower.
STAGE_POSE = "portrait"

# The hero has four slots (handoff §4.1b).
LINEUP_SLOTS = 4


def portrait_mode(game: str, has_dna: bool) -> str:
    if _GAME_PORTRAITS.get(game) == "species":
        return PORTRAIT_SPECIES
    return PORTRAIT_RENDER if has_dna else PORTRAIT_WAITING


def played_text(played_at: Optional[float], now: Optional[float] = None) -> str:
    """"Played today", "Played yesterday", "Played 4d ago"; empty when no
    toon of the account was ever stamped. The Accounts sheet's wording
    (accounts_model.played_text), capitalised to start a line."""
    from utils.widgets.launchpad.accounts_model import played_text as sheet_text
    text = sheet_text(played_at, time.time() if now is None else now)
    return text[:1].upper() + text[1:] if text else ""


def toons_text(count: int) -> str:
    """"1 toon", "3 toons"; empty at 0. The toons MultiTool has seen played
    on the account, which is the list the card can show and switch between."""
    if count <= 0:
        return ""
    return "1 toon" if count == 1 else f"{count} toons"


def footer_text(state: str, has_toon: bool, is_primary: bool) -> str:
    """The card's one-line status (handoff §4.1d). A live session outranks
    identity; without a toon there is no identity to report."""
    if state == "running":
        return "Running"
    if not has_toon:
        return "No toon yet"
    return "Primary" if is_primary else "Last played"


@dataclass(frozen=True)
class RosterEntry:
    """Everything one shelf card draws."""
    account_id: str
    game: str
    label: str
    username: str
    toon_name: Optional[str]
    species: Optional[str]
    dna: str
    accent: str
    footer: str
    portrait_mode: str
    state: str
    message: str
    raw_error: str
    pose: str = "portrait"
    # The last sign-in was rejected and there is an Accounts sheet to fix it
    # in: the card shows a "Fix login" pill instead of its status line.
    login_failed: bool = False
    # The shown toon's stored look (backdrop, pattern, accent, pose), as the
    # Appearance editor saved it. Not part of identity or equality: it is a
    # plain dict, and the card repaints from it on every set_entry.
    look: dict = field(default_factory=dict, compare=False, hash=False)
    # The footer's "Played yesterday" (empty when never stamped), from the
    # newest played stamp among the account's seen toons, and how many toons
    # it has been seen with. Equality follows the words, not the stamp: a
    # playing toon is re-stamped every ten minutes, and a capture that
    # changes nothing the card shows must not rebuild the shelf.
    played: str = ""
    played_at: Optional[float] = field(default=None, compare=False)
    toon_count: int = 0

    @property
    def display_name(self) -> str:
        return self.toon_name or self.label or self.username or ""

    @property
    def initial(self) -> str:
        name = self.label or self.username or self.toon_name or "?"
        return name[:1].upper()


@dataclass(frozen=True)
class LineupEntry:
    """Everything one hero slot draws."""
    account_id: str
    game: str
    toon_name: Optional[str]
    treatment: str            # standing | bust | cameo | placeholder
    pose: str
    dna: str
    icon_stem: Optional[str]  # race-icon stem in species mode, else None
    species: Optional[str]    # passed straight to paint_race_silhouette
    accent: str
    initial: str


def roster_entry(*, account_id: str, game: str, label: str, username: str,
                 rec, entry: dict, state: str, message: str, raw_error: str,
                 is_primary: bool, login_failed: bool = False,
                 toons=None) -> RosterEntry:
    """Build a card's entry from an account plus its ToonRecord (or None) and
    its resolved customization dict. `toons` is every ToonRecord seen on the
    account (the footer's count and last-played time); None when unknown."""
    toon_name = getattr(rec, "toon_name", None) if rec is not None else None
    species = getattr(rec, "species", None) if rec is not None else None
    dna = (getattr(rec, "dna", "") if rec is not None else "") or ""
    rec_accent = getattr(rec, "accent", None) if rec is not None else None

    # Accent resolution is delegated twice rather than validated here: the
    # customization's accent wins, then the account's, then the game's. Calling
    # resolve_accent for both hops means hex validity is defined in exactly one
    # place (`_is_hex` accepts #RGB / #RRGGBB / #RRGGBBAA) and cannot drift.
    account_accent = resolve_accent(
        {"accent": rec_accent},
        QColor(game_accent(game)),
    )
    accent = resolve_accent(
        entry if isinstance(entry, dict) else {}, account_accent
    ).name()
    pose = resolve_pose(entry if isinstance(entry, dict) else {})
    seen = [t for t in (toons or ()) if t is not None]
    stamps = [t.played_at for t in seen
              if isinstance(getattr(t, "played_at", None), (int, float))
              and not isinstance(t.played_at, bool)]

    return RosterEntry(
        account_id=account_id, game=game, label=label, username=username,
        toon_name=toon_name, species=species, dna=dna, accent=accent,
        footer=footer_text(state, toon_name is not None, is_primary),
        portrait_mode=portrait_mode(game, bool(dna)),
        state=state, message=message, raw_error=raw_error,
        pose=pose, login_failed=bool(login_failed),
        look=dict(entry) if isinstance(entry, dict) and toon_name is not None else {},
        played=played_text(max(stamps)) if stamps else "",
        played_at=max(stamps) if stamps else None,
        toon_count=len({t.toon_name for t in seen}),
    )


def lineup_entries(entries: list[RosterEntry],
                   order: list[str], saved_pose: bool = False) -> list[LineupEntry]:
    """Resolve the hero lineup for one launch order.

    `saved_pose`: each toon stands in its saved pose, a bust or the whole
    toon (the toon look: "picked toons stand on the banner in their saved
    pose"); otherwise the stage draws STAGE_POSE for everyone.

    Two rules from README Q7 live here: the stage holds LINEUP_SLOTS toons, and
    an account with no discovered toon takes a slot **only when one is spare**,
    so checking a toonless account never displaces a real render.
    """
    by_id = {e.account_id: e for e in entries}
    picked = [by_id[aid] for aid in order if aid in by_id]

    real = [e for e in picked if e.toon_name is not None]
    toonless = [e for e in picked if e.toon_name is None]

    chosen = real[:LINEUP_SLOTS]
    spare = LINEUP_SLOTS - len(chosen)
    chosen += toonless[:spare]

    # Restore the caller's order among the accounts that made the cut.
    rank = {aid: i for i, aid in enumerate(order)}
    chosen.sort(key=lambda e: rank.get(e.account_id, 0))

    out: list[LineupEntry] = []
    for e in chosen:
        # The saved customizer pose (e.pose) feeds the badge, radial and
        # preview; the classic stage draws STAGE_POSE for everyone.
        pose = (e.pose or STAGE_POSE) if saved_pose else STAGE_POSE
        if e.toon_name is None:
            treatment, stem = "placeholder", None
        elif e.portrait_mode == PORTRAIT_SPECIES:
            treatment, stem = "cameo", asset_stem_for_species(e.species)
        elif pose in FULL_BODY_POSES:
            treatment, stem = "standing", None
        else:
            treatment, stem = "bust", None
        out.append(LineupEntry(
            account_id=e.account_id, game=e.game, toon_name=e.toon_name,
            treatment=treatment, pose=pose, dna=e.dna,
            icon_stem=stem, species=e.species, accent=e.accent,
            initial=e.initial))
    return out
