"""Resumable update download: partial files, Range requests, verification."""
import hashlib

import pytest
import requests

from utils import update_download as dl

DATA = bytes(range(256)) * 400            # 102,400 bytes
URL = "https://github.com/flossbud/ToonTown-MultiTool/releases/download/v9.9.9/Setup.exe"


def _asset(data=DATA, digest=True):
    asset = {"name": "Setup.exe", "size": len(data), "browser_download_url": URL}
    if digest:
        asset["digest"] = "sha256:" + hashlib.sha256(data).hexdigest()
    return asset


class _Response:
    def __init__(self, status, body, headers=None, fail_after=None):
        self.status_code = status
        self._body = body
        self.headers = headers or {}
        self._fail_after = fail_after

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))

    def iter_content(self, chunk_size=1):
        sent = 0
        for start in range(0, len(self._body), chunk_size):
            if self._fail_after is not None and sent >= self._fail_after:
                raise requests.ConnectionError("dropped")
            chunk = self._body[start:start + chunk_size]
            sent += len(chunk)
            yield chunk


class _Server:
    """Serves DATA; honours Range unless told not to."""

    def __init__(self, data=DATA, honour_range=True, fail_after=None):
        self.data = data
        self.honour_range = honour_range
        self.fail_after = fail_after
        self.requests = []

    def get(self, url, stream=True, headers=None, timeout=None):
        headers = headers or {}
        self.requests.append(dict(headers))
        start = 0
        if "Range" in headers and self.honour_range:
            start = int(headers["Range"].split("=")[1].rstrip("-"))
            if start >= len(self.data):
                return _Response(416, b"")
            return _Response(206, self.data[start:], {
                "Content-Range": f"bytes {start}-{len(self.data) - 1}/{len(self.data)}"},
                fail_after=self.fail_after)
        return _Response(200, self.data, {"Content-Length": str(len(self.data))},
                         fail_after=self.fail_after)


def test_a_whole_download_lands_at_its_final_name(tmp_path):
    seen = []
    path, reason = dl.fetch(_asset(), out_dir=str(tmp_path), session=_Server(),
                            on_progress=lambda r, t: seen.append((r, t)))
    assert reason == "" and path == str(tmp_path / "Setup.exe")
    assert (tmp_path / "Setup.exe").read_bytes() == DATA
    assert not (tmp_path / "Setup.exe.part").exists()
    assert seen[-1] == (len(DATA), len(DATA))


def test_a_dropped_connection_keeps_the_partial_file(tmp_path):
    server = _Server(fail_after=40_000)
    path, reason = dl.fetch(_asset(), out_dir=str(tmp_path), session=server)
    assert path is None and reason == dl.REASON_NETWORK
    partial = tmp_path / "Setup.exe.part"
    assert partial.exists() and 0 < partial.stat().st_size < len(DATA)
    assert dl.partial_size(_asset(), str(tmp_path)) == partial.stat().st_size


def test_the_next_try_resumes_at_the_byte_it_stopped(tmp_path):
    dl.fetch(_asset(), out_dir=str(tmp_path), session=_Server(fail_after=40_000))
    have = (tmp_path / "Setup.exe.part").stat().st_size
    server = _Server()
    path, reason = dl.fetch(_asset(), out_dir=str(tmp_path), session=server)
    assert reason == "" and (tmp_path / "Setup.exe").read_bytes() == DATA
    assert server.requests == [{"Range": f"bytes={have}-"}]


def test_a_server_that_ignores_the_range_starts_over(tmp_path):
    (tmp_path / "Setup.exe.part").write_bytes(DATA[:5000])
    path, reason = dl.fetch(_asset(), out_dir=str(tmp_path),
                            session=_Server(honour_range=False))
    assert reason == "" and (tmp_path / "Setup.exe").read_bytes() == DATA


def test_a_complete_partial_file_is_just_checked_and_renamed(tmp_path):
    (tmp_path / "Setup.exe.part").write_bytes(DATA)
    path, reason = dl.fetch(_asset(), out_dir=str(tmp_path), session=_Server())
    assert reason == "" and (tmp_path / "Setup.exe").read_bytes() == DATA


