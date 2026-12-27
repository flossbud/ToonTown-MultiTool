"""Disk-cached fetcher for Rendition pose pixmaps.

Verified pose names sourced from the TTR community wiki and probed
against rendition.toontownrewritten.com (HTTP 500 with invalid DNA
confirms the endpoint exists).

Cache: <config_dir>/rendition_cache/<dna>__<pose>__<size>.png
TTL:   24 hours (mtime-based). Expired entries refetch on access.

THREADING / PAINT-RACE NOTE
---------------------------
Per docs/postmortem-py314-gc-paint-segv.md (commits 1be26d4, 017eec2,
6b12fab), the Python 3.14 + Shiboken paint-time GC race is triggered
by high worker-side allocation rate during a main-thread paint
cascade. Mitigations in this module:

  * Bounded concurrency: max 3 worker threads via shared
    ThreadPoolExecutor.
  * Worker threads do HTTP + bytes only - NO QImage / QPixmap
    construction. Bytes are passed to the GUI thread via a private
    signal; decoding happens on the GUI thread.
  * No polling. Purely request-driven.
"""

from __future__ import annotations

import os
import ssl
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timezone
from email.utils import parsedate_to_datetime
from typing import Optional

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage, QPixmap

from utils.toon_poses import POSE_NAMES as POSE_NAMES
from utils.ttr_dna import is_render_dna


_ssl_ctx_lock = threading.Lock()
_ssl_ctx: Optional[ssl.SSLContext] = None


def _ssl_context() -> ssl.SSLContext:
    """A verifying SSL context backed by certifi's CA bundle.

    The default context relies on OpenSSL's compiled-in cert paths, which are
    frequently absent on macOS (the python.org framework build needs
    `Install Certificates.command`, and PyInstaller-frozen apps may not ship a
    default cert.pem). When they're missing, every HTTPS fetch dies with
    `CERTIFICATE_VERIFY_FAILED` and portraits never load. The app already
    bundles certifi, so we use it explicitly. Cached (and built once) because
    create_default_context is not free and workers call this concurrently.
    Falls back to the default context if certifi is unavailable.
    """
    global _ssl_ctx
    if _ssl_ctx is None:
        with _ssl_ctx_lock:
            if _ssl_ctx is None:
                try:
                    import certifi
                    _ssl_ctx = ssl.create_default_context(cafile=certifi.where())
                except Exception:
                    _ssl_ctx = ssl.create_default_context()
    return _ssl_ctx


_TTL_SECONDS = 24 * 60 * 60
_MAX_WORKERS = 3
_REQUEST_SIZE = 512
_URL = (
    "https://rendition.toontownrewritten.com/render/{dna}/{pose}/"
    f"{_REQUEST_SIZE}x{_REQUEST_SIZE}.png"
)

# ── Download primitive for the per-toon render cache ─────────────────────
# Pure function, no cache logic, no Qt. The old launcher still reads the
# flat cache through RenditionPoseFetcher. New code uses utils.render_prefetcher.

BREAKER_KINDS = frozenset({"timeout", "server", "other"})
# Only these responses say the requested pose/outfit is unavailable.
# Access blocks, rate limits and unknown statuses can clear on a later try.
REFUSED_STATUSES = frozenset({400, 404, 410, 422})
MAX_RETRY_AFTER_S = 24 * 60 * 60


class DownloadError(Exception):
    """A classified fetch failure. `kind` is one of timeout / server / client /
    other. Only a refused pose or invalid DNA is classified as `client`."""

    def __init__(self, kind: str, status: Optional[int] = None,
                 detail: str = "", *, retry_after_s: float = 0) -> None:
        super().__init__(f"{kind}{f' {status}' if status else ''}: {detail}")
        self.kind = kind
        self.status = status
        self.retry_after_s = retry_after_s


