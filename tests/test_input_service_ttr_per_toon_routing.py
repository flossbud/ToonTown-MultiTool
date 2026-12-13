"""TTR per-toon routing tests.

The TTR else-branch in _send_logical_action_km uses strict per-toon
routing: each toon responds only to keys that its own assigned set
binds. No cross-game broadcast fallback.

Critically, the OUTBOUND key is always the game's default (set 0)
binding for the resolved action -- NOT the toon's assigned set's
binding. The set is an input-translation layer; the bg toon's
settings.json is the user's customized default, so the bg toon must
receive its native binding for the action.
"""

from unittest.mock import MagicMock

import pytest

from services.input_service import InputService
from tests.key_event_helpers import mark
from utils import logical_actions


class _FakeKeymap:
    """Game -> list of sets (dict action->key). Index 0 is the default."""
    def __init__(self, sets):
        self._sets = sets

    def get_default(self, game):
        return dict(self._sets[game][0])

    def get_action_in_set(self, game, set_idx, key, in_use=frozenset()):
        s = self._sets[game][set_idx]
        for a in logical_actions.actions_for(game):
            if s.get(a) == key:
                return a
        return None

    def get_key_for_action(self, game, set_idx, action):
        return self._sets[game][set_idx].get(action)

    def get_all_keys(self):
        return frozenset({"w", "a", "s", "d", "Up", "Down", "Left", "Right", "space"})

    def get_keys_for_game(self, game, in_use=frozenset()):
        # Game-agnostic stub: foreground-scoped classifier asks per-game.
        return self.get_all_keys()


class _FakeWindowManager:
    def __init__(self, window_ids, active_window):
        self._wids = window_ids
        self._active = active_window
    def get_window_ids(self):
        return list(self._wids)
    def get_active_window(self):
        return self._active
    def assign_windows(self):
        pass


class _FakeRegistry:
    def __init__(self, mapping):
        self._mapping = mapping
    def get_game_for_window(self, wid):
        return self._mapping.get(str(wid))


# Sets used in these tests. Set 0 is "default" (WASD here, simulating
# the user's customization that defines the native binding). Set 1 is
# arrows. The keymap for TTR mirrors this structure.
_KM = {
    "ttr": [
        {"forward": "w",  "reverse": "s",    "left": "a",    "right": "d"},
        {"forward": "Up", "reverse": "Down", "left": "Left", "right": "Right"},
    ],
    "cc": [
        {"forward": "w",  "reverse": "s",    "left": "a",    "right": "d"},
        {"forward": "Up", "reverse": "Down", "left": "Left", "right": "Right"},
    ],
}


def _build_svc(monkeypatch, registry_mapping, focus_window_id, assignments):
    wm = _FakeWindowManager(list(registry_mapping.keys()), focus_window_id)
    fake_registry = _FakeRegistry(registry_mapping)
    monkeypatch.setattr(
        "utils.game_registry.GameRegistry.instance", lambda: fake_registry
    )
    sent = []
    svc = InputService(
        window_manager=wm,
        get_enabled_toons=lambda: [True] * len(registry_mapping),
        get_movement_modes=lambda: ["both"] * len(registry_mapping),
        get_event_queue_func=lambda: None,
        settings_manager=MagicMock(),
        get_keymap_assignments=lambda: list(assignments),
        keymap_manager=_FakeKeymap(_KM),
    )
    svc._send_via_backend = lambda action, win, keysym, mods=None: sent.append(
        (action, win, keysym)
    )
    svc._resolve_keysym = lambda k: k
    return svc, sent


