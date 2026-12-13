"""Unit tests for TTR strict per-window keyset separation.

Run: TTMT_NO_VENV_REEXEC=1 QT_QPA_PLATFORM=offscreen pytest tests/test_ttr_strict_separation.py -v
"""
from types import SimpleNamespace

import pytest
from unittest.mock import MagicMock

from services.input_service import STRICT_TTR_SEPARATION
from tests.key_event_helpers import HookQueue, bind, mark, stand_in_hook


def _make_service(monkeypatch, tmp_path, active_wid="100", windows=None,
                  games=None, assignments=None, settings=None):
    """Construct an InputService with stub deps; the run loop is never started."""
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    from utils.keymap_manager import KeymapManager
    from utils.game_registry import GameRegistry
    from services.input_service import InputService

    km = KeymapManager()
    windows = windows or []
    games = games or {}
    assignments = assignments or [0] * len(windows)

    monkeypatch.setattr(
        GameRegistry.instance(), "get_game_for_window",
        lambda wid: games.get(str(wid)),
    )

    wm = SimpleNamespace(
        get_active_window=lambda: active_wid,
        get_window_ids=lambda: windows,
        assign_windows=lambda: None,
    )

    store = dict(settings or {})
    sm = SimpleNamespace(
        get=lambda k, d=None: store.get(k, d),
        set=lambda k, v: store.__setitem__(k, v),
        on_change=lambda cb: None,
    )

    svc = InputService(
        window_manager=wm,
        get_enabled_toons=lambda: [True] * len(windows),
        get_movement_modes=lambda: ["WASD"] * len(windows),
        get_event_queue_func=lambda: None,
        keymap_manager=km,
        get_keymap_assignments=lambda: assignments,
        settings_manager=sm,
    )
    # Default to a usable delivery backend so _delivery_backend_ready() is True
    # regardless of platform under test (tests that need a dead backend override).
    svc._xlib = object()
    svc._xlib_backend_failed = False
    return svc, km


def test_strict_ttr_enabled_defaults_true(monkeypatch, tmp_path):
    svc, _ = _make_service(monkeypatch, tmp_path)
    assert svc._strict_ttr_enabled() is True


def test_strict_ttr_enabled_reads_setting_false(monkeypatch, tmp_path):
    svc, _ = _make_service(monkeypatch, tmp_path,
                           settings={STRICT_TTR_SEPARATION: False})
    assert svc._strict_ttr_enabled() is False


def test_strict_ttr_active_false_without_installed_grabs(monkeypatch, tmp_path):
    """Toggle ON but grabs not installed for the focused window -> not active
    (router must fall back; _ttr_grabs_active defaults False)."""
    svc, _ = _make_service(monkeypatch, tmp_path)
    assert svc._ttr_grabs_active is False  # default
    assert svc._strict_ttr_active() is False


def test_strict_ttr_active_true_with_installed_grabs(monkeypatch, tmp_path):
    """All conditions met (toggle ON + a live grabber + grabs installed for the
    focused TTR window): returns True."""
    svc, _ = _make_service(monkeypatch, tmp_path)
    svc._key_grabber = object()  # a live grabber must exist
    svc._ttr_grabs_active = True
    assert svc._strict_ttr_active() is True


def test_strict_ttr_active_false_when_toggle_off(monkeypatch, tmp_path):
    svc, _ = _make_service(monkeypatch, tmp_path,
                           settings={STRICT_TTR_SEPARATION: False})
    svc._ttr_grabs_active = True
    assert svc._strict_ttr_active() is False


def test_canonical_set_for_ttr_arrows_default_toon(monkeypatch, tmp_path):
    svc, km = _make_service(
        monkeypatch, tmp_path, active_wid="ttr-1",
        windows=["ttr-1"], games={"ttr-1": "ttr"}, assignments=[0],
    )
    # TTR default set 0 forward == 'Up' -> arrows
    assert km.get_key_for_action("ttr", 0, "forward") == "Up"
    assert svc._canonical_set_for_toon_index(0) == "arrows"


def test_canonical_set_for_ttr_wasd_toon(monkeypatch, tmp_path):
    svc, km = _make_service(
        monkeypatch, tmp_path, active_wid="ttr-2",
        windows=["ttr-1", "ttr-2"], games={"ttr-1": "ttr", "ttr-2": "ttr"},
        assignments=[0, 1],
    )
    # Build a WASD set at index 1 for ttr (set 0 stays the arrows default).
    km.add_set("ttr")  # creates set index 1
    km.update_set_key("ttr", 1, "forward", "w")
    km.update_set_key("ttr", 1, "reverse", "s")
    km.update_set_key("ttr", 1, "left", "a")
    km.update_set_key("ttr", 1, "right", "d")
    # toon index 1 -> assignment set 1 -> forward 'w' -> wasd
    assert svc._canonical_set_for_toon_index(1) == "wasd"


def test_canonical_set_for_ttr_custom_set_returns_none(monkeypatch, tmp_path):
    """A non-preset (custom) movement set yields None, which makes the grabber
    uninstall and the window fall back to today's behavior (no strict
    separation) - matching CC's preset-only capability."""
    svc, km = _make_service(
        monkeypatch, tmp_path, active_wid="ttr-2",
        windows=["ttr-1", "ttr-2"], games={"ttr-1": "ttr", "ttr-2": "ttr"},
        assignments=[0, 1],
    )
    km.add_set("ttr")  # creates set index 1
    km.update_set_key("ttr", 1, "forward", "i")  # custom: neither 'w' nor 'Up'
    assert svc._canonical_set_for_toon_index(1) is None


