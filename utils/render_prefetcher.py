# utils/render_prefetcher.py
"""Downloads renders into the per-toon store, ahead of need.

Owns the queue, a small in-flight cap so a stalled origin cannot starve warm
work, priority (an on-screen `want` beats a speculative sweep), and a circuit
breaker: three consecutive temporary failures stop all downloads; a single
probe retries on a backoff; one success closes the breaker and drains the
queue. Store mutations and signal emissions happen on the GUI thread only —
workers hand back bytes or an error through a queued signal.
"""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from typing import Iterable, Optional

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QImage

from utils.rendition_poses import BREAKER_KINDS, REFUSED_STATUSES, DownloadError, download_pose
from utils.toon_render_store import PNG_SIGNATURE, RenderName, ToonRenderStore, toon_name
from utils.ttr_dna import is_render_dna

PRIORITY_WANT = 0
PRIORITY_DISCOVERED = 1
PRIORITY_SWEEP = 2
# A pose that already failed is worth less than any untried one: the probe
# that closes the breaker is far more likely to be a pose nobody has asked
# the origin for yet (it may be warm at the edge) than one that just hung.
PRIORITY_RETRY = 3
# The one pose sent for an outfit nobody has ever rendered (unless a consumer
# already asked for another). The origin either draws the outfit or it does
# not; one request finds out, twelve more would only hang the same way.
CANARY_POSE = "head"
BREAKER_THRESHOLD = 3
BACKOFF_S = (30, 60, 120, 300)

_Key = tuple[str, RenderName, str, str]   # game, name, dna, pose