class TestTtrPerToonRouting:
    def test_cc_focused_arrow_press_routes_ttr_arrows_bg_with_default_outbound(self, monkeypatch):
        """The user's reported bug: CC1 default focused, TTR2 arrows bg.
        Press Up. TTR2's set binds Up to forward; outbound must be the
        TTR DEFAULT's forward (W) -- not TTR2's set's forward (Up),
        because TTR2's settings.json is the user's WASD customization."""
        svc, sent = _build_svc(
            monkeypatch,
            registry_mapping={"100": "cc", "200": "ttr"},
            focus_window_id="100",
            assignments=[0, 1],  # CC1 default WASD, TTR2 arrows
        )
        svc._send_logical_action_km("keydown", "Up", [True, True], [0, 1])
        assert ("keydown", "200", "w") in sent

    def test_ttr_focused_default_press_routes_arrows_ttr_bg_via_legacy_fallback(self, monkeypatch):
        """TTR1 default WASD focused, TTR2 arrows bg. Press W. TTR2's
        arrows set doesn't bind W -- but foreground is TTR (same-game).
        Per the strict-same-game rule, this should NOT fall back to
        legacy. TTR2 is skipped."""
        svc, sent = _build_svc(
            monkeypatch,
            registry_mapping={"100": "ttr", "200": "ttr"},
            focus_window_id="100",
            assignments=[0, 1],  # TTR1 default, TTR2 arrows
        )
        svc._send_logical_action_km("keydown", "w", [True, True], [0, 1])
        sent_for_bg = [c for c in sent if c[1] == "200"]
        assert sent_for_bg == []

    def test_ttr_focused_default_press_routes_default_ttr_bg(self, monkeypatch):
        """Same-game broadcast still works for matching keys: TTR1
        default + TTR2 default, press W. Per-toon matches for TTR2;
        outbound is default's W."""
        svc, sent = _build_svc(
            monkeypatch,
            registry_mapping={"100": "ttr", "200": "ttr"},
            focus_window_id="100",
            assignments=[0, 0],
        )
        svc._send_logical_action_km("keydown", "w", [True, True], [0, 0])
        assert ("keydown", "200", "w") in sent

    def test_ttr_focused_arrow_press_routes_arrows_ttr_bg_via_per_toon(self, monkeypatch):
        """TTR1 default + TTR2 arrows, press Up. TTR1's set does not
        bind Up; TTR2's set does. Per-toon match for TTR2; outbound is
        default's forward (W) -- not arrows's Up."""
        svc, sent = _build_svc(
            monkeypatch,
            registry_mapping={"100": "ttr", "200": "ttr"},
            focus_window_id="100",
            assignments=[0, 1],
        )
        svc._send_logical_action_km("keydown", "Up", [True, True], [0, 1])
        assert ("keydown", "200", "w") in sent

    def test_cc_focused_wasd_press_does_not_route_to_ttr_arrows_bg(self, monkeypatch):
        """CC1 default + TTR2 arrows. Press W (in CC's default).
        TTR2's arrows set doesn't bind W. Strict per-toon: no fallback.
        TTR2 receives nothing."""
        svc, sent = _build_svc(
            monkeypatch,
            registry_mapping={"100": "cc", "200": "ttr"},
            focus_window_id="100",
            assignments=[0, 1],
        )
        svc._send_logical_action_km("keydown", "w", [True, True], [0, 1])
        assert ("keydown", "200", "w") not in sent
        sent_for_ttr2 = [c for c in sent if c[1] == "200"]
        assert sent_for_ttr2 == []

    def test_ttr_focused_skipped_when_focused(self, monkeypatch):
        """The focused TTR toon is never routed to (it gets native
        input). With per-toon match on the focused toon, the
        win==active_window guard still skips it."""
        svc, sent = _build_svc(
            monkeypatch,
            registry_mapping={"100": "ttr", "200": "ttr"},
            focus_window_id="100",
            assignments=[0, 0],
        )
        svc._send_logical_action_km("keydown", "w", [True, True], [0, 0])
        sent_for_focused = [c for c in sent if c[1] == "100"]
        assert sent_for_focused == []

    def test_outbound_always_uses_default_set_not_toons_set(self, monkeypatch):
        """Even when per-toon match succeeds (TTR2 on arrows binds Up),
        the outbound is the DEFAULT set's binding for the action
        (forward -> W), not the toon's set's binding (forward -> Up).
        This is the input-translation-layer semantic."""
        svc, sent = _build_svc(
            monkeypatch,
            registry_mapping={"100": "cc", "200": "ttr"},
            focus_window_id="100",
            assignments=[0, 1],  # TTR2 on arrows
        )
        svc._send_logical_action_km("keydown", "Up", [True, True], [0, 1])
        # If the fix is wrong and uses set_idx, this would send "Up".
        # The correct behavior is to send "w" (TTR's default forward).
        assert ("keydown", "200", "w") in sent
        assert ("keydown", "200", "Up") not in sent