def _capture_sends(svc):
    """Replace _send_via_backend with a recorder; return the list of calls.
    Also mark grabs as installed so _strict_ttr_active() is True (the run loop
    isn't started in unit tests, so _ttr_grabs_active would otherwise be False
    and the router would take the fallback path)."""
    sends = []
    svc._send_via_backend = lambda action, win, keysym, modifiers=None: sends.append(
        (action, str(win), keysym)
    )
    # Simulate a live grabber with grabs installed for the focused TTR window so
    # _strict_ttr_active() (grabber-not-None AND _ttr_grabs_active) is True.
    svc._key_grabber = object()
    svc._ttr_grabs_active = True
    # The press's mark: the full grab this grabber stands for withholds every
    # key while the grabs are in (services/key_events).
    svc._press_withheld = lambda key: stand_in_hook(svc, key)
    return sends


def _two_ttr_toons(monkeypatch, tmp_path, active_wid, settings=None):
    """Toon1 (ttr-1) on set 0 (the ARROWS default = TTR's shared native), and
    Toon2 (ttr-2) on set 1 (a WASD set we build). Returns (svc, km).
    Because the shared native is arrows, the outbound for 'forward' is 'Up'."""
    svc, km = _make_service(
        monkeypatch, tmp_path, active_wid=active_wid,
        windows=["ttr-1", "ttr-2"], games={"ttr-1": "ttr", "ttr-2": "ttr"},
        assignments=[0, 1], settings=settings or {STRICT_TTR_SEPARATION: True},
    )
    km.add_set("ttr")  # creates set index 1 (defaults to arrows)
    km.update_set_key("ttr", 1, "forward", "w")
    km.update_set_key("ttr", 1, "reverse", "s")
    km.update_set_key("ttr", 1, "left", "a")
    km.update_set_key("ttr", 1, "right", "d")
    return svc, km


def test_ttr_strict_focused_mismatched_key_synthesizes_to_focused(monkeypatch, tmp_path):
    """Toon2 focused, assigned WASD (set 1). User presses 'w'. The shared native
    (set 0) is arrows, so outbound for forward is 'Up'; 'w' != 'Up' -> synthesize
    'Up' to the focused window (strict ON). Toon1 (arrows set 0) ignores 'w'."""
    svc, km = _two_ttr_toons(monkeypatch, tmp_path, "ttr-2")
    sends = _capture_sends(svc)
    svc._send_logical_action_km("keydown", "w", [True, True], [0, 1])
    assert ("keydown", "ttr-2", "Up") in sends
    assert not any(w == "ttr-1" for (_, w, _) in sends)


def test_ttr_strict_focused_canonical_key_synthesizes_when_strict_active(monkeypatch, tmp_path):
    """Toon1 focused, assigned arrows (set 0 = native). User presses 'Up'.
    With route_all active, the grabber suppresses native delivery even for
    keys that match the outbound (Up == Up). The router must therefore
    synthesize 'Up' to the focused window so it can move; the old
    key==outbound skip no longer applies when strict is active."""
    svc, km = _two_ttr_toons(monkeypatch, tmp_path, "ttr-1")
    sends = _capture_sends(svc)
    svc._send_logical_action_km("keydown", "Up", [True, True], [0, 1])
    assert ("keydown", "ttr-1", "Up") in sends


def test_ttr_strict_off_skips_focused_unconditionally(monkeypatch, tmp_path):
    """With the toggle OFF, the focused window is skipped even on a mismatched
    key (today's behavior). Toon2 focused (wasd), press 'w' -> no synth to it."""
    svc, km = _two_ttr_toons(monkeypatch, tmp_path, "ttr-2",
                             settings={STRICT_TTR_SEPARATION: False})
    sends = _capture_sends(svc)
    svc._send_logical_action_km("keydown", "w", [True, True], [0, 1])
    assert not any(w == "ttr-2" for (_, w, _) in sends)


def test_ttr_background_window_still_forwards(monkeypatch, tmp_path):
    """Regression: background TTR forwarding is unchanged. Toon1 focused
    (arrows), Toon2 background (wasd); pressing 'w' routes outbound 'Up' to
    background Toon2."""
    svc, km = _two_ttr_toons(monkeypatch, tmp_path, "ttr-1")
    sends = _capture_sends(svc)
    svc._send_logical_action_km("keydown", "w", [True, True], [0, 1])
    assert ("keydown", "ttr-2", "Up") in sends


def test_ttr_grabs_inactive_falls_back_to_skip(monkeypatch, tmp_path):
    """Toggle ON but grabs NOT installed for the focused window -> router keeps
    today's unconditional focused-window skip (no synth to the focused window),
    because without suppression the conditional-skip path would double-move the
    focused toon. This is the custom-set / non-game-focus state."""
    svc, km = _two_ttr_toons(monkeypatch, tmp_path, "ttr-2")
    sends = _capture_sends(svc)
    svc._ttr_grabs_active = False  # grabs not installed for this focus
    svc._send_logical_action_km("keydown", "w", [True, True], [0, 1])
    assert not any(w == "ttr-2" for (_, w, _) in sends)


