"""Tests for the Windows win32_event_filter suppression path in HotkeyManager.

Regression guard for the bug where returning False from a pynput callback to
"suppress" actually raised StopException and STOPPED the listener on Windows
(symptom: the first grabbed key stuck on a background toon, then no input
worked at all). Suppression now goes through the pynput win32 event filter,
which calls suppress_event() and never stops the listener.

Run: TTMT_NO_VENV_REEXEC=1 QT_QPA_PLATFORM=offscreen pytest tests/test_hotkey_manager_win32_suppress.py -v
"""
from __future__ import annotations

import queue
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

from services.hotkey_manager import HotkeyManager, _WM_KEYDOWN, _WM_KEYUP


VK_A = 0x41   # -> "a" (a grabbed movement key)
VK_H = 0x48   # 'h' — not a movement key the grabber ever suppresses


def _make_hk(suppress=None, should_capture=True, vk_lookup=None, system_down=()):
    wm = MagicMock()
    wm.should_capture_input.return_value = should_capture
    q: queue.Queue = queue.Queue()
    hk = HotkeyManager(wm, q, suppress_predicate=suppress,
                       vk_keysym_lookup=vk_lookup)
    # The system's async key state (GetAsyncKeyState): these vks are down.
    hk._async_key_down = lambda vk: vk in system_down
    return hk, q, wm


def _data(vk):
    return SimpleNamespace(vkCode=vk)


class _FakeListener:
    def __init__(self):
        self.suppressed = 0

    def suppress_event(self):
        self.suppressed += 1


class _FakeKey:
    def __init__(self, char):
        self.char = char


class _FakeKbd:
    class Key:
        ctrl_l = object()
        ctrl_r = object()


# ── The win32 event filter ──────────────────────────────────────────────────

