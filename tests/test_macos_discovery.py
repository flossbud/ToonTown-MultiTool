"""Tests for utils.macos_discovery pure parsing layer."""

from __future__ import annotations

import pytest

import utils.macos_discovery as md
from utils.macos_discovery import GameWindow, identify_game_windows


@pytest.fixture(autouse=True)
def _reset_enum_cache():
    """Keep the module-level enumeration snapshot cache from leaking between
    tests (the real-_enumerate tests would otherwise pollute later ones)."""
    md._reset_enum_cache()
    yield
    md._reset_enum_cache()


def _w(pid, num, name, x=0, y=0, w=800, h=600):
    """Build a CGWindowListCopyWindowInfo-shaped dict."""
    return {
        "kCGWindowOwnerPID": pid,
        "kCGWindowNumber": num,
        "kCGWindowOwnerName": name,
        "kCGWindowBounds": {"X": x, "Y": y, "Width": w, "Height": h},
    }


def test_identifies_game_windows_and_excludes_others():
    info = [
        _w(101, 1, "Toontown Rewritten"),
        _w(102, 2, "Finder"),
        _w(103, 3, "Corporate Clash"),
    ]
    result = identify_game_windows(info)
    assert len(result) == 2
    assert [(r.pid, r.window_id, r.game) for r in result] == [
        (101, 1, "ttr"),
        (103, 3, "cc"),
    ]


def test_skips_zero_area_and_missing_fields():
    info = [
        _w(101, 1, "Toontown Rewritten", w=0, h=0),
        {
            "kCGWindowOwnerName": "Corporate Clash",
            "kCGWindowBounds": {"X": 0, "Y": 0, "Width": 800, "Height": 600},
        },
    ]
    assert identify_game_windows(info) == []


def test_startswith_semantics():
    info = [
        _w(101, 1, "Toontown Rewritten (Beta)"),
        _w(102, 2, "Not Toontown Rewritten"),
    ]
    result = identify_game_windows(info)
    assert len(result) == 1
    assert result[0].pid == 101
    assert result[0].game == "ttr"


def test_bounds_tuple_and_bundle_id_default():
    info = [_w(101, 1, "Toontown Rewritten", x=10, y=20, w=300, h=400)]
    result = identify_game_windows(info)
    assert len(result) == 1
    win = result[0]
    assert isinstance(win, GameWindow)
    assert win.bounds == (10, 20, 300, 400)
    assert win.bundle_id is None


def test_cc_prefix_and_beta_suffix_match():
    info = [
        _w(1, 1, "Corporate Clash"),
        _w(2, 2, "Corporate Clash (Test)"),
        _w(3, 3, "Not Corporate Clash"),
    ]
    recs = identify_game_windows(info)
    assert [(r.pid, r.game) for r in recs] == [(1, "cc"), (2, "cc")]


def test_malformed_record_skipped_not_aborting():
    # A bad record in the middle must not drop the good ones around it.
    good1 = _w(10, 11, "Toontown Rewritten")
    bad_owner = {"kCGWindowOwnerName": None, "kCGWindowOwnerPID": 1, "kCGWindowNumber": 2,
                 "kCGWindowBounds": {"X": 0, "Y": 0, "Width": 8, "Height": 8}}
    bad_bounds = {"kCGWindowOwnerName": "Toontown Rewritten", "kCGWindowOwnerPID": 5,
                  "kCGWindowNumber": 6, "kCGWindowBounds": None}
    bad_dims = {"kCGWindowOwnerName": "Toontown Rewritten", "kCGWindowOwnerPID": 7,
                "kCGWindowNumber": 8, "kCGWindowBounds": {"X": 0, "Y": 0, "Width": "x", "Height": 9}}
    bad_pid = {"kCGWindowOwnerName": "Toontown Rewritten", "kCGWindowOwnerPID": "nope",
               "kCGWindowNumber": 9, "kCGWindowBounds": {"X": 0, "Y": 0, "Width": 8, "Height": 8}}
    good2 = _w(20, 21, "Corporate Clash")
    recs = identify_game_windows([good1, bad_owner, bad_bounds, bad_dims, bad_pid, good2])
    assert [(r.pid, r.window_id) for r in recs] == [(10, 11), (20, 21)]


