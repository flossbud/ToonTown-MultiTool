"""Discovery feeds the prefetcher; startup imports once and sweeps remembered toons."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("TTMT_NO_VENV_REEXEC", "1")

import pytest

from tests._render_fixtures import PNG
from utils.recent_toons import RecentToonsStore
from utils.render_prefetcher import RenderPrefetcher
from utils.toon_render_store import AccountToon, PNG_SIGNATURE, ToonRenderStore
from utils.toon_renders import ToonRenders

POSES = ("portrait", "head")
HIRO = AccountToon("Hiro", "acc1")


class _Settings:
    def __init__(self):
        self.d = {}
    def get(self, k, default=None):
        return self.d.get(k, default)
    def set(self, k, v):
        self.d[k] = v


class _Immediate:
    def submit(self, fn, *a):
        from concurrent.futures import Future
        f = Future()
        try:
            f.set_result(fn(*a))
        except Exception as exc:                        # noqa: BLE001
            f.set_exception(exc)
        return f


@pytest.fixture
def facade(qapp, tmp_path):
    store = ToonRenderStore(str(tmp_path / "cache"), poses=POSES)
    pf = RenderPrefetcher(store, downloader=lambda d, p: PNG,
                          executor=_Immediate(), max_in_flight=1)
    f = ToonRenders(store, pf)
    ToonRenders.install_for_tests(f)
    yield f, store, pf, tmp_path
    ToonRenders.install_for_tests(None)


def test_all_records_walks_every_account():
    sm = _Settings()
    rt = RecentToonsStore(sm)
    rt.record("acc1", "Hiro", "ttr", "74000001")
    rt.record("acc1", "Hiro Alt", "ttr", "74000015")
    rt.record("acc2", "Blue Cat", "ttr", "74000002")
    got = sorted((aid, r.toon_name, r.dna) for aid, r in rt.all_records())
    assert got == [("acc1", "Hiro", "74000001"), ("acc1", "Hiro Alt", "74000015"),
                   ("acc2", "Blue Cat", "74000002")]


def test_import_once_runs_exactly_once(facade):
    f, store, pf, tmp_path = facade
    flat = tmp_path / "flat"
    flat.mkdir()
    for pose in POSES:
        (flat / f"74000001__{pose}__512.png").write_bytes(PNG_SIGNATURE + b"old")
    sm = _Settings()
    RecentToonsStore(sm).record("acc1", "Hiro", "ttr", "74000001")
    assert f.import_once(sm, str(flat)) == 2
    assert store.current_dna("ttr", HIRO) == "74000001"
    (flat / "74000001__head__512.png").write_bytes(PNG_SIGNATURE + b"changed")
    assert f.import_once(sm, str(flat)) == 0                  # marker file honoured


def test_import_once_announces_every_toon_it_copied_for(facade):
    """The import promotes inside the store, which emits nothing, and the
    sweep then finds nothing to fetch -- so a card mounted before the warm
    would keep its silhouette. import_once must announce every toon it
    copied at least one pose for: a partial set is served too."""
    f, store, pf, tmp_path = facade
    flat = tmp_path / "flat"
    flat.mkdir()
    for pose in POSES:
        (flat / f"74000001__{pose}__512.png").write_bytes(PNG_SIGNATURE + b"old")
    (flat / "74000002__portrait__512.png").write_bytes(PNG_SIGNATURE + b"half")   # partial: no promotion
    sm = _Settings()
    rt = RecentToonsStore(sm)
    rt.record("acc1", "Hiro", "ttr", "74000001")
    rt.record("acc2", "Hiro", "ttr", "74000001")            # same name and DNA: two copies, one announcement
    rt.record("acc3", "Blue Cat", "ttr", "74000002")
    rt.record("acc4", "Nothing", "ttr", "74000003")         # nothing in the flat cache: silent
    seen = []
    f.set_promoted.connect(lambda g, n: seen.append((g, n)))
    assert f.import_once(sm, str(flat)) == 5               # two accounts x2 poses + one
    assert seen == [("ttr", "Hiro"), ("ttr", "Blue Cat")]
    assert store.current_dna("ttr", HIRO) == "74000001"
    assert store.current_dna("ttr", AccountToon("Hiro", "acc2")) == "74000001"
    assert store.current_dna("ttr", AccountToon("Blue Cat", "acc3")) is None
    assert store.lookup("ttr", AccountToon("Blue Cat", "acc3"), "portrait")[1] == "candidate"
    assert f.import_once(sm, str(flat)) == 0              # marker: nothing to announce
    assert seen == [("ttr", "Hiro"), ("ttr", "Blue Cat")]


def test_import_once_announces_partial_sets_too(qapp, tmp_path):
    """Two of the real thirteen poses -- head and portrait, the ones the old
    surfaces asked for -- for a remembered toon. Not promotable, but served,
    so the card must be told to repaint."""
    store = ToonRenderStore(str(tmp_path / "cache"))            # the real 13-pose contract
    pf = RenderPrefetcher(store, downloader=lambda d, p: PNG,
                          executor=_Immediate(), max_in_flight=1)
    f = ToonRenders(store, pf)
    flat = tmp_path / "flat"
    flat.mkdir()
    for pose in ("head", "portrait"):
        (flat / f"74000001__{pose}__512.png").write_bytes(PNG_SIGNATURE + b"old")
    sm = _Settings()
    RecentToonsStore(sm).record("acc1", "Hiro", "ttr", "74000001")
    seen = []
    f.set_promoted.connect(lambda g, n: seen.append((g, n)))
    assert f.import_once(sm, str(flat)) == 2
    assert seen == [("ttr", "Hiro")]
    assert store.current_dna("ttr", HIRO) is None
    assert store.candidate_dna("ttr", HIRO) == "74000001"


def test_import_and_sweep_print_their_startup_stamps(facade, capsys):
    """Running-code proof: live validation begins by confirming these lines."""
    f, store, pf, tmp_path = facade
    flat = tmp_path / "flat"
    flat.mkdir()
    for pose in POSES:
        (flat / f"74000001__{pose}__512.png").write_bytes(PNG_SIGNATURE + b"old")
    (flat / "74000002__portrait__512.png").write_bytes(PNG_SIGNATURE + b"half")
    sm = _Settings()
    rt = RecentToonsStore(sm)
    rt.record("acc1", "Hiro", "ttr", "74000001")
    rt.record("acc2", "Blue Cat", "ttr", "74000002")
    rt.record("acc3", "NoDna", "ttr", "")
    f.import_once(sm, str(flat))
    assert "[ToonRenders] imported 3 renders for 2 toons" in capsys.readouterr().out
    f.import_once(sm, str(flat))
    assert "[ToonRenders] import skipped (marker present)" in capsys.readouterr().out
    f.sweep_remembered(sm)
    assert "[ToonRenders] sweeping 2 remembered toons" in capsys.readouterr().out


def test_import_once_is_guarded_by_the_marker_even_when_the_first_import_was_partial(facade):
    f, store, pf, tmp_path = facade
    flat = tmp_path / "flat"
    flat.mkdir()
    (flat / "74000001__portrait__512.png").write_bytes(PNG_SIGNATURE + b"old")  # "head" missing
    sm = _Settings()
    RecentToonsStore(sm).record("acc1", "Hiro", "ttr", "74000001")
    first = f.import_once(sm, str(flat))
    assert 0 < first < len(POSES)                              # partial: only "portrait" landed
    marker = os.path.join(store.toons_root(), ".imported")
    assert os.path.exists(marker)
    (flat / "74000001__head__512.png").write_bytes(PNG_SIGNATURE + b"new")   # now the rest becomes available
    assert f.import_once(sm, str(flat)) == 0                  # marker guards the second call
    assert store.missing_poses("ttr", HIRO, "74000001") == ["head"]  # never copied in


def test_sweep_remembered_queues_missing_work_only(facade, qapp):
    f, store, pf, tmp_path = facade
    sm = _Settings()
    rt = RecentToonsStore(sm)
    rt.record("acc1", "Hiro", "ttr", "74000001")
    rt.record("acc2", "NoDna", "ttr", "")
    assert f.sweep_remembered(sm) == 1
    for _ in range(20):
        qapp.processEvents()
    assert store.current_dna("ttr", HIRO) == "74000001"


def test_the_sweep_never_overrides_a_live_discovery(facade, qapp):
    """The hook reported the live outfit (its candidate is downloading); the
    settings file still holds yesterday's. Feeding the stale DNA would drop
    the live candidate, and with `_seen` set the hook would never re-report
    it -- so the sweep skips any toon the hook has already reported."""
    f, store, pf, tmp_path = facade
    sm = _Settings()
    rt = RecentToonsStore(sm)
    rt.record("acc1", "Hiro", "ttr", "7400000d")
    rt.record("acc2", "Other", "ttr", "7400000e")
    f.discovered("ttr", "Hiro", "7400000c", account_id="acc1")               # queued, not yet delivered
    assert store.candidate_dna("ttr", HIRO) == "7400000c"
    assert f.sweep_remembered(sm) == 1                      # Other only
    assert store.candidate_dna("ttr", HIRO) == "7400000c"
    keys = set(pf._queue) | set(pf._in_flight)
    assert not any(k[2] == "7400000d" for k in keys)
    assert any(k[1] == AccountToon("Other", "acc2") for k in keys)
    for _ in range(20):
        qapp.processEvents()
    assert store.current_dna("ttr", HIRO) == "7400000c"
    assert store.current_dna("ttr", AccountToon("Other", "acc2")) == "7400000e"


def test_discovery_reaches_the_prefetcher_with_the_windows_game(facade, qapp, monkeypatch):
    f, store, pf, tmp_path = facade
    from tabs.multitoon import _tab as mt
    from utils.game_registry import GameRegistry
    monkeypatch.setattr(GameRegistry, "pid_for_window", staticmethod(lambda wid: None))
    monkeypatch.setattr(GameRegistry.instance(), "get_game_for_window", lambda wid: "ttr")
    tab = mt.MultitoonTab.__new__(mt.MultitoonTab)
    tab._toon_capture_sink = tab._account_for_pid = None
    tab._last_captured_toon = {}
    tab._render_seen = {}
    seen = []
    monkeypatch.setattr(f, "discovered", lambda g, n, d: seen.append((g, n, d)))
    mt.MultitoonTab._capture_account_toon(tab, "0x1", "Hiro", "74000001", laff=10)
    assert seen == [("ttr", "Hiro", "74000001")]
    mt.MultitoonTab._capture_account_toon(tab, "0x1", "Hiro", "", laff=10)   # no dna: nothing
    assert seen == [("ttr", "Hiro", "74000001")]


def test_discovery_hook_skips_the_window_lookup_on_unchanged_polls(facade, qapp, monkeypatch):
    f, store, pf, tmp_path = facade
    from tabs.multitoon import _tab as mt
    from utils.game_registry import GameRegistry
    monkeypatch.setattr(GameRegistry, "pid_for_window", staticmethod(lambda wid: None))
    monkeypatch.setattr(f, "discovered", lambda g, n, d: None)
    tab = mt.MultitoonTab.__new__(mt.MultitoonTab)
    tab._toon_capture_sink = tab._account_for_pid = None
    tab._last_captured_toon = {}
    tab._render_seen = {}

    calls = []
    monkeypatch.setattr(GameRegistry.instance(), "get_game_for_window",
                        lambda wid: (calls.append(wid), "ttr")[1])

    mt.MultitoonTab._capture_account_toon(tab, "0x1", "Hiro", "74000001", laff=10)
    mt.MultitoonTab._capture_account_toon(tab, "0x1", "Hiro", "74000001", laff=10)
    mt.MultitoonTab._capture_account_toon(tab, "0x1", "Hiro", "74000001", laff=10)
    assert len(calls) == 1                                     # unchanged: memoised, no lookup

    mt.MultitoonTab._capture_account_toon(tab, "0x1", "Hiro", "74000002", laff=10)
    assert len(calls) == 2                                     # new outfit: looked up again

    mt.MultitoonTab._capture_account_toon(tab, "0x2", "Hiro", "74000002", laff=10)
    assert len(calls) == 3                                     # same toon/dna, different window

    none_calls = []
    monkeypatch.setattr(GameRegistry.instance(), "get_game_for_window",
                        lambda wid: (none_calls.append(wid), None)[1])
    mt.MultitoonTab._capture_account_toon(tab, "0x3", "Hiro", "74000003", laff=10)
    mt.MultitoonTab._capture_account_toon(tab, "0x3", "Hiro", "74000003", laff=10)
    assert len(none_calls) == 2                                # a None resolution is never memoised


def test_discovered_is_memoised_per_toon_until_the_dna_changes(facade):
    f, store, pf, tmp_path = facade
    calls = []
    monkeypatch_target = f.prefetcher
    orig_discovered = monkeypatch_target.discovered
    monkeypatch_target.discovered = lambda g, n, d: calls.append((g, n, d))
    try:
        f.discovered("ttr", "Hiro", "74000001")
        f.discovered("ttr", "Hiro", "74000001")
        assert calls == [("ttr", "Hiro", "74000001")]           # second call: memoised, not forwarded
        f.discovered("ttr", "Hiro", "74000002")
        assert calls == [("ttr", "Hiro", "74000001"), ("ttr", "Hiro", "74000002")]
        f.discovered("ttr", "Blue Cat", "74000001")
        assert calls == [("ttr", "Hiro", "74000001"), ("ttr", "Hiro", "74000002"),
                          ("ttr", "Blue Cat", "74000001")]
    finally:
        monkeypatch_target.discovered = orig_discovered


@pytest.mark.parametrize("startup", ["import", "sweep"])
@pytest.mark.parametrize("pending", [False, True])
def test_startup_never_reselects_an_old_account_outfit(facade, qapp, startup, pending):
    """Keep the last observed outfit across a restart with a stale settings file."""
    from tests._render_fixtures import complete_set
    f, store, _, tmp_path = facade
    old, live = "74000001", "74000002"
    complete_set(store, "ttr", HIRO, old)
    complete_set(store, "ttr", HIRO, live)
    if pending:
        store.note_dna("ttr", HIRO, "74000003")
    sm = _Settings()
    RecentToonsStore(sm).record("acc1", "Hiro", "ttr", old)

    if startup == "import":
        flat = tmp_path / "flat"
        flat.mkdir()
        f.import_once(sm, str(flat))
    else:
        f.sweep_remembered(sm)
    assert store.current_dna("ttr", HIRO) == live
    assert store.candidate_dna("ttr", HIRO) == ("74000003" if pending else None)
    if pending and startup == "sweep":
        for _ in range(8):
            qapp.processEvents()
        assert store.current_dna("ttr", HIRO) == "74000003"


def test_startup_announces_an_outfit_completed_just_before_exit(facade):
    """The last pose hit disk, but the promotion didn't run before shutdown."""
    from tests._render_fixtures import real_png
    f, store, pf, tmp_path = facade
    dna = "74000002"
    store.note_dna("ttr", HIRO, dna)
    for pose in POSES:
        real_png(store.path_for("ttr", HIRO, dna, pose))
        store.mark_landed("ttr", HIRO, dna, pose)
    sm = _Settings()
    RecentToonsStore(sm).record("acc1", "Hiro", "ttr", dna)
    changes = []
    f.set_promoted.connect(lambda g, n: changes.append((g, n)))
    flat = tmp_path / "flat"
    flat.mkdir()
    f.import_once(sm, str(flat))
    f.sweep_remembered(sm)
    assert store.current_dna("ttr", HIRO) == dna
    assert changes == [("ttr", "Hiro")]
    assert pf.in_flight_count == 0