class TestWin32EventFilter:
    def test_non_movement_key_passes_through(self):
        hk, q, _ = _make_hk(suppress=lambda k: True)
        hk.listener = _FakeListener()
        assert hk._win32_event_filter(_WM_KEYDOWN, _data(VK_H)) is True
        assert q.empty()
        assert hk.listener.suppressed == 0

    def test_movement_key_not_suppressed_passes_through(self):
        # on_press will enqueue it; the filter must not, and must not suppress.
        hk, q, _ = _make_hk(suppress=lambda k: False)
        hk.listener = _FakeListener()
        assert hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A)) is True
        assert q.empty()
        assert hk.listener.suppressed == 0

    def test_suppressed_keydown_enqueues_and_suppresses(self):
        hk, q, _ = _make_hk(suppress=lambda k: True, should_capture=True)
        hk.listener = _FakeListener()
        hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A))
        assert q.get_nowait() == ("keydown", "a")
        assert hk.listener.suppressed == 1

    def test_keyup_of_suppressed_keydown_enqueues_and_suppresses(self):
        hk, q, _ = _make_hk(suppress=lambda k: True)
        hk.listener = _FakeListener()
        hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A))
        assert q.get_nowait() == ("keydown", "a")
        hk._win32_event_filter(_WM_KEYUP, _data(VK_A))
        assert q.get_nowait() == ("keyup", "a")
        assert hk.listener.suppressed == 2

    def test_keyup_without_suppressed_keydown_passes_through(self):
        """A release whose press was delivered natively must be delivered
        natively too: eating it would strand OS async key state down (for a
        modifier that turns the next Tab press into an accidental Alt+Tab)."""
        hk, q, _ = _make_hk(suppress=lambda k: True)
        hk.listener = _FakeListener()
        assert hk._win32_event_filter(_WM_KEYUP, _data(VK_A)) is True
        assert q.empty()
        assert hk.listener.suppressed == 0

    def test_stop_listener_clears_suppressed_down_tracking(self):
        hk, q, _ = _make_hk(suppress=lambda k: True)
        hk.listener = _FakeListener()
        hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A))
        q.get_nowait()
        hk.is_listening = True
        hk._stop_listener()
        hk.listener = _FakeListener()
        # After the restart the tracked down is stale; its keyup must pass.
        assert hk._win32_event_filter(_WM_KEYUP, _data(VK_A)) is True
        assert q.empty()

    # A physical key's disposition is decided at its key-down and holds for
    # its repeats and its key-up (Windows autorepeat: more key-downs, no up).

    def _clocked(self, suppress, vk_lookup=None):
        hk, q, wm = _make_hk(suppress=suppress, vk_lookup=vk_lookup)
        hk.listener = _FakeListener()
        clock = [100.0]
        hk._clock = lambda: clock[0]
        return hk, q, clock

    def test_a_key_down_natively_stays_native_when_it_becomes_withheld_mid_hold(self):
        """A keyset edit binds a held, unbound key: its repeats and its key-up
        still reach the focused game, which got the key-down, so it is not
        left holding the key."""
        grabbed = {}
        hk, q, clock = self._clocked(lambda k: True, vk_lookup=grabbed.get)
        VK_J = 0x4A
        assert hk._win32_event_filter(_WM_KEYDOWN, _data(VK_J)) is True
        grabbed[VK_J] = "j"                    # the edit: j is withheld now
        for _ in range(3):
            clock[0] += 0.05
            assert hk._win32_event_filter(_WM_KEYDOWN, _data(VK_J)) is True
        assert hk._win32_event_filter(_WM_KEYUP, _data(VK_J)) is True
        assert q.empty()
        assert hk.listener.suppressed == 0

    def test_a_key_down_withheld_stays_withheld_when_the_focus_moves_mid_hold(self):
        """The focus goes to a toon on passthru or another app: the held key's
        repeats must not reach it (the system never saw the down, so the first
        repeat would be a new press there) and its key-up still goes to the
        router, not to that window."""
        withhold = [True]
        hk, q, clock = self._clocked(lambda k: withhold[0])
        hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A))
        assert q.get_nowait() == ("keydown", "a")
        withhold[0] = False                    # the focus moved
        for _ in range(3):
            clock[0] += 0.05
            hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A))
            assert q.get_nowait() == ("keyrepeat", "a")
        hk._win32_event_filter(_WM_KEYUP, _data(VK_A))
        assert q.get_nowait() == ("keyup", "a")
        assert hk.listener.suppressed == 5
        assert hk._win_held == {}

    def test_a_lost_key_up_does_not_make_the_next_press_a_repeat_after_another_key(self):
        """A withheld key's up was lost (the secure desktop, a lock, a hook
        timeout). Another key went down since: the next press of the first
        key is a new press, decided afresh, not a repeat of the stale one."""
        withhold = [True]
        hk, q, clock = self._clocked(lambda k: withhold[0])
        hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A))
        q.get_nowait()
        clock[0] += 0.2
        hk._win32_event_filter(_WM_KEYDOWN, _data(VK_H))       # another key
        hk._win32_event_filter(_WM_KEYUP, _data(VK_H))
        withhold[0] = False
        clock[0] += 0.2
        assert hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A)) is True   # native now
        assert hk._win32_event_filter(_WM_KEYUP, _data(VK_A)) is True     # and its up
        assert q.empty()
        assert hk.listener.suppressed == 1      # the first press only
        assert "a" not in hk._suppressed_down

    def test_a_lost_key_up_does_not_make_the_next_press_a_repeat_after_a_pause(self):
        """Same, with no other key between: a key-down later than any repeat
        can come is a new press."""
        withhold = [True]
        hk, q, clock = self._clocked(lambda k: withhold[0])
        hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A))
        q.get_nowait()
        withhold[0] = False
        clock[0] += 5.0
        assert hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A)) is True
        assert hk._win32_event_filter(_WM_KEYUP, _data(VK_A)) is True
        assert q.empty()
        assert hk.listener.suppressed == 1

    def test_a_repeat_after_the_slowest_keyboard_delay_still_inherits(self):
        withhold = [True]
        hk, q, clock = self._clocked(lambda k: withhold[0])
        hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A))
        q.get_nowait()
        withhold[0] = False
        clock[0] += 1.0                         # the slowest delay: 1 s
        hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A))
        assert q.get_nowait() == ("keyrepeat", "a")
        assert hk.listener.suppressed == 2

    def test_a_repeat_while_capture_is_off_is_withheld_but_not_enqueued(self):
        hk, q, clock = self._clocked(lambda k: True)
        hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A))
        q.get_nowait()
        hk.window_manager.should_capture_input.return_value = False
        clock[0] += 0.05
        hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A))
        assert q.empty()
        assert hk.listener.suppressed == 2
        hk._win32_event_filter(_WM_KEYUP, _data(VK_A))
        assert q.get_nowait() == ("keyup", "a")

    def test_a_key_the_system_already_holds_went_down_natively_while_the_hook_was_off(self):
        """The listener was stopped and started on a focus change (the record
        went with it) while a key was held natively: the system still holds
        it down, so its next key-down is a repeat of a native press. It stays
        native, and so does its key-up, though it is now withheld."""
        hk, q, wm = _make_hk(suppress=lambda k: True, system_down={VK_A})
        hk.listener = _FakeListener()
        assert hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A)) is True
        assert hk._win32_event_filter(_WM_KEYUP, _data(VK_A)) is True
        assert q.empty()
        assert hk.listener.suppressed == 0

    def test_the_system_state_is_not_read_for_a_key_in_the_record(self):
        """A withheld key-down never reached the system: its repeats follow
        the record, whatever the system says."""
        hk, q, wm = _make_hk(suppress=lambda k: True)
        hk.listener = _FakeListener()
        hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A))
        q.get_nowait()
        hk._async_key_down = lambda vk: True
        hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A))
        assert q.get_nowait() == ("keyrepeat", "a")
        assert hk.listener.suppressed == 2

    def test_a_native_repeat_is_marked_for_on_press(self):
        """The filter lets a native repeat through and tells on_press (the
        same event, the same thread) it is a repeat; a new press is not."""
        hk, q, wm = _make_hk(suppress=lambda k: False)
        hk.listener = _FakeListener()
        hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A))
        assert hk._win_native_repeat is False
        hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A))
        assert hk._win_native_repeat is True
        hk._win32_event_filter(_WM_KEYUP, _data(VK_A))
        hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A))
        assert hk._win_native_repeat is False

    def test_a_key_already_down_when_the_hook_started_is_a_native_repeat(self):
        hk, q, wm = _make_hk(suppress=lambda k: True, system_down={VK_A})
        hk.listener = _FakeListener()
        hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A))
        assert hk._win_native_repeat is True

    def test_suppressed_keydown_without_capture_neither_enqueues_nor_suppresses(self):
        # No game focused: pass the key natively, do not steal it.
        hk, q, _ = _make_hk(suppress=lambda k: True, should_capture=False)
        hk.listener = _FakeListener()
        assert hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A)) is True
        assert q.empty()
        assert hk.listener.suppressed == 0

    def test_no_suppress_predicate_passes_through(self):
        hk, q, _ = _make_hk(suppress=None)
        hk.listener = _FakeListener()
        assert hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A)) is True
        assert q.empty()
        assert hk.listener.suppressed == 0

    def test_filter_passes_normalized_keysym_to_predicate(self):
        seen: list[str] = []
        hk, _, _ = _make_hk(suppress=lambda k: seen.append(k) or True)
        hk.listener = _FakeListener()
        hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A))     # 0x41 -> "a"
        hk._win32_event_filter(_WM_KEYDOWN, _data(0x26))     # VK_UP -> "Up"
        assert seen == ["a", "Up"]