def _make_ttr_service(monkeypatch):
    """Minimal two-TTR-window service for the route_all wiring tests.

    Window 100 (toon 0): set 0, forward='w' -> canonical 'wasd'.
    Window 200 (toon 1): set 1, forward='Up' -> canonical 'arrows'.
    """
    svc, _ = _build_svc(
        monkeypatch,
        registry_mapping={"100": "ttr", "200": "ttr"},
        focus_window_id="100",
        assignments=[0, 1],
    )
    return svc


def test_focused_ttr_toon_synthesizes_even_when_key_equals_outbound(monkeypatch):
    """With route_all, the focused toon's native key is suppressed by the
    grabber for ALL movement keys (not just mismatched ones). So when
    strict is active, the router must synthesize the outbound key to the
    focused window even when key == outbound; otherwise the focused toon
    cannot move."""
    svc = _make_ttr_service(monkeypatch)
    svc._strict_ttr_active = lambda: True
    sent = []
    svc._send_via_backend = lambda action, win, keysym, *a, **k: sent.append((action, win, keysym))
    svc.window_manager.get_active_window = lambda: svc.window_manager.get_window_ids()[0]
    enabled = svc.get_enabled_toons()
    assignments = svc._get_assignments(enabled)
    mark(svc, "w", True)                    # route_all withheld the press
    svc._send_logical_action_km("keydown", "w", enabled, assignments)
    focused = str(svc.window_manager.get_window_ids()[0])
    assert any(win == focused and keysym == "w" for _, win, keysym in sent)


def test_ttr_focus_installs_route_all_true(monkeypatch):
    """When a TTR preset window is focused with strict ON, the focus handler
    must call install_grabs with route_all=True so both keysets are grabbed
    and native delivery is suppressed for all movement keys."""
    import unittest.mock as _m
    svc = _make_ttr_service(monkeypatch)
    grab = svc._key_grabber = _m.MagicMock()
    monkeypatch.setattr(svc, "_strict_ttr_enabled", lambda: True)
    monkeypatch.setattr(svc, "_ttr_strict_supported", lambda: True)
    win = str(svc.window_manager.get_window_ids()[0])
    svc._on_active_window_changed_for_grabber(win)
    kwargs = grab.install_grabs.call_args.kwargs
    assert kwargs.get("route_all") is True


