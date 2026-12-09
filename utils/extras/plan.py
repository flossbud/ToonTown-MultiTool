"""Whether the extras chooser shows on this launch, and what it shows. Pure.

Handoff section 1. A brand-new player gets the suggested defaults. An
updating player starts from what they already have: an extra they have had
keeps its current setting ("Kept as you had it."); only an extra that is new
to them takes its suggested setting and is outlined in gold. Nothing is
written until Continue (see result()).

"Had" means: its key is in EXTRAS_PRESENTED, or its setting is stored in the
settings file, or (for a player from before this screen existed, who has no
EXTRAS_PRESENTED yet) it shipped before the screen did (BASELINE_PRESENTED).
A stored setting always counts, so no choice the player has made is ever
replaced by a suggestion.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping, Sequence

from utils.extras import catalogue as C
from utils.extras.catalogue import Extra

# Question 1 (handoff section 11): a later version that adds an extra shows
# the screen again, with only that tile marked New. False: the screen shows
# once (first launch, or the first update that has it) and never again.
SHOW_FOR_NEW_EXTRA = True

# The extras that shipped before this screen existed. A player updating from
# such a version has had them, even if they never touched their setting.
BASELINE_PRESENTED = frozenset({C.KEEP_ALIVE, C.CLICK_SYNC})

# Why the screen shows or not: the "[Extras] chooser=" stamp's value.
FIRST_LAUNCH = "shown:first-launch"
UPDATE = "shown:update"
NEW_EXTRA = "shown:new-extra"
ALREADY = "skipped:already-presented"
FORCED = "forced"            # TTMT_EXTRAS_CHOOSER=1 or dry (see Plan.writes)
OFF = "skipped:off"          # TTMT_EXTRAS_CHOOSER=0
HEADLESS = "skipped:headless"  # --self-check, or Qt's offscreen / minimal platform

# TTMT_EXTRAS_CHOOSER: "1" shows it (Continue writes), "dry" shows it and
# writes nothing, "0" never shows it.
FORCE_SHOW, FORCE_DRY, FORCE_OFF = "1", "dry", "0"

NEW_PLAYER_TITLE = "Pick your extras"
NEW_PLAYER_BODY = ("All optional. The ones that only change how things look or "
                   "feel start on; anything that sends input or opens another "
                   "site starts off.")
UPDATING_BODY = ("Your existing choices have not been touched. The new ones are "
                 "outlined in gold with their suggested setting.")
_COUNT_WORDS = ("", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight")

# Notes: a warning (gold dot) or the quieter "kept" line.
NOTE_WARN, NOTE_KEPT = "warn", "kept"


@dataclass(frozen=True)
class Tile:
    extra: Extra
    start: bool          # the switch when the screen opens
    new: bool            # outlined in gold, tagged New (updating players only)
    kept: bool           # an updating player's extra they already had

    @property
    def key(self) -> str:
        return self.extra.key


@dataclass(frozen=True)
class Plan:
    reason: str
    show: bool
    writes: bool                  # False: a dry run, Continue writes nothing
    tiles: tuple[Tile, ...]
    new_player: bool              # the brand-new player's title and body
    presented_before: tuple[str, ...] | None
    keep_alive_consented: bool = False
    connected: tuple[str, ...] = ()    # sites already signed in: no setup step

    @property
    def focus(self) -> str | None:
        """The tile the bubble opens on: the first new one, else the first."""
        for tile in self.tiles:
            if tile.new:
                return tile.key
        return self.tiles[0].key if self.tiles else None

    @property
    def new_count(self) -> int:
        return sum(1 for t in self.tiles if t.new)

    @property
    def title(self) -> str:
        n = self.new_count
        if self.new_player or n == 0:
            return NEW_PLAYER_TITLE
        word = _COUNT_WORDS[n] if n < len(_COUNT_WORDS) else str(n)
        return f"{word} new extra" + ("" if n == 1 else "s")

    @property
    def body(self) -> str:
        return NEW_PLAYER_BODY if self.new_player or self.new_count == 0 else UPDATING_BODY

    def tile(self, key: str) -> Tile | None:
        return next((t for t in self.tiles if t.key == key), None)

    def starting_values(self) -> dict[str, bool]:
        return {t.key: t.start for t in self.tiles}


def presented_list(raw) -> tuple[str, ...] | None:
    """EXTRAS_PRESENTED as stored: a list of keys, or None when absent or
    unreadable (read as a player who has never pressed Continue)."""
    if not isinstance(raw, (list, tuple)):
        return None
    return tuple(k for k in raw if isinstance(k, str))


def make_plan(extras: Sequence[Extra], *, current: Mapping[str, bool],
              stored: Iterable[str], presented_raw, first_run: bool,
              force: str = "", headless: bool = False, self_check: bool = False,
              keep_alive_consented: bool = False, connected=()) -> Plan:
    """The plan for this launch. `extras` are the ones this build can offer
    (in display order), `current` each one's setting as the app uses it now,
    `stored` the keys whose setting the settings file held at start."""
    presented = presented_list(presented_raw)
    stored = set(stored)
    force = (force or "").strip().lower()

    if first_run and presented is None:
        tiles = tuple(Tile(e, bool(current[e.key]) if e.key in stored else e.default,
                           new=False, kept=False) for e in extras)
        reason, new_player = FIRST_LAUNCH, True
    else:
        had = set(presented) if presented is not None else set(BASELINE_PRESENTED)
        had |= stored
        tiles = tuple(Tile(e, bool(current[e.key]) if e.key in had else e.default,
                           new=e.key not in had, kept=e.key in had) for e in extras)
        new_player = False
        if not any(t.new for t in tiles):
            reason = ALREADY
        elif presented is None:
            reason = UPDATE
        else:
            reason = NEW_EXTRA if SHOW_FOR_NEW_EXTRA else ALREADY

    show = reason in (FIRST_LAUNCH, UPDATE, NEW_EXTRA)
    writes = True
    if self_check:
        # --self-check never shows it, forced or not: nothing may wait on a
        # click there.
        reason, show = HEADLESS, False
    elif force == FORCE_OFF:
        reason, show = OFF, False
    elif force in (FORCE_SHOW, FORCE_DRY):
        writes = force == FORCE_SHOW
        reason, show = FORCED, True
    elif headless and show:
        reason, show = HEADLESS, False
    return Plan(reason=reason, show=show and bool(tiles), writes=writes,
                tiles=tiles, new_player=new_player,
                presented_before=presented,
                keep_alive_consented=bool(keep_alive_consented),
                connected=tuple(k for k in C.SITES if k in set(connected)))


# ── What the screen says ───────────────────────────────────────────────────

def note_for(plan: Plan, tile: Tile, on: bool) -> tuple[str, str]:
    """(text, kind) under a tile's name and in the bubble; ("", "") for none.
    Keep-alive switched on here, and not on before, says a confirmation
    follows (unless its consent was already given)."""
    extra = tile.extra
    if (extra.key == C.KEEP_ALIVE and on and not tile.start
            and not plan.keep_alive_consented):
        return C.KEEP_ALIVE_CONFIRM_NOTE, NOTE_WARN
    if extra.note:
        return extra.note, NOTE_WARN
    if tile.kept and not plan.new_player:
        return C.KEPT_NOTE, NOTE_KEPT
    return "", ""


def sections(plan: Plan) -> list[str]:
    """The Settings cards the tiles on screen live in, in tile order."""
    out: list[str] = []
    for tile in plan.tiles:
        if tile.extra.section not in out:
            out.append(tile.extra.section)
    return out


def _join(names: Sequence[str]) -> str:
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def settings_path_html(plan: Plan) -> str:
    """'<b>Settings › Features</b>, <b>Games</b> and <b>Sites</b>'"""
    parts = sections(plan)
    if not parts:
        return "<b>Settings</b>"
    bolded = [f"<b>Settings › {parts[0]}</b>"] + [f"<b>{s}</b>" for s in parts[1:]]
    return _join(bolded)


def sites_on(plan: Plan, values: Mapping[str, bool]) -> list[str]:
    """The sites switched on that are not signed in yet: each gets a setup
    step after Continue, in this order. A site with no sign-in never does."""
    return [k for k in C.SITES
            if plan.tile(k) is not None and values.get(k) and k not in plan.connected
            and C.signs_in(k)]


def footer_html(plan: Plan, values: Mapping[str, bool]) -> str:
    sites = [C.SITE_NAMES[k] for k in sites_on(plan, values)]
    lead = f"Next you’ll sign in to {_join(sites)}. " if sites else ""
    return f"{lead}Change these any time in {settings_path_html(plan)}."


def reminder_html(plan: Plan) -> str:
    """The dashed tile in a spare grid cell (an odd number of extras)."""
    return f"Change your mind later in {settings_path_html(plan)}"


# ── Continue ───────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Result:
    changes: dict[str, bool]        # only the switches that differ from now
    presented: tuple[str, ...]      # EXTRAS_PRESENTED after Continue
    consent_needed: bool            # Keep-alive turned on without consent
    sites: tuple[str, ...]          # setup steps to run, in order


def result(plan: Plan, values: Mapping[str, bool],
           current: Mapping[str, bool]) -> Result:
    changes = {t.key: bool(values[t.key]) for t in plan.tiles
               if bool(values[t.key]) != bool(current.get(t.key))}
    before = list(plan.presented_before or ())
    presented = tuple(before + [t.key for t in plan.tiles if t.key not in before])
    consent = bool(changes.get(C.KEEP_ALIVE)) and not plan.keep_alive_consented
    return Result(changes=changes, presented=presented, consent_needed=consent,
                  sites=tuple(sites_on(plan, values)))