class _StoppableListener(_FakeListener):
    def __init__(self):
        super().__init__()
        self.stopped = False

    def stop(self):
        self.stopped = True

    def join(self, timeout=None):
        pass

    def is_alive(self):
        return False


class TestListenerOutlivesTheFocusWhileAWithheldKeyIsDown:
    """The focus leaves for a window the app does not capture while a key
    whose key-down was withheld is still down: the hook stays on until that
    key is up, so the other window gets neither its repeats (a new press
    there: the system never saw the key-down) nor its key-up."""

    def _hk(self, monkeypatch, withhold=True):
        monkeypatch.setattr("services.hotkey_manager.sys.platform", "win32")
        hk, q, wm = _make_hk(suppress=lambda k: withhold)
        hk.listener = _StoppableListener()
        hk.is_listening = True
        wm.has_game_windows.return_value = True
        wm.active_window_id = "other-app"
        return hk, q, wm

    def test_the_hook_stays_on_until_the_withheld_key_is_up(self, monkeypatch):
        hk, q, wm = self._hk(monkeypatch)
        hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A))
        listener = hk.listener
        wm.should_capture_input.return_value = False        # the focus left
        hk._on_active_window_changed("other-app")
        assert hk.is_listening and not listener.stopped
        hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A))    # a repeat: still withheld
        assert listener.suppressed == 2
        hk._win32_event_filter(_WM_KEYUP, _data(VK_A))
        assert listener.suppressed == 3
        hk._end_deferred_stop()                             # what the signal runs
        assert not hk.is_listening and listener.stopped

    def test_with_no_withheld_key_down_the_hook_stops_at_once(self, monkeypatch):
        hk, q, wm = self._hk(monkeypatch, withhold=False)
        hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A))    # native
        listener = hk.listener
        wm.should_capture_input.return_value = False
        hk._on_active_window_changed("other-app")
        assert not hk.is_listening and listener.stopped

    def test_a_lost_key_up_ends_the_deferral_after_its_cap(self, monkeypatch):
        hk, q, wm = self._hk(monkeypatch)
        hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A))
        listener = hk.listener
        wm.should_capture_input.return_value = False
        clock = [1000.0]
        monkeypatch.setattr("services.hotkey_manager.time.monotonic", lambda: clock[0])
        hk._on_active_window_changed("other-app")
        assert hk.is_listening
        clock[0] += 31.0                                    # the key-up never came
        hk._end_deferred_stop()
        assert not hk.is_listening and listener.stopped

    def test_after_the_cap_the_key_passes_natively_and_nothing_is_left_down(self, monkeypatch):
        """The cap ran out with the key still held: the hook is off, the
        record gone. The key's next repeat reaches the other app natively (a
        new press there: bit 30 clear) and the system holds it from then; a
        hook started again meanwhile reads that and lets the key pass, so its
        key-up follows natively and nothing is left down anywhere."""
        hk, q, wm = self._hk(monkeypatch)
        hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A))
        assert q.get_nowait() == ("keydown", "a")
        wm.should_capture_input.return_value = False
        clock = [1000.0]
        monkeypatch.setattr("services.hotkey_manager.time.monotonic", lambda: clock[0])
        hk._on_active_window_changed("other-app")
        clock[0] += 31.0
        hk._end_deferred_stop()
        assert not hk.is_listening
        assert hk._win_held == {} and not hk._suppressed_down
        # The focus comes back to a game with the key still down.
        hk._async_key_down = lambda vk: vk == VK_A
        hk.listener = _StoppableListener()
        hk.is_listening = True
        wm.should_capture_input.return_value = True
        assert hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A)) is True
        assert hk._win32_event_filter(_WM_KEYUP, _data(VK_A)) is True
        assert hk.listener.suppressed == 0 and q.empty()

    def test_the_focus_coming_back_mid_hold_keeps_the_key_withheld(self, monkeypatch):
        """Back in a game during the deferral: the same listener goes on, the
        key's repeats stay withheld and reach the router as repeats (no
        press, it released the key when the focus left), and its key-up is
        withheld too."""
        hk, q, wm = self._hk(monkeypatch)
        hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A))
        assert q.get_nowait() == ("keydown", "a")
        listener = hk.listener
        wm.should_capture_input.return_value = False
        hk._on_active_window_changed("other-app")
        wm.should_capture_input.return_value = True
        hk._on_active_window_changed("game")
        assert hk.listener is listener and not listener.stopped
        for _ in range(3):
            hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A))
            assert q.get_nowait() == ("keyrepeat", "a")
        hk._win32_event_filter(_WM_KEYUP, _data(VK_A))
        assert q.get_nowait() == ("keyup", "a")
        assert listener.suppressed == 5 and hk._win_held == {}

    def test_the_focus_coming_back_ends_the_deferral(self, monkeypatch):
        hk, q, wm = self._hk(monkeypatch)
        hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A))
        wm.should_capture_input.return_value = False
        hk._on_active_window_changed("other-app")
        wm.should_capture_input.return_value = True
        hk._on_active_window_changed("game")
        assert hk.is_listening and hk._stop_deferred_until is None


