"""Rendition timing from the HTTP answer to a real Accounts repaint, offline."""
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from tests._render_fixtures import PNG, RetryClock, complete_set
from utils.render_prefetcher import RenderPrefetcher
from utils.rendition_poses import DownloadError, download_pose
from utils.toon_renders import ToonRenders, ToonRenderStore
from utils.widgets.launchpad.accounts_toon import _ToonPick

A, B, C = "74000001", "74000002", "74000003"


def _busy(status, retry=None):
    def stub(req, timeout, context):
        headers = {} if retry is None else {"Retry-After": retry}
        raise HTTPError(req.full_url, status, "busy", headers, None)

    with pytest.raises(DownloadError) as caught:
        download_pose(A, "portrait", opener=stub)
    return caught.value


@pytest.fixture
def queue(tmp_path, monkeypatch, qapp):
    calls = []

    class Held:
        def submit(self, fn, *args):
            calls.append(args)

    clock = RetryClock(monkeypatch)
    store = ToonRenderStore(str(tmp_path), poses=("portrait",))
    pf = RenderPrefetcher(store, executor=Held(), max_in_flight=2)
    renders = ToonRenders(store, pf)
    ToonRenders.install_for_tests(renders)

    def complete(i, err=None):
        pf._on_result(*calls[i], None if err else PNG, err)

    yield SimpleNamespace(pf=pf, renders=renders, calls=calls, complete=complete,
                          wait=lambda s: clock.advance(pf, s))
    pf._probe.stop()
    ToonRenders.install_for_tests(None)


def test_timeout_delays_just_that_resource_even_across_accounts_and_repaints(queue):
    q = queue
    q.renders.discovered("ttr", "A", A, account_id="first")
    q.complete(0, DownloadError("timeout"))
    assert len(q.calls) == 1 and not q.pf.breaker_open
    q.renders.discovered("ttr", "A", A, account_id="second")
    q.renders.discovered("ttr", "B", B)
    assert [row[2] for row in q.calls] == [A, B]
    q.complete(1)
    q.wait(29.999)
    q.renders.pixmap_for("ttr", "A", "portrait", account_id="first")
    assert len(q.calls) == 2
    q.wait(.001)
    assert q.calls[2][2] == A


@pytest.mark.parametrize(("status", "header", "delay"), [
    (403, None, 60), (429, None, 60), (429, "1", 60),
    (429, "180", 180), (503, "120", 120),
])
def test_pause_covers_other_looks_late_success_and_paint_events(queue, status, header, delay):
    q = queue
    q.renders.discovered("ttr", "A", A)
    q.renders.discovered("ttr", "B", B)
    q.complete(0, _busy(status, header))
    assert q.pf.breaker_open
    q.complete(1)  # already in flight at the time. Keep its PNG and the deadline.
    assert q.renders.pixmap_for("ttr", "B", "portrait")
    assert q.pf.breaker_open and q.pf.probe_interval_ms == delay * 1000
    q.renders.discovered("ttr", "C", C)
    pick = _ToonPick(SimpleNamespace(name="C", game="ttr", dna=C, accent=None), {}, False, "")
    for _ in range(10):
        pick.grab()
    pick.deleteLater()
    assert len(q.calls) == 2
    q.wait(delay - .01)
    q.renders.invalidate("ttr", "C")
    assert len(q.calls) == 2
    q.wait(.01)
    assert len(q.calls) == 3 and q.calls[-1][2] == C
    q.complete(2)
    assert not q.pf.breaker_open and q.calls[3][2] == A


def test_a_second_throttle_cannot_shorten_the_deadline(queue):
    q = queue
    q.renders.discovered("ttr", "A", A)
    q.renders.discovered("ttr", "B", B)
    q.complete(0, _busy(429, "900"))
    q.complete(1, _busy(403))
    q.wait(899)
    assert len(q.calls) == 2
    q.wait(1)
    assert len(q.calls) == 3
    q.complete(2, _busy(429))
    assert q.pf.probe_interval_ms == 120000


def test_http_dates_and_invalid_waits(monkeypatch):
    import time
    monkeypatch.setattr(time, "time", lambda: 1445412360)
    assert _busy(503, "Wed, 21 Oct 2015 07:28:00 GMT").retry_after_s == 120
    for text in ("garbage", "-5", "1.5", "Wed, 21 Oct 2015 07:23:00 GMT"):
        assert not _busy(503, text).retry_after_s


@pytest.mark.parametrize("header", [
    "3000000", "9" * 400, "Fri, 31 Dec 9999 23:59:59 GMT",
], ids=["seconds", "overflow", "date"])
def test_an_excessive_retry_after_pauses_for_one_day(queue, header):
    queue.renders.discovered("ttr", "A", A)
    error = _busy(429, header)
    assert error.retry_after_s == 86400
    queue.complete(0, error)
    queue.wait(86399)
    assert len(queue.calls) == 1 and queue.pf._probe.isActive()
    queue.wait(1)
    assert len(queue.calls) == 2


@pytest.mark.parametrize("status", [400, 404, 410, 422])
def test_final_refusal_still_honours_wait_for_other_poses(queue, status):
    q = queue
    q.renders.discovered("ttr", "A", A)
    q.complete(0, _busy(status, "240"))
    q.renders.discovered("ttr", "B", B)
    q.wait(239)
    assert len(q.calls) == 1
    q.wait(1)
    assert [row[2] for row in q.calls] == [A, B]
    q.complete(1)
    assert not q.pf.pending_count and not q.pf.breaker_open


@pytest.mark.parametrize("status", [400, 404, 410, 422])
def test_refused_repair_cannot_start_a_repaint_loop_on_a_full_disk(queue, monkeypatch, status):
    q = queue
    store = q.pf._store
    complete_set(store, "ttr", "A", A)
    Path(store.path_for("ttr", "A", A, "portrait")).unlink()
    monkeypatch.setattr(store, "_write_manifest", lambda *args: None)
    q.pf.set_promoted.connect(lambda game, name: q.renders.pixmap_for(game, name, "portrait"))

    q.renders.pixmap_for("ttr", "A", "portrait")
    assert len(q.calls) == 1
    q.complete(0, _busy(status))
    assert len(q.calls) == 1
    q.wait(29)
    assert len(q.calls) == 1
    q.wait(1)
    assert len(q.calls) == 2
