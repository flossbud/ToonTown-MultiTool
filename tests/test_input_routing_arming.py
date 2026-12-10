"""Strict routing arms whatever order the focus and the window list arrive in.

WindowManager's poll loop announces a focus change as soon as it sees one and
lists game windows only every 2 s, after the announcement. A game window that
takes the keyboard as it appears is therefore announced before it is a listed
game window. Routing (the key grabs in InputService, the key listener in
HotkeyManager) used to be decided on focus changes only, so such a game stayed
unrouted until the focus moved away and back: its keys went to it natively and
no other toon got them.

These tests use the real WindowManager (its own window scan, with the
platform's discovery faked), the real InputService (its own grabber wiring,
with the platform's grabber faked) and the real HotkeyManager (with pynput's
Listener faked), on each platform's path.
"""
from __future__ import annotations

import queue
import sys
import types

import pytest

from services import hotkey_manager as hk_mod
from services.hotkey_manager import HotkeyManager
from services.input_service import InputService
from services.window_manager import WindowManager
from utils.keymap_manager import KeymapManager
from utils.win32_integrity import Capability

GAME = "4194304"
SECOND = "4194400"
GAME_PID = 4242


class FakeGrabber:
    """Stands in for the platform's movement grabber: records each command and
    reports the change back the way the real ones do."""

    needs_focused_passthrough = True

    def __init__(self):
        self.calls: list = []
        self.route_keys = None          # the keys withheld by the last install
        self._changed = None

    def prepare(self, **kwargs):
        self._changed = kwargs.get("on_grabs_changed")
        return True

    def install_grabs(self, canonical_set, passthrough_keysyms=None,
                      route_all=False, route_keys=None):
        self.calls.append(("install", canonical_set, bool(route_all)))
        self.route_keys = frozenset(route_keys or ())
        if self._changed:
            self._changed(canonical_set)

    def uninstall_grabs(self):
        self.calls.append(("uninstall",))
        if self._changed:
            self._changed(None)

    def should_suppress(self, _key):
        return True

    def stop(self):
        pass


class FakeListener:
    started = 0

    def __init__(self, **kwargs):
        self.kwargs = kwargs

    def start(self):
        FakeListener.started += 1

    def stop(self):
        pass

    def join(self, timeout=None):
        pass


class Settings:
    def __init__(self):
        self.values: dict = {}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def on_change(self, _cb):
        pass


class Registry:
    def __init__(self, games):
        self.games = games

    def get_game_for_window(self, wid):
        return self.games.get(str(wid))

    def classify_window_for_filtering(self, wid):
        return self.games.get(str(wid)), True

    def get_game(self, _pid):
        return None


@pytest.fixture(params=["linux", "darwin", "win32"])
def rig(request, monkeypatch, tmp_path, qapp):
    platform = request.param
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    games: dict[str, str] = {}
    shown: list[str] = []                    # what the platform's discovery finds
    monkeypatch.setattr("utils.game_registry.GameRegistry.instance",
                        lambda: Registry(games))

    grabber = FakeGrabber()
    monkeypatch.setattr("utils.x11_movement_grabber.MovementKeyGrabber", lambda: grabber)
    monkeypatch.setattr("utils.x11_movement_grabber.xlib_available", lambda: True)
    monkeypatch.setattr("utils.macos_movement_grabber.MacOSMovementKeyGrabber", lambda: grabber)
    monkeypatch.setattr("utils.win32_movement_grabber.Win32MovementKeyGrabber", lambda: grabber)

    # Each platform's window discovery, behind the real WindowManager scan.
    monkeypatch.setattr("utils.x11_discovery.find_game_windows",
                        lambda: [(w, games[w]) for w in shown])
    monkeypatch.setattr("utils.macos_discovery.find_game_windows",
                        lambda: [(w, games[w]) for w in shown])
    monkeypatch.setattr("utils.macos_discovery._enumerate_game_windows",
                        lambda: [types.SimpleNamespace(pid=GAME_PID) for _ in shown])
    win32gui = types.SimpleNamespace(
        IsWindowVisible=lambda h: True,
        GetWindowText=lambda h: "Toontown Rewritten",
        GetParent=lambda h: 0, GetWindow=lambda h, k: 0,
        GetWindowLong=lambda h, k: 0, GetClientRect=lambda h: (0, 0, 800, 600),
        EnumWindows=lambda proc, arg: [proc(int(w), arg) for w in shown])
    win32con = types.SimpleNamespace(GW_OWNER=4, GWL_STYLE=-16, GWL_EXSTYLE=-20,
                                     WS_CHILD=0x40000000, WS_EX_TOOLWINDOW=0x80)
    monkeypatch.setitem(sys.modules, "win32gui", win32gui)
    monkeypatch.setitem(sys.modules, "win32con", win32con)

    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(hk_mod, "keyboard", types.SimpleNamespace(Listener=FakeListener))
    FakeListener.started = 0

    wm = WindowManager(None)
    wm._detection_enabled = True
    q: queue.Queue = queue.Queue()
    n = lambda: max(1, len(wm.get_window_ids()))      # noqa: E731
    svc = InputService(
        window_manager=wm,
        get_enabled_toons=lambda: [True] * n(),
        get_movement_modes=lambda: ["both"] * n(),
        get_event_queue_func=lambda: q,
        settings_manager=Settings(),
        get_keymap_assignments=lambda: [0] * n(),
        keymap_manager=KeymapManager(),
        capability_provider=lambda _w: Capability.OK,
    )
    svc._xlib = types.SimpleNamespace()       # a connected delivery backend
    svc._start_key_grabber()                  # the real wiring
    hm = HotkeyManager(wm, q)
    hm._darwin_capture_ready = True           # the macOS keyboard shim cannot load here

    def focus(wid):
        """What the poll loop does on seeing a new active window: record it,
        announce it. It lists windows only afterwards, every 2 s."""
        with wm._lock:
            wm._active_id = wid
        wm.active_window_changed.emit(wid or "")

    def show(wid, game="ttr"):
        games[wid] = game
        shown.append(wid)

    def hide(wid):
        shown.remove(wid)

    rig = types.SimpleNamespace(platform=platform, wm=wm, svc=svc, hm=hm,
                                grabber=grabber, focus=focus, show=show, hide=hide)
    yield rig
    hm._stop_listener()