def test_an_already_downloaded_file_is_not_fetched_again(tmp_path):
    (tmp_path / "Setup.exe").write_bytes(DATA)
    server = _Server()
    path, reason = dl.fetch(_asset(), out_dir=str(tmp_path), session=server)
    assert reason == "" and server.requests == []


def test_wrong_bytes_are_thrown_away(tmp_path):
    wrong = bytes(reversed(DATA))
    path, reason = dl.fetch(_asset(), out_dir=str(tmp_path), session=_Server(data=wrong))
    assert path is None and reason == dl.REASON_VERIFY
    assert not (tmp_path / "Setup.exe").exists()
    assert not (tmp_path / "Setup.exe.part").exists()


def test_a_short_stream_is_a_network_failure_not_a_bad_file(tmp_path):
    path, reason = dl.fetch(_asset(), out_dir=str(tmp_path),
                            session=_Server(data=DATA[:60_000], honour_range=False))
    assert path is None and reason == dl.REASON_NETWORK
    assert (tmp_path / "Setup.exe.part").stat().st_size == 60_000


def test_a_partial_file_larger_than_the_asset_is_not_trusted(tmp_path):
    (tmp_path / "Setup.exe.part").write_bytes(DATA + b"extra")
    server = _Server()
    path, reason = dl.fetch(_asset(), out_dir=str(tmp_path), session=server)
    assert reason == "" and server.requests == [{}]


def test_cancelling_stops_and_keeps_what_arrived(tmp_path):
    progress = []
    path, reason = dl.fetch(_asset(), out_dir=str(tmp_path), session=_Server(),
                            on_progress=lambda n, total: progress.append(n),
                            cancelled=lambda: bool(progress))
    assert path is None and reason == dl.REASON_CANCELLED
    assert (tmp_path / "Setup.exe.part").read_bytes() == DATA[:progress[0]]


def test_size_alone_never_decides(tmp_path):
    # S4: a file whose release gives no SHA-256 never matches, whatever its
    # size (it was size alone until then).
    asset = _asset(digest=False)
    (tmp_path / "Setup.exe").write_bytes(bytes(len(DATA)))
    assert not dl.file_matches(str(tmp_path / "Setup.exe"), asset)


def test_discard_removes_both_files(tmp_path):
    (tmp_path / "Setup.exe").write_bytes(DATA)
    (tmp_path / "Setup.exe.part").write_bytes(DATA[:10])
    dl.discard(_asset(), str(tmp_path))
    assert list(tmp_path.glob("Setup.exe*")) == []


def test_the_downloader_reports_on_the_gui_thread(qapp, tmp_path, monkeypatch):
    import time
    monkeypatch.setattr(requests, "get", _Server().get)
    downloader = dl.UpdateDownloader(out_dir=str(tmp_path))
    finished, failed = [], []
    downloader.finished.connect(finished.append)
    downloader.failed.connect(failed.append)
    assert downloader.start(_asset()) is True
    assert downloader.start(_asset()) is False          # one at a time
    deadline = time.monotonic() + 10
    while not (finished or failed) and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    assert finished == [str(tmp_path / "Setup.exe")] and failed == []
    assert not downloader.is_running()


def test_the_downloader_reports_a_failure(qapp, tmp_path, monkeypatch):
    import time
    monkeypatch.setattr(requests, "get", _Server(fail_after=1000).get)
    downloader = dl.UpdateDownloader(out_dir=str(tmp_path))
    finished, failed = [], []
    downloader.finished.connect(finished.append)
    downloader.failed.connect(failed.append)
    downloader.start(_asset())
    deadline = time.monotonic() + 10
    while not (finished or failed) and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    assert finished == [] and failed == [dl.REASON_NETWORK]


