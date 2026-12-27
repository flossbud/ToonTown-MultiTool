# tests/test_render_prefetcher.py
"""Queue order, in-flight cap, breaker trip/probe/close, signals — with a
synchronous executor and a scripted downloader. No network."""
import json
import os
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("TTMT_NO_VENV_REEXEC", "1")

from concurrent.futures import Future, ThreadPoolExecutor

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from tests._render_fixtures import PNG, RetryClock
from utils.rendition_poses import DownloadError
from utils.render_prefetcher import (
    BACKOFF_S, BREAKER_THRESHOLD, PRIORITY_DISCOVERED, PRIORITY_SWEEP,
    PRIORITY_WANT, RenderPrefetcher,
)
from utils.toon_render_store import PNG_SIGNATURE, ToonRenderStore

POSES = ("portrait", "head", "waving")


class _Immediate:
    """Runs submit() synchronously. The prefetcher's result signal is queued,
    so delivery still happens on processEvents — deterministic ordering."""
    def submit(self, fn, *a):
        f = Future()
        try:
            f.set_result(fn(*a))
        except Exception as exc:                        # noqa: BLE001
            f.set_exception(exc)
        return f


class _Downloader:
    """Scripted: `outcomes[(dna, pose)]` is PNG bytes or a DownloadError kind."""
    def __init__(self, outcomes=None, default=PNG):
        self.outcomes = dict(outcomes or {})
        self.default = default
        self.calls = []

    def __call__(self, dna, pose):
        self.calls.append((dna, pose))
        out = self.outcomes.get((dna, pose), self.default)
        if isinstance(out, str):
            raise DownloadError(out, 524 if out == "server" else (404 if out == "client" else None))
        return out


@pytest.fixture
def rig(qapp, tmp_path):
    store = ToonRenderStore(str(tmp_path), poses=POSES)
    dl = _Downloader()
    # max_in_flight=1 makes the attempt count deterministic: with a
    # synchronous executor, N in flight means N attempts land per pump.
    pf = RenderPrefetcher(store, downloader=dl, executor=_Immediate(), max_in_flight=1)
    landed, promoted, breaker = [], [], []
    pf.render_landed.connect(lambda g, n, p: landed.append((g, n, p)))
    pf.set_promoted.connect(lambda g, n: promoted.append((g, n)))
    pf.breaker_changed.connect(breaker.append)
    return store, dl, pf, landed, promoted, breaker


def _drain(qapp, pf, rounds=20):
    for _ in range(rounds):
        qapp.processEvents()
        if pf.pending_count == 0 and pf.in_flight_count == 0:
            break


def test_discovery_fetches_every_missing_pose_and_promotes(rig, qapp):
    store, dl, pf, landed, promoted, breaker = rig
    pf.discovered("ttr", "Hiro", "74000001")
    _drain(qapp, pf)
    assert sorted(p for _, p in dl.calls) == sorted(POSES)
    assert sorted(landed) == sorted(("ttr", "Hiro", p) for p in POSES)
    assert promoted == [("ttr", "Hiro")]
    assert store.current_dna("ttr", "Hiro") == "74000001"
    assert breaker == []


def test_discovery_of_the_current_dna_downloads_nothing(rig, qapp):
    store, dl, pf, *_ = rig
    pf.discovered("ttr", "Hiro", "74000001")
    _drain(qapp, pf)
    dl.calls.clear()
    pf.discovered("ttr", "Hiro", "74000001")
    _drain(qapp, pf)
    assert dl.calls == []


def test_sweep_refills_a_gap_in_a_current_set(rig, qapp):
    """A current set with a lost or corrupt file is refilled by the sweep,
    not only by an on-screen want: noting a current DNA must still walk
    `missing_poses` (13 stats per toon per sweep) rather than return early."""
    store, dl, pf, landed, promoted, breaker = rig
    pf.discovered("ttr", "Hiro", "74000001")
    _drain(qapp, pf)
    assert store.current_dna("ttr", "Hiro") == "74000001"
    os.remove(store.path_for("ttr", "Hiro", "74000001", "waving"))
    dl.calls.clear()
    pf.sweep([("ttr", "Hiro", "74000001")])
    assert ("ttr", "Hiro", "74000001", "waving") in pf._queue or \
           ("ttr", "Hiro", "74000001", "waving") in pf._in_flight
    _drain(qapp, pf)
    assert dl.calls == [("74000001", "waving")]                       # the gap, and only the gap
    assert store.missing_poses("ttr", "Hiro", "74000001") == []
    assert landed[-1] == ("ttr", "Hiro", "waving")