def test_individual_zero_or_negative_dimension_skipped():
    assert identify_game_windows([_w(1, 1, "Toontown Rewritten", w=10, h=0)]) == []
    assert identify_game_windows([_w(1, 1, "Toontown Rewritten", w=-5, h=10)]) == []


def test_fullscreen_helper_windows_are_not_game_windows():
    # What a native-fullscreen TTR engine owns on macOS 26.5 (2026-11-21): a
    # menu-bar-level strip and the slide-down title bar, both alpha 0, beside
    # the game itself. Only the game is a toon.
    menu_strip = dict(_w(7, 45221, "Toontown Rewritten", y=0, w=1470, h=33),
                      kCGWindowLayer=26, kCGWindowAlpha=0.0)
    title_bar = dict(_w(7, 45216, "Toontown Rewritten", y=33, w=1470, h=44),
                     kCGWindowLayer=0, kCGWindowAlpha=0.0)
    game = dict(_w(7, 44041, "Toontown Rewritten", y=33, w=1470, h=923),
                kCGWindowLayer=0, kCGWindowAlpha=1.0)
    recs = identify_game_windows([menu_strip, title_bar, game])
    assert [r.window_id for r in recs] == [44041]


def test_window_on_another_layer_is_not_a_game_window():
    floating = dict(_w(7, 1, "Toontown Rewritten"), kCGWindowLayer=3, kCGWindowAlpha=1.0)
    assert identify_game_windows([floating]) == []


def test_translucent_game_window_is_still_a_game_window():
    faded = dict(_w(7, 1, "Toontown Rewritten"), kCGWindowLayer=0, kCGWindowAlpha=0.4)
    assert [r.window_id for r in identify_game_windows([faded])] == [1]


def test_malformed_layer_or_alpha_skips_only_that_record():
    bad = dict(_w(7, 1, "Toontown Rewritten"), kCGWindowLayer="x")
    worse = dict(_w(7, 2, "Toontown Rewritten"), kCGWindowAlpha="y")
    good = _w(7, 3, "Toontown Rewritten")
    assert [r.window_id for r in identify_game_windows([bad, worse, good])] == [3]


def _gw(pid, wid, game, owner, bounds=(0, 0, 800, 600), bundle_id=None):
    return GameWindow(
        pid=pid, window_id=wid, game=game, owner=owner, bounds=bounds, bundle_id=bundle_id
    )


def test_find_game_windows_pairs_ids_and_games(monkeypatch):
    recs = [
        _gw(101, 11, "ttr", "Toontown Rewritten"),
        _gw(103, 33, "cc", "Corporate Clash"),
    ]
    monkeypatch.setattr(md, "_enumerate_game_windows", lambda: recs)
    assert md.find_game_windows() == [("11", "ttr"), ("33", "cc")]


def test_get_window_root_x(monkeypatch):
    recs = [_gw(101, 11, "ttr", "Toontown Rewritten", bounds=(42, 0, 800, 600))]
    monkeypatch.setattr(md, "_enumerate_game_windows", lambda: recs)
    assert md.get_window_root_x("11") == 42
    assert md.get_window_root_x("999") is None


def test_geometry_pid_game_for_window(monkeypatch):
    recs = [_gw(101, 11, "ttr", "Toontown Rewritten", bounds=(42, 7, 800, 600))]
    monkeypatch.setattr(md, "_enumerate_game_windows", lambda: recs)
    assert md.get_window_geometry("11") == (42, 7, 800, 600)
    assert md.get_window_pid("11") == 101
    assert md.game_for_window_id("11") == "ttr"
    assert md.get_window_geometry("999") is None
    assert md.get_window_pid("999") is None
    assert md.game_for_window_id("999") is None


def test_toplevel_at_point_returns_none():
    assert md.toplevel_at_point(10, 20) is None


# ── Error contract: query functions never raise (match x11_discovery) ────────

def test_enumerate_returns_empty_on_quartz_error(monkeypatch):
    def _boom():
        raise RuntimeError("Quartz unavailable")

    monkeypatch.setattr(md, "_quartz", _boom)
    assert md._enumerate_game_windows() == []


