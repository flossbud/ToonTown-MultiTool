"""Exercise both live views with real cache reads and controlled downloads."""
import json
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt

from tests.test_account_portraits import (
    A, B, C, D, COLOURS, NAME, POSES, colour, rig, settings,
)
from tests.test_multitoon_tab_cc_clear_on_stop import _make_tab
from tests.toon_session_harness import Rig
from utils.cc_toon_info import CCToonInfo
from utils.game_registry import GameRegistry
from utils.recent_toons import RecentToonsStore
from utils.strips.portraits import PortraitProvider
from utils.toon_capture_bridge import ToonCaptureBridge


@pytest.fixture(params=["strips", "classic"])
def live(request, rig, qapp, tmp_path, monkeypatch):
    r = rig(limit=12)
    sm = settings()
    bridge = ToonCaptureBridge(RecentToonsStore(sm))
    monkeypatch.setattr(GameRegistry, "pid_for_window", staticmethod(int))
    games = {}
    monkeypatch.setattr(GameRegistry.instance(), "get_game_for_window", lambda wid: games.get(wid, "ttr"))
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    if request.param == "classic":
        from tabs.multitoon._tab import MultitoonTab
        monkeypatch.setattr(MultitoonTab, "_build_click_sync", lambda self: None)
        monkeypatch.setattr(MultitoonTab, "_start_service_internal", lambda self: None)
        host = _make_tab(monkeypatch, tmp_path)
        monkeypatch.setattr(host, "schedule_toon_data_fetch", lambda delay: None)

        def windows(*ids):
            host.window_manager.ttr_window_ids = list(ids)
            host.window_manager.window_games = {wid: games.get(wid, "ttr") for wid in ids}
            host.update_toon_controls(list(ids))

        def show(wid, dna):
            host._apply_merged_toon_data([wid], [NAME], [dna], [None], [10], [20], [30])

        def picture(wid):
            badge = host.slot_badges[host.window_manager.ttr_window_ids.index(wid)]
            return colour(badge._pixmap)

        def close():
            host.shutdown()
            host.deleteLater()
            qapp.processEvents()
    else:
        runtime = Rig(tmp_path)
        host = runtime.session
        provider = PortraitProvider(r.f)

        def windows(*ids):
            runtime.wm.set_windows(ids, games)

        def show(wid, dna):
            runtime.ttr(wid, NAME, dna=dna, laff=10, max_laff=20, beans=30)

        def picture(wid):
            return colour(provider.pixmap(host.toon(wid)))

        def close():
            provider.shutdown()
            runtime.close()

    host.set_toon_capture_sink(bridge.capture, bridge.account_for_pid)
    yield SimpleNamespace(r=r, bridge=bridge, windows=windows, show=show, picture=picture,
                          host=host, sm=sm, games=games, finish=lambda dna=None: r.jobs.finish(qapp, dna))
    close()


def test_linked_windows_follow_their_own_outfit_through_reorder_and_late_replies(live):
    s = live
    s.bridge.record_launch(11, "ttr", "one")
    s.bridge.record_launch(22, "ttr", "two")
    s.windows("11", "22")
    s.show("11", A)
    s.show("22", B)
    s.finish(B)
    assert s.picture("22") == COLOURS[B] and s.picture("11") is None
    s.finish(A)
    s.show("11", C)
    s.show("11", D)
    s.windows("22", "11")
    assert (s.picture("22"), s.picture("11")) == (COLOURS[B], COLOURS[A])
    s.finish(D)
    s.finish(C)
    assert (s.picture("22"), s.picture("11")) == (COLOURS[B], COLOURS[D])
    s.show("11", A)  # a cached swap back
    assert (s.picture("22"), s.picture("11")) == (COLOURS[B], COLOURS[A])


def test_two_manual_windows_never_select_a_same_named_account_or_each_other(live):
    s = live
    s.bridge.record_launch(11, "ttr", "one")
    s.windows("11", "22", "33")
    s.show("11", A)
    s.finish()
    assert s.picture("11") == COLOURS[A]
    s.show("22", B)
    s.show("33", C)
    s.finish(C)
    assert s.picture("22") is None and s.picture("33") == COLOURS[C]
    s.finish(B)
    s.windows("33", "11", "22")
    s.show("22", D)
    assert [s.picture(w) for w in ("11", "22", "33")] == [COLOURS[x] for x in (A, B, C)]
    s.finish()
    assert [s.picture(w) for w in ("11", "22", "33")] == [COLOURS[x] for x in (A, D, C)]
    assert RecentToonsStore(s.sm).get("one").dna == A
    assert sorted(s.r.calls) == sorted((d, p) for d in (A, B, C, D) for p in POSES)


def test_a_late_link_repaints_from_a_warm_account_without_a_download_signal(live):
    s = live
    s.r.f.sweep_remembered(settings(("one", A), ("two", B)))
    s.finish()
    s.windows("11")
    s.show("11", A)
    assert s.picture("11") is None  # a manual window cannot borrow either account's art
    s.bridge.record_launch(11, "ttr", "one")
    s.show("11", A)
    assert s.picture("11") == COLOURS[A]
    s.finish()  # even the old anonymous job arriving now cannot retarget it
    assert s.picture("11") == COLOURS[A]


