"""Hotkeys in the launchpad shell: the Float UI cards toggle hides / shows
the strips, the two cluster-scale actions are neither grabbed nor listed,
and the classic window's registry is untouched."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from utils.hotkey_actions import ACTIONS, effective_bindings, make_hotkey_hook
from utils.hotkey_chords import parse_chord
from utils.hotkey_dispatch import build_dispatch
from utils.hotkey_wiring import HotkeySettings
from utils.settings_keys import HOTKEY_BINDINGS
from utils.widgets.launchpad import hotkeys


class _Settings:
    def __init__(self, data=None):
        self.data = dict(data or {})
        self.cbs = []

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value
        for cb in list(self.cbs):
            cb(key, value)

    def on_change(self, cb):
        self.cbs.append(cb)


class _Strips:
    def __init__(self):
        self.toggles = 0

    def toggle_user_hidden(self):
        self.toggles += 1


class _Session:
    def toggle_running(self): pass
    def toggle_keep_alive_all(self): pass
    def refresh(self): pass


def _dispatch(strips):
    return build_dispatch(mode_controller=hotkeys.StripsHotkeyMode(lambda: strips),
                          launch_tab=object(), settings_manager=_Settings(),
                          session=_Session())


# ── the list ────────────────────────────────────────────────────────────────

def test_shell_actions_drop_scaling_and_relabel_the_cards_toggle():
    acts = hotkeys.actions()
    ids = [a.id for a in acts]
    assert "overlay.scale_up" not in ids and "overlay.scale_down" not in ids
    toggle = acts[ids.index("overlay.toggle_cards")]
    assert toggle.label == "Hide / show strips"
    assert toggle.category == "Float strips"
    assert len(acts) == len(ACTIONS) - 2
    # The registry itself is untouched (the classic window keeps Float UI).
    from utils.hotkey_actions import action_by_id
    assert action_by_id("overlay.toggle_cards").label == "Hide/Show cards"
    assert action_by_id("overlay.toggle_cards").category == "Float UI"


# ── dispatch ────────────────────────────────────────────────────────────────

def test_cards_toggle_hides_and_shows_the_strips():
    strips = _Strips()
    d = _dispatch(strips)
    d["overlay.toggle_cards"]()
    d["overlay.toggle_cards"]()
    assert strips.toggles == 2


def test_cards_toggle_is_a_no_op_until_the_strips_have_it():
    d = _dispatch(object())                 # a controller without the method
    d["overlay.toggle_cards"]()             # no error
    d = _dispatch(None)                     # strips could not be built
    d["overlay.toggle_cards"]()


def test_scale_actions_do_nothing():
    strips = _Strips()
    d = _dispatch(strips)
    d["overlay.scale_up"]()
    d["overlay.scale_down"]()
    assert strips.toggles == 0


# ── grabbing ────────────────────────────────────────────────────────────────

def test_excluded_actions_are_not_grabbed_even_when_bound():
    sm = _Settings({HOTKEY_BINDINGS: {"overlay.scale_up": "ctrl+alt+u",
                                      "overlay.scale_down": "ctrl+alt+d",
                                      "overlay.toggle_cards": "ctrl+alt+h"}})
    view = HotkeySettings(sm, hotkeys.HIDDEN)
    eff = effective_bindings(view)
    assert "overlay.scale_up" not in eff and "overlay.scale_down" not in eff
    assert eff["overlay.toggle_cards"] == "ctrl+alt+h"
    hook = make_hotkey_hook(view)
    up = parse_chord("ctrl+alt+u")
    assert hook(up.mods, up.keys) is None
    h = parse_chord("ctrl+alt+h")
    assert hook(h.mods, h.keys) == "overlay.toggle_cards"
    # The stored bindings are not rewritten; the classic window still sees them.
    assert effective_bindings(sm)["overlay.scale_up"] == "ctrl+alt+u"


def test_the_view_follows_binding_changes():
    sm = _Settings()
    view = HotkeySettings(sm, hotkeys.HIDDEN)
    hook = make_hotkey_hook(view)
    sm.set(HOTKEY_BINDINGS, {"overlay.scale_up": "ctrl+alt+u", "service.toggle": "ctrl+alt+s"})
    s = parse_chord("ctrl+alt+s")
    u = parse_chord("ctrl+alt+u")
    assert hook(s.mods, s.keys) == "service.toggle"
    assert hook(u.mods, u.keys) is None


def test_a_corrupt_store_still_excludes():
    view = HotkeySettings(_Settings({HOTKEY_BINDINGS: ["not", "a", "dict"]}), hotkeys.HIDDEN)
    assert "overlay.scale_up" not in effective_bindings(view)


# ── the Settings sheet and the old page ─────────────────────────────────────

@pytest.fixture
def quiet(monkeypatch):
    import utils.widgets.settings_rows as sr
    monkeypatch.setattr(sr, "find_engine_path", lambda: None)
    monkeypatch.setattr(sr, "find_cc_engine_path", lambda: None)
    monkeypatch.setattr(sr, "discover_cc_installs", lambda: [])
    monkeypatch.setattr("services.cc_login_service.discover_cc_installs", lambda: [])


# The Settings sheet's hotkey rows (the launchpad's list, the conflict
# prompt) are tested on the toon sheet: tests/test_toon_settings.py.


def test_classic_page_leaves_strip_only_controls_free(qapp, quiet):
    from tests._settings_rows_harness import RowsUnderTest
    rows = RowsUnderTest(_Settings())
    from utils.hotkey_actions import STRIP_ONLY
    assert set(rows._hotkey_rows) == {a.id for a in ACTIONS} - STRIP_ONLY
    saved = _Settings({HOTKEY_BINDINGS: {"passthru.toggle": "ctrl+1"}})
    assert "passthru.toggle" not in effective_bindings(HotkeySettings(saved, STRIP_ONLY))
    assert effective_bindings(saved)["passthru.toggle"] == "ctrl+1"


def test_inactive_feature_does_not_reserve_a_key_or_lose_the_saved_shortcut():
    from utils.settings_keys import CLICK_SYNC_ENABLED, HOTKEY_LAUNCH_SLOTS
    saved = {"clicksync.toggle": "ctrl+1", "launch.slot_1": "ctrl+2"}
    sm = _Settings({HOTKEY_BINDINGS: saved})
    hook = make_hotkey_hook(HotkeySettings(sm, hotkeys.HIDDEN))
    assert hook({"ctrl"}, {"1"}) is None
    assert hook({"ctrl"}, {"2"}) is None
    sm.set(CLICK_SYNC_ENABLED, True)
    sm.set(HOTKEY_LAUNCH_SLOTS, {"1": "a"})
    assert hook({"ctrl"}, {"1"}) == "clicksync.toggle"
    assert hook({"ctrl"}, {"2"}) == "launch.slot_1"
    sm.set(CLICK_SYNC_ENABLED, False)
    sm.set(HOTKEY_LAUNCH_SLOTS, {"1": None})
    assert hook({"ctrl"}, {"1"}) is None
    assert hook({"ctrl"}, {"2"}) is None
    assert sm.get(HOTKEY_BINDINGS) == saved


def test_worker_rebuild_reads_a_snapshot_and_registered_numbers_follow_visibility(
        tmp_path, monkeypatch):
    from tests.toon_session_harness import make_keymaps
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    sm = _Settings({HOTKEY_BINDINGS: {"keyset.select_3": "ctrl+3"}})
    keymaps = make_keymaps()
    view = HotkeySettings(sm, hotkeys.HIDDEN, keymaps)
    hook = make_hotkey_hook(view)
    assert hook({"ctrl"}, {"3"}) == "keyset.select_3"
    keymaps.set_hidden("ttr", "t2", True)
    assert hook({"ctrl"}, {"3"}) is None
    keymaps.set_hidden("ttr", "t2", False)
    assert hook({"ctrl"}, {"3"}) == "keyset.select_3"
    # The X11 grabber compiles its own table. No settings or keymap locks there.
    sm.get = keymaps.get_sets = lambda *a: pytest.fail("worker read a live manager")
    assert effective_bindings(view)["keyset.select_3"] == "ctrl+3"


def test_deleting_a_launch_target_releases_its_keys_until_reassigned(qapp, quiet):
    from tests._settings_rows_harness import RowsUnderTest
    from utils.settings_keys import HOTKEY_LAUNCH_SLOTS

    class Accounts:
        roster = [("one", "ttr", "One"), ("two", "cc", "Two")]

        def on_change(self, callback):
            self.changed = callback

        def get_accounts_basic(self):
            return self.roster

    accounts = Accounts()
    sm = _Settings({HOTKEY_BINDINGS: {"launch.slot_1": "ctrl+1"},
                    HOTKEY_LAUNCH_SLOTS: {"1": "one"}})
    rows = RowsUnderTest(sm)
    rows.set_hotkey_accounts_provider(accounts.get_accounts_basic)
    hook = make_hotkey_hook(HotkeySettings(sm, hotkeys.HIDDEN, credentials_manager=accounts))
    assert hook({"ctrl"}, {"1"}) == "launch.slot_1"
    accounts.roster.pop(0)
    accounts.changed()
    assert hook({"ctrl"}, {"1"}) is None
    rows._rebuild_hotkey_slot_rows()
    rows._refresh_hotkey_status()
    assert "Choose an account" in rows._hotkey_lines["launch.slot_1"].helper_widget.text()
    assert rows._hotkey_rows["launch.slot_1"].text() == "Ctrl+1"
    rows._hotkey_slot_combos["1"].setCurrentIndex(1)
    assert hook({"ctrl"}, {"1"}) == "launch.slot_1"
    assert sm.get(HOTKEY_LAUNCH_SLOTS) == {"1": "two"}