class TestDynamicVkLookup:
    """The grabber's dynamic vk map extends suppression beyond the static
    8-key movement table to every keymap-bound key (e.g. a jump rebound to
    right alt, whose LL-hook vk is the side-specific VK_RMENU 0xA5)."""

    VK_RMENU = 0xA5

    def test_lookup_hit_suppresses_non_movement_key(self):
        hk, q, _ = _make_hk(
            suppress=lambda k: True,
            vk_lookup=lambda vk: "Alt_R" if vk == self.VK_RMENU else None,
        )
        hk.listener = _FakeListener()
        hk._win32_event_filter(_WM_KEYDOWN, _data(self.VK_RMENU))
        assert q.get_nowait() == ("keydown", "Alt_R")
        assert hk.listener.suppressed == 1

    def test_lookup_miss_falls_back_to_static_movement_table(self):
        hk, q, _ = _make_hk(suppress=lambda k: True,
                            vk_lookup=lambda vk: None)
        hk.listener = _FakeListener()
        hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A))
        assert q.get_nowait() == ("keydown", "a")
        assert hk.listener.suppressed == 1

    def test_lookup_raising_falls_back_and_never_unwinds(self):
        def boom(vk):
            raise RuntimeError("lookup died")
        hk, q, _ = _make_hk(suppress=lambda k: True, vk_lookup=boom)
        hk.listener = _FakeListener()
        hk._win32_event_filter(_WM_KEYDOWN, _data(VK_A))
        assert q.get_nowait() == ("keydown", "a")
        assert hk.listener.suppressed == 1

    def test_unbound_key_still_passes_through(self):
        hk, q, _ = _make_hk(
            suppress=lambda k: True,
            vk_lookup=lambda vk: "Alt_R" if vk == self.VK_RMENU else None,
        )
        hk.listener = _FakeListener()
        assert hk._win32_event_filter(_WM_KEYDOWN, _data(VK_H)) is True
        assert q.empty()
        assert hk.listener.suppressed == 0


