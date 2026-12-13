"""Preserved external API: update_dot_state (id-keyed, off-page/out-of-range
safe, repaint-on-flip), clear_all_credentials (cancels sign-ins, keeps
games and accounts),
and shutdown (cleans transient resources without killing running games)."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("TTMT_NO_VENV_REEXEC", "1")

import pytest
from unittest.mock import MagicMock
from types import SimpleNamespace
from PySide6.QtWidgets import QApplication

from tabs.launch_tab import LaunchTab


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _meta(aid, game="ttr"):
    return SimpleNamespace(id=aid, game=game, label=aid, username=aid,
                           password="pw", launcher_token="")


def _tab(qapp, n):
    cred = MagicMock()
    cred.keyring_available = True
    cred.keyring_probe_pending = False
    cred.get_accounts_metadata.return_value = [_meta(f"t{i}") for i in range(n)]
    from utils.credentials_manager import RemovalReport
    cred.clear_passwords.return_value = RemovalReport()
    sm = MagicMock()
    sm.get.return_value = None
    tab = LaunchTab(cred_manager=cred, settings_manager=sm)
    tab._build_ui()
    return tab


@pytest.mark.parametrize("grandstand_mounted", [False, True])
def test_render_current_view_routes_to_the_mounted_launcher(
        qapp, grandstand_mounted):
    tab = _tab(qapp, 1)
    tab._render_section = MagicMock()
    tab._render_grandstand = MagicMock()
    if grandstand_mounted:
        tab.grandstand = object()

    tab._render_current_view("ttr")

    if grandstand_mounted:
        tab._render_grandstand.assert_called_once_with("ttr")
        tab._render_section.assert_not_called()
    else:
        tab._render_section.assert_called_once_with("ttr")
        tab._render_grandstand.assert_not_called()


def test_update_dot_state_offpage_updates_slot_only(qapp):
    tab = _tab(qapp, 6)  # t5 off page 0
    tab._slots["ttr"]["t5"].launcher = SimpleNamespace(is_running=lambda: True)
    tab.update_dot_state(5, "active")
    assert tab._slots["ttr"]["t5"].dot_state == "active"
    assert "t5" not in tab._visible_tiles["ttr"]  # off page, no tile


def test_update_dot_state_out_of_range_is_safe(qapp):
    tab = _tab(qapp, 2)
    tab.update_dot_state(99, "active")   # too high
    tab.update_dot_state(-1, "active")   # negative must not negative-index
    # no exception == pass; and no slot got a spurious dot_state from -1 indexing
    assert all(s.dot_state == "" for s in tab._slots["ttr"].values())


def test_update_dot_state_repaints_on_flip(qapp):
    tab = _tab(qapp, 6)  # 2 pages; t5 on page 1
    running = SimpleNamespace(is_running=lambda: True)
    tab._slots["ttr"]["t5"].launcher = running
    tab._slots["ttr"]["t5"].state = "running"
    # Use a distinct dot_state ("warn" -> #E8A838) so the assertion proves the
    # render re-applied dot_state and overrode set_state's running #56c856.
    tab.update_dot_state(5, "warn")       # off-page: slot only
    tab._on_page_changed("ttr", 1)        # flip to t5's page -> tile rebuilt
    tile = tab._visible_tiles["ttr"]["t5"]
    dot = getattr(tile, "status_dot", None)
    assert dot is not None
    assert dot._color.name().lower() == "#e8a838"  # re-applied warn color


def test_clear_all_credentials_leaves_a_running_game_alone(qapp):
    """Off the visible page too: a game that is up keeps its launcher, its
    window wait and its state; only the logins go."""
    tab = _tab(qapp, 6)
    killed, cancelled = [], []
    slot = tab._slots["ttr"]["t5"]
    launcher = SimpleNamespace(is_running=lambda: True, kill=lambda: killed.append("t5"))
    slot.launcher = launcher
    slot.worker = SimpleNamespace(cancel=lambda: cancelled.append("t5"))
    slot.loading_timer = timer = _FakeTimer()
    slot.state = "loading"
    tab._loading["ttr"] = ["t5"]
    tab.clear_all_credentials()
    tab.cred_manager.clear_passwords.assert_called_once_with()
    tab.cred_manager.clear_all.assert_not_called()
    assert killed == [] and cancelled == []
    assert slot.launcher is launcher and slot.loading_timer is timer
    assert tab._loading["ttr"] == ["t5"] and slot.state == "loading"


def test_clear_all_credentials_cancels_a_sign_in_under_way(qapp):
    """Off the visible page too: the sign-in would go on with the login
    just cleared, so it stops and the card is idle again."""
    tab = _tab(qapp, 6)
    cancelled = []
    slot = tab._slots["ttr"]["t5"]
    slot.worker = SimpleNamespace(cancel=lambda: cancelled.append("t5"))
    slot.launcher = SimpleNamespace(is_running=lambda: False, kill=lambda: None)
    slot.state = "logging_in"
    tab.clear_all_credentials()
    assert cancelled == ["t5"]
    assert slot.worker is None and slot.launcher is None
    assert slot.state == "idle"


def test_clear_all_credentials_lets_a_signed_in_game_start(qapp):
    """Past the sign-in (game files being checked, the game starting) the
    server's token is already in hand: the game is not stopped."""
    tab = _tab(qapp, 2)
    cancelled = []
    slot = tab._slots["ttr"]["t1"]
    launcher = SimpleNamespace(is_running=lambda: False, kill=lambda: None)
    slot.worker = SimpleNamespace(cancel=lambda: cancelled.append("t1"))
    slot.launcher = launcher
    slot.state = "launching"
    tab.clear_all_credentials()
    assert cancelled == [] and slot.launcher is launcher and slot.state == "launching"