def test_in_flight_cap_is_respected(qapp, tmp_path):
    """A blocking executor exposes the cap: only max_in_flight submitted."""
    store = ToonRenderStore(str(tmp_path), poses=POSES)
    submitted = []

    class _Hold:
        def submit(self, fn, *a):
            submitted.append(a)
            return Future()                             # never completes

    pf = RenderPrefetcher(store, downloader=_Downloader(), executor=_Hold(), max_in_flight=1)
    # A never-rendered outfit sends one canary regardless of the cap, so land
    # one pose first: the remaining two then compete for the single slot.
    store.note_dna("ttr", "Hiro", "74000001")
    with open(store.path_for("ttr", "Hiro", "74000001", "waving"), "wb") as f:
        f.write(PNG)
    store.mark_landed("ttr", "Hiro", "74000001", "waving")
    pf.discovered("ttr", "Hiro", "74000001")
    qapp.processEvents()
    assert len(submitted) == 1
    assert pf.pending_count == 1
    assert pf.in_flight_count == 1


def test_want_jumps_ahead_of_sweep_work(qapp, tmp_path):
    store = ToonRenderStore(str(tmp_path), poses=POSES)
    submitted = []

    class _Hold:
        def submit(self, fn, *a):
            submitted.append(a)
            return Future()

    pf = RenderPrefetcher(store, downloader=_Downloader(), executor=_Hold(), max_in_flight=1)
    pf.sweep([("ttr", "Sleepy", "74000008")])            # 3 sweep-priority items, 1 goes in flight
    pf.discovered("ttr", "Hiro", "74000001")             # 3 discovered-priority items queued
    pf.want("ttr", "Hiro", "head")                   # bumps that one to the front
    order = [(a[1], a[3]) for a in submitted]        # (name, pose) submitted so far
    assert order == [("Sleepy", "head")]              # the sweep's canary
    # simulate the in-flight one finishing so the next pops
    pf._on_result("ttr", "Sleepy", "74000008", "head", PNG, None)
    qapp.processEvents()
    assert (submitted[1][1], submitted[1][3]) == ("Hiro", "head")


def test_a_404_marks_the_pose_failed_and_is_not_a_breaker_event(rig, qapp):
    store, dl, pf, landed, promoted, breaker = rig
    dl.outcomes[("74000001", "waving")] = "client"
    pf.discovered("ttr", "Hiro", "74000001")
    _drain(qapp, pf)
    assert pf.breaker_open is False
    assert breaker == []
    assert "waving" not in store.missing_poses("ttr", "Hiro", "74000001")
    assert promoted == [("ttr", "Hiro")]              # 2 landed + 1 refused: complete
    assert store.current_dna("ttr", "Hiro") == "74000001"


def test_a_refused_final_pose_still_promotes_the_set(qapp, tmp_path):
    """Complete means every pose landed OR was refused, with at least one
    landed. When the refusal is the LAST result in, the refusal branch is the
    only place left that can promote -- it must not just mark and move on."""
    store = ToonRenderStore(str(tmp_path), poses=("head", "portrait"))
    dl = _Downloader({("74000001", "head"): PNG, ("74000001", "portrait"): "client"})
    pf = RenderPrefetcher(store, downloader=dl, executor=_Immediate(), max_in_flight=1)
    landed, promoted = [], []
    pf.render_landed.connect(lambda g, n, p: landed.append((g, n, p)))
    pf.set_promoted.connect(lambda g, n: promoted.append((g, n)))
    pf.discovered("ttr", "Hiro", "74000001")             # head first (enqueued first), then portrait
    _drain(qapp, pf)
    assert dl.calls == [("74000001", "head"), ("74000001", "portrait")]
    assert landed == [("ttr", "Hiro", "head")]
    assert promoted == [("ttr", "Hiro")]
    assert store.current_dna("ttr", "Hiro") == "74000001"
    assert store.candidate_dna("ttr", "Hiro") is None