def test_ttr_strict_focused_mismatched_keyup_synthesizes_to_focused(monkeypatch, tmp_path):
    """keyup symmetry (load-bearing for VP hold-release): releasing 'w' on the
    focused WASD toon synthesizes keyup 'Up' to the focused window, mirroring the
    keydown. The skip conditional is action-agnostic, so down and up stay paired."""
    svc, km = _two_ttr_toons(monkeypatch, tmp_path, "ttr-2")
    sends = _capture_sends(svc)
    svc._send_logical_action_km("keyup", "w", [True, True], [0, 1])
    assert ("keyup", "ttr-2", "Up") in sends
    assert not any(w == "ttr-1" for (_, w, _) in sends)


def test_ttr_strict_focused_native_keyup_synthesizes_when_strict_active(monkeypatch, tmp_path):
    """keyup symmetry: releasing 'Up' on the focused arrows toon with
    route_all active also synthesizes the keyup to the focused window.
    route_all suppresses native delivery for all movement keys (matched
    and mismatched), so the router must synthesize both down and up."""
    svc, km = _two_ttr_toons(monkeypatch, tmp_path, "ttr-1")
    sends = _capture_sends(svc)
    svc._send_logical_action_km("keyup", "Up", [True, True], [0, 1])
    assert ("keyup", "ttr-1", "Up") in sends


class _FakeGrabber:
    """Stub grabber that, like the real x11 grabber, fires on_grabs_changed with
    the now-current canonical (None on uninstall) AFTER each grab op. This is how
    _ttr_grabs_active gets set (the focus handler only records intent).

    Accepts route_all / passthrough_keysyms / route_keys kwargs so it can
    handle both the TTR (route_all=True, route_keys=keymap union) and CC
    (passthrough_keysyms=[...]) install paths."""
    def __init__(self, on_grabs_changed=None):
        self.calls = []
        self.route_keys_seen = []
        self._on_grabs_changed = on_grabs_changed
        self._current = None
    def install_grabs(self, canonical_set, passthrough_keysyms=None, route_all=False,
                      route_keys=None):
        self.calls.append(("install", canonical_set))
        self.route_keys_seen.append(route_keys)
        self._current = canonical_set
        if self._on_grabs_changed:
            self._on_grabs_changed(self._current)
    def uninstall_grabs(self):
        self.calls.append(("uninstall",))
        self._current = None
        if self._on_grabs_changed:
            self._on_grabs_changed(None)


def test_focus_ttr_installs_grabs_and_sets_flag(monkeypatch, tmp_path):
    svc, km = _make_service(
        monkeypatch, tmp_path, active_wid="ttr-1",
        windows=["ttr-1"], games={"ttr-1": "ttr"},
        assignments=[0], settings={STRICT_TTR_SEPARATION: True},
    )
    fg = _FakeGrabber(on_grabs_changed=svc._on_grabs_changed); svc._key_grabber = fg
    svc._on_active_window_changed_for_grabber("ttr-1")
    assert ("install", "arrows") in fg.calls
    assert svc._intended_ttr_strict is True
    # The grabber's completion callback flips the gate on once grabs are live.
    assert svc._ttr_grabs_active is True


def test_focus_ttr_install_passes_keymap_union_as_route_keys(monkeypatch, tmp_path):
    """The TTR install must hand the grabber EVERY key bound in the sets
    toons are on (not just the 8 preset movement keys), so a rebound
    non-movement key (jump=Alt_R) is suppressed from the focused window on
    Windows instead of leaking its native meaning (alt = book). Here the
    second toon is on the set that rebinds them."""
    svc, km = _make_service(
        monkeypatch, tmp_path, active_wid="ttr-1",
        windows=["ttr-1", "ttr-2"], games={"ttr-1": "ttr", "ttr-2": "ttr"},
        assignments=[0, 1], settings={STRICT_TTR_SEPARATION: True},
    )
    km.add_set("ttr")
    km.update_set_key("ttr", 1, "jump", "Alt_R")
    km.update_set_key("ttr", 1, "book", "Shift_R")
    fg = _FakeGrabber(on_grabs_changed=svc._on_grabs_changed); svc._key_grabber = fg
    svc._on_active_window_changed_for_grabber("ttr-1")
    assert fg.route_keys_seen, "install_grabs never called"
    route_keys = fg.route_keys_seen[-1]
    assert route_keys is not None
    assert "Alt_R" in route_keys
    assert "Shift_R" in route_keys
    assert route_keys == km.get_keys_for_game("ttr", svc._sets_in_use("ttr"))
    assert svc._strict_ttr_active() is True


def test_focus_ttr_uninstalls_when_toggle_off(monkeypatch, tmp_path):
    svc, km = _make_service(
        monkeypatch, tmp_path, active_wid="ttr-1",
        windows=["ttr-1"], games={"ttr-1": "ttr"},
        assignments=[0], settings={STRICT_TTR_SEPARATION: False},
    )
    fg = _FakeGrabber(on_grabs_changed=svc._on_grabs_changed); svc._key_grabber = fg
    svc._on_active_window_changed_for_grabber("ttr-1")
    assert fg.calls == [("uninstall",)]
    assert svc._intended_ttr_strict is False
    assert svc._ttr_grabs_active is False


def test_focus_ttr_custom_set_uninstalls_and_clears_flag(monkeypatch, tmp_path):
    svc, km = _make_service(
        monkeypatch, tmp_path, active_wid="ttr-1",
        windows=["ttr-1"], games={"ttr-1": "ttr"},
        assignments=[0], settings={STRICT_TTR_SEPARATION: True},
    )
    km.update_set_key("ttr", 0, "forward", "i")  # custom forward -> canonical None
    fg = _FakeGrabber(on_grabs_changed=svc._on_grabs_changed); svc._key_grabber = fg
    svc._ttr_grabs_active = True
    svc._on_active_window_changed_for_grabber("ttr-1")
    assert ("uninstall",) in fg.calls
    assert svc._intended_ttr_strict is False
    assert svc._ttr_grabs_active is False


