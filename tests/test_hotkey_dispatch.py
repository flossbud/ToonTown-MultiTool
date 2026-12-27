from utils.hotkey_dispatch import build_dispatch
from utils.settings_keys import CLICK_SYNC_ENABLED, HOTKEY_LAUNCH_SLOTS


class _Rec:
    def __init__(self):
        self.calls = []
    def __getattr__(self, name):
        return lambda *a, **k: self.calls.append((name, a, k))


class _Mode(_Rec):
    def __init__(self, active=True, radial_open=False):
        super().__init__()
        self.is_active = active
        # Real attribute (not a _Rec recorder): the dispatch reads it as a bool.
        self.is_radial_open = radial_open


class _Settings:
    def __init__(self, data=None):
        self._d = dict(data or {})
        self.sets = []
    def get(self, key, default=None):
        return self._d.get(key, default)
    def set(self, key, value):
        self._d[key] = value
        self.sets.append((key, value))


class _Launch(_Rec):
    def game_of_account(self, aid):
        return "ttr" if aid == "acct-1" else None


def _dispatch(mode=None, settings=None, launch=None, tab=None):
    return build_dispatch(
        mode_controller=mode or _Mode(),
        launch_tab=launch or _Launch(),
        multitoon_tab=tab or _Rec(),
        settings_manager=settings or _Settings(),
    )


def test_every_registry_action_has_a_handler():
    from utils.hotkey_actions import ACTIONS, STRIP_ONLY
    d = _dispatch()
    assert set(d) == {a.id for a in ACTIONS} - STRIP_ONLY


def test_overlay_actions_guarded_by_float_active():
    mode = _Mode(active=False)
    d = _dispatch(mode=mode)
    d["overlay.toggle_cards"](); d["overlay.scale_up"]()
    assert mode.calls == []                       # framed -> no-op
    mode = _Mode(active=True)
    d = _dispatch(mode=mode)
    d["overlay.toggle_cards"](); d["overlay.scale_down"]()
    assert ("toggle_cards_hidden", (), {"animate": True}) in mode.calls
    assert ("set_scale_by_notches", (-1,), {}) in mode.calls


def test_launch_slot_uses_assignment_and_noops_unassigned():
    launch = _Launch()
    settings = _Settings({HOTKEY_LAUNCH_SLOTS: {"1": "acct-1"}})
    d = _dispatch(launch=launch, settings=settings)
    d["launch.slot_1"]()
    assert ("launch_account", ("ttr", "acct-1"), {}) in launch.calls
    d["launch.slot_2"]()                          # unassigned
    assert len([c for c in launch.calls if c[0] == "launch_account"]) == 1


def test_clicksync_leaves_disabled_feature_off():
    settings = _Settings({CLICK_SYNC_ENABLED: False})
    d = _dispatch(settings=settings)
    d["clicksync.toggle"]()
    assert not settings.sets


def test_service_keepalive_refresh_route():
    tab = _Rec()
    d = _dispatch(tab=tab)
    d["service.toggle"](); d["keepalive.toggle_all"](); d["app.refresh"]()
    names = [c[0] for c in tab.calls]
    assert names == ["toggle_service", "toggle_keep_alive_all",
                     "_on_refresh_requested"]


def test_toggle_cards_dismisses_open_radial_first():
    # Mirrors the radial spoke's behavior (main._radial_toggle_cards): an open
    # ring is dismissed BEFORE the cards tuck, never left floating stale.
    mode = _Mode(active=True, radial_open=True)
    d = _dispatch(mode=mode)
    d["overlay.toggle_cards"]()
    names = [c[0] for c in mode.calls]
    assert names == ["dismiss_radial_menu", "toggle_cards_hidden"]
    assert ("toggle_cards_hidden", (), {"animate": True}) in mode.calls
    # Closed ring: no dismiss call at all.
    mode = _Mode(active=True, radial_open=False)
    d = _dispatch(mode=mode)
    d["overlay.toggle_cards"]()
    assert [c[0] for c in mode.calls] == ["toggle_cards_hidden"]


def test_launch_slot_noops_when_account_deleted():
    launch = _Launch()
    settings = _Settings({HOTKEY_LAUNCH_SLOTS: {"1": "acct-2"}})  # unknown to game_of_account
    d = _dispatch(launch=launch, settings=settings)
    d["launch.slot_1"]()
    assert not [c for c in launch.calls if c[0] == "launch_account"]


def test_clicksync_without_a_game_and_wrong_typed_slots_noop():
    settings = _Settings({CLICK_SYNC_ENABLED: True,
                          HOTKEY_LAUNCH_SLOTS: "oops"})
    d = _dispatch(settings=settings)
    d["clicksync.toggle"]()
    assert not settings.sets
    d["launch.slot_1"]()          # wrong-typed slots store: no crash, no call


