"""Two real launcher cards must not share the outfit behind the same toon name."""
import json
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from tests._render_fixtures import RetryClock, complete_set, real_png
from utils.recent_toons import RecentToonsStore
from utils.render_prefetcher import DownloadError, RenderPrefetcher, PRIORITY_SWEEP
from utils.toon_capture_bridge import ToonCaptureBridge
from utils.toon_poses import POSE_NAMES
from utils.toon_render_store import AccountToon, ToonRenderStore
from utils.toon_renders import ToonRenders
from utils.widgets.grandstand.model import RosterEntry
from utils.widgets.grandstand.party import LaunchParty
from utils.widgets.grandstand.view import GrandstandView

NAME = "Flossbud"
A, B, C, D = ("7400000" + c for c in "abcd")
COLOURS = {A: "#ff0000", B: "#00ff00", C: "#0000ff", D: "#eeaa22"}
POSES = ("portrait", "head", "waving")


class Settings(dict):
    set = dict.__setitem__


def settings(*pairs):
    sm = Settings()
    for account, dna in pairs:
        RecentToonsStore(sm).record(account, NAME, "ttr", dna)
    return sm


class Pending:
    """Run the real worker and queued result in any chosen order."""
    def __init__(self):
        self.jobs = []

    def submit(self, fn, *args):
        self.jobs.append((fn, args))

    def finish(self, qapp, dna=None):
        for _ in range(40):
            job = next((job for job in self.jobs if not dna or dna in job[1]), None)
            if not job:
                return
            self.jobs.remove(job)
            job[0](*job[1])
            qapp.processEvents()
        pytest.fail("the queue did not empty")


@pytest.fixture
def rig(tmp_path, qapp):
    def start(limit=3):
        store = ToonRenderStore(str(tmp_path / "rendition_cache"), poses=POSES)
        calls, answers, todo = [], {}, Pending()

        def download(dna, pose):
            calls.append((dna, pose))
            status = answers.get((dna, pose))
            if status:
                raise DownloadError("client" if status == 404 else "server", status)
            src = tmp_path / "fake.png"
            real_png(str(src), COLOURS[dna])
            return src.read_bytes()

        pf = RenderPrefetcher(store, downloader=download, executor=todo, max_in_flight=limit)
        f = ToonRenders(store, pf)
        ToonRenders.install_for_tests(f)
        return SimpleNamespace(f=f, store=store, pf=pf, jobs=todo, calls=calls, answers=answers)

    yield start
    ToonRenders.install_for_tests(None)


def old_set(r, dna, refused=()):
    complete_set(r.store, "ttr", NAME, dna, COLOURS[dna], refused=refused)
    path = Path(r.store.toon_dir("ttr", NAME)) / "manifest.json"
    data = json.loads(path.read_text())
    for record in data["sets"].values():
        for key in set(record) - {"landed", "failed"}:
            del record[key]
    path.write_text(json.dumps(data))
    return path


def entry(aid, dna):
    return RosterEntry(account_id=aid, game="ttr", label=aid, username=aid,
                       toon_name=NAME, species="dog", dna=dna, accent="#4a8fe7",
                       footer="Primary", portrait_mode="render", state="idle",
                       message="", raw_error="")


def colour(pm):
    return pm.toImage().pixelColor(0, 0).name() if pm else None


def selected(sm, pairs):
    view = GrandstandView(LaunchParty(sm), toon=True)
    view.set_accounts("ttr", [entry(aid, dna) for aid, dna in pairs])
    for aid, _ in pairs:
        QTest.mouseClick(view.shelf.card_for(aid), Qt.LeftButton)
    return view


def pictures(view, aid):
    card = view.shelf.card_for(aid)
    slot = view.hero.crew_area.slot_for(aid)
    return colour(card.portrait_pixmap()), colour(slot.pixmap)