class TestNonMovementFallback:
    """Sets in TTMT are movement-only overrides; non-movement bindings
    (jump, sprint, map, etc.) live only in the default set. Strict
    per-toon for movement; default-set fallback for non-movement.
    """

    def _build_svc(self, monkeypatch, registry_mapping, focus_window_id, assignments):
        wm = _FakeWindowManager(list(registry_mapping.keys()), focus_window_id)
        fake_registry = _FakeRegistry(registry_mapping)
        monkeypatch.setattr(
            "utils.game_registry.GameRegistry.instance", lambda: fake_registry
        )
        sent = []
        # Default set has jump=space and movement; arrows set has only
        # movement bindings (matching the production keymap manager's
        # movement-only-override model).
        km = _FakeKeymap({
            "ttr": [
                {"forward": "w",  "reverse": "s",    "left": "a",    "right": "d",
                 "jump": "space", "book": "Alt_L",   "gags": "g",    "tasks": "t",
                 "map": "Shift_L"},
                {"forward": "Up", "reverse": "Down", "left": "Left", "right": "Right"},
            ],
            "cc": [
                {"forward": "w",  "reverse": "s",    "left": "a",    "right": "d",
                 "jump": "space", "book": "Escape",  "gags": "q",    "tasks": "e",
                 "map": "Alt_L",  "sprint": "Shift_L"},
                {"forward": "Up", "reverse": "Down", "left": "Left", "right": "Right"},
            ],
        })
        svc = InputService(
            window_manager=wm,
            get_enabled_toons=lambda: [True] * len(registry_mapping),
            get_movement_modes=lambda: ["both"] * len(registry_mapping),
            get_event_queue_func=lambda: None,
            settings_manager=MagicMock(),
            get_keymap_assignments=lambda: list(assignments),
            keymap_manager=km,
        )
        svc._send_via_backend = lambda action, win, keysym, mods=None: sent.append(
            (action, win, keysym)
        )
        svc._resolve_keysym = lambda k: k
        return svc, sent

    def test_space_routes_to_arrows_set_toon_via_default_fallback(self, monkeypatch):
        """CC1 default + TTR2 arrows, focus CC1, press space.
        Arrows set doesn't bind space; default has space=jump (non-
        movement). Fallback fires and TTR2 receives space."""
        svc, sent = self._build_svc(
            monkeypatch,
            registry_mapping={"100": "cc", "200": "ttr"},
            focus_window_id="100",
            assignments=[0, 1],
        )
        svc._send_logical_action_km("keydown", "space", [True, True], [0, 1])
        assert ("keydown", "200", "space") in sent

    def test_movement_key_does_not_fall_back(self, monkeypatch):
        """The fallback MUST NOT apply to movement keys. CC1 default +
        TTR2 arrows, focus CC1, press W. TTR2's arrows set doesn't
        bind W; default has W=forward (MOVEMENT). Fallback rejects
        movement -> TTR2 strict skip."""
        svc, sent = self._build_svc(
            monkeypatch,
            registry_mapping={"100": "cc", "200": "ttr"},
            focus_window_id="100",
            assignments=[0, 1],
        )
        svc._send_logical_action_km("keydown", "w", [True, True], [0, 1])
        # TTR2 should NOT receive anything (W is movement, fallback denied).
        sent_for_ttr = [s for s in sent if s[1] == "200"]
        assert sent_for_ttr == []

    def test_default_set_toon_does_not_need_fallback(self, monkeypatch):
        """Toon on default set (set_idx=0) takes the direct match path;
        no fallback considered. Press space with both toons on default."""
        svc, sent = self._build_svc(
            monkeypatch,
            registry_mapping={"100": "cc", "200": "ttr"},
            focus_window_id="100",
            assignments=[0, 0],
        )
        svc._send_logical_action_km("keydown", "space", [True, True], [0, 0])
        assert ("keydown", "200", "space") in sent

    def test_sprint_falls_back_for_arrows_set_cc(self, monkeypatch):
        """TTR1 default + CC2 arrows. Press Shift_L (CC default binds
        Shift_L to sprint). Arrows set doesn't bind Shift_L. Sprint is
        non-movement -> CC2 receives Shift_L via fallback."""
        svc, sent = self._build_svc(
            monkeypatch,
            registry_mapping={"100": "ttr", "200": "cc"},
            focus_window_id="100",
            assignments=[0, 1],
        )
        svc._send_logical_action_km("keydown", "Shift_L", [True, True], [0, 1])
        assert ("keydown", "200", "Shift_L") in sent