def test_clear_all_credentials_drops_party_accounts_waiting_their_turn(qapp):
    tab = _tab(qapp, 3)
    timer = _FakeTimer()
    tab._party_timers.append(timer)
    tab._party_pending.update({("ttr", "t1"), ("ttr", "t2")})
    tab.clear_all_credentials()
    assert tab._party_timers == [] and tab._party_pending == set()


def test_shutdown_cleans_transient_but_does_not_kill_games(qapp):
    tab = _tab(qapp, 2)
    killed, cancelled = [], []
    slot = tab._slots["ttr"]["t0"]
    slot.launcher = SimpleNamespace(is_running=lambda: True, kill=lambda: killed.append(1))
    slot.worker = SimpleNamespace(cancel=lambda: cancelled.append(1))
    slot.loading_timer = _FakeTimer()
    tab._loading["ttr"] = ["t0"]
    tab.shutdown()
    assert cancelled == [1]      # in-flight login cancelled
    assert killed == []          # running game NOT killed on UI shutdown
    assert tab._loading["ttr"] == []
    assert slot.loading_timer is None
    assert slot.worker is None   # detached, so a late signal fails the guard


def test_refresh_theme_preserves_multitoon_dot(qapp):
    # A direct refresh_theme() (e.g. theme change from main.py) must not clobber
    # a visible running account's Multitoon dot_state back to the running color.
    tab = _tab(qapp, 2)
    tab._slots["ttr"]["t0"].launcher = SimpleNamespace(is_running=lambda: True)
    tab._slots["ttr"]["t0"].state = "running"
    tab.update_dot_state(0, "warn")          # t0 is on the visible page
    assert tab._visible_tiles["ttr"]["t0"].status_dot._color.name().lower() == "#e8a838"
    tab.refresh_theme()                       # must re-apply the warn dot last
    assert tab._visible_tiles["ttr"]["t0"].status_dot._color.name().lower() == "#e8a838"


def test_offpage_queue_message_rehydrates_on_flip(qapp):
    # A queue_update for an off-page account stores the position/ETA on the slot
    # so flipping to its page shows "#N (~Ms)", not a bare "In queue".
    tab = _tab(qapp, 6)  # t5 on page 1
    tab._update_queue("ttr", "t5", 7, 42)
    assert tab._slots["ttr"]["t5"].message == "#7 (~42s)"
    tab._on_page_changed("ttr", 1)
    tile = tab._visible_tiles["ttr"]["t5"]
    # The rendered tile carries the queue detail (its raw/status message).
    st, msg, _ = tab._effective_state("ttr", tab._slots["ttr"]["t5"])
    assert msg == "#7 (~42s)"


def test_later_flip_tiles_inherit_layout_mode(qapp):
    # Tiles created on a later page flip must reflect the section's layout mode.
    tab = _tab(qapp, 6)
    tab.set_layout_mode("full")
    tab._on_page_changed("ttr", 1)   # builds fresh tiles for page 1
    assert tab.ttr_section._layout_mode == "full"
    # Fresh tiles exist and are the fixed v2 size (336x96) - tiles no longer
    # scale with layout mode (content-scale was removed in the v2 reskin).
    assert tab.ttr_section.tiles
    assert tab.ttr_section.tiles[0].height() == 96
    assert tab.ttr_section.tiles[0].width() == 336


class _FakeTimer:
    def __init__(self):
        self.stopped = False
    def stop(self):
        self.stopped = True
    def deleteLater(self):
        pass


class _FakeSM:
    def __init__(self):
        self.d = {}
    def get(self, k, dv=None):
        return self.d.get(k, dv)
    def set(self, k, v):
        self.d[k] = v