def test_focus_handler_clears_intent_when_no_grabber(monkeypatch, tmp_path):
    """If the grabber was torn down, the focus handler still clears intent and
    _strict_ttr_active() stays False (it requires a live grabber), so a stale
    _ttr_grabs_active can't leak into the router."""
    svc, _ = _make_service(
        monkeypatch, tmp_path, active_wid="ttr-1",
        windows=["ttr-1"], games={"ttr-1": "ttr"},
        assignments=[0], settings={STRICT_TTR_SEPARATION: True},
    )
    svc._key_grabber = None
    svc._ttr_grabs_active = True  # stale from a prior focus
    svc._intended_ttr_strict = True
    svc._on_active_window_changed_for_grabber("ttr-1")
    assert svc._intended_ttr_strict is False
    assert svc._strict_ttr_active() is False  # no grabber -> not active regardless


def test_focus_non_game_uninstalls(monkeypatch, tmp_path):
    svc, _ = _make_service(
        monkeypatch, tmp_path, active_wid="other",
        windows=["ttr-1"], games={"ttr-1": "ttr"},
        assignments=[0], settings={STRICT_TTR_SEPARATION: True},
    )
    fg = _FakeGrabber(on_grabs_changed=svc._on_grabs_changed); svc._key_grabber = fg
    svc._ttr_grabs_active = True
    svc._on_active_window_changed_for_grabber("other")  # unknown -> game None
    assert ("uninstall",) in fg.calls
    assert svc._intended_ttr_strict is False
    assert svc._ttr_grabs_active is False


def test_focus_cc_still_installs_without_ttr_flag(monkeypatch, tmp_path):
    svc, km = _make_service(
        monkeypatch, tmp_path, active_wid="cc-1",
        windows=["cc-1"], games={"cc-1": "cc"},
        assignments=[0], settings={STRICT_TTR_SEPARATION: False},
    )
    fg = _FakeGrabber(on_grabs_changed=svc._on_grabs_changed); svc._key_grabber = fg
    svc._on_active_window_changed_for_grabber("cc-1")
    assert ("install", "wasd") in fg.calls
    # CC focus installs grabs but must NOT flip the TTR gate.
    assert svc._intended_ttr_strict is False
    assert svc._ttr_grabs_active is False


def test_consume_true_for_ttr_when_enabled(monkeypatch, tmp_path):
    svc, _ = _make_service(
        monkeypatch, tmp_path, active_wid="ttr-1",
        windows=["ttr-1"], games={"ttr-1": "ttr"}, settings={STRICT_TTR_SEPARATION: True},
    )
    svc.global_chat_active = False
    assert svc._should_consume_grabbed_key("w") is True


def test_consume_false_for_ttr_when_toggle_off(monkeypatch, tmp_path):
    svc, _ = _make_service(
        monkeypatch, tmp_path, active_wid="ttr-1",
        windows=["ttr-1"], games={"ttr-1": "ttr"}, settings={STRICT_TTR_SEPARATION: False},
    )
    svc.global_chat_active = False
    assert svc._should_consume_grabbed_key("w") is False


def test_consume_false_during_chat(monkeypatch, tmp_path):
    svc, _ = _make_service(
        monkeypatch, tmp_path, active_wid="ttr-1",
        windows=["ttr-1"], games={"ttr-1": "ttr"}, settings={STRICT_TTR_SEPARATION: True},
    )
    svc.global_chat_active = True
    assert svc._should_consume_grabbed_key("w") is False


def test_consume_true_for_cc(monkeypatch, tmp_path):
    svc, _ = _make_service(
        monkeypatch, tmp_path, active_wid="cc-1",
        windows=["cc-1"], games={"cc-1": "cc"}, settings={STRICT_TTR_SEPARATION: False},
    )
    svc.global_chat_active = False
    assert svc._should_consume_grabbed_key("Up") is True


def test_passthrough_ttr_uses_backend(monkeypatch, tmp_path):
    svc, _ = _make_service(
        monkeypatch, tmp_path, active_wid="ttr-1",
        windows=["ttr-1"], games={"ttr-1": "ttr"}, settings={STRICT_TTR_SEPARATION: True},
    )
    sends = []
    svc._send_via_backend = lambda action, win, keysym, modifiers=None: sends.append(
        (action, str(win), keysym)
    )
    svc._on_passthrough_key("keydown", "w")
    assert ("keydown", "ttr-1", "w") in sends


def test_toggle_change_releases_before_reseed(monkeypatch, tmp_path):
    """The handler must release held keys BEFORE re-seeding the grabber, so no
    toon is left walking when grabs are torn down."""
    svc, _ = _make_service(
        monkeypatch, tmp_path, active_wid="ttr-1", windows=["ttr-1"],
        games={"ttr-1": "ttr"},
    )
    order = []
    svc.release_all_keys = lambda: order.append("release")
    svc._on_active_window_changed_for_grabber = lambda wid: order.append("reseed")
    svc._on_strict_ttr_setting_changed("strict_ttr_separation", False)
    assert order == ["release", "reseed"]


def test_toggle_change_ignores_unrelated_key(monkeypatch, tmp_path):
    """A change to an unrelated setting must not release keys."""
    svc, _ = _make_service(
        monkeypatch, tmp_path, active_wid="ttr-1", windows=["ttr-1"],
        games={"ttr-1": "ttr"},
    )
    order = []
    svc.release_all_keys = lambda: order.append("release")
    svc._on_active_window_changed_for_grabber = lambda wid: order.append("reseed")
    svc._on_strict_ttr_setting_changed("some_other_setting", True)
    assert order == []