def test_reused_window_cannot_inherit_another_lifetimes_fallback(live):
    s = live
    s.windows("11")
    s.show("11", A)
    s.finish()
    assert s.picture("11") == COLOURS[A]
    s.windows("22")
    assert s.picture("22") is None
    s.windows("11")
    s.show("11", B)
    assert s.picture("11") is None
    s.finish()
    assert s.picture("11") == COLOURS[B]


def test_an_unresolved_capture_cannot_borrow_a_unique_accounts_picture(live, monkeypatch):
    s = live
    s.r.f.sweep_remembered(settings(("one", A)))
    s.finish()
    s.windows("11")
    with monkeypatch.context() as patch:
        def failed(*args, **kwargs):
            raise OSError("offline cache")
        patch.setattr(s.r.f, "discovered", failed)
        s.show("11", B)
        assert s.picture("11") is None
    s.show("11", B)
    s.finish()
    assert s.picture("11") == COLOURS[B]


@pytest.mark.parametrize("game", ["ttr", "cc"])
def test_a_queued_game_response_cannot_capture_into_a_reused_window(live, monkeypatch, qapp, game):
    """The worker finished. Its queued answer hasn't run on the GUI thread."""
    from tabs.multitoon import _tab
    from services import toon_session

    s = live
    s.games["11"] = game
    s.windows("11")
    sent = threading.Event()
    values = ([NAME], [A], [None], [10], [20], [30], [None], [None])
    classic = isinstance(s.host, _tab.MultitoonTab)
    module = _tab if classic else toon_session
    if game == "ttr":
        def poll(count, windows, on_partial, *, live):
            on_partial(values)
            return values
        monkeypatch.setattr(module, "get_toon_names_by_slot", poll)
        signal = s.host._toon_data_merge_ready if classic else s.host._ttr_data_ready
    else:
        monkeypatch.setattr(module.cc_api, "get_toon_data_threaded",
                            lambda count, windows, done: done([CCToonInfo(name=NAME)]))
        signal = s.host._cc_toon_info_ready if classic else s.host._cc_data_ready
    connection = signal.connect(lambda *args: sent.set(), Qt.DirectConnection)
    try:
        if classic:
            s.host._fetch_names_if_enabled(1)
        else:
            s.host._fetch_toon_data()
        assert sent.wait(2)
        s.windows()
        s.bridge.record_launch(11, game, "two")
        s.windows("11")
        qapp.processEvents()
        assert RecentToonsStore(s.sm).get("two") is None
        assert not s.r.jobs.jobs
        if game == "ttr":
            s.show("11", B)
            s.finish()
            assert s.picture("11") == COLOURS[B]
        else:
            info = CCToonInfo(name="Fresh")
            if classic:
                s.host._apply_cc_toon_info(["11"], [info])
            else:
                s.host._apply_cc_data((s.host._refresh_gen, ["11"], [info]))
            assert RecentToonsStore(s.sm).get("two").toon_name == "Fresh"
    finally:
        signal.disconnect(connection)


def test_manual_slots_are_reused_without_persisting_window_handles(live):
    s = live
    s.windows("115577", "226688")
    s.show("115577", A)
    s.show("226688", B)
    s.finish()
    for wid in ("339900", "440011"):
        s.windows("226688", wid)
        s.show(wid, A)
        assert s.picture(wid) == COLOURS[A]
        assert s.picture("226688") == COLOURS[B]
    assert len(s.r.calls) == 2 * len(POSES)
    folders = list((Path(s.r.store.toons_root()) / "ttr").iterdir())
    assert {d.name for d in folders} == {"flossbud", "flossbud--2"}
    for folder in folders:
        manifest = json.loads((folder / "manifest.json").read_text())
        del manifest["updated"]
        assert all(wid not in json.dumps(manifest) for wid in ("115577", "226688", "339900", "440011"))
    assert not RecentToonsStore(s.sm).all_records()


def test_late_link_publishes_one_changed_snapshot(rig, monkeypatch, tmp_path):
    rig()
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(GameRegistry, "pid_for_window", staticmethod(int))
    runtime = Rig(tmp_path)
    try:
        bridge = ToonCaptureBridge(RecentToonsStore(settings()))
        runtime.session.set_toon_capture_sink(bridge.capture, bridge.account_for_pid)
        runtime.wm.set_windows(["11"])
        runtime.ttr("11", NAME, dna=A)
        runtime.spy.events.clear()
        bridge.record_launch(11, "ttr", "not-a-public-name")
        runtime.ttr("11", NAME, dna=A)
        runtime.ttr("11", NAME, dna=A)
        assert runtime.spy.events == [("toon", "11")]
        assert "not-a-public-name" not in repr(runtime.session.toon("11"))
    finally:
        runtime.close()