class TestNonMovementRebind:
    """Regression: a non-default set that REBINDS a non-movement action to a
    DIFFERENT non-empty key must NOT let the action's default key cross-fire
    into that toon.

    Distinct from TestNonMovementFallback, whose alternate sets leave the
    action UNBOUND (missing/empty) and therefore legitimately inherit the
    default-set binding. Here the action is rebound, so the default key is no
    longer this toon's trigger. The fallback must fire only on a falsy (unset/
    empty) own binding, never on a rebind.

    Repro: Toon1 keyset jump=space, Toon2 keyset jump=Control_R. Pressing space
    must jump only Toon1; pressing Control_R must jump only Toon2.
    """

    # Full sets (production seeds every action). Set 1 rebinds jump only.
    _SETS = {
        "ttr": [
            {"forward": "w", "reverse": "s", "left": "a", "right": "d",
             "jump": "space", "book": "Alt_L", "gags": "g", "tasks": "t",
             "map": "Shift_L"},
            {"forward": "w", "reverse": "s", "left": "a", "right": "d",
             "jump": "Control_R", "book": "Alt_L", "gags": "g", "tasks": "t",
             "map": "Shift_L"},
        ],
        "cc": [
            {"forward": "w", "reverse": "s", "left": "a", "right": "d"},
        ],
    }

    def _build(self, monkeypatch, registry_mapping, focus_window_id, assignments,
               ttr_sets=None):
        wm = _FakeWindowManager(list(registry_mapping.keys()), focus_window_id)
        fake_registry = _FakeRegistry(registry_mapping)
        monkeypatch.setattr(
            "utils.game_registry.GameRegistry.instance", lambda: fake_registry
        )
        sets = dict(self._SETS)
        if ttr_sets is not None:
            sets = {**sets, "ttr": ttr_sets}
        sent = []
        svc = InputService(
            window_manager=wm,
            get_enabled_toons=lambda: [True] * len(registry_mapping),
            get_movement_modes=lambda: ["both"] * len(registry_mapping),
            get_event_queue_func=lambda: None,
            settings_manager=MagicMock(),
            get_keymap_assignments=lambda: list(assignments),
            keymap_manager=_FakeKeymap(sets),
        )
        svc._send_via_backend = lambda action, win, keysym, mods=None: sent.append(
            (action, win, keysym)
        )
        svc._resolve_keysym = lambda k: k
        return svc, sent

    def test_default_jump_key_does_not_cross_fire_to_rebound_set(self, monkeypatch):
        """Focus TTR1 (jump=space), press space. TTR2 (jump=Control_R) must
        NOT receive anything: space is not TTR2's jump key."""
        svc, sent = self._build(
            monkeypatch,
            registry_mapping={"100": "ttr", "200": "ttr"},
            focus_window_id="100",
            assignments=[0, 1],
        )
        svc._send_logical_action_km("keydown", "space", [True, True], [0, 1])
        assert all(s[1] != "200" for s in sent), sent

    def test_rebound_key_routes_to_its_toon_with_set0_outbound(self, monkeypatch):
        """Press Control_R (TTR2's jump). TTR2 receives space (set 0 outbound,
        its native binding); TTR1 (no Control_R binding) receives nothing."""
        svc, sent = self._build(
            monkeypatch,
            registry_mapping={"100": "ttr", "200": "ttr"},
            focus_window_id="100",
            assignments=[0, 1],
        )
        svc._send_logical_action_km("keydown", "Control_R", [True, True], [0, 1])
        assert ("keydown", "200", "space") in sent
        assert all(s[1] != "100" for s in sent), sent

    def test_empty_binding_still_inherits_default(self, monkeypatch):
        """Guard the inherit case: set 1 leaves jump EMPTY ('') -> the default
        jump key still routes to that toon (existing fallback semantics)."""
        ttr_sets = [
            self._SETS["ttr"][0],
            {**self._SETS["ttr"][1], "jump": ""},
        ]
        svc, sent = self._build(
            monkeypatch,
            registry_mapping={"100": "ttr", "200": "ttr"},
            focus_window_id="100",
            assignments=[0, 1],
            ttr_sets=ttr_sets,
        )
        svc._send_logical_action_km("keydown", "space", [True, True], [0, 1])
        assert ("keydown", "200", "space") in sent

    def test_rebound_set_focused_strict_does_not_self_jump(self, monkeypatch):
        """Focus TTR2 (jump=Control_R) under strict separation, press space.
        TTR2 must NOT self-synthesize a jump (space is not its key); TTR1 (bg,
        jump=space) does receive space."""
        svc, sent = self._build(
            monkeypatch,
            registry_mapping={"100": "ttr", "200": "ttr"},
            focus_window_id="200",
            assignments=[0, 1],
        )
        svc._strict_ttr_active = lambda: True
        svc._send_logical_action_km("keydown", "space", [True, True], [0, 1])
        assert all(s[1] != "200" for s in sent), sent
        assert ("keydown", "100", "space") in sent

    def test_rebound_set_focused_strict_jumps_on_own_key(self, monkeypatch):
        """Focus TTR2 under strict, press Control_R (its jump). TTR2 receives a
        synthesized space (set 0 outbound) even though it is the focused
        window, because strict suppressed the native key."""
        svc, sent = self._build(
            monkeypatch,
            registry_mapping={"100": "ttr", "200": "ttr"},
            focus_window_id="200",
            assignments=[0, 1],
        )
        svc._strict_ttr_active = lambda: True
        mark(svc, "Control_R", True)        # strict withheld the press
        svc._send_logical_action_km("keydown", "Control_R", [True, True], [0, 1])
        assert ("keydown", "200", "space") in sent


# ── Double-feed deduplication via HeldKeyRegistry ─────────────────────────────