class RenderPrefetcher(QObject):
    render_landed = Signal(str, str, str)      # game, name, pose
    set_promoted = Signal(str, str)            # game, name
    breaker_changed = Signal(bool)             # True = open (paused)
    # worker -> GUI thread. Always queued so a synchronous executor in tests
    # still delivers on processEvents, never re-entrantly inside submit().
    _result = Signal(str, object, str, str, object, object)

    def __init__(self, store: ToonRenderStore, downloader=download_pose,
                 executor=None, max_in_flight: int = 3,
                 backoff_s: tuple[int, ...] = BACKOFF_S, parent=None) -> None:
        super().__init__(parent)
        self._store = store
        self._download = downloader
        self._executor = executor or ThreadPoolExecutor(max_workers=max_in_flight)
        self._max = max_in_flight
        self._backoff = tuple(backoff_s)
        self._queue: dict[_Key, tuple[int, int]] = {}   # key -> (priority, seq)
        self._in_flight: set[_Key] = set()
        # Recheck each pre-status refusal once per process. A temporary
        # answer leaves it unconfirmed on disk for the next start.
        self._rechecked: set[_Key] = set()
        self._rechecking: set[_Key] = set()
        self._seq = 0
        self._consecutive = 0
        self._open = False
        self._backoff_i = 0
        self._probe_key: Optional[_Key] = None
        # On-screen needs for toons whose DNA is not known yet (a card mounts
        # before the hook reports the toon). Honoured at discovery.
        self._pending_wants: set[tuple[str, RenderName, str]] = set()
        # Outfits waiting on their canary: (game, name, dna) -> the priority
        # the deferred poses get once the canary lands.
        self._canaries: dict[tuple[str, RenderName, str], int] = {}
        self._probe = QTimer(self)
        self._probe.setSingleShot(True)
        self._probe.timeout.connect(self.fire_probe_now)
        self._result.connect(self._on_result, Qt.QueuedConnection)

    # ── inbound ────────────────────────────────────────────────────────────

    def discovered(self, game: str, name: RenderName, dna: str) -> None:
        if not is_render_dna(dna) or not name:
            return
        previous_target = self._store.target_dna(game, name)
        status = self._store.note_dna(game, name, dna)
        self._purge_stale(game, name)
        if status == "current" and previous_target != dna:
            # Switching back to cached art (or cancelling a pending look)
            # finishes without a download. Mounted cards still need to reload.
            self.set_promoted.emit(game, toon_name(name))
        self._enqueue_missing(game, name, dna, PRIORITY_DISCOVERED)
        self._recheck_old(game, name)

    def sweep(self, toons: Iterable[tuple[str, RenderName, str]]) -> None:
        for game, name, dna in toons:
            if not is_render_dna(dna) or not name:
                continue
            target = self._store.target_dna(game, name)
            if target is None:
                self._store.note_dna(game, name, dna)
            self._enqueue_missing(game, name, target or dna, PRIORITY_SWEEP)
            self._recheck_old(game, name)

    def _recheck_old(self, game: str, name: RenderName) -> None:
        for dna, pose in self._store.old_refusals(game, name):
            key = (game, name, dna, pose)
            if key not in self._rechecked:
                self._rechecked.add(key)
                self._rechecking.add(key)
                self._enqueue(key, PRIORITY_SWEEP)

    def want(self, game: str, name: RenderName, pose: str) -> None:
        """A consumer needs this pose on screen now: front of the queue."""
        dna = self._store.target_dna(game, name)
        if not is_render_dna(dna):
            self._pending_wants.add((game, name, pose))
            return
        if pose not in self._store.missing_poses(game, name, dna):
            return
        self._enqueue((game, name, dna, pose), PRIORITY_WANT)

    def invalidate(self, game: str, name: RenderName) -> None:
        dna = self._store.invalidate(game, name)
        self._purge_stale(game, name)
        if dna:
            self._enqueue_missing(game, name, dna, PRIORITY_WANT)

    # ── state ──────────────────────────────────────────────────────────────

    @property
    def breaker_open(self) -> bool:
        return self._open

    @property
    def pending_count(self) -> int:
        return len(self._queue)

    @property
    def in_flight_count(self) -> int:
        return len(self._in_flight)

    @property
    def probe_interval_ms(self) -> int:
        return self._probe.interval()

    # ── queue ──────────────────────────────────────────────────────────────

    def _enqueue_missing(self, game: str, name: RenderName, dna: str, priority: int) -> None:
        # A late canary can resume a refill of the fallback. Queue its
        # remaining poses without treating it as a fresh outfit selection.
        # No early return on "current": a complete set costs 13 stats here,
        # and a current set with a lost or corrupt file is refilled by the
        # sweep rather than only by an on-screen want.
        # Each enqueue pumps, so the poses a consumer is already waiting for
        # must go in first, not merely at a higher priority.
        missing = self._store.missing_poses(game, name, dna)
        if not missing:
            if self._store.candidate_dna(game, name) == dna:
                self._promote(game, name)  # last file landed before a restart
            return
        wanted = [p for p in missing if (game, name, p) in self._pending_wants]
        if len(missing) == len(self._store.poses):
            # Never rendered: nothing landed, nothing refused. Send the canary
            # (every wanted pose counts as one) and hold the rest back.
            canary = wanted or [CANARY_POSE if CANARY_POSE in missing else missing[0]]
            self._canaries[(game, name, dna)] = priority
            missing = canary
        for pose in wanted + [p for p in missing if p not in wanted]:
            if pose in wanted:
                self._pending_wants.discard((game, name, pose))
                self._enqueue((game, name, dna, pose), PRIORITY_WANT)
            else:
                self._enqueue((game, name, dna, pose), priority)

    def _live(self, game: str, name: RenderName) -> set[Optional[str]]:
        """The DNAs the store still tracks for this toon; anything else is a
        superseded outfit whose bytes must not touch disk or the manifest."""
        return {self._store.current_dna(game, name), self._store.candidate_dna(game, name)}

    def _purge_stale(self, game: str, name: RenderName) -> None:
        """Drop queued work for outfits the store no longer tracks for this toon."""
        live = self._live(game, name)
        for key in [k for k in self._queue if k[0] == game and k[1] == name and k[2] not in live]:
            if key in self._rechecking:
                if key[2:] in self._store.old_refusals(game, name):
                    continue  # the previous slot is still eligible
                self._rechecking.remove(key)
                self._rechecked.discard(key)
            del self._queue[key]
        for key in [k for k in self._canaries if k[0] == game and k[1] == name and k[2] not in live]:
            del self._canaries[key]

    def _enqueue(self, key: _Key, priority: int) -> None:
        if key in self._in_flight:
            return
        prev = self._queue.get(key)
        if prev is None:
            self._seq += 1
            self._queue[key] = (priority, self._seq)
        elif priority < prev[0]:
            self._queue[key] = (priority, prev[1])
        if priority == PRIORITY_WANT and self._open and not self._in_flight:
            # An on-screen need is the most valuable probe there is: send it
            # now rather than after the backoff. One request, bounded by user
            # actions, and it may well be warm at the edge.
            self.fire_probe_now()
            return
        self._pump()

    def _next_key(self) -> Optional[_Key]:
        if not self._queue:
            return None
        return min(self._queue, key=self._queue.__getitem__)

    def _pump(self) -> None:
        if self._open:
            return
        while len(self._in_flight) < self._max:
            key = self._next_key()
            if key is None:
                return
            self._submit(key)

    def _submit(self, key: _Key) -> None:
        self._queue.pop(key, None)
        self._in_flight.add(key)
        self._executor.submit(self._worker, *key)

    def _worker(self, game: str, name: RenderName, dna: str, pose: str) -> None:
        """Pool thread. Bytes or an error — never a Qt object, never the store."""
        try:
            data = self._download(dna, pose)
        except DownloadError as exc:
            self._result.emit(game, name, dna, pose, None, exc)
            return
        except Exception as exc:                       # noqa: BLE001
            self._result.emit(game, name, dna, pose, None,
                              DownloadError("other", None, str(exc)))
            return
        self._result.emit(game, name, dna, pose, data, None)

    # ── results (GUI thread) ───────────────────────────────────────────────

    def _on_result(self, game: str, name: RenderName, dna: str, pose: str,
                   data, err) -> None:
        key = (game, name, dna, pose)
        self._in_flight.discard(key)
        was_probe = key == self._probe_key
        self._probe_key = None
        recheck = key in self._rechecking
        self._rechecking.discard(key)
        # The outfit changed while this was out: the store already dropped the
        # set. The bytes are worthless but the origin did answer, so the
        # breaker bookkeeping below still counts the result as evidence.
        stale = not is_render_dna(dna) or dna not in self._live(game, name)
        if recheck:
            # A swap can move this pose to the other slot in flight. A
            # discarded outfit must never be recreated by a late reply.
            # An explicit refresh can also turn the same request into
            # the first download for a fresh set. Let that reply fill it.
            recheck = (dna, pose) in self._store.old_refusals(game, name)
            stale = stale and not recheck

        # Validate on the GUI thread before publishing even the file. If a
        # broken body lands, a widget can discard it and request it again
        # on every repaint, resetting the breaker on every bad response.
        if err is None and not stale and (
            not data or not data.startswith(PNG_SIGNATURE) or not QImage().loadFromData(data, "PNG")
        ):
            err = DownloadError("server", None, "body was not a decodable PNG")

        if err is None:
            if stale:
                self._consecutive = 0
                if self._open:
                    self._close_breaker()
                self._pump()
                return
            tmp = None
            try:
                path = self._store.path_for(game, name, dna, pose)
                tmp = path + ".part"
                # Atomic: a crash mid-write must not leave a truncated PNG
                # whose header still passes the store's validity check.
                with open(tmp, "wb") as f:
                    f.write(data)
                os.replace(tmp, path)
            except OSError as exc:
                try:
                    if tmp is not None:
                        os.unlink(tmp)
                except OSError:
                    pass
                err = DownloadError("other", None, f"write failed: {exc}")
            else:
                if self._store.mark_landed(game, name, dna, pose):
                    self._consecutive = 0
                    if self._open:
                        self._close_breaker()
                    self.render_landed.emit(game, toon_name(name), pose)
                    # A repaired substitute can restore a silhouette in a
                    # widget that normally listens only for its chosen pose.
                    changed = (self._store.needs_substitutes(game, name, dna)
                               or (recheck and self._store.current_dna(game, name) == dna))
                    self._promote(game, name, changed=changed)
                    deferred = self._canaries.pop((game, name, dna), None)
                    if deferred is not None:
                        # The origin draws this outfit: release the rest.
                        self._enqueue_missing(game, name, dna, deferred)
                    self._pump()
                    return
                err = DownloadError("server", None, "body was not a valid PNG")

        if err.kind not in BREAKER_KINDS and err.status in REFUSED_STATUSES:
            if not stale:
                changed = self._store.mark_failed(game, name, dna, pose)
                deferred = self._canaries.pop((game, name, dna), None)
                if deferred is not None:
                    # A refusal is an answer: the origin knows this outfit,
                    # it just will not draw this pose. Try the others.
                    self._enqueue_missing(game, name, dna, deferred)
                # A refusal may complete a candidate, or change a current
                # pose from temporarily missing to unavailable during repair.
                self._promote(game, name, changed=changed)
            self._consecutive = 0
            if self._open:
                self.fire_probe_now()               # answered ⇒ probe the next item now
            else:
                self._pump()
            return

        # A breaker event (timeout / 5xx / other): keep the work, count it.
        if not stale and not recheck:
            self._enqueue_silently(key)
        self._consecutive += 1
        if was_probe:
            self._backoff_i = min(self._backoff_i + 1, len(self._backoff) - 1)
            self._schedule_probe()
        elif not self._open and self._consecutive >= BREAKER_THRESHOLD:
            self._open_breaker()
        elif self._open:
            self._ensure_probe()                    # a straggler: nothing else will re-arm
        else:
            self._pump()

    def _promote(self, game: str, name: RenderName, *, changed: bool = False) -> None:
        """Try to promote; announce a change of served look. `promote_if_complete`
        returns False both when nothing changed and when it abandoned a dead
        (all-refused) candidate -- and the second case changes what consumers
        should show (the "previous look" tooltip no longer applies), so it is
        announced the same way as a promotion."""
        had = self._store.candidate_dna(game, name)
        promoted = self._store.promote_if_complete(game, name)
        if changed or promoted or (had and not self._store.candidate_dna(game, name)):
            self.set_promoted.emit(game, toon_name(name))

    def _enqueue_silently(self, key: _Key) -> None:
        if key not in self._queue:
            self._seq += 1
            self._queue[key] = (PRIORITY_RETRY, self._seq)  # behind every untried pose

    # ── breaker ────────────────────────────────────────────────────────────

    def _open_breaker(self) -> None:
        self._open = True
        self._backoff_i = 0
        self.breaker_changed.emit(True)
        self._schedule_probe()

    def _close_breaker(self) -> None:
        self._open = False
        self._backoff_i = 0
        self._consecutive = 0
        self._probe.stop()
        self.breaker_changed.emit(False)

    def _schedule_probe(self) -> None:
        self._probe.start(self._backoff[self._backoff_i] * 1000)

    def _ensure_probe(self) -> None:
        """Open ⇒ a probe is in flight or the timer is armed. Restores that after
        any result that is not itself the probe."""
        if self._open and self._probe_key is None and not self._probe.isActive():
            self._schedule_probe()

    def fire_probe_now(self) -> None:
        """Send exactly one queued download past the open breaker. On success
        the breaker closes and the queue drains; on failure the backoff grows."""
        self._probe.stop()
        if not self._open:
            return
        if self._in_flight:
            # A straggler is still out. Do not drop the probe on the floor —
            # re-arm at the current backoff and try again.
            self._schedule_probe()
            return
        key = self._next_key()
        if key is None:
            self._close_breaker()
            return
        self._probe_key = key
        self._submit(key)
