"""Pure hotkey action registry - the single source of bindable actions.

Dispatch deliberately lives elsewhere (utils/hotkey_dispatch.py wires ids
to live objects); this module must stay importable with no Qt/X deps.

Binding resolution: settings[HOTKEY_BINDINGS] maps action_id -> chord
string or None. ABSENT id = use the registry default (so refresh
works on first run with no migration); EXPLICIT None = user cleared the
binding. Invalid ids/chords are dropped defensively (hand-edited config).
"""
from __future__ import annotations

import sys
from dataclasses import dataclass

from utils.hotkey_chords import parse_chord, chord_error, format_chord
from utils.settings_keys import HOTKEY_BINDINGS

# A stock MacBook keyboard sends media/system actions for bare F-keys (F5 is
# the Dictation key - pressing it pops the "enable Dictation?" dialog and no
# F5 ever reaches Carbon; live 2026-07-05). The refresh default must work out
# of the box, so darwin gets a modifier chord instead. Users who set the
# "Use F1, F2... as standard function keys" system toggle can still bind F5
# by hand; ABSENT settings entries resolve to this default with no migration.
_REFRESH_DEFAULT = "ctrl+alt+r" if sys.platform == "darwin" else "F5"


@dataclass(frozen=True)
class HotkeyAction:
    id: str
    label: str
    category: str          # Settings-card grouping
    default_chord: str | None = None
    repeat_ok: bool = False   # accept X auto-repeat while held


# These are strip controls. The classic window has no equivalent.
STRIP_ONLY = frozenset({"passthru.toggle", "instant.toggle", "chat.toggle"})
KEYSET_NUMBERS = range(1, 9)  # The numbers on the strip, including gaps.

ACTIONS = (
    HotkeyAction("overlay.toggle_cards", "Hide/Show cards", "Float UI"),
    HotkeyAction("overlay.scale_up", "Scale cluster up", "Float UI", repeat_ok=True),
    HotkeyAction("overlay.scale_down", "Scale cluster down", "Float UI", repeat_ok=True),
    *(HotkeyAction(f"launch.slot_{n}", f"Account {n}", "Launch accounts")
      for n in range(1, 5)),

    HotkeyAction("service.toggle", "Start or stop all toons", "All toons"),
    HotkeyAction("clicksync.toggle_all", "Toggle Click Sync for all TTR toons", "All toons"),
    HotkeyAction("keepalive.toggle_all", "Toggle Keep-Alive for all", "All toons"),
    HotkeyAction("app.refresh", "Refresh game windows", "All toons",
                 default_chord=_REFRESH_DEFAULT),

    HotkeyAction("clicksync.toggle", "Toggle Click Sync (TTR)", "Focused toon"),
    HotkeyAction("keepalive.toggle", "Toggle Keep-Alive", "Focused toon"),
    HotkeyAction("instant.toggle", "Toggle Instant Action (TTR)", "Focused toon"),
    HotkeyAction("chat.toggle", "Toggle per-toon chat", "Focused toon"),
    # A correction to the app's belief. Does not type into the game.
    HotkeyAction("chat.line_toggle", "Mark chat line open / closed", "Focused toon"),

    HotkeyAction("keyset.next", "Next keyset", "Keysets"),
    HotkeyAction("keyset.previous", "Previous keyset", "Keysets"),
    HotkeyAction("passthru.toggle", "Toggle passthru", "Keysets"),
    *(HotkeyAction(f"keyset.select_{n}", f"Switch to keyset {n}", "Keysets")
      for n in KEYSET_NUMBERS),
)

_BY_ID = {a.id: a for a in ACTIONS}


def action_by_id(action_id: str) -> HotkeyAction:
    return _BY_ID[action_id]


def effective_bindings(settings_manager) -> dict[str, str]:
    """action_id -> canonical chord string, for every BOUND action."""
    stored = settings_manager.get(HOTKEY_BINDINGS, {}) or {}
    if not isinstance(stored, dict):
        stored = {}                       # hand-edited config: wrong type
    out: dict[str, str] = {}
    for action in ACTIONS:
        if action.id in stored:
            chord_text = stored[action.id]
            if chord_text is None:
                continue                      # explicitly cleared
            try:
                chord = parse_chord(chord_text)
            except ValueError:
                chord_text = action.default_chord      # corrupt -> default
            else:
                if chord_error(chord) is not None:
                    continue                  # guardrail violation -> unbound
                chord_text = format_chord(chord)
        else:
            chord_text = action.default_chord
        if chord_text:
            out[action.id] = chord_text
    return out


def make_hotkey_hook(settings_manager):
    """(mods: frozenset, keys: frozenset) -> action_id|None against the
    CURRENT effective bindings. Rebuilds its table on HOTKEY_BINDINGS
    changes via the manager's on_change (cheap: the table is a small dict).

    PURE exact-set lookup keyed by the chord's full keys-frozenset, so
    multi-key bindings are matchable: pass frozenset({key}) to match a
    single-key binding, or the full held key set to match a two-key one.
    The two-step preference (full held set first, then the just-pressed
    key alone) lives in HotkeyManager, keeping this hook a pure lookup."""
    table = {}

    def _rebuild(*_a):
        table.clear()
        for action_id, chord_text in effective_bindings(settings_manager).items():
            c = parse_chord(chord_text)
            # First-wins on duplicate chords (effective_bindings iterates in
            # ACTIONS order), mirroring the X11 provider's _compile_bindings.
            table.setdefault((c.mods, c.keys), action_id)

    _rebuild()
    on_change = getattr(settings_manager, "on_change", None)
    if on_change is not None:
        on_change(lambda key, _v: _rebuild() if key == HOTKEY_BINDINGS else None)
    return lambda mods, keys: table.get((frozenset(mods), frozenset(keys)))