def test_enumerate_is_cached_within_ttl(monkeypatch):
    """The expensive window-server enumeration is served from a snapshot cache on
    repeated calls within the TTL (the per-keystroke + N+1-per-poll fix), and a
    reset forces a fresh enumeration."""
    calls = {"n": 0}

    def _fake_uncached():
        calls["n"] += 1
        return [GameWindow(1, 1, "ttr", "Toontown Rewritten", (0, 0, 800, 600))]

    monkeypatch.setattr(md, "_enumerate_game_windows_uncached", _fake_uncached)
    r1 = md._enumerate_game_windows()
    r2 = md._enumerate_game_windows()
    assert calls["n"] == 1              # second call served from the cache
    assert r1 == r2
    md._reset_enum_cache()
    md._enumerate_game_windows()
    assert calls["n"] == 2              # reset forces a fresh enumeration


def test_concurrent_miss_older_started_does_not_clobber_newer(monkeypatch):
    """Race fix: a slow OLDER-started enumeration that finishes AFTER a newer one
    must not overwrite the newer snapshot or restart its TTL (serving stale data
    past the TTL). Deterministic via events: the older call is held in-flight
    while a newer call completes and publishes, then the older is released."""
    import threading

    md._reset_enum_cache()
    started_evt = threading.Event()   # set once the older enumeration is in-flight
    release_evt = threading.Event()   # release the older enumeration to finish
    calls = {"n": 0}
    OLD = [GameWindow(1, 1, "ttr", "old", (0, 0, 1, 1))]
    NEW = [GameWindow(2, 2, "ttr", "new", (0, 0, 1, 1))]

    def _fake_uncached():
        calls["n"] += 1
        if calls["n"] == 1:           # older: started first, blocks, finishes last
            started_evt.set()
            release_evt.wait(timeout=5)
            return OLD
        return NEW                    # newer: started later, finishes first

    monkeypatch.setattr(md, "_enumerate_game_windows_uncached", _fake_uncached)

    older = {}
    t = threading.Thread(
        target=lambda: older.setdefault("r", md._enumerate_game_windows()))
    t.start()
    assert started_evt.wait(timeout=5)         # older enumeration now in-flight
    newer = md._enumerate_game_windows()        # newer: started later, publishes NEW
    assert newer == NEW
    release_evt.set()                           # older finishes, attempts a stale write
    t.join(timeout=5)
    assert not t.is_alive()
    # The older snapshot must NOT have clobbered the newer one or reset the TTL.
    assert md._enumerate_game_windows() == NEW
    md._reset_enum_cache()


def test_geometry_queries_return_none_when_enumeration_empty(monkeypatch):
    monkeypatch.setattr(md, "_enumerate_game_windows", lambda: [])
    assert md.get_window_root_x("11") is None
    assert md.get_window_geometry("11") is None
    assert md.get_window_pid("11") is None
    assert md.game_for_window_id("11") is None
    assert md.find_game_windows() == []


def test_get_active_window_id_returns_none_on_error(monkeypatch):
    def _boom():
        raise RuntimeError("window server gone")

    # Whether the AppKit import fails (CI/Linux) or _enumerate raises (macOS),
    # get_active_window_id must swallow it and return None, never propagate.
    monkeypatch.setattr(md, "_enumerate_game_windows", _boom)
    assert md.get_active_window_id() is None


def test_process_bundle_id_returns_none_on_error(monkeypatch):
    # Not importable on non-macOS, and AppKit can raise; must yield None.
    assert md.process_bundle_id(-1) is None


# ── Bundle-id refinement: launcher exclusion + authoritative engine id ────────
# Both the TTR engine and the Toontown Launcher run under owner name
# "Toontown Rewritten", so owner-name matching alone counts the launcher as a
# game window. The fix refines owner-name candidates by bundle id (resolved via
# NSRunningApplication, permission-free) AFTER identify_game_windows().

# Real identities observed live (TTMT + launcher + game window up):
_ENGINE = "com.toontownrewritten.engine"
_LAUNCHER = "com.toontownrewritten.Toontown-Launcher"