def test_an_outfit_refused_for_every_pose_is_dropped_and_nothing_promotes(rig, qapp):
    store, dl, pf, landed, promoted, breaker = rig
    dl.default = "client"
    pf.discovered("ttr", "Hiro", "74000001")
    _drain(qapp, pf)
    assert len(dl.calls) == len(POSES)                # each pose asked exactly once
    assert landed == []
    assert store.candidate_dna("ttr", "Hiro") is None   # abandoned, not pending forever
    assert store.current_dna("ttr", "Hiro") is None
    # Nothing was promoted, but the drop changed what consumers should show
    # (no outfit is pending any more), and it is announced exactly once.
    assert promoted == [("ttr", "Hiro")]
    assert pf.breaker_open is False and breaker == []
    assert pf.pending_count == 0 and pf.in_flight_count == 0


def test_a_dropped_dead_candidate_is_announced_so_the_previous_look_tooltip_clears(qapp, tmp_path):
    """`promote_if_complete` returns False both for "nothing changed" and for
    "abandoned an all-refused candidate". Only the second changes the served
    look (the facade's tier goes back from "previous" to "current"), and no
    consumer would repaint for it without a signal."""
    from tests._render_fixtures import complete_set
    from utils.toon_renders import ToonRenders
    store = ToonRenderStore(str(tmp_path), poses=POSES)
    dl = _Downloader(default="client")
    pf = RenderPrefetcher(store, downloader=dl, executor=_Immediate(), max_in_flight=1)
    facade = ToonRenders(store, pf)
    promoted = []
    pf.set_promoted.connect(lambda g, n: promoted.append((g, n)))
    complete_set(store, "ttr", "Hiro", "74000001", "#ff0000", poses=POSES)
    pf.discovered("ttr", "Hiro", "74000002")
    assert facade.pixmap_for("ttr", "Hiro", "head")[1] == "previous"    # pending: tooltip case
    _drain(qapp, pf)
    assert store.candidate_dna("ttr", "Hiro") is None
    assert store.current_dna("ttr", "Hiro") == "74000001"
    assert promoted == [("ttr", "Hiro")]
    assert facade.pixmap_for("ttr", "Hiro", "head")[1] == "current"

    # And a landing that leaves the candidate still pending is silent as before.
    store.note_dna("ttr", "Hiro", "74000003")
    pf._on_result("ttr", "Hiro", "74000003", "head", PNG, None)
    assert store.candidate_dna("ttr", "Hiro") == "74000003"
    assert promoted == [("ttr", "Hiro")]


def test_breaker_opens_after_three_consecutive_failures_and_stops_downloading(rig, qapp, monkeypatch):
    clock = RetryClock(monkeypatch)
    store, dl, pf, landed, promoted, breaker = rig
    dl.default = "timeout"
    pf.discovered("ttr", "Hiro", "74000001")
    pf.discovered("ttr", "Blue", "74000002")
    _drain(qapp, pf)
    clock.until_open(pf, qapp)
    assert pf.breaker_open is True
    assert breaker == [True]
    assert len(dl.calls) == BREAKER_THRESHOLD            # exactly three attempts, then silence
    assert pf.pending_count == 2                          # one canary per outfit re-queued;
                                                          # the other poses wait on them
    assert pf.probe_interval_ms == BACKOFF_S[0] * 1000


def test_probe_backs_off_then_one_success_closes_and_drains(rig, qapp, monkeypatch):
    clock = RetryClock(monkeypatch)
    store, dl, pf, landed, promoted, breaker = rig
    dl.default = "server"
    pf.discovered("ttr", "Hiro", "74000001")
    _drain(qapp, pf)
    clock.until_open(pf, qapp)
    assert pf.breaker_open is True
    for i, expected in enumerate(BACKOFF_S[1:] + (BACKOFF_S[-1],)):
        clock.tick(pf)                               # one probe download
        _drain(qapp, pf)
        assert pf.breaker_open is True
        assert pf.probe_interval_ms == expected * 1000    # 60, 120, 300, 300 (capped)
    dl.default = PNG                                      # origin recovers
    clock.tick(pf)
    _drain(qapp, pf)
    assert pf.breaker_open is False
    assert breaker == [True, False]
    assert store.current_dna("ttr", "Hiro") == "74000001"     # queue drained, set complete
    assert promoted == [("ttr", "Hiro")]


