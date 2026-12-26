"""Widgets read `portrait_for` for the displayed pose and hint, or
`pixmap_for` for pixels alone. Both read synchronously from disk with a
small decoded-pixmap LRU. Consumers repaint on `render_landed` (their pose)
and `set_promoted` (always). `tier == "previous"` means the toon's last
complete look is being shown while a newer outfit downloads -- the user's
notion, which the facade owns; the store's tier only names the slot served."""
from __future__ import annotations

import os
import threading
from collections import OrderedDict
from dataclasses import dataclass
from typing import Iterable, Optional

from PySide6.QtCore import QObject
from PySide6.QtGui import QImage, QPixmap

from utils.toon_poses import POSE_LABELS
from utils.render_prefetcher import RenderPrefetcher
from utils.toon_render_store import (
    AccountToon, ExtraToon, LivePortrait, RenderName, ToonRenderStore, toon_name,
)
from utils.ttr_dna import is_render_dna

PREVIOUS_LOOK_TOOLTIP = "Showing previous look — new render pending."
# A silhouette that persists: the toon has been discovered and asked for, but
# the render origin has not produced this outfit yet (2026-09-22: it takes
# anywhere from tens of seconds to never). The prefetcher keeps probing.
AWAITING_RENDER_TOOLTIP = "The render service hasn't drawn {name} yet — retrying in the background."
_LRU_MAX = 64


@dataclass(frozen=True)
class Portrait:
    """The art to display. A refused selection can have art for the preview
    but must never use that art as its own thumbnail."""
    pixmap: Optional[QPixmap]
    tier: Optional[str]
    pose: Optional[str]
    refused: bool

    @property
    def hint(self) -> str:
        if self.refused:
            hint = "This pose isn't available for this outfit."
            if self.pose:
                hint += f" Showing {POSE_LABELS.get(self.pose, self.pose)}."
            return hint
        return PREVIOUS_LOOK_TOOLTIP if self.tier == "previous" else ""


def _on_breaker_changed(is_open: bool) -> None:
    print(f"[ToonRenders] breaker {'open' if is_open else 'closed'}")


def make_default(cache_root: str) -> "ToonRenders":
    """The production facade. Prints its startup stamp so a live validation
    can begin by confirming which code path -- and which cache root -- is
    running, and stamps every breaker transition the same way."""
    store = ToonRenderStore(cache_root)
    pf = RenderPrefetcher(store)
    print(f"[ToonRenders] cache root {cache_root}")
    pf.breaker_changed.connect(_on_breaker_changed)
    return ToonRenders(store, pf)