def test_is_launcher_bundle_tokenized():
    assert md._is_launcher_bundle(_LAUNCHER) is True          # trailing "-launcher"
    assert md._is_launcher_bundle("com.x.Game-Launcher") is True
    assert md._is_launcher_bundle("com.x.game_launcher") is True
    assert md._is_launcher_bundle("com.x.launcher.thing") is True  # ".launcher"
    assert md._is_launcher_bundle(_ENGINE) is False
    assert md._is_launcher_bundle("com.x.relauncherator") is False  # not tokenized
    assert md._is_launcher_bundle(None) is False
    assert md._is_launcher_bundle("") is False


def test_refine_game_ttr_engine_kept():
    assert md._refine_game("ttr", _ENGINE) == "ttr"          # authoritative engine id


def test_refine_game_ttr_launcher_dropped():
    assert md._refine_game("ttr", _LAUNCHER) is None         # launcher is never a game


def test_refine_game_ttr_unresolved_bundle_fails_open():
    # NSRunningApplication could not resolve a bundle id -> never strand the real
    # game on a transient resolver miss.
    assert md._refine_game("ttr", None) == "ttr"


def test_refine_game_ttr_resolved_unknown_bundle_rejected():
    # Strict policy for games WITH an authoritative engine id: a resolved,
    # non-engine TTR bundle (e.g. a future news/patch window) is NOT the game.
    assert md._refine_game("ttr", "com.toontownrewritten.news") is None


def test_refine_game_cc_owner_name_fallback_kept():
    # CC has no known native macOS engine bundle, so owner-name identification is
    # the authority; an unknown/None bundle must still count as CC.
    assert md._refine_game("cc", None) == "cc"
    assert md._refine_game("cc", "com.corporateclash.client") == "cc"


def test_refine_game_cc_launcher_dropped():
    assert md._refine_game("cc", "com.corporateclash.Game-Launcher") is None


def test_refine_records_drops_launcher_keeps_engine():
    recs = [
        _gw(94197, 15053, "ttr", "Toontown Rewritten"),
        _gw(94209, 15071, "ttr", "Toontown Rewritten"),
    ]
    bundles = {94197: _ENGINE, 94209: _LAUNCHER}
    out = md._refine_records(recs, lambda pid: bundles.get(pid))
    assert [(r.window_id, r.game, r.bundle_id) for r in out] == [
        (15053, "ttr", _ENGINE),
    ]


def test_enumerate_uncached_excludes_launcher(monkeypatch):
    """End-to-end through the enumerator (mocking only the window-server read):
    the launcher window is excluded, the engine window kept and bundle-stamped."""
    info = [
        _w(94197, 15053, "Toontown Rewritten", w=1440, h=928),
        _w(94209, 15071, "Toontown Rewritten", w=874, h=653),
    ]
    monkeypatch.setattr(md, "_raw_window_info", lambda: info)
    bundles = {94197: _ENGINE, 94209: _LAUNCHER}
    monkeypatch.setattr(md, "process_bundle_id", lambda pid: bundles.get(pid))
    recs = md._enumerate_game_windows_uncached()
    assert [(r.window_id, r.game) for r in recs] == [(15053, "ttr")]
    assert recs[0].bundle_id == _ENGINE


def test_get_window_geometry_fresh_excludes_launcher(monkeypatch):
    """Click-sync's fresh-geometry path sees the SAME refined truth (no launcher)."""
    info = [
        _w(94197, 15053, "Toontown Rewritten", x=0, y=0, w=1440, h=928),
        _w(94209, 15071, "Toontown Rewritten", x=5, y=5, w=874, h=653),
    ]
    monkeypatch.setattr(md, "_raw_window_info", lambda: info)
    monkeypatch.setattr(
        md, "process_bundle_id",
        lambda pid: _ENGINE if pid == 94197 else _LAUNCHER)
    assert md.get_window_geometry_fresh("15053") == (0, 0, 1440, 928)
    assert md.get_window_geometry_fresh("15071") is None  # launcher excluded


# ── frontmost_is_self: the darwin is_multitool_active basis ──────────────────