def test_dispatch_targets_exist_on_real_classes():
    from tabs.multitoon._tab import MultitoonTab
    from tabs.launch_tab import LaunchTab
    for name in ("toggle_service", "toggle_keep_alive_all",
                 "_on_refresh_requested", "manual_refresh"):
        assert hasattr(MultitoonTab, name), name
    for name in ("game_of_account", "launch_account"):
        assert hasattr(LaunchTab, name), name


def test_toggle_keep_alive_all_semantics():
    from tabs.multitoon._tab import MultitoonTab

    class _Stub:
        def __init__(self, enabled, master=True):
            self.keep_alive_enabled = list(enabled)
            self._master = master
            self.flipped = []
        def _keep_alive_globally_enabled(self):
            return self._master
        def toggle_keep_alive(self, i):
            self.flipped.append(i)
            self.keep_alive_enabled[i] = not self.keep_alive_enabled[i]

    s = _Stub([False, True, False, True])
    MultitoonTab.toggle_keep_alive_all(s)
    assert s.flipped == [1, 3]                      # any on -> those off
    s = _Stub([False, False, False, False])
    MultitoonTab.toggle_keep_alive_all(s)
    assert s.flipped == [0, 1, 2, 3]                # none on -> all on
    s = _Stub([True, True, True, True], master=False)
    MultitoonTab.toggle_keep_alive_all(s)
    assert s.flipped == []                          # master flag off -> no-op


# ── The same actions on a ToonSession (the launchpad window) ────────────────

def test_service_keepalive_refresh_route_to_a_session():
    session = _Rec()
    d = build_dispatch(
        mode_controller=_Mode(), launch_tab=_Launch(), session=session,
        settings_manager=_Settings())
    d["service.toggle"](); d["keepalive.toggle_all"](); d["app.refresh"]()
    assert [c[0] for c in session.calls] == [
        "toggle_running", "toggle_keep_alive_all", "refresh"]


def test_a_session_dispatch_covers_every_registry_action():
    from utils.hotkey_actions import ACTIONS
    d = build_dispatch(
        mode_controller=_Mode(), launch_tab=_Launch(), session=_Rec(),
        settings_manager=_Settings())
    assert set(d) == {a.id for a in ACTIONS}


def test_dispatch_needs_exactly_one_of_tab_and_session():
    import pytest
    common = dict(mode_controller=_Mode(), launch_tab=_Launch(),
                  settings_manager=_Settings())
    with pytest.raises(ValueError):
        build_dispatch(**common)
    with pytest.raises(ValueError):
        build_dispatch(multitoon_tab=_Rec(), session=_Rec(), **common)


def test_session_dispatch_targets_exist_on_both_sessions():
    from services.toon_session import ToonSession
    from services.toon_session_fake import FakeToonSession
    for cls in (ToonSession, FakeToonSession):
        for name in ("toggle_running", "toggle_keep_alive_all", "refresh"):
            assert callable(getattr(cls, name)), (cls.__name__, name)


def _session_hotkeys(rig):
    return build_dispatch(
        mode_controller=_Mode(), launch_tab=_Launch(), session=rig.session,
        settings_manager=rig.settings, window_manager=rig.wm, keymap_manager=rig.keymaps)


def test_focused_keysets_use_strip_numbers_and_skip_hidden(qapp, tmp_path, monkeypatch):
    from tests.toon_session_harness import Rig
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    rig = Rig(tmp_path, windows=["a", "b"], games={"b": "cc"})
    try:
        d = _session_hotkeys(rig)
        rig.keymaps.set_hidden("ttr", "t1", True)
        rig.wm.active = "a"
        d["keyset.select_2"]()
        assert rig.session.toon("a").keyset_id == "t0"
        d["keyset.next"]()
        assert rig.session.toon("a").keyset_id == "t2"
        d["keyset.next"]()
        assert rig.session.toon("a").keyset_id == "t0"
        d["keyset.previous"]()
        assert rig.session.toon("a").keyset_id == "t2"
        d["passthru.toggle"]()
        assert rig.session.toon("a").passthru
        d["keyset.select_3"]()
        assert not rig.session.toon("a").passthru
        rig.wm.active = "b"
        d["keyset.select_2"]()
        d["keyset.select_8"]()
        assert rig.session.toon("b").keyset_id == "c1"
        rig.wm.active = "other"
        d["keyset.select_1"]()
        assert [t.keyset_id for t in rig.session.toons()] == ["t2", "c1"]
    finally:
        rig.close()


