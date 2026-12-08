"""Unit tests for per-game input service routing.

These tests construct InputService with stub dependencies so the run loop
isn't started. They exercise the resolution and routing helpers directly.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest


def _make_service(monkeypatch, tmp_path, active_wid="100", windows=None):
    """Construct an InputService bound to a stub WindowManager and stub registry."""
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    from utils.keymap_manager import KeymapManager
    from services.input_service import InputService

    km = KeymapManager()
    windows = windows or []

    wm = SimpleNamespace(
        get_active_window=lambda: active_wid,
        get_window_ids=lambda: windows,
        assign_windows=lambda: None,
    )

    svc = InputService(
        window_manager=wm,
        get_enabled_toons=lambda: [True] * len(windows),
        get_movement_modes=lambda: ["WASD"] * len(windows),
        get_event_queue_func=lambda: None,
        keymap_manager=km,
        get_keymap_assignments=lambda: [0] * len(windows),
    )
    return svc, km


class TestForegroundGame:
    def test_focus_on_ttr_window_updates_state(self, monkeypatch, tmp_path):
        from utils.game_registry import GameRegistry
        svc, _ = _make_service(monkeypatch, tmp_path, active_wid="ttr-1",
                                windows=["ttr-1"])
        monkeypatch.setattr(GameRegistry.instance(), "get_game_for_window",
                            lambda wid: "ttr" if wid == "ttr-1" else None)
        assert svc._foreground_game() == "ttr"

    def test_focus_on_cc_window_updates_state(self, monkeypatch, tmp_path):
        from utils.game_registry import GameRegistry
        svc, _ = _make_service(monkeypatch, tmp_path, active_wid="cc-1",
                                windows=["cc-1"])
        monkeypatch.setattr(GameRegistry.instance(), "get_game_for_window",
                            lambda wid: "cc" if wid == "cc-1" else None)
        assert svc._foreground_game() == "cc"

    def test_ttmt_focus_preserves_last_known(self, monkeypatch, tmp_path):
        from utils.game_registry import GameRegistry
        svc, _ = _make_service(monkeypatch, tmp_path, active_wid="ttr-1",
                                windows=["ttr-1"])
        monkeypatch.setattr(GameRegistry.instance(), "get_game_for_window",
                            lambda wid: "ttr" if wid == "ttr-1" else None)
        assert svc._foreground_game() == "ttr"
        # Now focus shifts to TTMT (unknown wid)
        svc.window_manager.get_active_window = lambda: "ttmt-window"
        monkeypatch.setattr(GameRegistry.instance(), "get_game_for_window",
                            lambda wid: None)
        assert svc._foreground_game() == "ttr"  # preserved


class TestResolveLogicalAction:
    def test_resolves_via_foreground_default(self, monkeypatch, tmp_path):
        from utils.game_registry import GameRegistry
        svc, _ = _make_service(monkeypatch, tmp_path, active_wid="ttr-1",
                                windows=["ttr-1"])
        monkeypatch.setattr(GameRegistry.instance(), "get_game_for_window",
                            lambda wid: "ttr")
        # TTR's default keyset is the arrow keys, as TTR ships (21cd5100).
        assert svc._resolve_logical_action("Up") == "forward"
        assert svc._resolve_logical_action("space") == "jump"
        assert svc._resolve_logical_action("nonexistent") is None

    def test_resolves_cc_sprint(self, monkeypatch, tmp_path):
        from utils.game_registry import GameRegistry
        svc, _ = _make_service(monkeypatch, tmp_path, active_wid="cc-1",
                                windows=["cc-1"])
        monkeypatch.setattr(GameRegistry.instance(), "get_game_for_window",
                            lambda wid: "cc")
        assert svc._resolve_logical_action("Shift_L") == "sprint"
        assert svc._resolve_logical_action("w") == "forward"


class TestSendLogicalActionKm:
    def _setup_with_two_toons(self, monkeypatch, tmp_path,
                              toon0_game="ttr", toon1_game="cc", fg_game="ttr"):
        from utils.game_registry import GameRegistry
        svc, km = _make_service(
            monkeypatch, tmp_path,
            active_wid="fg-window",
            windows=["bg-0", "bg-1"],
        )
        def _game_for(wid):
            if wid == "fg-window":
                return fg_game
            if wid == "bg-0":
                return toon0_game
            if wid == "bg-1":
                return toon1_game
            return None
        monkeypatch.setattr(GameRegistry.instance(), "get_game_for_window", _game_for)
        sent: list = []
        svc._send_via_backend = lambda action, win, keysym, modifiers=None: \
            sent.append((action, win, keysym, modifiers))
        return svc, km, sent

    def test_each_toon_answers_only_its_own_sets_keys(self, monkeypatch, tmp_path):
        """Strict per-toon routing (5aab61a): with TTR focused, TTR's
        forward (Up, its arrow default) moves only the TTR toon, and CC's
        forward (w) moves only the CC toon. No cross-game fallback."""
        svc, km, sent = self._setup_with_two_toons(monkeypatch, tmp_path,
                                                   toon0_game="ttr", toon1_game="cc",
                                                   fg_game="ttr")
        enabled = [True, True]
        svc._send_logical_action_km("keydown", "Up", enabled, [0, 0])
        assert {(s[0], s[1], s[2]) for s in sent} == {("keydown", "bg-0", "Up")}
        sent.clear()
        svc._send_logical_action_km("keydown", "w", enabled, [0, 0])
        assert {(s[0], s[1], s[2]) for s in sent} == {("keydown", "bg-1", "w")}

    def test_press_action_key_routes_per_toons_own_set(self, monkeypatch, tmp_path):
        """Strict per-toon: each background toon evaluates Shift_L against
        its OWN set's binding, not the foreground game's. TTR's default
        binds Shift_L to map; CC's default binds it to sprint. Both
        receive Shift_L (each interprets it natively per its set)."""
        svc, km, sent = self._setup_with_two_toons(monkeypatch, tmp_path,
                                                   toon0_game="ttr", toon1_game="cc",
                                                   fg_game="cc")
        enabled = [True, True]
        svc._send_logical_action_km("keydown", "Shift_L", enabled, [0, 0])
        sent_wids = {s[1] for s in sent}
        assert "bg-0" in sent_wids  # TTR: Shift_L=map under its default set
        assert "bg-1" in sent_wids  # CC:  Shift_L=sprint under its default set

    def test_press_unknown_key_no_send(self, monkeypatch, tmp_path):
        svc, km, sent = self._setup_with_two_toons(monkeypatch, tmp_path,
                                                   fg_game="ttr")
        svc._send_logical_action_km("keydown", "j", [True, True], [0, 0])
        assert sent == []

    def test_a_toon_on_another_set_gets_the_games_own_key(self, monkeypatch, tmp_path):
        """A toon on a WASD set answers w and receives TTR's native forward
        (outbound comes from set 0, the game's own binding); the toon on
        the default arrows set does not answer w, and the other way round."""
        svc, km, sent = self._setup_with_two_toons(monkeypatch, tmp_path,
                                                   toon0_game="ttr", toon1_game="ttr",
                                                   fg_game="ttr")
        km.add_set("ttr", name="WASD")
        km.update_set_key("ttr", 1, "forward", "w")
        svc._send_logical_action_km("keydown", "w", [True, True], [0, 1])
        assert {(s[1], s[2]) for s in sent} == {("bg-1", "Up")}
        sent.clear()
        svc._send_logical_action_km("keydown", "Up", [True, True], [0, 1])
        assert {(s[1], s[2]) for s in sent} == {("bg-0", "Up")}

    def test_chat_active_suppresses_movement(self, monkeypatch, tmp_path):
        svc, km, sent = self._setup_with_two_toons(monkeypatch, tmp_path,
                                                   fg_game="ttr")
        svc.global_chat_active = True
        svc._send_logical_action_km("keydown", "w", [True, True], [0, 0])
        assert sent == []

    def test_unclassified_window_falls_back_to_ttr(self, monkeypatch, tmp_path):
        svc, km, sent = self._setup_with_two_toons(monkeypatch, tmp_path,
                                                   toon0_game=None, toon1_game="ttr",
                                                   fg_game="ttr")
        # Toon 0's window is unclassified; should still receive input as if
        # TTR (forward = Up under TTR's arrow default).
        svc._send_logical_action_km("keydown", "Up", [True, True], [0, 0])
        sent_wids = {s[1] for s in sent}
        assert "bg-0" in sent_wids
        assert "bg-1" in sent_wids