def test_two_cards_keep_their_own_cached_outfit_and_refusals_after_restart(rig, qapp):
    r = rig()
    old_set(r, A, ("portrait",))
    path = old_set(r, B, ("waving",))
    original = path.read_bytes()
    pairs = [("one", A), ("two", B)]
    sm = settings(*pairs)
    r.f.sweep_remembered(sm)
    view = selected(sm, pairs)
    assert pictures(view, "one") == (COLOURS[A],) * 2
    assert pictures(view, "two") == (COLOURS[B],) * 2
    assert r.f.portrait_for("ttr", NAME, "portrait") is None  # name alone is ambiguous
    assert r.f.portrait_for("ttr", NAME, "portrait", account_id="one").refused
    assert not r.f.portrait_for("ttr", NAME, "portrait", account_id="two").refused
    for aid, dna in pairs:
        folder = Path(r.store.toon_dir("ttr", AccountToon(NAME, aid)))
        data = json.loads((folder / "manifest.json").read_text())
        assert data["current"] == dna and list(data["sets"]) == [dna]
        assert data["sets"][dna]["failed"] == (["portrait"] if dna == A else ["waving"])
        assert {p.name for p in folder.iterdir() if p.is_dir()} == {dna}
    r.answers[(B, "waving")] = 404
    r.jobs.finish(qapp)
    assert sorted(r.calls) == [(A, "portrait"), (B, "waving")]
    assert not r.f.portrait_for("ttr", NAME, "portrait", account_id="one").refused
    assert path.read_bytes() == original
    view.deleteLater()
    qapp.processEvents()
    r = rig()
    pairs.reverse()
    sm = settings(*pairs)
    r.f.sweep_remembered(sm)
    view = selected(sm, pairs)
    for aid, dna in pairs:
        assert pictures(view, aid) == (COLOURS[dna],) * 2
    assert not r.jobs.jobs and not r.calls
    view.deleteLater()


def test_switch_in_flight_and_unlinked_window_do_not_retarget_either_card(rig, qapp):
    r = rig(limit=6)
    pairs = [("one", A), ("two", B)]
    sm = settings(*pairs)
    r.f.sweep_remembered(sm)
    view = selected(sm, pairs)
    r.f.discovered("ttr", NAME, C, account_id="one")
    r.jobs.finish(qapp, B)
    assert pictures(view, "two") == (COLOURS[B],) * 2
    r.jobs.finish(qapp, C)
    r.jobs.finish(qapp, A)  # old reply arrives last
    assert pictures(view, "one") == (COLOURS[C],) * 2
    assert pictures(view, "two") == (COLOURS[B],) * 2
    card = view.shelf.card_for("one")
    QTest.mouseClick(card, Qt.LeftButton)
    QTest.mouseClick(card, Qt.LeftButton)
    r.f.discovered("ttr", NAME, D)
    r.jobs.finish(qapp)
    assert pictures(view, "one") == (COLOURS[C],) * 2
    assert pictures(view, "two") == (COLOURS[B],) * 2
    assert all(dna in COLOURS and pose in POSES for dna, pose in r.calls)
    view.deleteLater()
    r = rig()
    r.f.sweep_remembered(settings(*reversed(pairs)))
    assert colour(r.f.pixmap_for("ttr", NAME, "portrait", account_id="one")[0]) == COLOURS[C]
    assert not r.jobs.jobs


def test_old_refusal_is_rechecked_once_per_start_behind_the_breaker(rig, qapp, monkeypatch):
    clock = RetryClock(monkeypatch)
    r = rig(limit=1)
    old_set(r, A, ("portrait",))
    old_set(r, B, ("head",))
    r.pf._open_breaker()
    r.f.sweep([("ttr", NAME, B)])
    r.f.sweep([("ttr", NAME, B)])
    assert not r.jobs.jobs and r.pf.pending_count == 2
    assert all(priority == PRIORITY_SWEEP for priority, _ in r.pf._queue.values())
    r.answers[(A, "portrait")] = 429
    r.answers[(B, "head")] = 404
    for _ in range(2):
        if not r.pf.pending_count:
            break
        clock.tick(r.pf)
        r.jobs.finish(qapp)
    r.f.discovered("ttr", NAME, A)
    r.f.sweep([("ttr", NAME, A)])
    r.jobs.finish(qapp)
    assert sorted(r.calls) == [(A, "portrait"), (B, "head")]
    hit = r.f.portrait_for("ttr", NAME, "portrait")
    assert hit.refused and colour(hit.pixmap) == COLOURS[A]
    r = rig()
    r.f.sweep([("ttr", NAME, A)])
    r.jobs.finish(qapp)
    assert r.calls == [(A, "portrait")]
    assert not r.f.portrait_for("ttr", NAME, "portrait").refused
    r = rig()
    r.f.sweep([("ttr", NAME, A)])
    assert not r.jobs.jobs


