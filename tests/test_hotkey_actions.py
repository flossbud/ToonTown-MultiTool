from utils.hotkey_actions import ACTIONS, action_by_id, effective_bindings
from utils.settings_keys import HOTKEY_BINDINGS

# The refresh default is platform-dependent (bare F5 is the Dictation
# media key on Mac laptop keyboards, so darwin defaults to a modifier
# chord). Assertions compare against the registry's own answer.
_REFRESH = action_by_id("app.refresh").default_chord
_REFRESH_MODS = frozenset(p for p in _REFRESH.split("+")
                          if p in ("ctrl", "alt", "shift", "super"))
_REFRESH_KEYS = frozenset(p for p in _REFRESH.split("+")
                          if p not in ("ctrl", "alt", "shift", "super"))


class _FakeSettings:
    def __init__(self, data=None):
        self._d = dict(data or {})
    def get(self, key, default=None):
        return self._d.get(key, default)


def test_registry_ids_and_defaults():
    ids = [a.id for a in ACTIONS]
    from utils.keymap_manager import KeymapManager
    assert len(set(ids)) == len(ids)
    assert {"clicksync.toggle", "clicksync.toggle_all", "chat.line_toggle",
            "keepalive.toggle", "keyset.next", "keyset.previous"} <= set(ids)
    assert {i for i in ids if i.startswith("keyset.select_")} == {
        f"keyset.select_{n}" for n in range(1, KeymapManager.MAX_SETS_PER_GAME + 1)}
    import sys
    assert action_by_id("app.refresh").default_chord == (
        "ctrl+alt+r" if sys.platform == "darwin" else "F5")
    assert action_by_id("overlay.toggle_cards").default_chord is None
    assert action_by_id("overlay.scale_up").repeat_ok is True
    assert action_by_id("service.toggle").label == "Start or stop all toons"
    assert action_by_id("service.toggle").repeat_ok is False


def test_effective_bindings_defaults_absent_null():
    # Empty config -> only the actions with defaults are bound.
    eff = effective_bindings(_FakeSettings())
    assert eff["app.refresh"] == _REFRESH
    assert eff == {"app.refresh": _REFRESH}
    assert "overlay.toggle_cards" not in eff
    # Explicit null CLEARS a default; explicit chord overrides it.
    eff = effective_bindings(_FakeSettings({
        HOTKEY_BINDINGS: {"app.refresh": None,
                          "overlay.toggle_cards": "ctrl+alt+h"}}))
    assert "app.refresh" not in eff
    assert eff["overlay.toggle_cards"] == "ctrl+alt+h"


def test_effective_bindings_drops_invalid_entries():
    eff = effective_bindings(_FakeSettings({
        HOTKEY_BINDINGS: {"app.refresh": "not a + chord +",
                          "no.such.action": "ctrl+9",
                          "clicksync.toggle": "h"}}))   # guardrail violation
    assert eff["app.refresh"] == _REFRESH  # invalid override -> default survives
    assert "no.such.action" not in eff
    assert "clicksync.toggle" not in eff


def test_default_chords_are_canonical_and_bindable():
    from utils.hotkey_chords import parse_chord, chord_error, format_chord
    for action in ACTIONS:
        if action.default_chord is None:
            continue
        chord = parse_chord(action.default_chord)
        assert chord_error(chord) is None, action.id
        assert format_chord(chord) == action.default_chord, action.id


def test_effective_bindings_canonicalizes_and_survives_wrong_type():
    eff = effective_bindings(_FakeSettings({
        HOTKEY_BINDINGS: {"overlay.toggle_cards": "alt+ctrl+H"}}))
    assert eff["overlay.toggle_cards"] == "ctrl+alt+h"
    eff = effective_bindings(_FakeSettings({HOTKEY_BINDINGS: "oops"}))
    assert eff["app.refresh"] == _REFRESH  # wrong-typed store -> defaults only
    assert "overlay.toggle_cards" not in eff


def test_make_hotkey_hook_matches_and_tracks_changes():
    from utils.hotkey_actions import make_hotkey_hook

    class _S(_FakeSettings):
        def __init__(self, data=None):
            super().__init__(data)
            self._cbs = []
        def on_change(self, cb):
            self._cbs.append(cb)
        def set(self, key, value):
            self._d[key] = value
            for cb in self._cbs:
                cb(key, value)

    s = _S()
    hook = make_hotkey_hook(s)
    assert hook(_REFRESH_MODS, _REFRESH_KEYS) == "app.refresh"
    assert hook(frozenset({"ctrl"}), frozenset({"2"})) is None
    assert hook(frozenset({"ctrl", "alt"}), frozenset({"h"})) is None
    s.set(HOTKEY_BINDINGS, {"overlay.toggle_cards": "ctrl+alt+h"})
    assert hook(frozenset({"ctrl", "alt"}),
                frozenset({"h"})) == "overlay.toggle_cards"


def test_make_hotkey_hook_duplicate_chord_first_wins():
    from utils.hotkey_actions import make_hotkey_hook

    # overlay.toggle_cards precedes app.refresh in ACTIONS order; binding
    # it to the refresh default chord creates a duplicate. First-wins,
    # mirroring the X11 provider's _compile_bindings.
    s = _FakeSettings({HOTKEY_BINDINGS: {"overlay.toggle_cards": _REFRESH}})
    hook = make_hotkey_hook(s)
    assert hook(_REFRESH_MODS, _REFRESH_KEYS) == "overlay.toggle_cards"


def test_make_hotkey_hook_multikey_keyset_matching():
    from utils.hotkey_actions import make_hotkey_hook

    # The hook is a PURE (mods, keys-frozenset) table lookup: a multi-key
    # chord matches its exact full keys-set and nothing else. The two-step
    # preference (full held set first, then the just-pressed key alone)
    # lives in HotkeyManager, not here.
    s = _FakeSettings({HOTKEY_BINDINGS: {"overlay.toggle_cards": "ctrl+h+t"}})
    hook = make_hotkey_hook(s)
    assert hook(frozenset({"ctrl"}),
                frozenset({"h", "t"})) == "overlay.toggle_cards"
    assert hook(frozenset({"ctrl"}), frozenset({"h"})) is None
    assert hook(frozenset({"ctrl"}), frozenset({"t"})) is None
    # exact-set matching: a superset never matches
    assert hook(frozenset({"ctrl"}), frozenset({"h", "t", "x"})) is None
    # default bindings still resolve
    assert hook(_REFRESH_MODS, _REFRESH_KEYS) == "app.refresh"


def test_retired_profile_shortcuts_never_take_a_key():
    from utils.hotkey_actions import make_hotkey_hook
    settings = _FakeSettings({HOTKEY_BINDINGS: {"profile.load_2": "ctrl+alt+w"}})
    hook = make_hotkey_hook(settings)
    assert not any(a.id.startswith("profile.") for a in ACTIONS)
    for n in range(1, 6):
        assert hook({"ctrl"}, {str(n)}) is None
    assert hook(frozenset({"ctrl", "alt"}), frozenset({"w"})) is None
    assert not any(key.startswith("profile.") for key in effective_bindings(settings))