def test_invalidate_requeues_the_current_set_at_high_priority(rig, qapp):
    store, dl, pf, landed, promoted, breaker = rig
    pf.discovered("ttr", "Hiro", "74000001")
    _drain(qapp, pf)
    dl.calls.clear()
    pf.invalidate("ttr", "Hiro")
    assert pf.pending_count + pf.in_flight_count <= len(POSES)
    _drain(qapp, pf)
    assert sorted(p for _, p in dl.calls) == sorted(POSES)
    assert store.current_dna("ttr", "Hiro") == "74000001"
    assert promoted == [("ttr", "Hiro"), ("ttr", "Hiro")]


def test_corrupt_bytes_count_as_a_failure_not_a_landing(rig, qapp):
    store, dl, pf, landed, promoted, breaker = rig
    dl.outcomes[("74000001", "head")] = b"not png"
    pf.discovered("ttr", "Hiro", "74000001")
    _drain(qapp, pf)
    assert ("ttr", "Hiro", "head") not in landed
    assert "head" in store.missing_poses("ttr", "Hiro", "74000001")


def test_signature_only_downloads_back_off_without_announcing_a_repair(rig, qapp, monkeypatch):
    clock = RetryClock(monkeypatch)
    from tests._render_fixtures import complete_set
    store, dl, pf, landed, promoted, breaker = rig
    name, dna = "Hiro", "74000001"
    complete_set(store, "ttr", name, dna, refused={"waving"})
    path = store.path_for("ttr", name, dna, "head")
    os.remove(path)
    dl.default = PNG_SIGNATURE + bytes(64)
    pf.sweep([("ttr", name, dna)])
    _drain(qapp, pf)
    clock.until_open(pf, qapp)
    assert landed == promoted == []
    assert not os.path.exists(path) and not os.path.exists(path + ".part")
    assert dl.calls == [(dna, "head")] * BREAKER_THRESHOLD
    assert pf.breaker_open and pf.probe_interval_ms == BACKOFF_S[0] * 1000
    clock.tick(pf)
    _drain(qapp, pf)
    assert pf.probe_interval_ms == BACKOFF_S[1] * 1000
    assert landed == promoted == []
    dl.default = PNG
    clock.tick(pf)
    _drain(qapp, pf)
    assert breaker == [True, False]
    assert landed == [("ttr", name, "head")] and promoted == [("ttr", name)]


def test_a_404_probe_probes_the_next_item_instead_of_stranding_the_breaker(rig, qapp, monkeypatch):
    """A 404 is an answer: it cannot close the breaker (only a
    success may) but it must not leave it open with no probe and no timer."""
    clock = RetryClock(monkeypatch)
    store, dl, pf, landed, promoted, breaker = rig
    dl.default = "timeout"
    pf.discovered("ttr", "Hiro", "74000001")              # one cold pose trips the breaker
    _drain(qapp, pf)
    clock.until_open(pf, qapp)
    assert pf.breaker_open is True
    pf.discovered("ttr", "Blue", "74000002")              # queued behind the breaker, untried,
                                                      # so it is probed before Hiro's retries
    dl.outcomes[("74000002", "head")] = "client"          # the probe (Blue's canary): refused
    dl.default = PNG                                  # everything after it succeeds
    clock.tick(pf)                               # the next scheduled probe
    _drain(qapp, pf)
    assert dl.calls[BREAKER_THRESHOLD] == ("74000002", "head")          # the 404 probe
    assert dl.calls[BREAKER_THRESHOLD + 1] == ("74000002", "portrait")  # released and probed next, unprompted
    assert pf.breaker_open is False
    assert breaker == [True, False]
    assert "head" not in store.missing_poses("ttr", "Blue", "74000002")
    assert store.current_dna("ttr", "Blue") == "74000002"               # queue drained
    assert pf.pending_count == 0

    # Degenerate: the 404 probe was the only queued item. Nothing is left to
    # probe and the origin answered, so the breaker closes on an empty queue.
    store.note_dna("ttr", "Solo", "74000003")
    for pose in ("head", "waving"):
        store.mark_failed("ttr", "Solo", "74000003", pose)   # only portrait is missing
    dl.default = "timeout"
    pf.discovered("ttr", "Solo", "74000003")
    _drain(qapp, pf)
    clock.until_open(pf, qapp)
    assert pf.breaker_open is True
    assert pf.pending_count == 1
    dl.outcomes[("74000003", "portrait")] = "client"
    clock.tick(pf)
    _drain(qapp, pf)
    assert pf.breaker_open is False
    assert pf.pending_count == 0
    assert breaker == [True, False, True, False]


