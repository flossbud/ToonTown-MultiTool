"""
Keymap Manager — stores and translates per-game movement/action sets.

Persisted at ~/.config/toontown_multitool/keymaps.json as:

    {
      "version": 2,
      "ttr": [ {id, name, forward, reverse, left, right, jump, book, gags, tasks, map}, ... ],
      "cc":  [ {id, name, forward, reverse, left, right, jump, book, gags, tasks, map, sprint}, ... ]
    }

Set 0 of each game ("Default") represents both what the user physically presses
when that game is foregrounded AND what that game's client expects to receive.
Alternate sets define alternate per-toon client configurations.

Every set carries a stable `"id"` (unique across the whole file). Sets that
lack one, or share one with an earlier set, are given a fresh id on load and
the file is re-saved. Ids survive renames and reordering, so anything that
must keep pointing at "the same bindings" stores the id, never the index.
A set may also carry `"hidden": true`; the key is absent when the set is
visible. Each game keeps at least one visible set: a file in which every set
of a game is hidden loads with set 0 shown again. A hidden set is off the
strips, and no toon sits on it.

Routing (see get_keys_for_game): set 0's keys are always withheld from the
focused game window and routed, hidden or not; any other set's keys only
while a toon is on that set. A set no toon is on, hidden or not, is free:
its keys go to the focused game like normal typing.

Set 0 is pinned: it cannot be deleted or moved (the input engine translates
from it). It may be hidden. Sets 1..7 can be reordered with move_set().

Migration: a top-level list (legacy v1) is detected at load and rewritten as v2
with the list moved into the `ttr` bucket (with up->forward, down->reverse rename)
and a default CC bucket seeded from LogicalActionRegistry.
"""

from __future__ import annotations

import os
import json
import threading
import uuid

from utils import logical_actions
from utils.settings_recovery import SettingsRecovery

GAMES = ("ttr", "cc")

# Left/right pairs of the side-specific modifier keys.
_MODIFIER_TWIN = {
    "Control_L": "Control_R", "Control_R": "Control_L",
    "Shift_L": "Shift_R", "Shift_R": "Shift_L",
    "Alt_L": "Alt_R", "Alt_R": "Alt_L",
}

# Games whose client binds modifiers generically (either side triggers the
# binding). Verified for TTR: a stock install's settings.json has
# `jump: control`, and the client jumps on left AND right Ctrl. Not verified
# for Corporate Clash, so it is left out.
_GENERIC_MODIFIER_GAMES = ("ttr",)


def _seed_default_set(game: str) -> dict:
    """Build a fresh Default set for a game from the registry."""
    s = {"name": "Default"}
    for action in logical_actions.actions_for(game):
        k = logical_actions.default_key(game, action)
        if k is not None:
            s[action] = k
    return s


def _new_set_id(taken: set) -> str:
    """A short random id not in `taken`. The caller adds it to `taken`."""
    while True:
        sid = uuid.uuid4().hex[:8]
        if sid not in taken:
            return sid