@pytest.mark.parametrize("classic", [True, False])
def test_capture_routes_by_the_launched_game_pid_before_discovery(rig, qapp, monkeypatch, classic):
    from services.toon_session import ToonSession
    from tabs.multitoon._tab import MultitoonTab
    from utils.game_registry import GameRegistry

    r = rig()
    sm = Settings()
    bridge = ToonCaptureBridge(RecentToonsStore(sm))
    bridge.record_launch(10, "ttr", "one")
    bridge.record_launch(20, "ttr", "two")
    bridge.record_launch(30, "cc", "other-game")
    pids = []
    monkeypatch.setattr(GameRegistry, "pid_for_window",
                        staticmethod(lambda wid: pids.append(wid) or int(wid)))
    monkeypatch.setattr(GameRegistry.instance(), "get_game_for_window", lambda wid: "ttr")
    host = SimpleNamespace(_render_seen={}, _last_captured={}, _last_captured_toon={})
    cls = MultitoonTab if classic else ToonSession
    cls.set_toon_capture_sink(host, bridge.capture, bridge.account_for_pid)
    for wid, dna in [("10", A), ("20", B), ("10", A), ("30", D), ("40", D)]:
        if classic:
            cls._capture_account_toon(host, wid, NAME, dna)
        else:
            cls._capture(host, SimpleNamespace(window_id=wid, game="ttr", name=NAME, dna=dna))
    assert pids == ["10", "20", "30", "40"]
    r.jobs.finish(qapp)
    for aid, dna in [("one", A), ("two", B)]:
        assert colour(r.f.pixmap_for("ttr", NAME, "portrait", account_id=aid)[0]) == COLOURS[dna]
        assert RecentToonsStore(sm).get(aid).dna == dna
    assert RecentToonsStore(sm).get("other-game") is None
    assert r.store.current_dna("ttr", NAME) == D


def test_private_portable_directory_and_exact_name_after_truncation(rig, tmp_path):
    from hashlib import sha256

    r = rig()
    account = r"../../CON\D:foo/../a-user-name"
    digest = sha256(account.encode()).hexdigest()[:32]
    name = "Megalongtoon" + "cat" * 40
    one = AccountToon(name, account)
    two = AccountToon(name + "x", account)
    dna = "74050102013b1b301bb31b12001212010400113800020000016000000000020800"
    path = Path(r.store.path_for("ttr", one, dna, max(POSE_NAMES, key=len)))
    rel = path.relative_to(tmp_path)
    assert rel.parts[3] == "megalongtoon_" + digest
    assert (path.parents[1] / "manifest.json").read_text().find("a-user-name") == -1
    guessed_path = PureWindowsPath("C:/Users", "x" * 40, ".config/toontown_multitool_beta", *rel.parts)
    assert len(str(guessed_path) + ".part") < 240
    assert r.store.toon_dir("ttr", two) != str(path.parents[1])
    assert r.store.toon_dir("ttr", name) != str(path.parents[1])
    assert AccountToon(name, "unrelated") != one
    print(str(guessed_path) + ".part", len(str(guessed_path) + ".part"))


def test_a_previous_unmarked_refusal_can_land_after_swapping_back(rig, qapp):
    r = rig()
    old_set(r, A, ("portrait",))
    old_set(r, B)
    r.f.sweep([("ttr", NAME, B)])
    assert len(r.jobs.jobs) == 1
    r.f.discovered("ttr", NAME, A)
    assert r.f.portrait_for("ttr", NAME, "portrait").refused
    r.jobs.finish(qapp)
    assert r.calls == [(A, "portrait")]
    assert not r.f.portrait_for("ttr", NAME, "portrait").refused


def test_old_marker_and_reversed_accounts_seed_before_first_paint(rig, tmp_path, qapp):
    r = rig()
    old_set(r, A)
    old_set(r, B)
    (Path(r.store.toons_root()) / ".imported").write_text("1")
    pairs = [("two", B), ("one", A)]
    sm = settings(*pairs)
    assert r.f.import_once(sm, str(tmp_path)) == 0
    view = selected(sm, pairs)
    for aid, dna in pairs:
        assert pictures(view, aid) == (COLOURS[dna],) * 2
    assert not r.jobs.jobs
    view.deleteLater()


