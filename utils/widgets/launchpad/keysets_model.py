"""What the Keysets sheet shows, with no widgets in it: one view per keyset
(its number, keys, what may be done to it, its conflicts), the count line,
the drop place of a drag, and the Detect action. Both looks of the sheet
(keysets_sheet.py and keysets_toon.py) read this, so the rules live once:

- Keyset 1 is the base set the input engine translates from: it stays first
  (no drag), cannot be deleted, and can be hidden. Its keys are locked while
  a game config file drives them.
- At least one keyset stays on the strips.
- A key bound to two actions in one set is a conflict (red); a key that
  means different actions in two sets is a warning (amber) with a note.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from utils import logical_actions
from utils.key_registry import DISPLAY_NAMES_FROM_REGISTRY

TITLE = "Keysets"
SUB = "Numbered movement-key layouts. Each toon picks one from its strip."
FOOTER = ("Bindings can also be changed from any strip: right-click a keyset "
          "number, then Edit keyset.")
GAMES = ("ttr", "cc")
ROW_CAPS = ("forward", "left", "reverse", "right", "jump")
MOVE_ACTIONS = ("forward", "left", "reverse", "right")      # the cross, in its order
LOCK_TEXT = ("Keyset 1 follows your game's own key settings, so its keys are "
             "changed in the game.")
LOCK_TIP = "Keyset 1 follows your game's own key settings"

_SHORT = {
    "Up": "↑", "Down": "↓", "Left": "←", "Right": "→",
    "space": "Space", "Escape": "Esc", "Delete": "Del", "Return": "Enter",
    "Control_L": "Ctrl", "Control_R": "R Ctrl", "Shift_L": "Shift",
    "Shift_R": "R Shift", "Alt_L": "Alt", "Alt_R": "R Alt", "BackSpace": "Bksp",
    "Prior": "PgUp", "Next": "PgDn",
}


def cap_text(key: str | None) -> str:
    """Short keycap label for a stored key name."""
    if not key:
        return "–"
    if key in _SHORT:
        return _SHORT[key]
    if len(key) == 1:
        return key.upper()
    return DISPLAY_NAMES_FROM_REGISTRY.get(key, key)


def action_label(action: str) -> str:
    return logical_actions.ACTION_LABELS.get(action, action.replace("_", " ").title())


@dataclass
class SetView:
    id: str
    index: int
    keys: dict
    hidden: bool
    can_hide: bool
    can_delete: bool
    can_drag: bool
    can_detect: bool
    locked: bool
    conflicts: set = field(default_factory=set)     # key values bound twice in this set
    warn: set = field(default_factory=set)          # key values another set uses otherwise
    notes: list = field(default_factory=list)       # one sentence per such key

    @property
    def number(self) -> int:
        return self.index + 1


def count_line(sets: list, max_sets: int) -> str:
    visible = sum(1 for s in sets if s.get("hidden") is not True)
    hidden = len(sets) - visible
    line = f"{visible} shown on strips"
    if hidden:
        line += f" · {hidden} hidden"
    return line + f" · {len(sets)} of {max_sets} used"


def views(km, game: str, default_locked=None) -> list[SetView]:
    """One SetView per keyset of `game`, in order. `default_locked(game)`
    says whether keyset 1's keys follow the game's own settings file."""
    sets = km.get_sets(game)
    visible = sum(1 for s in sets if s.get("hidden") is not True)
    cross = km.cross_set_conflicts(game)
    try:
        locked0 = bool(default_locked(game)) if default_locked is not None else False
    except Exception:  # noqa: BLE001
        locked0 = False
    out = []
    for i, s in enumerate(sets):
        _, pairs = km.has_conflicts(game, i)
        conflicts = {s.get(a) for pair in pairs for a in pair if s.get(a)}
        warn, notes = set(), []
        for a_i, a_act, b_i, b_act, key in cross:
            if i not in (a_i, b_i):
                continue
            here, other_i, other_act = ((a_act, b_i, b_act) if a_i == i
                                        else (b_act, a_i, a_act))
            warn.add(key)
            notes.append(f"{cap_text(key)} is {action_label(here)} here and "
                         f"{action_label(other_act)} in keyset {other_i + 1}.")
        is_hidden = s.get("hidden") is True
        out.append(SetView(
            id=s["id"], index=i, keys=s, hidden=is_hidden,
            can_hide=is_hidden or visible > 1, can_delete=i > 0, can_drag=i > 0,
            can_detect=i == 0, locked=locked0 and i == 0,
            conflicts=conflicts, warn=warn, notes=notes))
    return out


def tone_of(view: SetView, action: str) -> str:
    """"conflict", "warn" or "plain" for the key `action` has in this set."""
    value = view.keys.get(action)
    if value and value in view.conflicts:
        return "conflict"
    if value and value in view.warn:
        return "warn"
    return "plain"


def drop_index(other_centres: list[int], y: int, count: int) -> int:
    """Where a dragged set lands for a pointer at `y`: `other_centres` are
    the centre lines of the other rows, top to bottom, and `count` is how
    many sets there are. Never 0: keyset 1 stays first."""
    pos = sum(1 for c in other_centres if c < y)
    return max(1, min(pos, count - 1))


def detect(km, settings_manager, game: str, short: str) -> str:
    """Read the game's own settings file onto keyset 1 (the Settings Keysets
    page's Detect action). Returns the sentence to show."""
    from utils.widgets.keysets import detect as _detect
    try:
        updates = _detect.detect_settings_for_game(game, km, settings_manager)
    except Exception as e:  # noqa: BLE001
        print(f"[Keysets] detect failed: {type(e).__name__}: {e}")
        updates = 0
    if updates:
        return f"Updated {updates} key{'s' if updates != 1 else ''} from {short}'s settings."
    return f"No changes found in {short}'s settings."