# ── Windows is now SUPPORTED (parity with Linux) ─────────────────────────────

def test_ttr_strict_supported_true_on_windows(monkeypatch, tmp_path):
    import sys
    svc, _ = _make_service(monkeypatch, tmp_path)
    monkeypatch.setattr(sys, "platform", "win32")
    assert svc._ttr_strict_supported() is True
    # With a live grabber, the flag set, and a usable backend, strict is active.
    svc._key_grabber = object()
    svc._ttr_grabs_active = True
    assert svc._strict_ttr_active() is True


def test_ttr_strict_supported_true_on_macos(monkeypatch, tmp_path):
    import sys
    svc, _ = _make_service(monkeypatch, tmp_path)
    monkeypatch.setattr(sys, "platform", "darwin")
    assert svc._ttr_strict_supported() is True


def test_delivery_backend_ready_with_xlib(monkeypatch, tmp_path):
    svc, _ = _make_service(monkeypatch, tmp_path)
    svc._xlib = object()
    svc._xlib_backend_failed = False
    assert svc._delivery_backend_ready() is True


def test_delivery_backend_ready_false_when_failed(monkeypatch, tmp_path):
    svc, _ = _make_service(monkeypatch, tmp_path)
    svc._xlib = None
    svc._xlib_backend_failed = True
    assert svc._delivery_backend_ready() is False


def test_delivery_backend_ready_win32_uninitialized_is_false(monkeypatch, tmp_path):
    import sys
    svc, _ = _make_service(monkeypatch, tmp_path)
    svc._xlib = None
    svc._xlib_backend_failed = False
    monkeypatch.setattr(sys, "platform", "win32")
    assert svc._delivery_backend_ready() is False


def test_delivery_backend_ready_linux_xdotool_is_true(monkeypatch, tmp_path):
    import sys
    svc, _ = _make_service(monkeypatch, tmp_path)
    svc._xlib = None
    svc._xlib_backend_failed = False
    monkeypatch.setattr(sys, "platform", "linux")
    assert svc._delivery_backend_ready() is True


def test_strict_ttr_active_false_when_backend_dead(monkeypatch, tmp_path):
    svc, _ = _make_service(monkeypatch, tmp_path)
    svc._key_grabber = object()
    svc._ttr_grabs_active = True
    svc._xlib = None
    svc._xlib_backend_failed = True
    assert svc._strict_ttr_active() is False


def test_consume_false_for_ttr_when_backend_dead(monkeypatch, tmp_path):
    svc, _ = _make_service(
        monkeypatch, tmp_path, active_wid="ttr-1",
        windows=["ttr-1"], games={"ttr-1": "ttr"},
        settings={STRICT_TTR_SEPARATION: True},
    )
    svc.global_chat_active = False
    svc._xlib = None
    svc._xlib_backend_failed = True
    assert svc._should_consume_grabbed_key("w") is False


def test_consume_unaffected_for_cc_when_backend_dead(monkeypatch, tmp_path):
    # CC suppression is NOT gated on backend health (no scope creep): unchanged.
    svc, _ = _make_service(
        monkeypatch, tmp_path, active_wid="cc-1",
        windows=["cc-1"], games={"cc-1": "cc"},
        settings={STRICT_TTR_SEPARATION: False},
    )
    svc.global_chat_active = False
    svc._xlib = None
    svc._xlib_backend_failed = True
    assert svc._should_consume_grabbed_key("Up") is True


# ── D4: the gate reflects REAL grab state via on_grabs_changed ────────────────

def test_on_grabs_changed_tracks_real_grab_state(monkeypatch, tmp_path):
    svc, _ = _make_service(monkeypatch, tmp_path)
    # Intent True + a grab actually installed (canonical not None) -> active.
    svc._intended_ttr_strict = True
    svc._on_grabs_changed("arrows")
    assert svc._ttr_grabs_active is True
    # Grabs uninstalled (canonical None) -> inactive, even though intent is True.
    svc._on_grabs_changed(None)
    assert svc._ttr_grabs_active is False
    # Intent False (e.g. CC focus) + a grab installed -> TTR gate stays off.
    svc._intended_ttr_strict = False
    svc._on_grabs_changed("wasd")
    assert svc._ttr_grabs_active is False


# ── Task 4: chat/phantom/toggle-off drain + ungrab ────────────────────────────

def test_chat_open_drains_then_ungrabs_close_reinstalls(monkeypatch, tmp_path):
    """On chat open: drain held keys (while strict still active) THEN ungrab.
    On chat close: reinstall grabs for current focus."""
    svc, km = _two_ttr_toons(monkeypatch, tmp_path, "ttr-2")
    grab = MagicMock()
    svc._key_grabber = grab
    svc._intended_ttr_strict = True
    svc._ttr_grabs_active = True

    order = []
    monkeypatch.setattr(svc, "_drain_all_held", lambda *a, **k: order.append("drain"))
    grab.uninstall_grabs.side_effect = lambda *a, **k: order.append("ungrab")
    grab.install_grabs.side_effect = lambda *a, **k: order.append("install")
    monkeypatch.setattr(
        svc, "_on_active_window_changed_for_grabber",
        lambda *_: grab.install_grabs(canonical_set="wasd", route_all=True),
    )

    svc._set_chat_active(True)
    assert order[:2] == ["drain", "ungrab"], \
        f"expected drain before ungrab on open; got {order}"

    order.clear()
    svc._set_chat_active(False)
    assert "install" in order, \
        f"expected install on chat close; got {order}"