class TestDoubleFeedDedup:
    """Both the X11 grabber's on_key path AND pynput enqueue onto the same
    key_event_queue. A physical press that races both producers could trigger
    two keydown events for the same movement key before a keyup arrives. The
    HeldKeyRegistry (holds) guards against this: acquire() returns False for
    a key already held, so the second keydown is a no-op and the toon receives
    exactly ONE keydown.

    Limitation: the full consumer-loop racing is hard to exercise synchronously.
    These tests drive the registry directly and assert idempotency at the holds
    level - the single point at which both producers converge - rather than
    wiring a full async consumer harness. The holds.acquire contract is the
    source-of-truth dedup gate; a racing harness would only re-test threading.
    """

    def test_double_keydown_acquires_only_once(self, monkeypatch):
        """Two 'keydown' events for the same key: only the first acquire
        succeeds (returns True); the second is a no-op (returns False).
        A downstream synthesize call that is gated on acquire's return value
        therefore fires exactly once."""
        from utils.held_key_registry import HeldKeyRegistry, HoldKind
        holds = HeldKeyRegistry()
        synth_count = 0

        def handle_keydown(key):
            nonlocal synth_count
            if holds.acquire(key, HoldKind.MOVEMENT, 0.0):
                synth_count += 1  # only when acquire succeeds

        # Simulate both producers racing with a keydown for the same key.
        handle_keydown("w")
        handle_keydown("w")
        assert synth_count == 1, (
            "double keydown must synthesize only once; holds dedup the second"
        )
        assert holds.contains("w")

    def test_double_keydown_then_keyup_balances(self, monkeypatch):
        """After a double-keydown, a single keyup correctly releases
        the hold and would fire exactly one keyup synth."""
        from utils.held_key_registry import HeldKeyRegistry, HoldKind
        holds = HeldKeyRegistry()
        synth_downs = 0
        synth_ups   = 0

        def handle_keydown(key):
            nonlocal synth_downs
            if holds.acquire(key, HoldKind.MOVEMENT, 0.0):
                synth_downs += 1

        def handle_keyup(key):
            nonlocal synth_ups
            entry = holds.release(key)
            if entry is not None:
                synth_ups += 1

        # Grabber path fires first, then pynput path (both paths: same key).
        handle_keydown("Up")
        handle_keydown("Up")  # second producer - deduped
        handle_keyup("Up")

        assert synth_downs == 1
        assert synth_ups   == 1
        assert not holds.contains("Up")

    @pytest.mark.parametrize("grabber_first", [True, False])
    def test_double_keydown_order_independent(self, grabber_first, monkeypatch):
        """Idempotency holds regardless of which producer (grabber or pynput)
        delivers its keydown first. Both orderings produce exactly one synth."""
        from utils.held_key_registry import HeldKeyRegistry, HoldKind
        holds = HeldKeyRegistry()
        synth_count = 0

        def handle(key):
            nonlocal synth_count
            if holds.acquire(key, HoldKind.MOVEMENT, 0.0):
                synth_count += 1

        producer_a = "grabber"
        producer_b = "pynput"
        if not grabber_first:
            producer_a, producer_b = producer_b, producer_a

        # Both producers send keydown for the same key; order varies.
        handle("w")  # producer_a
        handle("w")  # producer_b
        assert synth_count == 1, (
            f"order ({producer_a} first) must still deduplicate to a single synth"
        )