def _retry_after(value: Optional[str]) -> float:
    """RFC 9110 section 10.2.3. Limit clock skew or bad headers to one day."""
    if not value:
        return 0
    value = value.strip()
    if value.isascii() and value.isdecimal():
        return min(MAX_RETRY_AFTER_S, float(value))
    try:
        when = parsedate_to_datetime(value)
        if when.tzinfo is None:  # the obsolete asctime form is UTC
            when = when.replace(tzinfo=timezone.utc)
        return min(MAX_RETRY_AFTER_S, max(0, when.timestamp() - time.time()))
    except (TypeError, ValueError, OverflowError, OSError):
        return 0


def _default_opener(req, timeout, context):
    import urllib.request
    return urllib.request.urlopen(req, timeout=timeout, context=context)


def download_pose(dna: str, pose: str, timeout: float = 10.0, opener=None) -> bytes:
    """Fetch one render. Returns PNG bytes or raises DownloadError."""
    if not is_render_dna(dna):
        raise DownloadError("client", detail="Invalid toon DNA")
    import socket
    import urllib.error
    import urllib.request
    url = _URL.format(dna=dna, pose=pose)
    req = urllib.request.Request(url, headers={"User-Agent": "ToonTown MultiTool"})
    try:
        with (opener or _default_opener)(req, timeout, _ssl_context()) as resp:
            data = resp.read()
    except urllib.error.HTTPError as exc:
        kind = "client" if exc.code in REFUSED_STATUSES else "server"
        delay = _retry_after(exc.headers.get("Retry-After")) if exc.headers else 0
        raise DownloadError(kind, exc.code, str(exc), retry_after_s=delay) from exc
    except (socket.timeout, TimeoutError) as exc:
        raise DownloadError("timeout", None, str(exc)) from exc
    except (urllib.error.URLError, OSError) as exc:
        raise DownloadError("other", None, str(exc)) from exc
    if not data:
        raise DownloadError("server", None, "empty body")
    return bytes(data)