def test_render_section_injects_primary_toon(qapp):
    # A captured toon for an account -> its tile leads with the toon silhouette + name.
    from utils.recent_toons import RecentToonsStore
    tab = _tab(qapp, 2)
    tab._recent_toons = RecentToonsStore(_FakeSM())
    aid = tab.cred_manager.get_accounts_metadata()[0].id
    tab._recent_toons.record(aid, "Moe", "ttr", "dna",
                             species="HORSE", accent="#4a8fe7", laff=120, max_laff=137)
    tab._render_section("ttr")
    tile = tab._visible_tiles["ttr"][aid]
    assert tile.portrait.is_set() is True
    assert "Moe" in tile.name_label.text()


def test_render_section_unset_when_no_toon(qapp):
    from utils.recent_toons import RecentToonsStore
    tab = _tab(qapp, 2)
    tab._recent_toons = RecentToonsStore(_FakeSM())
    aid = tab.cred_manager.get_accounts_metadata()[0].id
    tab._render_section("ttr")
    tile = tab._visible_tiles["ttr"][aid]
    assert tile.portrait.is_set() is False


def test_primary_picked_sets_and_persists(qapp):
    from utils.recent_toons import RecentToonsStore
    tab = _tab(qapp, 2)
    tab._recent_toons = RecentToonsStore(_FakeSM())
    aid = tab.cred_manager.get_accounts_metadata()[0].id
    tab._recent_toons.record(aid, "Moe", "ttr", "d1", species="HORSE")
    tab._recent_toons.record(aid, "Zed", "ttr", "d2", species="CAT")  # most recent
    assert tab._recent_toons.get(aid).toon_name == "Zed"     # unset -> most recent
    tab._on_primary_picked("ttr", aid, "Moe")                # user picks Moe
    assert tab._recent_toons.primary_name(aid) == "Moe"
    assert tab._recent_toons.get(aid).toon_name == "Moe"


def test_pinned_primary_survives_new_toon_in_radial_ring(qapp):
    # The exact scenario: pin a primary via the picker, then play a DIFFERENT
    # toon. The radial ring (recent_account_ring_model) must keep showing the
    # pinned toon, not the newly-played one.
    from utils.recent_toons import RecentToonsStore
    tab = _tab(qapp, 2)
    tab._recent_toons = RecentToonsStore(_FakeSM())
    # the ring builder resolves accounts via get_accounts_basic - wire it
    tab.cred_manager.get_accounts_basic.return_value = [("t0", "ttr", "t0"), ("t1", "ttr", "t1")]
    aid = tab.cred_manager.get_accounts_metadata()[0].id
    tab._recent_toons.record(aid, "Flossbud", "ttr", "", species="DOG")
    # user pins Flossbud via the popover
    tab._on_primary_picked("ttr", aid, "Flossbud")
    # ...then plays a different toon (Fat Soupy) - the drift scenario
    tab._recent_toons.record(aid, "Fat Soupy", "ttr", "", species="CAT")
    assert tab._recent_toons.get(aid).toon_name == "Flossbud"       # store still pinned
    # the radial ring model resolves the SAME store, so its toon_for(aid) is pinned
    tab._recent_launches.record(aid)   # make it appear in the MRU ring
    ring = tab.recent_account_ring_model(limit=8)
    entry = next((a for a in ring if a.account_id == aid), None)
    assert entry is not None and entry.toon_name == "Flossbud"      # ring shows pinned, not Fat Soupy


def test_unpinned_account_follows_most_recent(qapp):
    # Un-pinned (option-2 default): the header follows the most-recently played toon.
    from utils.recent_toons import RecentToonsStore
    tab = _tab(qapp, 2)
    tab._recent_toons = RecentToonsStore(_FakeSM())
    aid = tab.cred_manager.get_accounts_metadata()[0].id
    tab._recent_toons.record(aid, "Flossbud", "ttr", "", species="DOG")
    tab._recent_toons.record(aid, "Fat Soupy", "ttr", "", species="CAT")
    assert tab._recent_toons.get(aid).toon_name == "Fat Soupy"      # drifts until pinned


def test_portrait_click_opens_picker_with_account_toons(qapp):
    # Clicking a tile portrait opens the picker popover listing that account's
    # toons - the mechanism the user uses to pin a primary.
    from utils.recent_toons import RecentToonsStore
    tab = _tab(qapp, 2)
    tab._recent_toons = RecentToonsStore(_FakeSM())
    aid = tab.cred_manager.get_accounts_metadata()[0].id
    tab._recent_toons.record(aid, "Flossbud", "ttr", "", species="DOG")
    tab._recent_toons.record(aid, "Fat Soupy", "ttr", "", species="CAT")
    tab._render_section("ttr")           # builds the visible tile
    tab._on_tile_portrait_clicked("ttr", aid)
    pop = getattr(tab, "_toon_picker", None)
    assert pop is not None
    assert [r._name for r in pop.rows] == ["Fat Soupy", "Flossbud"]   # both pickable