def test_phantom_active_ungrabs_for_ttr(monkeypatch, tmp_path):
    """_resync_grabs_for_input_capture(True) with an active TTR grab calls
    uninstall_grabs so native keystrokes land during phantom/whisper mode."""
    svc, km = _two_ttr_toons(monkeypatch, tmp_path, "ttr-2")
    grab = MagicMock()
    svc._key_grabber = grab
    svc._intended_ttr_strict = True
    svc._ttr_grabs_active = True

    svc._resync_grabs_for_input_capture(True)
    assert grab.uninstall_grabs.called, \
        "uninstall_grabs must be called when capture opens"


def test_strict_toggle_off_while_held_sends_focused_keyup(monkeypatch, tmp_path):
    """When strict is toggled off while a movement key is held, the drain that
    fires inside _on_strict_ttr_setting_changed must deliver a keyup to the
    focused window so it does not remain walking.
    _strict_drain_active must be False afterwards (flag is transient)."""
    from utils.held_key_registry import HoldKind

    svc, km = _two_ttr_toons(monkeypatch, tmp_path, "ttr-2")
    # Strict is effectively disabled (the setting was just flipped off).
    monkeypatch.setattr(svc, "_strict_ttr_enabled", lambda: False)
    # Grabber must exist so _strict_ttr_active() can be computed; grabs were
    # previously live (we're mid-toggle).
    svc._key_grabber = MagicMock()
    svc._ttr_grabs_active = True

    sent = []
    svc._send_via_backend = lambda action, win, keysym, *a, **kw: sent.append(
        (action, str(win), keysym)
    )

    # Simulate a held "w" on toon index 1 (ttr-2, WASD set).
    svc.holds.acquire("w", HoldKind.MOVEMENT, 0.0)

    svc._on_strict_ttr_setting_changed(STRICT_TTR_SEPARATION, False)

    focused_keyups = [(a, w, k) for a, w, k in sent if a == "keyup" and w == "ttr-2"]
    assert focused_keyups, \
        f"focused toon must receive a keyup when strict toggles off mid-hold; got {sent}"
    assert svc._strict_drain_active is False, \
        "_strict_drain_active must be reset to False after drain"


def test_focus_change_during_chat_does_not_reinstall_ttr_grabs(monkeypatch, tmp_path):
    """Regression: focusing a TTR window while chat is open must NOT reinstall
    route_all grabs. Intent must stay True so that when chat closes the
    resync can reinstall them."""
    svc, km = _make_service(
        monkeypatch, tmp_path, active_wid="ttr-1",
        windows=["ttr-1"], games={"ttr-1": "ttr"},
        assignments=[0], settings={STRICT_TTR_SEPARATION: True},
    )
    fg = _FakeGrabber(on_grabs_changed=svc._on_grabs_changed)
    svc._key_grabber = fg
    svc.global_chat_active = True   # chat already open
    fg.calls.clear()

    svc._on_active_window_changed_for_grabber("ttr-1")

    assert not any(op == "install" for op, *_ in fg.calls), (
        "must NOT install grabs while chat is active; got: %s" % fg.calls
    )
    assert svc._intended_ttr_strict is True, (
        "_intended_ttr_strict must stay True so capture-close resync reinstalls route_all"
    )


def test_focus_change_during_phantom_does_not_reinstall_ttr_grabs(monkeypatch, tmp_path):
    """Regression: same guard applies when phantom/whisper capture is active
    instead of (or in addition to) chat."""
    svc, km = _make_service(
        monkeypatch, tmp_path, active_wid="ttr-1",
        windows=["ttr-1"], games={"ttr-1": "ttr"},
        assignments=[0], settings={STRICT_TTR_SEPARATION: True},
    )
    fg = _FakeGrabber(on_grabs_changed=svc._on_grabs_changed)
    svc._key_grabber = fg
    svc.global_chat_active = False
    svc._phantom_active = True      # phantom/whisper capture active
    fg.calls.clear()

    svc._on_active_window_changed_for_grabber("ttr-1")

    assert not any(op == "install" for op, *_ in fg.calls), (
        "must NOT install grabs while phantom is active; got: %s" % fg.calls
    )
    assert svc._intended_ttr_strict is True, (
        "_intended_ttr_strict must stay True so phantom-close resync reinstalls route_all"
    )


def test_focus_change_no_capture_installs_ttr_grabs(monkeypatch, tmp_path):
    """Sanity: when neither chat nor phantom is active, focusing a TTR window
    MUST install route_all grabs (baseline/non-regression check)."""
    svc, km = _make_service(
        monkeypatch, tmp_path, active_wid="ttr-1",
        windows=["ttr-1"], games={"ttr-1": "ttr"},
        assignments=[0], settings={STRICT_TTR_SEPARATION: True},
    )
    fg = _FakeGrabber(on_grabs_changed=svc._on_grabs_changed)
    svc._key_grabber = fg
    svc.global_chat_active = False
    svc._phantom_active = False
    fg.calls.clear()

    svc._on_active_window_changed_for_grabber("ttr-1")

    assert any(op == "install" for op, *_ in fg.calls), (
        "must install grabs when no capture is active; got: %s" % fg.calls
    )
    assert svc._intended_ttr_strict is True


