"""Click sync with a minimized member: it is skipped, the others keep syncing.

Before: on Windows a minimized window reads as an empty client area parked
near -32000, which failed the group's aspect check and paused the whole
group ("error" on every member); on X11 an iconified window keeps its
geometry, so it stayed in the group and was sent the clicks. Now a minimized
member stays a member (no re-click when it comes back) but shows "armed",
the others are judged without it, and no press, motion or hover goes to it.
The states read the window manager's cached minimized set (refreshed with
the geometry); each press reads it live, so a window minimized since the
last refresh is skipped too.
"""
import pytest

from services.click_sync_logic import compute_slot_states
from services.click_sync_service import ClickSyncService


class Backend:
    def __init__(self):
        self.calls = []

    def send_button_press(self, wid, x, y, root_x, root_y, button=1, state=0, time=0):
        self.calls.append(("press", wid))
        return True

    def send_button_release(self, wid, x, y, root_x, root_y, button=1, state=0, time=0):
        self.calls.append(("release", wid))
        return True

    def send_motion(self, wid, x, y, root_x, root_y, state=0, time=0):
        self.calls.append(("motion", wid))
        return True


class Capture:
    def __init__(self, on_event):
        self.started = False

    def start(self):
        self.started = True
        return True

    def stop(self):
        self.started = False

    def is_running(self):
        return self.started


WINDOWS = {0: "10", 1: "20", 2: "30"}
SHOWN = {"10": (0, 0, 1000, 500), "20": (1100, 0, 1000, 500), "30": (0, 600, 1000, 500)}
WIN32_MINIMIZED = (-32000, -32000, 0, 0)       # what GetClientRect + ClientToScreen give


class Rig:
    def __init__(self, reads_minimized=True):
        self.geoms = dict(SHOWN)
        self.cached_min = set()
        self.live_min = set()
        self.backend = Backend()
        kwargs = {}
        if reads_minimized:
            kwargs = dict(minimized_provider=lambda wid: wid in self.cached_min,
                          fresh_minimized_provider=lambda wid: wid in self.live_min)
        self.svc = ClickSyncService(
            slot_window_resolver=WINDOWS.get,
            geometry_provider=lambda wid: self.geoms.get(wid),
            source_resolver=lambda rx, ry, wids: next(
                (w for w in wids if self.geoms.get(w)
                 and self.geoms[w][0] <= rx < self.geoms[w][0] + self.geoms[w][2]
                 and self.geoms[w][1] <= ry < self.geoms[w][1] + self.geoms[w][3]), None),
            backend=self.backend,
            capture_factory=Capture,
            **kwargs)
        self.svc.set_enabled(True)
        for s in WINDOWS:
            self.svc.toggle_slot(s)

    def minimize(self, wid, win32=False, live_only=False):
        self.live_min.add(wid)
        if not live_only:
            self.cached_min.add(wid)
        if win32:
            self.geoms[wid] = WIN32_MINIMIZED
        self.svc.recompute()

    def restore(self, wid):
        self.live_min.discard(wid)
        self.cached_min.discard(wid)
        self.geoms[wid] = SHOWN[wid]
        self.svc.recompute()

    def click_in_first(self):
        self.backend.calls.clear()
        self.svc._on_capture_event("press", 500, 250, 0, 1000)
        self.svc._on_capture_event("release", 500, 250, 256, 1100)
        return sorted({wid for kind, wid in self.backend.calls if kind == "press"})

    def states(self):
        st = self.svc.slot_states()
        return [st[s] for s in WINDOWS]


@pytest.fixture
def rig():
    r = Rig()
    yield r
    r.svc.shutdown()


def test_all_three_sync_while_shown(rig):
    assert rig.states() == ["active"] * 3
    assert rig.click_in_first() == ["20", "30"]