class RenditionPoseFetcher(QObject):
    """Singleton: shared disk cache + bounded thread pool across all callers.
    Used by the old launcher's tiles until cut-over."""

    # Public signal: GUI-thread payload, ready-to-use QPixmap (or None on
    # failure). Internal _bytes_ready private signal stays inside this class.
    pose_ready = Signal(str, str, object)  # (dna, pose, QPixmap | None)
    # Private signal: worker thread emits bytes (no Qt object construction
    # on the worker side - see paint-race postmortem). The GUI-thread slot
    # decodes to QPixmap then re-emits the public pose_ready.
    _bytes_ready = Signal(str, str, object)  # (dna, pose, bytes | None)

    _instance: Optional["RenditionPoseFetcher"] = None
    _instance_lock = threading.Lock()

    @classmethod
    def instance(cls) -> "RenditionPoseFetcher":
        # Double-checked locking: matches utils/game_registry.py:43-57.
        if cls._instance is None:
            with cls._instance_lock:
                if cls._instance is None:
                    cls._instance = cls()
        return cls._instance

    def __init__(self) -> None:
        super().__init__()
        self._executor = ThreadPoolExecutor(max_workers=_MAX_WORKERS)
        from utils.build_flavor import config_dir as _config_dir
        self._cache_dir = os.path.join(_config_dir(), "rendition_cache")
        os.makedirs(self._cache_dir, exist_ok=True)
        try:
            os.chmod(self._cache_dir, 0o700)
        except OSError:
            pass
        self._cleanup_legacy_cache()
        self._bytes_ready.connect(self._on_bytes_ready)

    def cache_dir(self) -> str:
        return self._cache_dir

    def _cleanup_legacy_cache(self) -> None:
        """Remove old-format cache entries (pre-size-suffix). New format
        is <dna>__<pose>__<size>.png (two `__` separators); old format
        is <dna>__<pose>.png (one). Runs once per process from __init__.
        Touches only our own cache dir; failures are non-fatal."""
        try:
            names = os.listdir(self._cache_dir)
        except OSError:
            return
        for name in names:
            if not name.endswith(".png"):
                continue
            stem = name[:-4]
            if stem.count("__") == 1:
                try:
                    os.remove(os.path.join(self._cache_dir, name))
                except OSError:
                    pass

    # -- Disk cache ----------------------------------------------------------

    def _path_for(self, dna: str, pose: str) -> str:
        if not is_render_dna(dna):
            raise ValueError("Invalid toon DNA")
        return os.path.join(
            self._cache_dir, f"{dna}__{pose}__{_REQUEST_SIZE}.png"
        )

    def cached_pixmap(self, dna: str, pose: str) -> Optional[QPixmap]:
        """Sync read. Returns pixmap if disk entry exists AND is fresh.
        None for missing, stale (mtime older than TTL), or unreadable."""
        if not is_render_dna(dna):
            return None
        path = self._path_for(dna, pose)
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return None
        import time as _time
        if _time.time() - mtime > _TTL_SECONDS:
            return None
        pm = QPixmap(path)
        return pm if not pm.isNull() else None

    # -- Async request -------------------------------------------------------

    def request(self, dna: str, pose: str) -> None:
        """Async. If disk cache is fresh, emits pose_ready immediately
        (via QTimer.singleShot(0) so receivers see a consistent
        GUI-thread firing). Otherwise queues a worker that fetches the
        PNG, writes it to disk, and emits via the private signal."""
        from PySide6.QtCore import QTimer
        if not is_render_dna(dna) or not pose:
            QTimer.singleShot(0, lambda d=dna, p=pose: self.pose_ready.emit(d, p, None))
            return
        cached = self.cached_pixmap(dna, pose)
        if cached is not None:
            QTimer.singleShot(
                0, lambda d=dna, p=pose, pm=cached: self.pose_ready.emit(d, p, pm)
            )
            return
        self._executor.submit(self._fetch_worker, dna, pose)

    def _fetch_worker(self, dna: str, pose: str) -> None:
        """Runs on a pool thread. NO Qt object construction here -
        bytes only. The GUI-thread slot decodes."""
        if not is_render_dna(dna):
            self._bytes_ready.emit(dna, pose, None)
            return
        import urllib.request
        url = _URL.format(dna=dna, pose=pose)
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "ToonTown MultiTool"}
            )
            with urllib.request.urlopen(req, timeout=10, context=_ssl_context()) as resp:
                data = resp.read()
        except Exception as exc:
            # Surface the cause instead of failing silently: a bare swallow here
            # hid a CERTIFICATE_VERIFY_FAILED for ages (see _ssl_context).
            print(f"[Rendition] fetch failed for {dna}/{pose}: "
                  f"{type(exc).__name__}: {exc}")
            self._bytes_ready.emit(dna, pose, None)
            return
        # Write to disk before signaling so a same-thread reader sees the
        # bytes. Failure to write is non-fatal (we still emit the bytes).
        try:
            with open(self._path_for(dna, pose), "wb") as f:
                f.write(data)
        except OSError:
            pass
        self._bytes_ready.emit(dna, pose, data)

    def _on_bytes_ready(self, dna: str, pose: str, data) -> None:
        """GUI thread. Decode bytes -> QImage -> QPixmap, then emit public."""
        if data is None:
            self.pose_ready.emit(dna, pose, None)
            return
        img = QImage()
        if not img.loadFromData(bytes(data), "PNG"):
            self.pose_ready.emit(dna, pose, None)
            return
        pm = QPixmap.fromImage(img)
        self.pose_ready.emit(dna, pose, pm if not pm.isNull() else None)

    # -- Invalidate ----------------------------------------------------------

    def invalidate_dna(self, dna: str) -> None:
        """Remove all cache entries for `dna`. Called from the refresh
        button in the Toon section."""
        if not is_render_dna(dna):
            return
        prefix = f"{dna}__"
        try:
            for name in os.listdir(self._cache_dir):
                if name.startswith(prefix):
                    try:
                        os.remove(os.path.join(self._cache_dir, name))
                    except OSError:
                        pass
        except OSError:
            pass