def test_probe_timer_re_arms_while_a_straggler_is_in_flight(qapp, tmp_path, monkeypatch):
    """Open with a download still out: the probe timer must never be left
    stopped with no probe in flight — that state can only be woken by hand."""
    store = ToonRenderStore(str(tmp_path), poses=POSES)
    submitted = []

    class _Hold:
        def submit(self, fn, *a):
            submitted.append(a)
            return Future()

    clock = RetryClock(monkeypatch)
    pf = RenderPrefetcher(store, downloader=_Downloader(), executor=_Hold(), max_in_flight=2)
    pf.discovered("ttr", "Hiro", "74000001")
    straggler = submitted[0]
    timeout = DownloadError("timeout")
    # Three other outfits fail while the first download is still out.
    for i in range(BREAKER_THRESHOLD):
        pf.discovered("ttr", f"Blue{i}", f"7400000{i + 2}")
        assert len(submitted) == i + 2
        pf._on_result(*submitted[-1], None, timeout)
    assert pf.breaker_open
    assert pf._in_flight == {straggler}
    clock.tick(pf)
    assert pf._probe.isActive()
    assert pf._in_flight == {straggler}
    pf._on_result(*straggler, None, timeout)
    assert pf.breaker_open and not pf._in_flight
    clock.tick(pf)
    assert len(submitted) == BREAKER_THRESHOLD + 2
    assert pf._in_flight == {submitted[-1]}
    assert submitted[-1][1] == "Blue0"


def test_outfit_change_mid_download_purges_and_ignores_the_old_dna(qapp, tmp_path):
    """The store dropped set A the moment B was noted; the prefetcher must not
    fetch A's remaining poses ahead of B nor write A's in-flight bytes back."""
    store = ToonRenderStore(str(tmp_path), poses=POSES)
    submitted = []

    class _Hold:
        def submit(self, fn, *a):
            submitted.append(a)
            return Future()

    pf = RenderPrefetcher(store, downloader=_Downloader(), executor=_Hold(), max_in_flight=1)
    landed = []
    pf.render_landed.connect(lambda g, n, p: landed.append((g, n, p)))
    pf.discovered("ttr", "Hiro", "74000004")             # A/portrait in flight, A/head + A/waving queued
    assert [a[2] for a in submitted] == ["74000004"]
    pf.discovered("ttr", "Hiro", "74000005")             # outfit changed before A finished
    assert store.candidate_dna("ttr", "Hiro") == "74000005"
    assert all(k[2] == "74000005" for k in pf._queue)    # A's queued work is gone
    assert pf.pending_count == 1                      # B's canary; the rest wait on it
    # A's held download lands: real bytes for an outfit the store no longer tracks.
    pf._on_result(*submitted[0], PNG, None)
    toon_dir = store.toon_dir("ttr", "Hiro")
    assert not os.path.isdir(os.path.join(toon_dir, "74000004"))
    with open(os.path.join(toon_dir, "manifest.json")) as f:
        assert "74000004" not in json.load(f)["sets"]
    assert landed == []
    assert submitted[1][2] == "74000005"                  # the pump moved on to B


class _ThreadRecordingDownloader(_Downloader):
    """Same scripting as `_Downloader`, plus a record of which OS thread ran
    each call — so a test can prove downloads happen off the GUI thread."""
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.call_threads = []

    def __call__(self, dna, pose):
        self.call_threads.append(threading.get_ident())
        return super().__call__(dna, pose)