def test_chat_close_does_not_reinstall_while_phantom_active(monkeypatch, tmp_path):
    """Chat close must NOT reinstall grabs when phantom capture is still live.

    release_all_keys() calls _set_chat_active(False) then _phantom_reset(), so
    if both chat and phantom were active simultaneously, the naive unconditional
    call to _resync_grabs_for_input_capture(False) inside _set_chat_active would
    attempt to reinstall grabs before phantom is cleared — breaking native typing
    during the phantom window.  After Fix 1 the reinstall is gated on
    _phantom_active being False, so install_grabs must NOT be called here.
    """
    svc, km = _two_ttr_toons(monkeypatch, tmp_path, "ttr-2")
    grab = MagicMock()
    svc._key_grabber = grab
    svc._intended_ttr_strict = True
    svc._ttr_grabs_active = True
    # Simulate the state that release_all_keys() hits: chat AND phantom are both active.
    svc.global_chat_active = True
    svc._phantom_active = True
    # Wire _on_active_window_changed_for_grabber to call install_grabs so we
    # can detect any accidental reinstall attempt.
    monkeypatch.setattr(
        svc, "_on_active_window_changed_for_grabber",
        lambda *_: grab.install_grabs(canonical_set="wasd", route_all=True),
    )

    grab.reset_mock()
    svc._set_chat_active(False)  # chat closes, phantom still active

    assert not grab.install_grabs.called, (
        "install_grabs must NOT be called on chat-close while phantom is still active"
    )


# ── Movement-key classification is scoped to the FOREGROUND game ────────────
# Regression for the chat-close bug: CC binds book=Escape, and the keydown
# dispatch classifies `is_movement = key in _movement_keys()` BEFORE the
# `elif key == "Escape":` chat-close branch. When _movement_keys() unioned keys
# across BOTH games, Escape (CC's book) was always "movement", so in a TTR
# session the Escape keydown was swallowed by the movement branch, the chat-
# close branch never ran, global_chat_active stayed True, and the background
# toon got no movement until a service refresh. The classifier must interpret
# the physical key through the FOREGROUND game's key universe only.

def test_movement_keys_scoped_to_foreground_ttr(monkeypatch, tmp_path):
    """TTR foreground: CC-only Escape (book) must NOT classify as movement, or
    it shadows the chat-close branch. TTR's own action keys must classify."""
    svc, _ = _make_service(
        monkeypatch, tmp_path,
        active_wid="t1", windows=["t1", "t2"],
        games={"t1": "ttr", "t2": "ttr"},
    )
    mk = svc._movement_keys()
    assert "Escape" not in mk, "CC book=Escape must not leak into a TTR session"
    assert "Up" in mk, "TTR forward must classify"
    assert "Alt_L" in mk, "TTR book must classify"


def test_movement_keys_scoped_to_foreground_cc(monkeypatch, tmp_path):
    """CC foreground: Escape IS the CC 'book' action and must stay classified
    so it broadcasts to background toons."""
    svc, _ = _make_service(
        monkeypatch, tmp_path,
        active_wid="c1", windows=["c1", "c2"],
        games={"c1": "cc", "c2": "cc"},
    )
    mk = svc._movement_keys()
    assert "Escape" in mk, "CC book=Escape must remain classified in a CC session"
    assert "w" in mk, "CC forward must classify"


def test_movement_keys_unknown_foreground_classifies_nothing(monkeypatch, tmp_path):
    """No known foreground game => no coherent action namespace. Classify no
    keymap actions (do NOT fall back to the cross-game union, which would
    reintroduce the cross-game collision)."""
    svc, _ = _make_service(
        monkeypatch, tmp_path,
        active_wid="x", windows=["x"],
        games={},  # GameRegistry returns None; no last-known game
    )
    assert svc._foreground_game() is None
    assert svc._movement_keys() == frozenset()


def test_movement_keys_no_keymap_manager_legacy(monkeypatch, tmp_path):
    """Legacy path (no keymap manager) keeps the hard-coded MOVEMENT_KEYS."""
    from services.input_service import MOVEMENT_KEYS
    svc, _ = _make_service(
        monkeypatch, tmp_path,
        active_wid="t1", windows=["t1"], games={"t1": "ttr"},
    )
    svc.keymap_manager = None
    assert svc._movement_keys() == MOVEMENT_KEYS


class _FakeGrabberCap:
    def __init__(self, needs_focused_passthrough):
        self.needs_focused_passthrough = needs_focused_passthrough


def _make_focused_ttr_service(monkeypatch, tmp_path, needs_passthrough):
    svc, _ = _make_service(
        monkeypatch, tmp_path, active_wid="ttr-1",
        windows=["ttr-1"], games={"ttr-1": "ttr"},
        assignments=[0], settings={STRICT_TTR_SEPARATION: True},
    )
    svc._key_grabber = _FakeGrabberCap(needs_passthrough)
    svc._ttr_grabs_active = True        # strict active
    svc._xlib = object()                # backend present
    svc._xlib_backend_failed = False
    return svc


@pytest.mark.parametrize("needs_passthrough", [False, True],
                         ids=["non-exclusive", "full-grab"])
def test_the_focused_window_follows_the_press_mark(monkeypatch, tmp_path,
                                                   needs_passthrough):
    """The focused game gets a key from the router only when the hook
    withheld the press, whatever the grabber: a non-exclusive hook (Windows,
    macOS) withholds bound keys under strict too, and those have no other
    way in (I1)."""
    svc = _make_focused_ttr_service(monkeypatch, tmp_path, needs_passthrough)
    assert svc._strict_ttr_active() is True
    mark(svc, "Return", True)
    assert svc._focused_ttr_window_for("Return") == "ttr-1"
    mark(svc, "Return", False)
    assert svc._focused_ttr_window_for("Return") is None