class ToonRenders(QObject):
    _instance: Optional["ToonRenders"] = None
    _lock = threading.Lock()

    def __init__(self, store: ToonRenderStore, prefetcher: RenderPrefetcher,
                 parent=None) -> None:
        super().__init__(parent)
        self.store = store
        self.prefetcher = prefetcher
        self.render_landed = prefetcher.render_landed
        self.set_promoted = prefetcher.set_promoted
        self.breaker_changed = prefetcher.breaker_changed
        self._lru: "OrderedDict[str, QPixmap]" = OrderedDict()
        # Landing a pose never clears the LRU: a render is a pure function of its
        # DNA, a file at a given path is written once, and the only path ever
        # rewritten is a current set's file after invalidate() -- which already
        # clears the LRU below.
        prefetcher.set_promoted.connect(lambda g, n: self._lru.clear())
        # discovered() fires on every poll tick for every game window (every
        # few seconds, forever) with the same (game, name, dna); memoise so a
        # repeat costs nothing beyond a dict lookup instead of a manifest read.
        self._seen: dict[tuple[str, RenderName], str] = {}
        self._owners: dict[tuple[str, str], set[AccountToon]] = {}
        self._namesakes: set[tuple[str, str]] = set()

    # ── singleton ─────────────────────────────────────────────────────────

    @classmethod
    def instance(cls) -> "ToonRenders":
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    from utils.build_flavor import config_dir
                    cls._instance = make_default(os.path.join(config_dir(), "rendition_cache"))
        return cls._instance

    @classmethod
    def install_for_tests(cls, obj: Optional["ToonRenders"]) -> None:
        cls._instance = obj

    # ── consumer API ──────────────────────────────────────────────────────

    def _register(self, game: str, name: str, account_id: str) -> AccountToon:
        owner = AccountToon(name, account_id)
        self._owners.setdefault((game, name), set()).add(owner)
        return owner

    def _reader(self, game: str, name: str | LivePortrait, account_id: str) -> Optional[RenderName]:
        """Only settings and a confirmed launch establish an account's identity.
        Until all surfaces carry an id, a name-only reader can share a unique
        account's art. Never select between two owners by iteration order."""
        if isinstance(name, LivePortrait):
            return name.identity if name.game == game and is_render_dna(name.dna) else None
        if account_id:
            return AccountToon(name, account_id)
        if (game, name) in self._namesakes:
            return None
        owners = self._owners.get((game, name))
        if not owners:
            return name
        if len(owners) == 1 and (game, name) not in self._seen:
            return next(iter(owners))
        return None

    def pixmap_for(self, game: str, name: str | LivePortrait, pose: str, *,
                   account_id: str = "") -> Optional[tuple[QPixmap, str]]:
        """For displays that need only the picture and cache tier."""
        hit = self.portrait_for(game, name, pose, account_id=account_id)
        if hit and hit.pixmap is not None and hit.tier is not None:
            return hit.pixmap, hit.tier
        return None

    def portrait_for(self, game: str, name: str | LivePortrait, pose: str, *,
                     account_id: str = "") -> Optional[Portrait]:
        """A repairable miss returns None. A refusal is a result even if the
        only safe display is the silhouette. Never request a refused pose."""
        identity = self._reader(game, name, account_id)
        if identity is None:
            return None
        live = name if isinstance(name, LivePortrait) else None
        for path, tier, shown in self.store.render_options(game, identity, pose, live=live):
            if path is None or shown is None:
                return Portrait(None, None, None, True)
            pm = self._decode(path)
            if pm is None:
                self.prefetcher.want(game, identity, shown)
                continue
            # A pending candidate makes the whole current set a temporary
            # previous look. It never changes which file a tile represents.
            if tier == "current" and self.store.candidate_dna(game, identity):
                tier = "previous"
            return Portrait(pm, tier, shown, shown != pose)
        self.prefetcher.want(game, identity, pose)
        return None

    def _decode(self, path: str) -> Optional[QPixmap]:
        pm = self._lru.get(path)
        if pm is None:
            # QPixmap(path) consults Qt's own name+mtime+size decode cache, which
            # can serve stale pixels after invalidate() rewrites this same path
            # within the same wall-clock second; QImage has no such cache.
            img = QImage(path)
            pm = QPixmap.fromImage(img)
            if pm.isNull():
                # Signature passed but the decoder did not: treat as missing so
                # the prefetcher fetches it again rather than serving a blank.
                try:
                    os.remove(path)
                except OSError:
                    pass
                return None
            self._lru[path] = pm
            if len(self._lru) > _LRU_MAX:
                self._lru.popitem(last=False)
        else:
            self._lru.move_to_end(path)
        return pm

    def awaiting_render(self, game: str, name: str | LivePortrait, *, account_id: str = "") -> bool:
        """True while the toon's newest outfit is known but nothing of it has
        landed: a consumer with no picture can say so instead of staying mute."""
        identity = self._reader(game, name, account_id)
        if identity is None:
            return False
        dna = self.store.candidate_dna(game, identity)
        return bool(dna) and len(self.store.missing_poses(game, identity, dna)) == len(self.store.poses)

    def want(self, game: str, name: str, pose: str) -> None:
        identity = self._reader(game, name, "")
        if identity is not None:
            self.prefetcher.want(game, identity, pose)

    def discovered(self, game: str, name: str | ExtraToon, dna: str, *, account_id: str = "") -> None:
        if not name or not is_render_dna(dna):
            return
        if isinstance(name, ExtraToon):
            self._namesakes.add((game, name.name))
            identity = name
        else:
            identity = self._register(game, name, account_id) if account_id else name
        key = (game, identity)
        if self._seen.get(key) == dna:
            return
        self._seen[key] = dna
        self.prefetcher.discovered(game, identity, dna)

    def sweep(self, toons: Iterable[tuple[str, RenderName, str]]) -> None:
        self.prefetcher.sweep(toons)

    def invalidate(self, game: str, name: str) -> None:
        # Not cleared here: the prefetcher re-queues the invalidated DNA
        # itself, so a later identical discovered() call has nothing to add.
        identity = self._reader(game, name, "")
        if identity is not None:
            self._lru.clear()
            self.prefetcher.invalidate(game, identity)

    # ── startup ───────────────────────────────────────────────────────────

    def _remembered(self, settings_manager) -> list[tuple[str, AccountToon, str]]:
        from utils.recent_toons import RecentToonsStore
        return [(rec.game, self._register(rec.game, rec.toon_name, aid), rec.dna)
                for aid, rec in RecentToonsStore(settings_manager).all_records()
                if isinstance(aid, str) and aid and is_render_dna(rec.dna)]

    def import_once(self, settings_manager, flat_dir: str) -> int:
        """First run only: copy remembered toons' renders out of the legacy
        flat cache. A marker file makes it idempotent. The store promotes
        silently, so every toon the import copied at least one pose for is
        announced here as `set_promoted` -- not only the promoted ones: a
        partial set is served too (tier "candidate") and a card mounted
        before this warm would otherwise keep its silhouette until something
        else rebuilt it. Returns the number of renders copied."""
        remembered = self._remembered(settings_manager)
        # The old import marker covers flat PNGs only. Even on an upgrade
        # with that marker, seed matched outfits before the first frame.
        for game, identity, dna in remembered:
            if self.store.target_dna(game, identity) is None:
                self.store.note_dna(game, identity, dna)
                self.store.promote_if_complete(game, identity)
        marker = os.path.join(self.store.toons_root(), ".imported")
        if os.path.exists(marker):
            print("[ToonRenders] import skipped (marker present)")
            return 0
        per_toon = self.store.import_flat_cache(flat_dir, remembered)
        try:
            os.makedirs(os.path.dirname(marker), exist_ok=True)
            with open(marker, "w") as f:
                f.write("1\n")
        except OSError:
            pass
        n = sum(per_toon.values())
        print(f"[ToonRenders] imported {n} renders for {len(per_toon)} toons")
        for game, name in dict.fromkeys((g, toon_name(n)) for g, n in per_toon):
            self.prefetcher.set_promoted.emit(game, name)
        return n

    def sweep_remembered(self, settings_manager) -> int:
        """Fill gaps for every remembered toon -- except one the capture hook
        has already reported this session. Discovery already queued those.
        Across restarts the sweep resumes the cache's last known outfit,
        using the account's saved DNA only to seed an unknown toon."""
        toons = [t for t in self._remembered(settings_manager)
                 if (t[0], t[1]) not in self._seen]
        print(f"[ToonRenders] sweeping {len(toons)} remembered toons")
        self.sweep(toons)
        return len(toons)