def test_an_explicit_account_never_reads_the_other_outfit_before_startup(rig):
    r = rig()
    old_set(r, A)
    assert r.f.portrait_for("ttr", NAME, "portrait", account_id="two") is None
    assert not r.jobs.jobs


def test_same_outfit_in_flight_for_two_accounts_survives_one_switch(rig, qapp):
    r = rig()
    for aid in ("one", "two"):
        r.f.discovered("ttr", NAME, A, account_id=aid)
    assert len(r.jobs.jobs) == 2
    r.f.discovered("ttr", NAME, B, account_id="one")
    r.jobs.finish(qapp)
    for aid, dna in (("one", B), ("two", A)):
        owner = AccountToon(NAME, aid)
        assert r.store.current_dna("ttr", owner) == dna
        assert colour(r.f.pixmap_for("ttr", NAME, "portrait", account_id=aid)[0]) == COLOURS[dna]
    assert not r.store.lookup("ttr", NAME, "portrait")


def test_refresh_while_the_old_head_refusal_is_in_flight_can_still_complete(rig, qapp):
    r = rig()
    old_set(r, A, ("head",))
    r.f.sweep_remembered(settings(("one", A)))
    assert len(r.jobs.jobs) == 1
    r.f.invalidate("ttr", NAME)
    r.jobs.finish(qapp)
    assert sorted(r.calls) == sorted((A, pose) for pose in POSES)
    assert r.store.current_dna("ttr", AccountToon(NAME, "one")) == A


def test_a_lost_file_does_not_hide_a_substitute_during_the_first_sweep(rig, qapp, monkeypatch):
    clock = RetryClock(monkeypatch)
    r = rig()
    old_set(r, A, ("portrait",))
    Path(r.store.path_for("ttr", NAME, A, "waving")).unlink()
    r.pf._open_breaker()
    r.f.sweep_remembered(settings(("one", A)))
    hit = r.f.portrait_for("ttr", NAME, "portrait", account_id="one")
    assert hit and hit.refused and hit.pose == "head" and colour(hit.pixmap) == COLOURS[A]
    assert r.pf.pending_count == 2 and not r.jobs.jobs
    clock.tick(r.pf)
    r.jobs.finish(qapp)
    assert sorted(r.calls) == [(A, "portrait"), (A, "waving")]


@pytest.mark.parametrize("classic", [True, False])
def test_a_late_account_link_rediscovers_the_same_outfit_once(rig, qapp, monkeypatch, classic):
    from services.toon_session import ToonSession
    from tabs.multitoon._tab import MultitoonTab
    from utils.game_registry import GameRegistry

    r = rig()
    sm = Settings()
    bridge = ToonCaptureBridge(RecentToonsStore(sm))
    host = SimpleNamespace(_render_seen={}, _last_captured={}, _last_captured_toon={})
    cls = MultitoonTab if classic else ToonSession
    cls.set_toon_capture_sink(host, bridge.capture, bridge.account_for_pid)
    reads, discoveries = [], []
    monkeypatch.setattr(GameRegistry, "pid_for_window",
                        staticmethod(lambda wid: reads.append(wid) or 42))
    monkeypatch.setattr(GameRegistry.instance(), "get_game_for_window", lambda wid: "ttr")
    discover = r.f.discovered

    def record(game, name, dna, *, account_id=""):
        discoveries.append((name, dna, account_id))
        discover(game, name, dna, account_id=account_id)

    def poll():
        if classic:
            cls._capture_account_toon(host, "w", NAME, A)
        else:
            cls._capture(host, SimpleNamespace(window_id="w", game="ttr", name=NAME, dna=A))

    monkeypatch.setattr(r.f, "discovered", record)
    poll()
    r.jobs.finish(qapp)
    poll()
    assert reads == ["w"] and discoveries == [(NAME, A, "")]
    assert r.f.pixmap_for("ttr", NAME, "portrait", account_id="one") is None
    bridge.record_launch(42, "ttr", "one")
    poll()
    poll()
    assert discoveries == [(NAME, A, ""), (NAME, A, "one")]
    assert reads == ["w", "w"]  # validate the new link once, then skip unchanged polls
    assert RecentToonsStore(sm).get("one").dna == A
    assert colour(r.f.pixmap_for("ttr", NAME, "portrait", account_id="one")[0]) == COLOURS[A]
    assert not r.jobs.jobs