@pytest.mark.parametrize("stall", ["request", "stream", "checksum", "rename"])
def test_quit_keeps_only_the_prefix_and_a_new_downloader_resumes(
        qapp, tmp_path, monkeypatch, stall):
    import threading
    import time
    from PySide6.QtTest import QTest

    entered, release = threading.Event(), threading.Event()
    workers, events, hashed = [], [], []
    data = DATA * 12  # more than one checksum block
    asset = _asset(data)
    partial, final = tmp_path / "Setup.exe.part", tmp_path / "Setup.exe"
    prefix = data[:37]  # smaller than a buffered writer's internal buffer
    if stall == "request":
        partial.write_bytes(prefix)

    def block(stage):
        if stage == stall:
            workers.append(threading.current_thread())
            entered.set()
            release.wait(8)

    class Slow(_Response):
        def iter_content(self, chunk_size):
            yield prefix
            block("stream")
            yield data[len(prefix):]

    def get(*args, **kwargs):
        block("request")  # response ignores Range and would truncate the file
        return Slow(200, data)

    original_hash = hashlib.sha256

    class Digest:
        def __init__(self):
            self.sha = original_hash()

        def update(self, chunk):
            hashed.append(len(chunk))
            self.sha.update(chunk)
            if len(hashed) == 1:
                block("checksum")

        def hexdigest(self):
            result = self.sha.hexdigest()
            block("rename")  # the complete checksum is about to be returned
            return result

    downloader = dl.UpdateDownloader(out_dir=str(tmp_path))
    downloader.progress.connect(lambda *a: events.append("progress"))
    downloader.finished.connect(lambda *a: events.append("finished"))
    downloader.failed.connect(lambda *a: events.append("failed"))
    with monkeypatch.context() as patch:
        patch.setattr(requests, "get", get)
        patch.setattr(dl.hashlib, "sha256", Digest)
        assert downloader.start(asset)
        try:
            assert entered.wait(3)
            start = time.monotonic()
            downloader.shutdown()
            elapsed = time.monotonic() - start
            on_quit = partial.read_bytes() if partial.exists() else None
        finally:
            release.set()
            for worker in workers:
                worker.join(timeout=3)
                assert worker.daemon and not worker.is_alive()
            qapp.processEvents()
    assert elapsed < 1
    expected = prefix if stall in ("request", "stream") else data
    assert on_quit == expected
    assert partial.read_bytes() == expected and not final.exists()
    if stall == "checksum":
        assert len(hashed) == 1
    elif stall != "rename":
        assert not hashed
    assert not events and not downloader.is_running()
    assert not downloader.start(asset)

    server = _Server(data=data)
    monkeypatch.setattr(requests, "get", server.get)
    resumed = dl.UpdateDownloader(out_dir=str(tmp_path))
    resumed.finished.connect(events.append)
    resumed.failed.connect(events.append)
    assert resumed.start(asset)
    deadline = time.monotonic() + 5
    while not events and time.monotonic() < deadline:
        QTest.qWait(10)
    assert server.requests == [{"Range": f"bytes={len(expected)}-"}]
    assert events == [str(final)]
    assert not partial.exists()
    assert final.read_bytes() == data and dl.file_matches(str(final), asset)


def test_short_write_keeps_a_contiguous_prefix_for_resume(tmp_path, monkeypatch):
    def short_write(path, mode, **kwargs):
        fh = open(path, mode, **kwargs)
        if mode == "wb":
            write = fh.write
            fh.write = lambda chunk: write(chunk[:17])
        return fh

    with monkeypatch.context() as patch:
        patch.setattr(dl, "open", short_write, raising=False)
        assert dl.fetch(_asset(), out_dir=str(tmp_path), session=_Server()) == (
            None, dl.REASON_DISK)
    assert (tmp_path / "Setup.exe.part").read_bytes() == DATA[:17]
    server = _Server()
    path, reason = dl.fetch(_asset(), out_dir=str(tmp_path), session=server)
    assert server.requests == [{"Range": "bytes=17-"}]
    assert reason == "" and dl.file_matches(path, _asset())