def test_results_from_a_pool_thread_are_delivered_on_the_gui_thread(qapp, tmp_path):
    """Every other test drives the worker synchronously on the GUI thread via
    `_Immediate`. With a real `ThreadPoolExecutor`, `_worker` actually runs on
    a pool thread, and only the `_result` signal's `Qt.QueuedConnection`
    (declared in `utils/render_prefetcher.py`) hands the outcome back to
    `_on_result` — and therefore every public signal — on the GUI thread."""
    store = ToonRenderStore(str(tmp_path), poses=POSES)
    dl = _ThreadRecordingDownloader()
    executor = ThreadPoolExecutor(max_workers=2)
    pf = RenderPrefetcher(store, downloader=dl, executor=executor, max_in_flight=2)
    landed_threads = []
    promoted = []
    # Qt.DirectConnection here on purpose: PySide's AutoConnection marshals a
    # signal back to its *owning QObject's* thread (pf lives on the GUI
    # thread) even for a plain-lambda receiver, which would silently hide a
    # broken `_result` connection type. Direct makes this recorder run on
    # whatever thread actually calls emit(), so it reports the real thread
    # `_on_result`'s body (and this emit) executed on.
    pf.render_landed.connect(
        lambda g, n, p: landed_threads.append(threading.get_ident()), Qt.DirectConnection)
    pf.set_promoted.connect(lambda g, n: promoted.append((g, n)))
    try:
        pf.discovered("ttr", "Pool Toon", "74000001")

        deadline = time.monotonic() + 5.0
        while len(promoted) < 1 and time.monotonic() < deadline:
            QTest.qWait(20)
        assert len(promoted) == 1, (
            f"set_promoted never arrived within 5s; promoted={promoted!r}, "
            f"calls={dl.calls!r}"
        )

        main_id = threading.main_thread().ident
        assert dl.call_threads, "downloader was never invoked"
        assert all(t != main_id for t in dl.call_threads), (
            "a download ran on the GUI thread instead of a pool thread: "
            f"{dl.call_threads!r} (main={main_id})"
        )
        assert landed_threads, "render_landed never fired"
        assert all(t == main_id for t in landed_threads), (
            "render_landed was delivered off the GUI thread: "
            f"{landed_threads!r} (main={main_id})"
        )
        assert len(landed_threads) == len(POSES)
        assert store.current_dna("ttr", "Pool Toon") == "74000001"
    finally:
        executor.shutdown(wait=True)


def test_the_probe_timer_fires_the_probe_without_being_poked(qapp, tmp_path):
    """Nobody calls `fire_probe_now()` in production — the single-shot probe
    `QTimer`'s own `timeout` signal must drive it (wired in `__init__` as
    `self._probe.timeout.connect(self.fire_probe_now)`)."""
    store = ToonRenderStore(str(tmp_path), poses=POSES)
    dl = _Downloader()
    dl.outcomes[("74000001", "portrait")] = "server"        # the cold pose: 5xx
    pf = RenderPrefetcher(store, downloader=dl, executor=_Immediate(),
                           max_in_flight=1, backoff_s=(0.02,))
    breaker = []
    promoted = []
    pf.breaker_changed.connect(breaker.append)
    pf.set_promoted.connect(lambda g, n: promoted.append((g, n)))

    pf.discovered("ttr", "Timer Toon", "74000001")
    deadline = time.monotonic() + 3.0
    while not pf.breaker_open and time.monotonic() < deadline:
        QTest.qWait(5)
    assert pf.breaker_open is True
    calls_at_open = len(dl.calls)

    dl.outcomes.pop(("74000001", "portrait"))               # origin recovers

    # Deliberately never call fire_probe_now() — only the timer may.
    deadline = time.monotonic() + 3.0
    while pf.breaker_open and time.monotonic() < deadline:
        QTest.qWait(20)
    assert pf.breaker_open is False, (
        "breaker never closed within 3s; the probe timer's timeout -> "
        "fire_probe_now wiring looks broken"
    )

    assert len(dl.calls) > calls_at_open, "the timer never fired another probe"
    assert breaker[-1] is False
    _drain(qapp, pf)
    assert store.current_dna("ttr", "Timer Toon") == "74000001"


# ── 2026-09-22: a warm pose starved behind cold siblings ───────────────────

_KATSURO = ("portrait", "portrait-delighted", "portrait-grin", "head")
_COLD_PORTRAITS = {("74000001", p): "timeout" for p in _KATSURO[:3]}   # head stays warm (PNG)


def test_a_wanted_warm_pose_lands_even_when_cold_siblings_open_the_breaker(qapp, tmp_path):
    """Seen live: Katsuro's `head` was a Cloudflare edge HIT (0.1 s) while
    every portrait pose was cold. The card wanted `head` before the hook had
    reported the DNA, the three cold portraits opened the breaker, and the
    retried cold pose was the only thing the probe ever tried. `head` never
    landed although one request would have fetched it."""
    store = ToonRenderStore(str(tmp_path), poses=_KATSURO)
    dl = _Downloader(_COLD_PORTRAITS)
    pf = RenderPrefetcher(store, downloader=dl, executor=_Immediate(), max_in_flight=1)
    landed = []
    pf.render_landed.connect(lambda g, n, p: landed.append(p))

    pf.want("ttr", "Katsuro", "head")            # the card mounts first...
    pf.discovered("ttr", "Katsuro", "74000001")       # ...the hook reports the DNA later
    _drain(qapp, pf)

    assert "head" in landed
    assert dl.calls[0] == ("74000001", "head")         # the on-screen pose goes first
    assert pf.breaker_open is True                 # the cold ones still tripped it