class _FakeFrontApp:
    def __init__(self, pid):
        self._pid = pid

    def processIdentifier(self):
        return self._pid


class _FakeWorkspace:
    def __init__(self, app):
        self._app = app

    def frontmostApplication(self):
        return self._app


def _install_fake_appkit(monkeypatch, app):
    import sys as _sys
    import types
    mod = types.ModuleType("AppKit")
    mod.NSWorkspace = types.SimpleNamespace(
        sharedWorkspace=lambda: _FakeWorkspace(app))
    monkeypatch.setitem(_sys.modules, "AppKit", mod)


def test_frontmost_is_self_true_for_own_pid(monkeypatch):
    import os
    _install_fake_appkit(monkeypatch, _FakeFrontApp(os.getpid()))
    assert md.frontmost_is_self() is True


def test_frontmost_is_self_false_for_other_pid(monkeypatch):
    _install_fake_appkit(monkeypatch, _FakeFrontApp(1))
    assert md.frontmost_is_self() is False


def test_frontmost_is_self_false_when_no_frontmost_app(monkeypatch):
    _install_fake_appkit(monkeypatch, None)
    assert md.frontmost_is_self() is False


def test_frontmost_is_self_false_on_appkit_error(monkeypatch):
    import sys as _sys
    import types
    mod = types.ModuleType("AppKit")

    def _boom():
        raise RuntimeError("window server gone")

    mod.NSWorkspace = types.SimpleNamespace(sharedWorkspace=_boom)
    monkeypatch.setitem(_sys.modules, "AppKit", mod)
    assert md.frontmost_is_self() is False


# ── A game window stays a toon while it exists, on screen or not ─────────────

class _WindowServer:
    """Stand-in for the two window-server queries: what is on screen, and which
    of some window ids still exist."""

    def __init__(self, monkeypatch):
        self.on_screen = []
        self.existing = {}
        self.lookups = []
        monkeypatch.setattr(md, "_raw_window_info", lambda: list(self.on_screen))
        monkeypatch.setattr(md, "_window_info_by_id", self._by_id)
        monkeypatch.setattr(md, "process_bundle_id",
                            lambda pid: "com.toontownrewritten.engine")

    def _by_id(self, ids):
        self.lookups.append(list(ids))
        return [self.existing[i] for i in ids if i in self.existing]

    def show(self, *windows):
        self.on_screen = list(windows)
        for window in windows:
            self.existing[window["kCGWindowNumber"]] = window


def _seen(records):
    return [(r.window_id, r.on_screen) for r in records]


def test_game_on_another_space_is_still_a_game_window(monkeypatch):
    server = _WindowServer(monkeypatch)
    game = _w(101, 11, "Toontown Rewritten", 0, 33, 1470, 923)
    server.show(game)
    assert _seen(md._enumerate_game_windows_uncached()) == [(11, True)]

    server.on_screen = []                      # the user went to another Space
    records = md._enumerate_game_windows_uncached()
    assert _seen(records) == [(11, False)]
    assert records[0].bounds == (0, 33, 1470, 923)
    assert records[0].game == "ttr" and records[0].pid == 101

    server.show(game)                          # and came back
    assert _seen(md._enumerate_game_windows_uncached()) == [(11, True)]


def test_two_fullscreen_games_on_two_spaces_are_two_toons_in_a_fixed_order(monkeypatch):
    server = _WindowServer(monkeypatch)
    first = _w(101, 11, "Toontown Rewritten", 0, 33, 1470, 923)
    second = _w(202, 22, "Toontown Rewritten", 0, 33, 1470, 923)
    server.show(first)
    md._enumerate_game_windows_uncached()
    server.show(second)                        # Space two: only the second shows
    assert _seen(md._enumerate_game_windows_uncached()) == [(11, False), (22, True)]
    server.show(first)                         # back on Space one
    assert _seen(md._enumerate_game_windows_uncached()) == [(11, True), (22, False)]


