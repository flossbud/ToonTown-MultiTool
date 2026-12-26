"""Per-toon render cache on disk. Pure Python: no Qt, no network, no threads.

Layout (one folder per toon, up to two complete DNA sets):

    <root>/toons/<game>/<toon-slug>[_<account-key>]/
        manifest.json
        <current-dna>/   portrait.png ... head.png
        <previous-dna>/  the last complete set, kept until a newer one is whole

A DNA becomes *current* only once every pose in the contract is on disk and
PNG-valid; until then the previous complete set keeps serving, so a
half-fetched outfit never shadows a complete one. A toon with no complete set
at all shows whichever of the candidate's poses have landed (tier
"candidate"): the 13/13 rule exists to stop a half-new outfit hiding a whole
old one, not to withhold art from a toon that has nothing else. An outfit the
origin refuses for every pose can never complete, so it is dropped rather than
left pending. Nothing expires by age: a render is a pure function of its DNA.

Readers (`lookup`, `missing_poses`, `current_dna`, `candidate_dna`) create
nothing on disk; only mutators make a toon's folder.
See docs/superpowers/specs/2026-09-21-toon-render-cache-design.md.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable, Iterator, Optional, Union

from utils.toon_poses import FULL_BODY_POSES, POSE_NAMES
from utils.ttr_dna import is_render_dna

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_MANIFEST = "manifest.json"


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "toon"


@dataclass(frozen=True, init=False)
class AccountToon:
    """Local only. The downloader gets the DNA and pose alone."""
    name: str
    key: str

    def __init__(self, name: str, account_id: str):
        if not isinstance(account_id, str) or not account_id:
            raise ValueError("Missing account id")
        object.__setattr__(self, "name", name)
        digest = hashlib.sha256(account_id.encode("utf-8", "surrogatepass")).hexdigest()
        object.__setattr__(self, "key", digest[:32])


# An unlinked game has no account. Its name alone can never equal an
# AccountToon, even if a player names a toon after an account key.
@dataclass(frozen=True)
class ExtraToon:
    """Another manual window with the same name. Only a local ordinal goes
    on disk. Reuse the folder when the window closes, never the binding."""
    name: str
    number: int

    def __post_init__(self):
        if type(self.number) is not int or self.number < 2:
            raise ValueError("Invalid manual portrait number")


RenderName = Union[str, AccountToon, ExtraToon]


@dataclass(frozen=True)
class LivePortrait:
    """One window's selection. An account has a persistent outfit history.
    A manual window can vouch only for outfits seen during its own life."""
    game: str
    identity: Optional[RenderName]
    dna: str
    fallback: Optional[str] = None


# A live lookup failed. A consumer must show the silhouette rather than
# doing a legacy name-only lookup, even with just one known account.
UNRESOLVED = LivePortrait("", None, "")


def toon_name(identity: RenderName) -> str:
    return identity if isinstance(identity, str) else identity.name


def _outfit(name: RenderName, dna: str) -> str:
    # Keep both path components bounded on Windows. The manifest keeps the
    # original DNA, and legacy paths are read with their original spelling.
    if not isinstance(name, str) and len(dna) > 34:
        return "d-" + hashlib.sha256(dna.encode("ascii")).hexdigest()[:32]
    return dna


class ToonRenderStore:
    def __init__(self, root: str, poses: Optional[tuple[str, ...]] = None) -> None:
        self._root = root
        self._poses = POSE_NAMES if poses is None else tuple(poses)
        self._warned: set[str] = set()

    # ── paths ─────────────────────────────────────────────────────────────

    @property
    def poses(self) -> tuple[str, ...]:
        return self._poses

    def toons_root(self) -> str:
        return os.path.join(self._root, "toons")

    def _resolve_dir(self, game: str, name: RenderName) -> tuple[str, Optional[dict]]:
        """Read-only: the folder this toon uses -- or would use -- and its
        manifest (None when the folder has not been made yet). Walks the
        suffix chain and creates nothing, so a reader asking about a toon it
        has never seen leaves the disk exactly as it found it."""
        base = os.path.join(self._root, "toons", game)
        slug = _slugify(toon_name(name))
        if isinstance(name, AccountToon):
            # Legacy slugs cannot contain "_". Bound the human-readable
            # part to leave room for the profile, DNA and .png.part on Windows.
            slug = f"{slug[:12]}_{name.key}"
        elif isinstance(name, ExtraToon):
            # _slugify collapses runs of hyphens, so this cannot collide
            # with a name, a slug collision suffix or an account folder.
            slug = f"{slug[:12]}--{name.number}"
        n = 1
        while True:
            d = os.path.join(base, slug if n == 1 else f"{slug}-{n}")
            m = self._read_manifest(d)
            if m is None or m.get("name") == toon_name(name):
                return d, m
            n += 1

    def toon_dir(self, game: str, name: RenderName) -> str:
        """The toon's folder, creating it and its manifest on first use.
        Mutators only; readers resolve through `_resolve_dir`.
        Slugs collide ("Blue Cat" / "blue cat"); the manifest carries the exact
        name, so a collision gets a numeric suffix rather than a shared folder."""
        d, m = self._resolve_dir(game, name)
        if m is None:
            os.makedirs(d, exist_ok=True)
            self._write_manifest(d, self._blank(game, name))
        return d

    def path_for(self, game: str, name: RenderName, dna: str, pose: str) -> str:
        if not is_render_dna(dna):
            raise ValueError("Invalid toon DNA")
        d = os.path.join(self.toon_dir(game, name), _outfit(name, dna))
        os.makedirs(d, exist_ok=True)
        return os.path.join(d, f"{pose}.png")

    # ── manifest ──────────────────────────────────────────────────────────

    @staticmethod
    def _blank(game: str, name: RenderName) -> dict:
        return {"name": toon_name(name), "game": game, "current": None, "previous": None,
                "candidate": None, "sets": {}, "updated": None}

    @staticmethod
    def _valid_sets(sets) -> bool:
        if not isinstance(sets, dict):
            return False
        for record in sets.values():
            if not isinstance(record, dict):
                return False
            if not isinstance(record.get("confirmed", []), list):
                record.pop("confirmed")
            for key in ("landed", "failed"):
                poses = record.get(key)
                if not isinstance(poses, list) or not all(isinstance(p, str) for p in poses):
                    return False
        return True

    def _read_manifest(self, d: str) -> Optional[dict]:
        try:
            with open(os.path.join(d, _MANIFEST), encoding="utf-8") as f:
                manifest = json.load(f)
            if not isinstance(manifest, dict):
                return None
            if not self._valid_sets(manifest.get("sets")):
                # Two names can share a slug. Preserve who owns the folder
                # even when its pose records have to be rebuilt.
                return self._blank(manifest.get("game"), manifest.get("name"))
            # Old cache entries also feed lookup, promotion and deletion.
            for tier in ("current", "previous", "candidate"):
                if not is_render_dna(manifest.get(tier)):
                    manifest[tier] = None
            return manifest
        except (OSError, ValueError):
            return None

    def _write_manifest(self, d: str, m: dict) -> None:
        m["updated"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        tmp = os.path.join(d, _MANIFEST + ".tmp")
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(m, f, indent=1, sort_keys=True)
            os.replace(tmp, os.path.join(d, _MANIFEST))
        except OSError as exc:
            self._warn(f"manifest write failed for {d}: {exc}")

    def _manifest(self, game: str, name: RenderName) -> tuple[str, dict]:
        """Read-only: the toon's dir and manifest (blank if none). Creates nothing."""
        d, m = self._resolve_dir(game, name)
        return d, (m or self._blank(game, name))

    def _manifest_rw(self, game: str, name: RenderName) -> tuple[str, dict]:
        """For mutators: same as `_manifest`, but the folder exists afterwards
        so the write that follows has somewhere to land."""
        d = self.toon_dir(game, name)
        return d, (self._read_manifest(d) or self._blank(game, name))

    def _warn(self, msg: str) -> None:
        if msg not in self._warned:
            self._warned.add(msg)
            print(f"[ToonRenderStore] {msg}")

    # ── file checks ───────────────────────────────────────────────────────

    def _valid_png(self, path: str) -> bool:
        """Absent is a normal state (not logged). Present-but-unreadable or
        present-but-not-a-PNG is a disk fault: logged once, read as absent."""
        try:
            with open(path, "rb") as f:
                ok = f.read(len(PNG_SIGNATURE)) == PNG_SIGNATURE
        except FileNotFoundError:
            return False
        except OSError as exc:
            self._warn(f"unreadable render {path}: {exc}")
            return False
        if not ok:
            self._warn(f"not a PNG, ignored: {path}")
        return ok

    def _set_complete(self, d: str, m: dict, name: RenderName, dna: Optional[str]) -> bool:
        """Every pose is on disk or the server refused it. At least
        one pose must actually be on disk."""
        if not dna:
            return False
        failed = set(m.get("sets", {}).get(dna, {}).get("failed", []))
        present = [self._valid_png(os.path.join(d, _outfit(name, dna), f"{p}.png")) for p in self._poses]
        return any(present) and all(
            ok or p in failed for ok, p in zip(present, self._poses))

    # ── sets ──────────────────────────────────────────────────────────────

    def has_entry(self, game: str, name: RenderName) -> bool:
        """A pending or damaged record still owns its slot, even without art."""
        folder, manifest = self._resolve_dir(game, name)
        return manifest is not None or os.path.isfile(os.path.join(folder, _MANIFEST))

    def current_dna(self, game: str, name: RenderName) -> Optional[str]:
        return self._manifest(game, name)[1].get("current")

    def candidate_dna(self, game: str, name: RenderName) -> Optional[str]:
        return self._manifest(game, name)[1].get("candidate")

    def target_dna(self, game: str, name: RenderName) -> Optional[str]:
        """The last outfit selected for this toon, even across restarts.

        A game can report a new look without being linked to a launcher
        account. Its saved account record can therefore be older than this.
        """
        _, m = self._manifest(game, name)
        return m.get("candidate") or m.get("current")

    def note_dna(self, game: str, name: RenderName, dna: str) -> str:
        """Record a freshly observed DNA. Returns "current" when nothing needs
        fetching (it already is, or it was the previous set and is swapped
        straight back), "invalid" for unusable input, else "candidate"."""
        if not is_render_dna(dna):
            return "invalid"
        d, m = self._manifest_rw(game, name)
        if dna == m.get("current"):
            # The player changed back before the new set finished. A late
            # download must no longer be able to promote that set.
            if m.get("candidate"):
                self._drop_set(d, m, name, m["candidate"])
                m["candidate"] = None
                self._write_manifest(d, m)
            return "current"
        if dna == m.get("previous") and self._set_complete(d, m, name, dna):
            # Swapping back supersedes any outfit that was mid-download too.
            self._drop_set(d, m, name, m.get("candidate"))
            m["previous"], m["current"] = m["current"], dna
            m["candidate"] = None
            self._write_manifest(d, m)
            return "current"
        if dna != m.get("candidate"):
            # An outfit that was tried and superseded before it finished would
            # otherwise sit on disk forever.
            self._drop_set(d, m, name, m.get("candidate"))
            m["candidate"] = dna
            new_outfit = dna not in m["sets"]
            rec = self._set_record(m, dna)
            if new_outfit and isinstance(name, AccountToon):
                self._seed_matching(d, rec, game, name, dna)
            self._write_manifest(d, m)
        return "candidate"

    def _seed_matching(self, d: str, rec: dict, game: str, name: AccountToon,
                       dna: str) -> None:
        """Copy only a known outfit. The old current and previous slots can
        belong to different accounts. Do not copy their order or change them."""
        old, manifest = self._manifest(game, name.name)
        source = manifest["sets"].get(dna)
        if not source:
            return
        # Copy the refusal too. It protects against showing the previous
        # outfit until the one-time recheck finishes, even during an outage.
        rec["failed"] = [p for p in self._poses if p in source["failed"]]
        rec["confirmed"] = [p for p in rec["failed"] if p in source.get("confirmed", [])]
        for pose in self._poses:
            src = os.path.join(old, dna, pose + ".png")
            if not self._valid_png(src):
                continue
            dst = os.path.join(d, _outfit(name, dna), pose + ".png")
            try:
                if not self._valid_png(dst):
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    shutil.copyfile(src, dst + ".part")
                    os.replace(dst + ".part", dst)
            except OSError as exc:
                self._warn(f"could not copy a cached portrait: {exc}")
                continue
            if pose not in rec["landed"]:
                rec["landed"].append(pose)

    @staticmethod
    def _set_record(m: dict, dna: str) -> dict:
        return m["sets"].setdefault(dna, {"landed": [], "failed": []})

    def _drop_set(self, d: str, m: dict, name: RenderName, dna: Optional[str]) -> None:
        """Delete a DNA's files unless something still references them."""
        if dna and dna not in (m.get("current"), m.get("previous")):
            shutil.rmtree(os.path.join(d, _outfit(name, dna)), ignore_errors=True)
            m["sets"].pop(dna, None)

    def mark_landed(self, game: str, name: RenderName, dna: str, pose: str) -> bool:
        if not is_render_dna(dna):
            return False
        d, m = self._manifest_rw(game, name)
        path = os.path.join(d, _outfit(name, dna), f"{pose}.png")
        if not self._valid_png(path):          # _valid_png logs the fault itself
            return False
        rec = self._set_record(m, dna)
        if pose not in rec["landed"]:
            rec["landed"].append(pose)
        if pose in rec["failed"]:
            rec["failed"].remove(pose)
        if pose in rec.get("confirmed", []):
            rec["confirmed"].remove(pose)
        self._write_manifest(d, m)
        return True

    def mark_failed(self, game: str, name: RenderName, dna: str, pose: str) -> bool:
        """True if a repair just changed the pose served for the current outfit."""
        if not is_render_dna(dna):
            return False
        d, m = self._manifest_rw(game, name)
        rec = self._set_record(m, dna)
        if pose in rec.get("confirmed", []):
            return False
        changed = pose not in rec["failed"]
        if changed:
            rec["failed"].append(pose)
        rec.setdefault("confirmed", []).append(pose)
        self._write_manifest(d, m)
        path = os.path.join(d, _outfit(name, dna), f"{pose}.png")
        return changed and dna == m["current"] and not self._valid_png(path)

    def old_refusals(self, game: str, name: RenderName) -> list[tuple[str, str]]:
        """Older builds also recorded temporary 4xx responses as refusals.
        Each pose needs its own confirmation, including in the previous set."""
        d, m = self._manifest(game, name)
        pending = []
        for dna in (m.get("current"), m.get("previous"), m.get("candidate")):
            if not dna:
                continue
            rec = m["sets"].get(dna, {})
            for pose in rec.get("failed", []):
                if (pose in self._poses and pose not in rec.get("confirmed", [])
                        and not self._valid_png(os.path.join(d, _outfit(name, dna), pose + ".png"))):
                    pending.append((dna, pose))
        return pending

    def missing_poses(self, game: str, name: RenderName, dna: str) -> list[str]:
        if not is_render_dna(dna):
            return []
        d, m = self._manifest(game, name)
        failed = set(m["sets"].get(dna, {}).get("failed", []))
        return [p for p in self._poses
                if p not in failed and not self._valid_png(os.path.join(d, _outfit(name, dna), f"{p}.png"))]

    def needs_substitutes(self, game: str, name: RenderName, dna: str) -> bool:
        """A repair to this set can change other displayed poses too."""
        _, m = self._manifest(game, name)
        return dna == m.get("current") and bool(m["sets"].get(dna, {}).get("failed"))

    def promote_if_complete(self, game: str, name: RenderName) -> bool:
        """Promote the candidate once it is complete. A candidate with nothing
        landed and every pose refused is dead -- it can never satisfy the
        >=1-landed rule -- so it is abandoned here (files and record dropped,
        candidate cleared) instead of pinning the toon on its previous look
        with no way to refresh. Returns True only on a promotion."""
        d, m = self._manifest_rw(game, name)
        cand = m.get("candidate")
        if not cand:
            return False
        rec = m.get("sets", {}).get(cand, {})
        if not rec.get("landed") and set(rec.get("failed", [])) >= set(self._poses):
            self._drop_set(d, m, name, cand)
            m["candidate"] = None
            self._write_manifest(d, m)
            self._warn(f"{game}/{toon_name(name)}: outfit {cand} refused for every pose; dropped")
            return False
        if not self._set_complete(d, m, name, cand):
            return False
        older = m.get("previous")
        m["previous"], m["current"], m["candidate"] = m.get("current"), cand, None
        self._drop_set(d, m, name, older)
        self._write_manifest(d, m)
        return True

    def lookup(self, game: str, name: RenderName, pose: str) -> Optional[tuple[str, str]]:
        """The first usable file and its slot, for consumers that need only a path."""
        for path, tier, _shown in self.render_options(game, name, pose):
            return (path, tier) if path else None
        return None

    def render_options(
        self, game: str, name: RenderName, pose: str, *,
        live: Optional[LivePortrait] = None,
    ) -> Iterator[tuple[Optional[str], str, Optional[str]]]:
        """Yield (file, slot, pose) in display order. A refusal ends with an
        explicit silhouette (no file or pose) so callers never reach across
        outfits, even if the decoder rejects every substitute."""
        d, m = self._manifest(game, name)
        # With no complete set, a partially copied outfit supplies both
        # exact poses and same-outfit substitutes during the first sweep.
        tiers = ("current", "previous") if m.get("current") or m.get("previous") else ("candidate",)
        allowed = None
        if live is not None and not isinstance(name, AccountToon):
            allowed = (live.dna, live.fallback)
            if m.get("current") not in allowed:
                # The complete outfit belongs to a previous occupant of
                # this folder. Show the new window's partial set instead.
                tiers = ("candidate",)
        for tier in tiers:
            dna = m.get(tier)
            if not dna or (allowed is not None and dna not in allowed):
                continue
            path = os.path.join(d, _outfit(name, dna), f"{pose}.png")
            if self._valid_png(path):
                yield path, tier, pose
            if tier != "previous" and pose in m["sets"].get(dna, {}).get("failed", ()):
                # Keep a standing figure standing when possible. Otherwise
                # prefer the standard portrait, then head, then other poses.
                standing = [p for p in self._poses if p in FULL_BODY_POSES] \
                    if pose in FULL_BODY_POSES else []
                for other in dict.fromkeys([*standing, "portrait", "head", *self._poses]):
                    if other == pose or other not in self._poses:
                        continue
                    path = os.path.join(d, _outfit(name, dna), f"{other}.png")
                    if self._valid_png(path):
                        yield path, tier, other
                yield None, tier, None
                return

    def invalidate(self, game: str, name: RenderName) -> Optional[str]:
        """User-initiated refresh. If a newer outfit is already on its way,
        that IS the fresh art the user wants: return its DNA so the caller can
        re-prioritise it, and touch nothing — deleting current here would send
        the toon dark if that download stalls. Otherwise drop the current
        set's files and re-queue that DNA as the candidate; previous stays
        intact as the fallback."""
        d, m = self._manifest_rw(game, name)
        cand = m.get("candidate")
        if cand and cand != m.get("current"):
            return cand
        cur = m.get("current")
        if not cur:
            return None
        shutil.rmtree(os.path.join(d, _outfit(name, cur)), ignore_errors=True)
        m["current"], m["candidate"] = None, cur
        m["sets"][cur] = {"landed": [], "failed": []}
        self._write_manifest(d, m)
        return cur

    # ── migration ─────────────────────────────────────────────────────────

    def import_flat_cache(self, flat_dir: str,
                          toons: Iterable[tuple[str, RenderName, str]]) -> dict[tuple[str, RenderName], int]:
        """One-time copy from the legacy flat layout (`<dna>__<pose>__512.png`)
        for each remembered (game, name, dna). Complete sets promote; partial
        ones become the candidate the startup sweep fills in. Sources are left
        in place — the legacy launcher still reads them until cut-over.
        Returns how many poses were copied per (game, name), for the toons
        that got at least one -- a partial set is servable too, so the caller
        announces every toon here, not just the promoted ones."""
        copied: dict[tuple[str, RenderName], int] = {}
        if not os.path.isdir(flat_dir):
            return copied
        for game, name, dna in toons:
            if not is_render_dna(dna):
                continue
            if self.target_dna(game, name) not in (None, dna):
                continue  # never change an observed outfit for a legacy file
            if self.note_dna(game, name, dna) == "current":
                continue
            for pose in self._poses:
                src = os.path.join(flat_dir, f"{dna}__{pose}__512.png")
                try:
                    dst = self.path_for(game, name, dna, pose)
                    if self._valid_png(dst) or not self._valid_png(src):
                        continue
                    shutil.copyfile(src, dst)
                except OSError as exc:
                    self._warn(f"import of {src} failed: {exc}")
                    continue
                if self.mark_landed(game, name, dna, pose):
                    copied[(game, name)] = copied.get((game, name), 0) + 1
            # Only copied sets are announced by the importer. Leave an
            # already complete candidate for the sweep to promote and signal.
            if (game, name) in copied:
                self.promote_if_complete(game, name)
        return copied