@pytest.mark.parametrize("needs_passthrough", [False, True],
                         ids=["non-exclusive", "full-grab"])
@pytest.mark.parametrize("withheld", [False, True], ids=["native", "withheld"])
def test_send_passthrough_to_focused_sends_only_a_withheld_press(
        monkeypatch, tmp_path, needs_passthrough, withheld):
    svc = _make_focused_ttr_service(monkeypatch, tmp_path, needs_passthrough)
    sends = []
    svc._send_via_backend = lambda action, win, keysym, modifiers=None: sends.append(
        (action, str(win), keysym)
    )
    mark(svc, "Return", withheld)
    svc._send_passthrough_to_focused("Return")
    # native: the window has it already (no double); withheld: the one way in
    assert sends == ([("keydown", "ttr-1", "Return")] if withheld else [])


def test_escape_closes_chat_through_run_loop_ttr(monkeypatch, tmp_path):
    """End-to-end run-loop regression for the chat-close bug. With chat open
    and a TTR window focused, an Escape keydown must reach the `elif key ==
    "Escape":` branch and clear global_chat_active. Before the foreground-
    scoping fix, Escape was in the cross-game movement union (CC book=Escape)
    so the is_movement branch swallowed it and chat never closed -> the
    background toon got no movement until a service refresh."""
    import queue
    import time

    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    from utils.keymap_manager import KeymapManager
    from services.input_service import InputService

    # Keep the run loop pure and ISOLATED: no real X grabber, and a fake
    # GameRegistry (patch the classmethod, never the real singleton) so this
    # test cannot leak singleton/grabber state into later run-loop tests.
    monkeypatch.setattr(
        "services.input_service.InputService._start_key_grabber",
        lambda self: None,
    )
    # No real X/backend work: the dispatch is exercised via stubbed sends, and
    # opening a real XlibBackend connection here would perturb other run-loop
    # tests' X grab state.
    monkeypatch.setattr(
        "services.input_service.InputService._apply_backend_setting",
        lambda self: None,
    )
    fake_registry = MagicMock()
    fake_registry.get_game_for_window.side_effect = lambda wid: "ttr"
    monkeypatch.setattr(
        "utils.game_registry.GameRegistry.instance", lambda: fake_registry,
    )

    windows = ["t1", "t2"]
    wm = SimpleNamespace(
        get_active_window=lambda: "t1",          # a managed TTR toon is focused
        get_window_ids=lambda: windows,
        assign_windows=lambda: None,
    )
    store = {}
    sm = SimpleNamespace(
        get=lambda k, d=None: store.get(k, d),
        set=lambda k, v: store.__setitem__(k, v),
        on_change=lambda cb: None,
    )
    eq: queue.Queue = HookQueue()
    svc = InputService(
        window_manager=wm,
        get_enabled_toons=lambda: [True, True],
        get_movement_modes=lambda: ["both", "both"],
        get_event_queue_func=lambda: eq,
        keymap_manager=KeymapManager(),
        get_keymap_assignments=lambda: [0, 0],
        settings_manager=sm,
    )
    bind(svc)
    svc._send_via_backend = lambda *a, **k: None
    svc._resolve_keysym = lambda k: k

    try:
        svc.global_chat_active = True   # chat already open (user pressed Enter)
        svc.start()
        eq.put(("keydown", "Escape"))
        # Poll for the state change instead of a fixed sleep.
        deadline = time.monotonic() + 2.0
        while svc.global_chat_active and time.monotonic() < deadline:
            time.sleep(0.01)
        assert svc.global_chat_active is False, (
            "Escape keydown must reach the chat-close branch and clear chat"
        )
    finally:
        eq.put(("keyup", "Escape"))
        svc.stop(wait=True)  # join the run-loop thread (no backend/grabber created)


def test_dead_backend_degrades_through_should_suppress_bridge(monkeypatch, tmp_path):
    """End-to-end: even with route_all grabs INSTALLED for a focused TTR window,
    a dead delivery backend makes should_suppress() return False through the
    real grabber -> _should_consume_grabbed_key -> _delivery_backend_ready bridge,
    so the focused toon moves natively instead of freezing (the no-freeze
    guarantee proven through the suppression path, not just the consume unit)."""
    import sys
    monkeypatch.setattr(sys, "platform", "win32")
    from utils.win32_movement_grabber import Win32MovementKeyGrabber

    svc, _ = _make_service(
        monkeypatch, tmp_path, active_wid="ttr-1",
        windows=["ttr-1"], games={"ttr-1": "ttr"},
        assignments=[0], settings={STRICT_TTR_SEPARATION: True},
    )
    svc.global_chat_active = False
    grabber = Win32MovementKeyGrabber()
    grabber.prepare(should_consume=svc._should_consume_grabbed_key)
    grabber.install_grabs("arrows", route_all=True)  # both keysets grabbed
    assert grabber._grabbed_keysyms is not None and "w" in grabber._grabbed_keysyms

    # Healthy backend -> the grabbed key IS suppressed.
    svc._xlib = object()
    svc._xlib_backend_failed = False
    assert grabber.should_suppress("w") is True

    # Dead backend -> consume gate False -> NOT suppressed (degrade to native).
    svc._xlib = None
    svc._xlib_backend_failed = True
    assert grabber.should_suppress("w") is False