def test_click_sync_joins_the_group_without_hiding_the_button(qapp, tmp_path, monkeypatch):
    from tests.toon_session_harness import Rig
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    rig = Rig(tmp_path, windows=["a", "b", "c"], games={"b": "cc"},
              settings={CLICK_SYNC_ENABLED: True})
    try:
        d = _session_hotkeys(rig)
        rig.session.start()
        for wid in ("a", "b", "other"):
            rig.wm.active = wid
            d["clicksync.toggle"]()
        assert rig.click_sync.members() == {0}
        rig.wm.active = "c"
        d["clicksync.toggle"]()
        assert rig.click_sync.members() == {0, 2}
        d["clicksync.toggle_all"]()
        assert not rig.click_sync.members()
        d["clicksync.toggle_all"]()
        assert rig.click_sync.members() == {0, 2}
        d["clicksync.toggle"]()
        assert rig.click_sync.members() == {0}
        assert rig.settings.get(CLICK_SYNC_ENABLED) is True
    finally:
        rig.close()


def test_focused_controls_obey_the_feature_switches(qapp, tmp_path, monkeypatch):
    from tests.toon_session_harness import Rig, KEEP_ALIVE_ON
    from utils.settings_keys import (CHAT_HANDLING_MODE, CHAT_HANDLING_PER_TOON,
                                     INSTANT_ACTION_ENABLED)
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    rig = Rig(tmp_path, windows=["a", "b"], games={"b": "cc"},
              settings={INSTANT_ACTION_ENABLED: False})
    try:
        rig.wm.active = "a"
        d = _session_hotkeys(rig)
        actions = ["keepalive.toggle", "instant.toggle", "chat.toggle", "clicksync.toggle"]
        before = rig.session.toons()
        for action in actions:
            d[action]()
        assert rig.session.toons() == before
        rig.settings.set(INSTANT_ACTION_ENABLED, True)
        rig.settings.set(CHAT_HANDLING_MODE, CHAT_HANDLING_PER_TOON)
        for k, v in KEEP_ALIVE_ON.items():
            rig.settings.set(k, v)
        for action in actions:
            d[action]()
        toon = rig.session.toon("a")
        assert toon.instant_action and toon.keep_alive and not toon.chat
        assert not toon.click_sync
        rig.wm.active = "b"
        d["instant.toggle"]()
        assert rig.session.toon("b") == before[1]
    finally:
        rig.close()


def test_classic_hotkeys_use_the_visible_slot_controls(qapp, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from tests.toon_session_harness import FakeWindowManager, StubClickSyncService, make_keymaps
    from tabs.multitoon._tab import MultitoonTab, SetSelectorWidget
    from PySide6.QtWidgets import QPushButton
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    wm = FakeWindowManager()
    wm.set_windows(["a", "b", "c"], games={"b": "cc"})
    km = make_keymaps()
    km.set_hidden("ttr", "t1", True)
    service = StubClickSyncService(wm)
    service.set_enabled(True)
    tab = SimpleNamespace(set_selectors=[SetSelectorWidget(km) for _ in range(3)],
                          click_sync_buttons=[QPushButton() for _ in range(3)],
                          click_sync_service=service, toggle_service=lambda: None,
                          toggle_keep_alive_all=lambda: None, _on_refresh_requested=lambda: None)
    tab.toggle_click_sync = lambda slot: MultitoonTab.toggle_click_sync(tab, slot)
    tab.set_selectors[1].set_toon_game("cc")
    settings = _Settings({CLICK_SYNC_ENABLED: True})
    d = build_dispatch(mode_controller=_Mode(), launch_tab=_Launch(), multitoon_tab=tab,
                       keymap_manager=km, window_manager=wm, settings_manager=settings)
    wm.active = "b"
    d["keyset.select_2"]()
    d["clicksync.toggle"]()
    assert not service.members()
    wm.active = "a"
    d["keyset.next"]()
    assert [s.currentIndex() for s in tab.set_selectors] == [2, 1, 0]
    d["clicksync.toggle"]()
    assert service.members() == {0}
    d["clicksync.toggle_all"]()
    assert not service.members()
    d["clicksync.toggle_all"]()
    assert service.members() == {0, 2}
    assert not settings.sets


def test_focused_shortcuts_wait_until_the_toon_and_window_slot_agree(qapp, tmp_path, monkeypatch):
    from tests.toon_session_harness import Rig
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    rig = Rig(tmp_path, windows=["a", "b"])
    try:
        dispatch = _session_hotkeys(rig)
        rig.wm.active = "a"
        # The poll already changed the list. Its queued signal has yet to
        # deliver that change to the session.
        rig.wm.ttr_window_ids = ["b", "a"]
        before = [(t.window_id, t.keyset_id, t.passthru) for t in rig.session.toons()]
        for action in ("keyset.next", "keyset.select_2", "passthru.toggle"):
            dispatch[action]()
            assert [(t.window_id, t.keyset_id, t.passthru) for t in rig.session.toons()] == before
        rig.wm.set_windows(["b", "a"])
        dispatch["passthru.toggle"]()
        assert rig.session.toon("a").passthru
        assert not rig.session.toon("b").passthru
    finally:
        rig.close()