def _armed(rig) -> bool:
    return bool(rig.grabber.calls and rig.grabber.calls[-1][0] == "install"
                and rig.svc._ttr_grabs_active)


def test_a_game_focused_before_it_is_listed_is_routed_once_it_is_listed(rig):
    rig.show(GAME)
    rig.focus(GAME)                     # announced first: not a listed game yet
    assert not _armed(rig)
    assert not rig.hm.is_listening
    rig.wm.assign_windows()             # the next scan lists it; no focus change follows
    assert rig.wm.get_window_ids() == [GAME]
    assert _armed(rig), rig.grabber.calls
    assert rig.grabber.calls[-1] == ("install", "arrows", True)
    assert rig.hm.is_listening
    if rig.platform == "darwin":
        assert rig.hm._darwin_game_pids == frozenset({GAME_PID})


def test_a_game_listed_before_it_is_focused_is_routed_as_before(rig):
    rig.show(GAME)
    rig.wm.assign_windows()
    rig.focus(GAME)
    assert _armed(rig)
    assert rig.hm.is_listening


def test_a_listing_that_changes_nothing_for_the_focused_game_touches_nothing(rig, monkeypatch):
    rig.show(GAME)
    rig.wm.assign_windows()
    rig.focus(GAME)
    calls = list(rig.grabber.calls)
    started = FakeListener.started
    focus_side_effects = []
    monkeypatch.setattr(rig.svc, "_drain_focused_passthrough",
                        lambda: focus_side_effects.append("drain"))
    monkeypatch.setattr(rig.svc, "_fsm_handle_focus_change",
                        lambda wid: focus_side_effects.append(("fsm", wid)))
    rig.show(SECOND)                    # a second game window appears
    rig.wm.assign_windows()
    rig.wm.window_ids_updated.emit(rig.wm.get_window_ids())   # and the same list again
    assert set(rig.wm.get_window_ids()) == {GAME, SECOND}
    assert rig.grabber.calls == calls   # no grab churn
    assert FakeListener.started == started
    assert rig.hm.is_listening
    assert focus_side_effects == []     # a listing is not a focus change
    assert _armed(rig)


def test_a_focused_game_that_leaves_the_list_is_no_longer_routed(rig):
    rig.show(GAME)
    rig.wm.assign_windows()
    rig.focus(GAME)
    assert _armed(rig)
    rig.show(SECOND)
    rig.hide(GAME)                      # GAME closed; the focus has not moved yet
    rig.wm.assign_windows()
    assert rig.wm.get_window_ids() == [SECOND]
    assert rig.grabber.calls[-1] == ("uninstall",)
    assert not rig.svc._ttr_grabs_active


def test_routing_says_when_it_turns_on_and_off_and_why(rig, capsys):
    rig.show(GAME)
    rig.focus(GAME)
    capsys.readouterr()
    rig.wm.assign_windows()
    out = capsys.readouterr().out
    assert f"[Input] strict routing on: TTR window {GAME} listed while focused" in out
    rig.focus("")                       # the focus leaves for a window that is no game
    out = capsys.readouterr().out
    assert "[Input] strict routing off: no window has the focus" in out
    rig.focus(GAME)
    out = capsys.readouterr().out
    assert f"[Input] strict routing on: TTR window {GAME} focused" in out
    rig.wm.window_ids_updated.emit(rig.wm.get_window_ids())
    assert "strict routing" not in capsys.readouterr().out   # no change, no line