def test_windows_a_minimized_member_is_skipped_and_the_group_keeps_syncing(rig):
    rig.minimize("30", win32=True)
    assert rig.states() == ["active", "active", "armed"]
    assert rig.click_in_first() == ["20"]


def test_x11_an_iconified_member_gets_no_click(rig):
    rig.minimize("30")                                  # geometry unchanged
    assert rig.states() == ["active", "active", "armed"]
    assert rig.click_in_first() == ["20"]


def test_restored_it_syncs_again_without_a_new_click(rig):
    rig.minimize("30", win32=True)
    rig.restore("30")
    assert rig.svc.members() == frozenset({0, 1, 2})
    assert rig.states() == ["active"] * 3
    assert rig.click_in_first() == ["20", "30"]


def test_minimized_since_the_last_refresh_is_skipped_at_the_press(rig):
    rig.minimize("30", live_only=True)                  # the cache has not seen it yet
    assert rig.states() == ["active"] * 3
    assert rig.click_in_first() == ["20"]


def test_with_one_member_left_shown_nothing_syncs(rig):
    rig.minimize("20", win32=True)
    rig.minimize("30", win32=True)
    assert rig.states() == ["armed"] * 3
    assert rig.click_in_first() == []


def test_hover_goes_to_no_minimized_member(rig, monkeypatch):
    rig.minimize("30")
    rig.backend.calls.clear()
    rig.svc._on_capture_event("motion", 500, 250, 0, 1000)
    assert {wid for kind, wid in rig.backend.calls if kind == "motion"} == {"20"}


def test_a_shown_member_with_another_aspect_still_pauses_the_group(rig):
    rig.geoms["20"] = (1100, 0, 800, 800)
    rig.svc.recompute()
    assert rig.states() == ["error", "error", "error"]
    rig.minimize("20")                                  # the odd one minimized: the rest sync
    assert rig.states() == ["active", "armed", "active"]


def test_without_a_minimized_reader_nothing_is_skipped():
    """macOS passes none: unchanged there."""
    r = Rig(reads_minimized=False)
    try:
        r.minimize("30")
        assert r.states() == ["active"] * 3
        assert r.click_in_first() == ["20", "30"]
    finally:
        r.svc.shutdown()


def test_the_state_rule_on_its_own():
    usable = {0: True, 1: True, 2: True}
    assert compute_slot_states({0, 1, 2}, usable, True, frozenset({2}))[2] == "armed"
    assert compute_slot_states({0, 1, 2}, usable, True, frozenset({2}))[0] == "active"
    two = compute_slot_states({0, 1}, {0: True, 1: True}, True, frozenset({1}))
    assert (two[0], two[1]) == ("armed", "armed")
    assert compute_slot_states({0, 1}, {0: True, 1: True}, True)[0] == "active"


# ── the window manager's cached read ──────────────────────────────────────

def test_the_geometry_refresh_says_when_a_window_is_minimized_with_its_geometry_unchanged(
        qapp, monkeypatch):
    from services import window_manager as wm_mod

    class Backend:
        minimized = set()

        @staticmethod
        def get_window_geometry(wid):
            return SHOWN[wid]

        @classmethod
        def is_window_minimized(cls, wid):
            return wid in cls.minimized

    monkeypatch.setattr(wm_mod, "_geometry_backend", lambda: Backend)
    wm = wm_mod.WindowManager()
    wm.ttr_window_ids = ["10", "20"]
    fired = []
    wm.window_geometry_updated.connect(lambda: fired.append(1))
    wm.refresh_geometry()
    assert len(fired) == 1 and not wm.is_window_minimized("20")
    wm.refresh_geometry()
    assert len(fired) == 1                              # nothing changed
    Backend.minimized = {"20"}
    wm.refresh_geometry()
    assert len(fired) == 2 and wm.is_window_minimized("20")
    Backend.minimized = set()
    wm.refresh_geometry()
    assert len(fired) == 3 and not wm.is_window_minimized("20")