class KeymapManager:
    MAX_SETS_PER_GAME = 8

    def __init__(self):
        from utils.build_flavor import config_dir as _config_dir
        config_dir = _config_dir()
        os.makedirs(config_dir, exist_ok=True)
        os.chmod(config_dir, 0o700)
        self._path = os.path.join(config_dir, "keymaps.json")
        self.recovery = SettingsRecovery(self._path)
        self._lock = threading.Lock()
        self._listeners = []
        self._sets: dict[str, list[dict]] = {"ttr": [], "cc": []}
        self._load()

    # ── Persistence ────────────────────────────────────────────────────────

    def _load(self):
        data = self.recovery.load((dict, list), default_factory=lambda: None)

        # v1 detection: top-level list
        if isinstance(data, list):
            print("[KeymapManager] Migrating v1 keymaps.json to v2")
            self._sets = self._migrate_v1_list(self._read_sets("ttr", data))
            self._canonicalize_stored_keys()
            self._normalize_ids_and_visibility()
            self._save()
            return

        # v2
        if isinstance(data, dict) and data.get("version") == 2:
            self._sets = {game: self._read_sets(game, data.get(game, [])) for game in GAMES}
            changed = self._backfill_missing_actions()
            changed |= self._canonicalize_stored_keys()
            changed |= self._normalize_ids_and_visibility()
            if changed or self.recovery.skipped:
                self._save()
            return

        # A missing file needs no copy. A version we cannot read does.
        if data is not None:
            self.recovery.mark_damaged()
        self._sets = {"ttr": [_seed_default_set("ttr")],
                      "cc": [_seed_default_set("cc")]}
        self._normalize_ids_and_visibility()
        self._save()

    def _read_sets(self, game, entries):
        if not isinstance(entries, list):
            self.recovery.skipped_entries(1)
            return [_seed_default_set(game)]
        result = []
        keys = (*logical_actions.actions_for(game), "up", "down", "name")
        for index, entry in enumerate(entries):
            if not isinstance(entry, dict):
                self.recovery.skipped_entries(1)
                # Set zero defines what the game itself expects. An alternate
                # must not silently become the default when set zero is bad.
                if index == 0:
                    result.append(_seed_default_set(game))
                continue
            # Let the existing migration fill only the broken bindings.
            broken = [key for key in keys if not isinstance(entry.get(key, ""), str)]
            if broken:
                self.recovery.skipped_entries(1)
                for key in broken:
                    entry.pop(key, None)
                entry.setdefault("name", "Default" if index == 0 else f"Set {index + 1}")
            result.append(entry)
        return result or [_seed_default_set(game)]

    @staticmethod
    def _migrate_v1_list(legacy: list) -> dict[str, list[dict]]:
        """Convert v1 list-of-sets into v2 {ttr, cc} with up->forward, down->reverse rename."""
        ttr_sets: list[dict] = []
        for entry in legacy:
            if not isinstance(entry, dict):
                continue
            renamed = {}
            for k, v in entry.items():
                if k == "up":
                    renamed["forward"] = v
                elif k == "down":
                    renamed["reverse"] = v
                else:
                    renamed[k] = v
            ttr_sets.append(renamed)
        if not ttr_sets:
            ttr_sets = [_seed_default_set("ttr")]
        # Backfill any missing TTR actions from defaults
        for s in ttr_sets:
            for action in logical_actions.actions_for("ttr"):
                if action not in s:
                    s[action] = logical_actions.default_key("ttr", action) or ""
        return {"ttr": ttr_sets, "cc": [_seed_default_set("cc")]}

    def _backfill_missing_actions(self) -> bool:
        """Ensure every set has every action key. Returns True if anything changed."""
        changed = False
        for game in GAMES:
            sets = self._sets.get(game, [])
            for i, s in enumerate(sets):
                for action in logical_actions.actions_for(game):
                    if action in s:
                        continue
                    if i == 0:
                        fallback = logical_actions.default_key(game, action) or ""
                    else:
                        fallback = sets[0].get(action, "")
                    s[action] = fallback
                    changed = True
        return changed

    def _canonicalize_stored_keys(self) -> bool:
        """Migrate persisted X11 keysym name strings back to raw-char form.

        Historical bug: apply_ttr_controls_to_set() stored 'backslash' for
        TTR's raw '\\' performAction binding. pynput delivers '\\', so the
        stored form never matched. Fix existing keymaps.json files on load.
        """
        _KEYSYM_TO_CHAR = {"backslash": "\\"}
        changed = False
        for game in GAMES:
            for s in self._sets.get(game, []):
                for action in logical_actions.actions_for(game):
                    v = s.get(action)
                    if v in _KEYSYM_TO_CHAR:
                        s[action] = _KEYSYM_TO_CHAR[v]
                        changed = True
        return changed

    def _normalize_ids_and_visibility(self) -> bool:
        """Give every set a unique id, keep `hidden` only as a literal True,
        and make sure each game has a visible set. Returns True if anything
        changed. Caller holds self._lock or is still in __init__."""
        changed = False
        taken: set = set()
        for game in GAMES:
            for s in self._sets.get(game, []):
                sid = s.get("id")
                if isinstance(sid, str) and sid and sid not in taken:
                    taken.add(sid)
                    continue
                s["id"] = _new_set_id(taken)
                taken.add(s["id"])
                changed = True
        for game in GAMES:
            sets = self._sets.get(game, [])
            for s in sets:
                if "hidden" in s and s["hidden"] is not True:
                    del s["hidden"]
                    changed = True
            changed |= self._ensure_visible_locked(game)
        return changed

    def _ensure_visible_locked(self, game: str) -> bool:
        """If every set of `game` is hidden, show set 0 again. Caller holds
        self._lock. Returns True if it changed anything."""
        sets = self._sets.get(game, [])
        if sets and all(s.get("hidden") is True for s in sets):
            sets[0].pop("hidden", None)
            return True
        return False

    def _all_ids_locked(self) -> set:
        return {s["id"] for g in GAMES for s in self._sets.get(g, []) if "id" in s}

    def _index_of_locked(self, game: str, set_id: str) -> int:
        for i, s in enumerate(self._sets.get(game, [])):
            if s.get("id") == set_id:
                return i
        return -1

    def _save(self):
        try:
            self.recovery.before_save()
            with open(self._path, "w") as f:
                json.dump({"version": 2, "ttr": self._sets["ttr"], "cc": self._sets["cc"]}, f, indent=2)
                f.flush()
        except Exception as e:
            print(f"[KeymapManager] Failed to save keymaps: {e}")

    # ── Change notification ────────────────────────────────────────────────

    def on_change(self, callback):
        with self._lock:
            self._listeners.append(callback)

    def _notify(self):
        with self._lock:
            listeners = list(self._listeners)
        for cb in listeners:
            try:
                cb()
            except Exception as e:
                print(f"[KeymapManager] Listener error: {e}")

    # ── Read API ───────────────────────────────────────────────────────────

    def get_sets(self, game: str) -> list:
        with self._lock:
            return [dict(s) for s in self._sets.get(game, [])]

    def get_set(self, game: str, index: int) -> dict | None:
        with self._lock:
            sets = self._sets.get(game, [])
            if 0 <= index < len(sets):
                return dict(sets[index])
            return None

    def get_default(self, game: str) -> dict:
        with self._lock:
            sets = self._sets.get(game, [])
            return dict(sets[0]) if sets else {}

    def get_set_names(self, game: str) -> list:
        with self._lock:
            return [s.get("name", f"Set {i+1}") for i, s in enumerate(self._sets.get(game, []))]

    def num_sets(self, game: str) -> int:
        with self._lock:
            return len(self._sets.get(game, []))

    # ── Ids and visibility ─────────────────────────────────────────────────

    def get_set_ids(self, game: str) -> list:
        """Ids of `game`'s sets, in order (index i is set number i + 1)."""
        with self._lock:
            return [s["id"] for s in self._sets.get(game, [])]

    def get_set_by_id(self, game: str, set_id: str) -> dict | None:
        with self._lock:
            i = self._index_of_locked(game, set_id)
            return dict(self._sets[game][i]) if i >= 0 else None

    def index_of(self, game: str, set_id: str) -> int:
        """Current position of the set with this id, or -1. Positions change
        when sets are deleted or moved; ids do not."""
        with self._lock:
            return self._index_of_locked(game, set_id)

    def id_at(self, game: str, index: int) -> str | None:
        with self._lock:
            sets = self._sets.get(game, [])
            return sets[index]["id"] if 0 <= index < len(sets) else None

    def is_hidden(self, game: str, set_id: str) -> bool:
        with self._lock:
            i = self._index_of_locked(game, set_id)
            return i >= 0 and self._sets[game][i].get("hidden") is True

    def visible_sets(self, game: str) -> list:
        """Copies of `game`'s visible sets, in order. Each carries its "id";
        its number is index_of(game, id) + 1, not its place in this list."""
        with self._lock:
            return [dict(s) for s in self._sets.get(game, [])
                    if s.get("hidden") is not True]

    def lowest_visible_id(self, game: str) -> str | None:
        """Id of the first visible set of `game` (where a toon whose set was
        hidden or deleted goes), or None if the game has no sets."""
        with self._lock:
            for s in self._sets.get(game, []):
                if s.get("hidden") is not True:
                    return s["id"]
            return None

    def set_hidden(self, game: str, set_id: str, hidden: bool) -> bool:
        """Hide or show a set. Refuses (returns False) to hide the last
        visible set of a game or an unknown id; returns True otherwise,
        including when the set was already in the requested state."""
        if game not in GAMES:
            return False
        changed = False
        with self._lock:
            sets = self._sets.get(game, [])
            i = self._index_of_locked(game, set_id)
            if i < 0:
                return False
            s = sets[i]
            if hidden:
                if s.get("hidden") is True:
                    return True
                if not any(o.get("hidden") is not True
                           for j, o in enumerate(sets) if j != i):
                    return False
                s["hidden"] = True
            else:
                if s.get("hidden") is not True:
                    return True
                del s["hidden"]
            self._save()
            changed = True
        if changed:
            self._notify()
        return True

    def move_set(self, game: str, set_id: str, new_index: int) -> bool:
        """Move a set to `new_index`, shifting the sets between. Set 0 is
        pinned: it cannot be moved and nothing can be moved to index 0.
        Returns False for an unknown id, set 0, or an index outside
        1..num_sets-1; True otherwise (also when already there)."""
        if game not in GAMES:
            return False
        with self._lock:
            sets = self._sets.get(game, [])
            i = self._index_of_locked(game, set_id)
            if i <= 0 or not (1 <= new_index < len(sets)):
                return False
            if i == new_index:
                return True
            sets.insert(new_index, sets.pop(i))
            self._save()
        self._notify()
        return True

    def _routed_locked(self, game: str, in_use) -> list:
        """The sets of `game` whose keys the router withholds and routes:
        set 0, and every set in `in_use` (the positions of the sets toons
        are on). Set 0's keys are the game client's own bindings, so freeing
        them would make the focused toon alone act on them, which is the
        asymmetry strict routing exists to prevent; it counts even when it
        is hidden ("hidden" only takes it off the strips) and when no toon
        is on it. A set no toon is on is free: a freed key does in the
        focused game only what any unbound key does. A hidden set is no
        exception to that rule, as no toon sits on one. Caller holds
        self._lock."""
        return [s for i, s in enumerate(self._sets.get(game, []))
                if i == 0 or i in in_use]

    def _client_twin_locked(self, game: str, key: str, in_use) -> str | None:
        """The Default-set key that `key` stands in for, or None.

        The Default set mirrors the game client's own bindings, and the
        client binds modifiers generically: TTR's `jump: control` fires for
        either Ctrl key, but it is stored here as Control_L. So the other
        side (Control_R) is the client's key too. Unless some routed set
        (_routed_locked, by `in_use`) binds that side explicitly, it is
        treated as the stored twin; otherwise it would be an unknown key
        that reaches every toon untranslated. A free set's binding (no toon
        on it, hidden or not) does not count: its key is not withheld, so it
        would reach the focused client, which takes it as the generic
        modifier. Caller holds self._lock.
        """
        twin = _MODIFIER_TWIN.get(key)
        if twin is None or game not in _GENERIC_MODIFIER_GAMES:
            return None
        sets = self._sets.get(game, [])
        if not sets:
            return None
        actions = logical_actions.actions_for(game)
        if not any(sets[0].get(a) == twin for a in actions):
            return None
        if any(s.get(a) == key for s in self._routed_locked(game, in_use) for a in actions):
            return None          # bound in its own right: no aliasing
        return twin

    def get_action_in_set(self, game: str, set_index: int, key: str,
                          in_use) -> str | None:
        """The action `key` triggers in set `set_index` of `game`, or None.
        In set 0 the other side of a generically-bound client modifier
        stands in for it while no set in `in_use` binds that side (see
        _client_twin_locked): pass the router's `in_use`, as for
        get_keys_for_game, so a key is translated exactly when it is
        withheld."""
        with self._lock:
            sets = self._sets.get(game, [])
            if not (0 <= set_index < len(sets)):
                return None
            s = sets[set_index]
            for action in logical_actions.actions_for(game):
                if s.get(action) == key:
                    return action
            if set_index == 0:
                twin = self._client_twin_locked(game, key, in_use)
                if twin is not None:
                    for action in logical_actions.actions_for(game):
                        if s.get(action) == twin:
                            return action
            return None

    def get_key_for_action(self, game: str, set_index: int, action: str) -> str | None:
        with self._lock:
            sets = self._sets.get(game, [])
            if not (0 <= set_index < len(sets)):
                return None
            return sets[set_index].get(action)

    def get_all_keys(self) -> frozenset:
        """Union of every action's bound key across both games and all sets."""
        with self._lock:
            keys = set()
            for game in GAMES:
                for s in self._sets.get(game, []):
                    for action in logical_actions.actions_for(game):
                        k = s.get(action)
                        if k:
                            keys.add(k)
            return frozenset(keys)

    def get_keys_for_game(self, game: str, in_use) -> frozenset:
        """Union of every action's bound key for ONE game, across its routed
        sets: set 0, and the sets in `in_use`, the positions of the sets
        toons are on (see _routed_locked).

        Unlike get_all_keys() this is scoped to a single game, so a key that is
        an action only in the OTHER game is excluded. The input dispatcher uses
        this to classify a physical key through the FOREGROUND game's key
        universe only -- otherwise e.g. CC's book=Escape would make Escape
        count as movement in a TTR session and shadow the chat-close branch.
        The same union is what the grabber withholds from the focused window,
        so a key is routed exactly when it is withheld.

        A set no toon is on is left out, hidden or not: a key only it binds
        would be withheld and then routed to nobody. Left out, it goes on
        like a key no set binds, to the focused game like normal typing. A
        key bound in a free set and a routed one follows the routed one.
        Every change of `in_use` (a toon onto or off a set, on or off
        passthru, its window gone) must decide the grabs again; the session
        asks for that (InputService.recheck_focused).
        """
        if game not in GAMES:
            return frozenset()
        with self._lock:
            keys = set()
            for s in self._routed_locked(game, in_use):
                for action in logical_actions.actions_for(game):
                    k = s.get(action)
                    if k:
                        keys.add(k)
            # The other side of a generically-bound client modifier is the
            # client's key as well (see _client_twin_locked): it must be
            # withheld from the focused window and routed like its twin.
            for side in _MODIFIER_TWIN:
                if side not in keys and self._client_twin_locked(game, side, in_use) is not None:
                    keys.add(side)
            return frozenset(keys)

    def get_default_keys(self, game: str) -> frozenset:
        """The set of keys bound in this game's Default set."""
        with self._lock:
            sets = self._sets.get(game, [])
            if not sets:
                return frozenset()
            s = sets[0]
            return frozenset(v for a in logical_actions.actions_for(game) if (v := s.get(a)))

    # ── Write API (Task 4 expands this further) ────────────────────────────

    def update_set_key(self, game: str, set_index: int, action: str, key: str):
        if game not in GAMES:
            return
        if not logical_actions.supports(game, action):
            return
        changed = False
        with self._lock:
            sets = self._sets.get(game, [])
            if 0 <= set_index < len(sets):
                if sets[set_index].get(action) != key:
                    sets[set_index][action] = key
                    self._save()
                    changed = True
        if changed:
            self._notify()

    def update_set_key_by_id(self, game: str, set_id: str, action: str, key: str) -> bool:
        """Resolve and update a stable target under one lock.

        Returns False for an unknown target or unsupported action. A valid
        unchanged binding succeeds without notifying, as with index writes.
        """
        if game not in GAMES or not logical_actions.supports(game, action):
            return False
        changed = False
        with self._lock:
            index = self._index_of_locked(game, set_id)
            if index < 0:
                return False
            entry = self._sets[game][index]
            if entry.get(action) != key:
                entry[action] = key
                self._save()
                changed = True
        if changed:
            self._notify()
        return True

    def next_default_name(self, game: str, exclude_index: int = -1) -> str:
        with self._lock:
            return self._next_default_name_locked(game, exclude_index)

    def _next_default_name_locked(self, game: str, exclude_index: int = -1) -> str:
        """Caller must hold self._lock."""
        existing = set()
        for i, s in enumerate(self._sets.get(game, [])):
            if i == exclude_index:
                continue
            n = s.get("name", "")
            if n == "New Set" or (n.startswith("New Set ") and n[8:].isdigit()):
                existing.add(n)
        if "New Set" not in existing:
            return "New Set"
        i = 1
        while f"New Set {i}" in existing:
            i += 1
        return f"New Set {i}"

    def add_set(self, game: str, name: str | None = None, keys: dict | None = None) -> str | None:
        """Append a visible set. Returns its id, or None if the game is
        unknown or already has MAX_SETS_PER_GAME sets."""
        if game not in GAMES:
            return None
        action_map: dict[str, str] = {}
        for action in logical_actions.actions_for(game):
            if keys and action in keys:
                action_map[action] = keys[action]
            else:
                action_map[action] = logical_actions.default_key(game, action) or ""
        with self._lock:
            sets = self._sets.setdefault(game, [])
            if len(sets) >= self.MAX_SETS_PER_GAME:
                return None
            chosen_name = name if name is not None else self._next_default_name_locked(game)
            set_id = _new_set_id(self._all_ids_locked())
            sets.append({"id": set_id, "name": chosen_name, **action_map})
            self._save()
        self._notify()
        return set_id

    def delete_set(self, game: str, index: int):
        if game not in GAMES:
            return
        if index <= 0:
            # Default (index 0) is protected; negative indices are also rejected.
            return
        changed = False
        with self._lock:
            sets = self._sets.get(game, [])
            if index < len(sets):
                sets.pop(index)
                # Deleting the last visible set must not leave the game with
                # none to pick: show set 0 again.
                self._ensure_visible_locked(game)
                self._save()
                changed = True
        if changed:
            self._notify()

    def update_set_name(self, game: str, index: int, name: str):
        if game not in GAMES:
            return
        changed = False
        with self._lock:
            sets = self._sets.get(game, [])
            if 0 <= index < len(sets):
                sets[index]["name"] = name
                self._save()
                changed = True
        if changed:
            self._notify()

    def has_conflicts(self, game: str, set_index: int) -> tuple[bool, list[tuple[str, str]]]:
        """Return (has_conflict, list of conflicting action pairs)."""
        with self._lock:
            sets = self._sets.get(game, [])
            if not (0 <= set_index < len(sets)):
                return (False, [])
            s = sets[set_index]
            by_key: dict[str, list[str]] = {}
            for action in logical_actions.actions_for(game):
                k = s.get(action)
                if not k:
                    continue
                by_key.setdefault(k, []).append(action)
        pairs: list[tuple[str, str]] = []
        for actions in by_key.values():
            if len(actions) > 1:
                for i in range(len(actions)):
                    for j in range(i + 1, len(actions)):
                        pairs.append((actions[i], actions[j]))
        return (bool(pairs), pairs)

    def cross_set_conflicts(self, game: str) -> list[tuple[int, str, int, str, str]]:
        """Bindings in two DIFFERENT sets of `game` that share one key but
        mean DIFFERENT actions, as (set_a, action_a, set_b, action_b, key)
        with set_a < set_b. One key driving two toons differently is almost
        always an accident; the same action on the same key across sets is
        the normal broadcast case (every added set seeds from the game
        defaults) and is not reported. Same-set duplicates are
        has_conflicts()'s job."""
        with self._lock:
            by_key: dict[str, list[tuple[int, str]]] = {}
            for idx, s in enumerate(self._sets.get(game, [])):
                for action in logical_actions.actions_for(game):
                    k = s.get(action)
                    if not k:
                        continue
                    by_key.setdefault(k, []).append((idx, action))
        out: list[tuple[int, str, int, str, str]] = []
        for key, entries in by_key.items():
            for i in range(len(entries)):
                for j in range(i + 1, len(entries)):
                    (set_a, act_a), (set_b, act_b) = entries[i], entries[j]
                    if set_a == set_b or act_a == act_b:
                        continue
                    out.append((set_a, act_a, set_b, act_b, key))
        return out