# ── every input of the decision, not only the focus and the list ────────────
#
# The keys withheld from the focused game window are part of the routing
# decision (_routing_decision: every key bound in any of that game's sets).
# The router classifies each key by the keymaps as they are NOW, so a
# decision that is not made again when a keyset changes leaves the two out of
# step: a key no set binds any more is still withheld from the focused window
# while the router already treats it as unbound (and sends it to the other
# windows only); a newly bound key is routed to every toon AND reaches the
# focused window natively.

KEYSET_EDIT = [
    ("jump", "Control_L", {"Control_L", "Control_R"}, set()),     # now bound
    ("jump", "space", set(), {"Control_L", "Control_R"}),         # no longer bound
]


@pytest.mark.parametrize("action,key,now_in,now_out", KEYSET_EDIT)
def test_a_keyset_edit_while_a_game_has_the_focus_changes_the_keys_it_withholds(
        rig, action, key, now_in, now_out):
    km = rig.svc.keymap_manager
    if not now_in:                       # start from Ctrl bound
        km.update_set_key("ttr", 0, "jump", "Control_L")
    rig.show(GAME)
    rig.wm.assign_windows()
    rig.focus(GAME)
    assert _armed(rig)
    before = rig.grabber.route_keys
    assert before == km.get_keys_for_game("ttr")
    km.update_set_key("ttr", 0, action, key)         # the game keeps the focus
    assert _armed(rig)
    assert rig.grabber.route_keys == km.get_keys_for_game("ttr"), (
        "the grabber still withholds the keys of the keysets as they were")
    assert now_in <= rig.grabber.route_keys
    assert not (now_out & rig.grabber.route_keys)


def test_a_keyset_edit_that_changes_nothing_withheld_touches_nothing(rig):
    km = rig.svc.keymap_manager
    rig.show(GAME)
    rig.wm.assign_windows()
    rig.focus(GAME)
    calls = list(rig.grabber.calls)
    km.update_set_name("ttr", 0, "Mine")              # a name: no key changes
    assert rig.grabber.calls == calls



# ── hidden sets ────────────────────────────────────────────────────────────
#
# No toon sits on a hidden set, so a key only a hidden set binds is neither
# withheld nor routed: it goes on like a key no set binds. Set 0 is the
# exception: its keys are the game client's own bindings, so they stay
# withheld (and routed) when it is hidden. The keys withheld and the keys the
# router classifies as movement stay one set throughout.

_IJKL = {"forward": "i", "reverse": "k", "left": "j", "right": "l", "jump": "u",
         "book": "o", "gags": "p", "tasks": "y", "map": "h", "action": "n"}


def _focused_game(rig):
    rig.show(GAME)
    rig.wm.assign_windows()
    rig.focus(GAME)
    assert _armed(rig)


def test_hiding_a_set_frees_its_keys_and_the_classifier_follows(rig):
    km = rig.svc.keymap_manager
    sid = km.add_set("ttr", keys=_IJKL)
    _focused_game(rig)
    ijkl = set(_IJKL.values())
    assert ijkl <= rig.grabber.route_keys            # visible, though no toon is on it
    assert rig.svc._movement_keys() == rig.grabber.route_keys
    assert km.set_hidden("ttr", sid, True)            # the game keeps the focus
    assert _armed(rig)
    assert not (ijkl & rig.grabber.route_keys)
    assert not (ijkl & rig.svc._movement_keys())
    assert rig.svc._movement_keys() == rig.grabber.route_keys
    assert km.set_hidden("ttr", sid, False)
    assert ijkl <= rig.grabber.route_keys
    assert rig.svc._movement_keys() == rig.grabber.route_keys


def test_a_key_in_a_hidden_set_and_a_visible_one_stays_withheld(rig):
    km = rig.svc.keymap_manager
    hidden = km.add_set("ttr", keys=_IJKL)
    km.add_set("ttr", keys={**_IJKL, "forward": "x", "left": "i"})
    _focused_game(rig)
    assert km.set_hidden("ttr", hidden, True)
    assert "i" in rig.grabber.route_keys and "i" in rig.svc._movement_keys()


def test_hiding_set_0_leaves_its_keys_withheld_and_touches_nothing(rig):
    km = rig.svc.keymap_manager
    km.add_set("ttr", keys=_IJKL)
    _focused_game(rig)
    before = rig.grabber.route_keys
    calls = list(rig.grabber.calls)
    assert km.set_hidden("ttr", km.id_at("ttr", 0), True)
    assert km.get_default_keys("ttr") <= rig.grabber.route_keys
    assert rig.grabber.route_keys == before
    assert rig.grabber.calls == calls                 # nothing withheld changed