# ── The critical regression guard: callbacks must NEVER return False ─────────

class TestCallbacksNeverStopListener:
    def test_on_press_returns_none_even_when_suppress_true(self, monkeypatch):
        import services.hotkey_manager as hm
        monkeypatch.setattr(hm, "_keyboard_module", lambda: _FakeKbd)
        hk, q, _ = _make_hk(suppress=lambda k: True, should_capture=True)
        result = hk.on_global_key_press(_FakeKey("w"))
        assert result is None  # False would raise StopException and kill the listener
        assert q.get_nowait() == ("keydown", "w")

    def test_on_press_enqueues_a_repeat_the_hook_marked_as_a_repeat(self, monkeypatch):
        """Windows: the filter tells on_press (the same event) that this
        key-down repeats a key still down; the router then takes it as a
        press only for a key it holds."""
        import services.hotkey_manager as hm
        monkeypatch.setattr(hm, "_keyboard_module", lambda: _FakeKbd)
        hk, q, _ = _make_hk(suppress=lambda k: False, should_capture=True)
        hk._win_native_repeat = True
        hk.on_global_key_press(_FakeKey("w"))
        assert q.get_nowait() == ("keyrepeat", "w")

    def test_on_release_returns_none_even_when_suppress_true(self, monkeypatch):
        import services.hotkey_manager as hm
        monkeypatch.setattr(hm, "_keyboard_module", lambda: _FakeKbd)
        hk, q, _ = _make_hk(suppress=lambda k: True, should_capture=True)
        result = hk.on_global_key_release(_FakeKey("w"))
        assert result is None
        assert q.get_nowait() == ("keyup", "w")


# ── Listener construction wires the filter on Windows only ──────────────────

class TestListenerWiring:
    def _stub_kbd(self, captured):
        class _StubListener:
            def __init__(self, **kwargs):
                captured.update(kwargs)

            def start(self):
                pass

        return SimpleNamespace(Listener=_StubListener)

    def test_win32_wires_event_filter(self, monkeypatch):
        import services.hotkey_manager as hm
        monkeypatch.setattr(sys, "platform", "win32")
        captured: dict = {}
        monkeypatch.setattr(hm, "_keyboard_module", lambda: self._stub_kbd(captured))
        hk, _, _ = _make_hk()
        hk._start_listener()
        assert captured.get("win32_event_filter") == hk._win32_event_filter

    def test_linux_does_not_wire_event_filter(self, monkeypatch):
        import services.hotkey_manager as hm
        monkeypatch.setattr(sys, "platform", "linux")
        captured: dict = {}
        monkeypatch.setattr(hm, "_keyboard_module", lambda: self._stub_kbd(captured))
        hk, _, _ = _make_hk()
        hk._start_listener()
        assert "win32_event_filter" not in captured