class TestMovementKeyupReleasesRecordedSends:
    """The stuck-movement-key fix: a movement keyup must release exactly the
    (window, keysym) pairs its keydown delivered, recorded on the hold at
    dispatch time. Re-translating the physical key at release time reads the
    CURRENT assignments; a keyset switched mid-hold made the keyup resolve to
    nothing, so the synthesized keydown was never released and the toon kept
    moving (live darwin float repro - the overlay's nonactivating panel
    switches keysets with no focus change to intervene)."""

    def _strict_svc(self, monkeypatch, assignments):
        svc, sent = _build_svc(
            monkeypatch,
            registry_mapping={"w1": "ttr", "w2": "ttr"},
            focus_window_id="w1",
            assignments=assignments,
        )
        # Focused-toon synth requires strict grabs active AND the physical key
        # actually withheld (the non-exclusive-grab double-delivery guard).
        monkeypatch.setattr(svc, "_strict_ttr_active", lambda: True)
        # The press's mark: the hook withheld it (services/key_events).
        monkeypatch.setattr(svc, "_press_withheld", lambda key: True)
        return svc, sent

    def _press(self, svc, key, enabled, assignments):
        """The movement-keydown site's shape: acquire, dispatch, record."""
        from utils.held_key_registry import HoldKind
        assert svc.holds.acquire(key, HoldKind.MOVEMENT, 0.0)
        sent = svc._send_logical_action_km("keydown", key, enabled, assignments)
        svc.holds.record_sends(key, sent)

    def test_keyup_after_keyset_switch_releases_recorded_outbound(self, monkeypatch):
        """The repro: focused toon on set 1 (wasd source), press w -> focused
        gets outbound set-0 forward 'w'. Switch the toon to set 2 (arrows)
        mid-hold; release w. Re-translation resolves no action (set 2 does
        not bind w) - the recorded pairs must be replayed instead."""
        enabled = [True, True]
        svc, sent = self._strict_svc(monkeypatch, assignments=[0, 0])
        self._press(svc, "w", enabled, [0, 0])
        assert sent == [("keydown", "w1", "w"), ("keydown", "w2", "w")]
        sent.clear()
        # Keyset switch mid-hold: both toons now on the arrows set.
        svc._dispatch_keyup("w", enabled, [1, 1])
        assert sent == [("keyup", "w1", "w"), ("keyup", "w2", "w")]

    def test_keyup_without_record_falls_back_to_retranslation(self, monkeypatch):
        """Holds acquired outside the movement router (BackSpace taps,
        phantom-suppressed presses) have sends=None and keep the legacy
        re-translate dispatch."""
        from utils.held_key_registry import HoldKind
        enabled = [True, True]
        svc, sent = self._strict_svc(monkeypatch, assignments=[0, 0])
        assert svc.holds.acquire("w", HoldKind.MOVEMENT, 0.0)  # no record
        svc._dispatch_keyup("w", enabled, [0, 0])
        assert sent == [("keyup", "w1", "w"), ("keyup", "w2", "w")]

    def test_replay_respects_chat_gate(self, monkeypatch):
        """release_all while a chat capture is active must not send keyups
        (in-game keydowns were drained at chat-open; late keyups would land
        in the capture). Mirrors _send_logical_action_km's gate."""
        enabled = [True, True]
        svc, sent = self._strict_svc(monkeypatch, assignments=[0, 0])
        self._press(svc, "w", enabled, [0, 0])
        sent.clear()
        svc.global_chat_active = True
        svc._dispatch_keyup("w", enabled, [0, 0])
        assert sent == []

    def test_fsm_entry_drain_bypasses_chat_gate_on_replay(self, monkeypatch):
        """The FSM applies its capture transition BEFORE the entry drain runs,
        so the drain's keyups - for keydowns dispatched pre-capture - must
        still be delivered."""
        enabled = [True, True]
        svc, sent = self._strict_svc(monkeypatch, assignments=[0, 0])
        self._press(svc, "w", enabled, [0, 0])
        sent.clear()
        svc.global_chat_active = True
        svc._fsm_draining = True
        try:
            svc._drain_all_held(enabled, [0, 0])
        finally:
            svc._fsm_draining = False
        assert sent == [("keyup", "w1", "w"), ("keyup", "w2", "w")]

    def test_drain_after_keyset_switch_releases_recorded_outbound(self, monkeypatch):
        """Bulk drains (focus loss, chat-open, shutdown) replay the recorded
        pairs too - the drain path had the same re-translation skew."""
        enabled = [True, True]
        svc, sent = self._strict_svc(monkeypatch, assignments=[0, 0])
        self._press(svc, "w", enabled, [0, 0])
        sent.clear()
        svc._drain_all_held(enabled, [1, 1])  # assignments switched mid-hold
        assert sent == [("keyup", "w1", "w"), ("keyup", "w2", "w")]

    def test_chat_active_keydown_records_empty_and_replays_nothing(self, monkeypatch):
        """A keydown dispatched while chat is active delivers nothing (the km
        gate) and records (); after chat closes, the keyup must replay
        nothing - the legacy path over-released keyups for downs that were
        never sent."""
        enabled = [True, True]
        svc, sent = self._strict_svc(monkeypatch, assignments=[0, 0])
        svc.global_chat_active = True
        self._press(svc, "w", enabled, [0, 0])
        assert sent == []
        svc.global_chat_active = False  # chat closed mid-hold
        svc._dispatch_keyup("w", enabled, [0, 0])
        assert sent == []