def test_a_want_while_paused_gets_the_first_probe_at_the_deadline(qapp, tmp_path, monkeypatch):
    """Roboroni (all cold) opened the breaker first; Katsuro's card then
    wanted its warm head. The next scheduled probe should serve it."""
    clock = RetryClock(monkeypatch)
    poses = ("portrait", "head")
    store = ToonRenderStore(str(tmp_path), poses=poses)
    dl = _Downloader({("74000007", "portrait"): "timeout", ("74000007", "head"): "timeout",
                      ("74000006", "portrait"): "timeout"})       # Katsuro head warm
    pf = RenderPrefetcher(store, downloader=dl, executor=_Immediate(), max_in_flight=1)
    landed = []
    pf.render_landed.connect(lambda g, n, p: landed.append((n, p)))

    pf.discovered("ttr", "Roboroni", "74000007")
    _drain(qapp, pf)
    clock.until_open(pf, qapp)
    assert pf.breaker_open is True and landed == []

    pf.want("ttr", "Katsuro", "head")            # pending: DNA unknown yet
    pf.discovered("ttr", "Katsuro", "74000006")
    _drain(qapp, pf)
    assert not landed
    assert len(dl.calls) == BREAKER_THRESHOLD
    clock.tick(pf)
    _drain(qapp, pf)
    assert dl.calls[BREAKER_THRESHOLD] == ("74000006", "head")
    assert ("Katsuro", "head") in landed


def test_a_failed_pose_is_retried_only_after_every_untried_pose(qapp, tmp_path):
    """The probe is worth most when it tries something new. A pose that
    already failed goes to the back, never ahead of an untried one."""
    store = ToonRenderStore(str(tmp_path), poses=POSES)
    dl = _Downloader({("74000001", "portrait"): "timeout"})
    pf = RenderPrefetcher(store, downloader=dl, executor=_Immediate(), max_in_flight=1)
    # Partly landed (waving), so both remaining poses queue at once rather
    # than one canary holding the other back.
    store.note_dna("ttr", "Hiro", "74000001")
    with open(store.path_for("ttr", "Hiro", "74000001", "waving"), "wb") as f:
        f.write(PNG)
    store.mark_landed("ttr", "Hiro", "74000001", "waving")
    pf.discovered("ttr", "Hiro", "74000001")
    _drain(qapp, pf)
    assert dl.calls[:2] == [("74000001", "portrait"), ("74000001", "head")]


# ── canary: one request finds out whether the origin draws an outfit ────────

def _held():
    submitted = []

    class _Hold:
        def submit(self, fn, *a):
            submitted.append(a)
            return Future()

    return submitted, _Hold()


def test_a_never_rendered_outfit_sends_one_canary_and_holds_the_rest(qapp, tmp_path):
    """Roboroni, 2026-09-22: thirteen hanging requests taught us nothing the
    first one had not. Under an open breaker each probe retries ONE pose, so
    thirteen queued poses per cold toon meant a given toon was re-tried about
    once an hour; one canary per outfit means within one backoff period."""
    store = ToonRenderStore(str(tmp_path), poses=POSES)
    submitted, hold = _held()
    pf = RenderPrefetcher(store, downloader=_Downloader(), executor=hold, max_in_flight=3)
    pf.discovered("ttr", "Roboroni", "74000007")
    qapp.processEvents()
    assert [(a[1], a[3]) for a in submitted] == [("Roboroni", "head")]   # CARD_POSE, one request
    assert pf.pending_count == 0                                        # nothing else queued
    pf._on_result("ttr", "Roboroni", "74000007", "head", PNG, None)        # the origin draws it
    qapp.processEvents()
    assert sorted(a[3] for a in submitted[1:]) == sorted(p for p in POSES if p != "head")