def test_a_link_lost_then_reassigned_with_the_same_dna_changes_its_picture(live):
    s = live
    s.bridge.record_launch(11, "ttr", "one")
    s.windows("11")
    s.show("11", A)
    s.finish()
    assert s.picture("11") == COLOURS[A]
    s.bridge.clear_account("ttr", "one")
    s.show("11", A)
    assert s.picture("11") is None
    s.bridge.record_launch(11, "ttr", "two")
    s.show("11", A)
    s.finish()
    assert s.picture("11") == COLOURS[A]
    s.show("11", C)
    s.finish()
    assert s.picture("11") == COLOURS[C]
    assert RecentToonsStore(s.sm).get("one").dna == A
    assert RecentToonsStore(s.sm).get("two").dna == C


def test_classic_swap_moves_clash_paint_with_its_window(rig, qapp, monkeypatch, tmp_path):
    from tabs.multitoon._tab import MultitoonTab
    rig()
    monkeypatch.setattr(MultitoonTab, "_build_click_sync", lambda self: None)
    monkeypatch.setattr(MultitoonTab, "_start_service_internal", lambda self: None)
    games = {"11": "ttr", "22": "cc", "33": "ttr"}
    monkeypatch.setattr(GameRegistry.instance(), "get_game_for_window", games.get)
    tab = _make_tab(monkeypatch, tmp_path)
    monkeypatch.setattr(tab, "schedule_toon_data_fetch", lambda delay: None)

    def show(*ids):
        tab.window_manager.ttr_window_ids = list(ids)
        tab.window_manager.window_games = games
        tab.update_toon_controls(list(ids))

    try:
        show("11", "22")
        tab._apply_merged_toon_data(["11"], [NAME], [A], [None], [10], [20], [30])
        info = CCToonInfo(name=NAME, species_name="Dog", dna_colors=((0.2, 0.4, 0.6),) * 5)
        tab._apply_cc_toon_info(["22"], [info])
        assert not tab.slot_badges[0]._cc_mode and tab.slot_badges[1]._cc_mode
        show("22", "11")
        assert tab.slot_badges[0]._cc_mode and not tab.slot_badges[1]._cc_mode
        assert tab.slot_badges[0]._dna is None and tab.slot_badges[1]._dna == A
        show("33", "11")
        assert not tab.slot_badges[0]._cc_mode and tab.slot_badges[0]._toon_name is None
    finally:
        tab.shutdown()
        tab.deleteLater()
        qapp.processEvents()


def test_game_change_at_same_window_id_invalidates_previous_capture(live):
    s = live
    s.windows("11")
    s.show("11", A)
    s.finish()
    assert s.picture("11") == COLOURS[A]
    old_scan = s.host._refresh_gen
    s.games["11"] = "cc"
    s.windows("11")
    assert "11" not in s.host._render_seen
    assert old_scan != s.host._refresh_gen
    s.games["11"] = "ttr"
    s.windows("11")
    s.show("11", B)
    assert s.picture("11") is None
    s.finish()
    assert s.picture("11") == COLOURS[B]


@pytest.mark.parametrize("live", ["classic"], indirect=True)
def test_reply_before_the_layout_moves_keeps_laff_with_the_window(live):
    s = live
    t = s.host
    s.bridge.record_launch(11, "ttr", "one")
    s.bridge.record_launch(22, "ttr", "two")
    s.windows("11", "22")
    s.show("11", A)
    s.show("22", B)
    s.finish()

    # The poll thread has changed its list. The GUI has not yet handled
    # that signal, but another answer is already waiting on its queue.
    t.window_manager.ttr_window_ids = ["22", "11"]
    t._apply_merged_toon_data(["11", "22"], [NAME, NAME], [A, B], [None, None],
                              [15, 61], [20, 89], [30, 42])
    assert t.toon_laffs[:2] == [15, 61]
    t.update_toon_controls(["22", "11"])
    assert t.toon_laffs[:2] == [61, 15]
    assert t.toon_max_laffs[:2] == [89, 20]
    assert t.toon_beans[:2] == [42, 30]
    assert (s.picture("22"), s.picture("11")) == (COLOURS[B], COLOURS[A])


@pytest.mark.parametrize("live", ["classic"], indirect=True)
def test_clash_reply_before_the_layout_moves_keeps_the_other_card_clear(live):
    s = live
    t = s.host
    s.games["22"] = "cc"
    s.windows("11", "22")
    s.show("11", A)
    s.finish()
    t.window_manager.ttr_window_ids = ["22", "11"]
    info = CCToonInfo(name="Clasher", species_name="Dog", dna_colors=((0.2, 0.4, 0.6),) * 5)
    t._apply_cc_toon_info(["22"], [info])
    assert t.toon_names[:2] == [NAME, "Clasher"]
    assert not t.slot_badges[0]._cc_mode and t.slot_badges[1]._cc_mode
    t.update_toon_controls(["22", "11"])
    assert t.toon_names[:2] == ["Clasher", NAME]
    assert t.slot_badges[0]._cc_mode and not t.slot_badges[1]._cc_mode
    assert s.picture("11") == COLOURS[A]