def test_order_does_not_follow_which_window_is_in_front(monkeypatch):
    server = _WindowServer(monkeypatch)
    first = _w(101, 11, "Toontown Rewritten")
    second = _w(202, 22, "Toontown Rewritten", x=900)
    server.show(first, second)
    assert _seen(md._enumerate_game_windows_uncached()) == [(11, True), (22, True)]
    server.show(second, first)                 # the second one was clicked
    assert _seen(md._enumerate_game_windows_uncached()) == [(11, True), (22, True)]


def test_closed_game_window_is_dropped(monkeypatch):
    server = _WindowServer(monkeypatch)
    server.show(_w(101, 11, "Toontown Rewritten"))
    md._enumerate_game_windows_uncached()
    server.on_screen = []
    del server.existing[11]                    # the game quit
    assert md._enumerate_game_windows_uncached() == []
    assert server.lookups == [[11]]
    assert md._enumerate_game_windows_uncached() == []
    assert server.lookups == [[11]]            # forgotten: not asked about again


def test_window_id_reused_by_another_process_is_dropped(monkeypatch):
    server = _WindowServer(monkeypatch)
    server.show(_w(101, 11, "Toontown Rewritten"))
    md._enumerate_game_windows_uncached()
    server.on_screen = []
    server.existing[11] = _w(999, 11, "Toontown Rewritten")
    assert md._enumerate_game_windows_uncached() == []
    server.existing[11] = _w(999, 11, "Finder")
    assert md._enumerate_game_windows_uncached() == []


def test_a_window_never_seen_on_screen_is_never_a_game_window(monkeypatch):
    """The by-id lookup only keeps what was sighted; it finds nothing new. So
    the never-shown windows every app owns cannot become toons."""
    server = _WindowServer(monkeypatch)
    server.existing[77] = _w(101, 77, "Toontown Rewritten", 0, 456, 500, 500)
    assert md._enumerate_game_windows_uncached() == []
    assert server.lookups == []


def test_off_screen_window_gives_way_to_its_process_new_window(monkeypatch):
    server = _WindowServer(monkeypatch)
    server.show(_w(101, 11, "Toontown Rewritten"))
    md._enumerate_game_windows_uncached()
    server.on_screen = [_w(101, 12, "Toontown Rewritten")]   # 11 still exists
    assert _seen(md._enumerate_game_windows_uncached()) == [(12, True)]


def test_off_screen_window_keeps_following_its_bounds(monkeypatch):
    server = _WindowServer(monkeypatch)
    server.show(_w(101, 11, "Toontown Rewritten", 10, 20, 800, 600))
    md._enumerate_game_windows_uncached()
    server.on_screen = []
    server.existing[11] = _w(101, 11, "Toontown Rewritten", 0, 33, 1470, 923)
    assert md._enumerate_game_windows_uncached()[0].bounds == (0, 33, 1470, 923)


def test_failed_lookup_drops_the_off_screen_windows_without_raising(monkeypatch):
    server = _WindowServer(monkeypatch)
    game = _w(101, 11, "Toontown Rewritten")
    server.show(game)
    md._enumerate_game_windows_uncached()
    server.on_screen = []

    def _boom(_ids):
        raise RuntimeError("window server gone")

    monkeypatch.setattr(md, "_window_info_by_id", _boom)
    assert md._enumerate_game_windows_uncached() == []


def test_failed_on_screen_query_does_not_forget_the_windows(monkeypatch):
    server = _WindowServer(monkeypatch)
    game = _w(101, 11, "Toontown Rewritten")
    server.show(game)
    md._enumerate_game_windows_uncached()

    def _boom():
        raise RuntimeError("window server gone")

    monkeypatch.setattr(md, "_raw_window_info", _boom)
    assert md._enumerate_game_windows_uncached() == []
    monkeypatch.setattr(md, "_raw_window_info", lambda: [])
    assert _seen(md._enumerate_game_windows_uncached()) == [(11, False)]


def test_strip_follower_gets_no_rectangle_for_an_off_screen_window(monkeypatch):
    from utils.strips import follow
    records = [
        GameWindow(101, 11, "ttr", "Toontown Rewritten", (0, 33, 1470, 923)),
        GameWindow(202, 22, "ttr", "Toontown Rewritten", (0, 33, 1470, 923),
                   on_screen=False),
    ]
    monkeypatch.setattr(md, "_enumerate_game_windows_uncached", lambda: records)
    monkeypatch.setattr(md, "_ax_has_title_bar", lambda record: False)   # full screen
    md._inset_cache.clear()
    assert follow._darwin_batch(("11", "22")) == {"11": (0, 33, 1470, 923)}