def test_a_wanted_pose_is_the_canary(qapp, tmp_path):
    store = ToonRenderStore(str(tmp_path), poses=POSES)
    submitted, hold = _held()
    pf = RenderPrefetcher(store, downloader=_Downloader(), executor=hold, max_in_flight=3)
    pf.want("ttr", "Roboroni", "portrait")           # a badge asked before discovery
    pf.discovered("ttr", "Roboroni", "74000007")
    qapp.processEvents()
    assert [(a[1], a[3]) for a in submitted] == [("Roboroni", "portrait")]


def test_a_refused_canary_releases_the_rest(qapp, tmp_path):
    """A 404 refuses that one pose, so the others must still be tried."""
    store = ToonRenderStore(str(tmp_path), poses=POSES)
    dl = _Downloader({("74000007", "head"): "client"})
    pf = RenderPrefetcher(store, downloader=dl, executor=_Immediate(), max_in_flight=1)
    pf.discovered("ttr", "Roboroni", "74000007")
    _drain(qapp, pf)
    assert dl.calls[0] == ("74000007", "head")
    assert sorted(dl.calls[1:]) == sorted(("74000007", p) for p in POSES if p != "head")
    assert store.current_dna("ttr", "Roboroni") == "74000007"   # 2 landed + 1 refused: complete


def test_returning_to_the_current_look_cancels_the_superseded_download(rig, qapp):
    store, dl, pf, landed, promoted, _ = rig
    pf.discovered("ttr", "Hiro", "74000001")
    _drain(qapp, pf)
    landed.clear()
    promoted.clear()
    pf.discovered("ttr", "Hiro", "74000002")
    assert pf.in_flight_count == 1
    pf.discovered("ttr", "Hiro", "74000001")
    _drain(qapp, pf)
    assert store.current_dna("ttr", "Hiro") == "74000001"
    assert store.candidate_dna("ttr", "Hiro") is None
    assert landed == []  # even the result already in flight was discarded
    assert promoted == [("ttr", "Hiro")]  # clear the pending-look tooltip


def test_late_refill_of_the_current_look_cannot_reselect_it(rig, qapp):
    store, dl, pf, *_ = rig
    pf.discovered("ttr", "Hiro", "74000001")
    _drain(qapp, pf)
    for pose in POSES:
        os.remove(store.path_for("ttr", "Hiro", "74000001", pose))
    pf.sweep([("ttr", "Hiro", "74000001")])
    pf.discovered("ttr", "Hiro", "74000002")
    _drain(qapp, pf)
    assert store.current_dna("ttr", "Hiro") == "74000002"


@pytest.mark.parametrize("refused", ["head", "waving"])
def test_first_or_last_pose_refused_notifies_only_on_promotion(rig, qapp, refused):
    from tests._render_fixtures import complete_set
    store, dl, pf, _, promoted, _ = rig
    complete_set(store, "ttr", "Hiro", "74000001")
    dl.outcomes[("74000002", refused)] = "client"
    pf.discovered("ttr", "Hiro", "74000002")
    _drain(qapp, pf)
    assert dl.calls[0 if refused == "head" else -1] == ("74000002", refused)
    assert promoted == [("ttr", "Hiro")]
    path, tier = store.lookup("ttr", "Hiro", refused)
    assert tier == "current" and path.endswith(os.path.join("74000002", "portrait.png"))
    pf.want("ttr", "Hiro", refused)
    pf.sweep([("ttr", "Hiro", "74000002")])
    _drain(qapp, pf)
    assert len(dl.calls) == len(POSES)


def test_refusal_repairing_a_current_pose_announces_the_change_once(rig, qapp):
    from tests._render_fixtures import complete_set
    store, dl, pf, landed, promoted, _ = rig
    for dna in ("74000001", "74000002"):
        complete_set(store, "ttr", "Hiro", dna)
    os.unlink(store.path_for("ttr", "Hiro", dna, "head"))
    dl.outcomes[(dna, "head")] = "client"
    assert store.lookup("ttr", "Hiro", "head")[1] == "previous"
    pf.sweep([("ttr", "Hiro", dna)])
    _drain(qapp, pf)
    pf.want("ttr", "Hiro", "head")
    pf.sweep([("ttr", "Hiro", dna)])
    _drain(qapp, pf)
    assert promoted == [("ttr", "Hiro")]
    assert landed == []
    assert dl.calls == [(dna, "head")]
    assert store.lookup("ttr", "Hiro", "head")[1] == "current"