# -- the picture inside the frame (the title bar of a windowed game) ---------

@pytest.fixture
def _insets(monkeypatch):
    md._inset_cache.clear()
    monkeypatch.setattr(md, "_system_title_bar_height", lambda: 28)
    yield
    md._inset_cache.clear()


def test_a_windowed_game_loses_its_title_bar(monkeypatch, _insets):
    """Seen live on 2026-12-08: TTR's window is a standard macOS window, 720
    x 478 with a 28 pt title bar, and the strip sat on the title bar."""
    monkeypatch.setattr(md, "_ax_has_title_bar", lambda record: True)
    record = GameWindow(9261, 12110, "ttr", "Toontown Rewritten", (613, 144, 720, 478))
    assert md.title_bar_inset(record) == 28
    assert md.content_bounds(record) == (613, 172, 720, 450)


def test_a_full_screen_game_keeps_its_whole_frame(monkeypatch, _insets):
    monkeypatch.setattr(md, "_ax_has_title_bar", lambda record: False)
    record = GameWindow(1, 2, "ttr", "Toontown Rewritten", (0, 33, 1470, 923))
    assert md.content_bounds(record) == (0, 33, 1470, 923)


def test_a_window_that_cannot_be_asked_is_guessed_by_its_size(monkeypatch, _insets):
    monkeypatch.setattr(md, "_ax_has_title_bar", lambda record: None)
    monkeypatch.setattr(md, "_fills_a_screen", lambda bounds: bounds[2] >= 1470)
    windowed = GameWindow(1, 2, "ttr", "Toontown Rewritten", (613, 144, 720, 478))
    full = GameWindow(1, 3, "ttr", "Toontown Rewritten", (0, 33, 1470, 923))
    assert md.content_bounds(windowed) == (613, 172, 720, 450)
    assert md.content_bounds(full) == (0, 33, 1470, 923)


def test_the_window_is_asked_once_per_size_and_a_guess_again_later(monkeypatch, _insets):
    asked = []
    answer = [True]
    monkeypatch.setattr(md, "_ax_has_title_bar",
                        lambda record: (asked.append(record.bounds), answer[0])[1])
    monkeypatch.setattr(md, "_fills_a_screen", lambda bounds: False)
    record = GameWindow(1, 2, "ttr", "Toontown Rewritten", (613, 144, 720, 478))
    moved = GameWindow(1, 2, "ttr", "Toontown Rewritten", (10, 40, 720, 478))
    assert md.title_bar_inset(record, now=0.0) == md.title_bar_inset(moved, now=99.0) == 28
    assert len(asked) == 1                     # a sure answer stands; a move asks nothing
    resized = GameWindow(1, 2, "ttr", "Toontown Rewritten", (0, 33, 1470, 923))
    answer[0] = False
    assert md.title_bar_inset(resized, now=100.0) == 0
    assert len(asked) == 2                     # a new size asks again
    answer[0] = None                           # no answer: a guess, asked again later
    other = GameWindow(1, 7, "ttr", "Toontown Rewritten", (0, 0, 800, 628))
    assert md.title_bar_inset(other, now=200.0) == 28
    assert md.title_bar_inset(other, now=202.0) == 28
    assert len(asked) == 3
    md.title_bar_inset(other, now=200.0 + md._INSET_RETRY_S + 1)
    assert len(asked) == 4


def test_the_strip_follower_places_on_the_picture_not_the_frame(monkeypatch, _insets):
    from utils.strips import follow
    monkeypatch.setattr(md, "_ax_has_title_bar", lambda record: True)
    records = [GameWindow(9261, 12110, "ttr", "Toontown Rewritten", (613, 144, 720, 478))]
    monkeypatch.setattr(md, "_enumerate_game_windows_uncached", lambda: records)
    assert follow._darwin_batch(("12110",)) == {"12110": (613, 172, 720, 450)}
