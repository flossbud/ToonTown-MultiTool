"""Which toon the updater shows (updater handoff, section 5): the toon this
PC last played, waving, or the bundled default.

Everything here only reads, and every step may find its file missing or
malformed; each miss ends at the default toon with the reason, which goes
into the window's stamp:

1. settings.json in the app's config dir, key ``recent_toons`` (the v2 shape
   utils/recent_toons.py writes). The last toon is the one with the newest
   ``played_at`` across every account: the extras chooser's rule
   (utils/extras/flow.last_played_toon). ``played_at`` is stamped when the
   app saw the toon in a game; records older than the stamp have none.
2. The app's render cache: the per-toon store (utils/toon_render_store.py,
   whose readers create nothing on disk), then the legacy flat file
   ``<dna>__waving__512.png``.
3. The render service, once, with a short timeout. Never written to the
   cache: the updater leaves the app's files as it found them.

Standard library only (plus the store module, which is plain Python): the
updater is a lean program of its own.
"""
from __future__ import annotations

import json
import os
import re
import urllib.request
from dataclasses import dataclass

RENDER_URL = "https://rendition.toontownrewritten.com/render/{dna}/waving/512x512.png"
FETCH_TIMEOUT_S = 2.0
POSE = "waving"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_PNG_BYTES = 8 * 1024 * 1024
_DNA_RE = re.compile(r"^[0-9a-fA-F]{8,256}$")

# Why the default toon stands in (the stamp's default:<why>).
NOT_INSTALLED = "not-installed"
NO_CONFIG = "no-config"
NO_TOON = "no-toon"
CC_TOON = "cc-toon"
NO_DNA = "no-dna"
FETCH_FAILED = "fetch-failed"
TIMEOUT = "timeout"
BAD_IMAGE = "bad-image"


@dataclass(frozen=True)
class LastToon:
    name: str
    game: str
    dna: str


@dataclass(frozen=True)
class ToonPick:
    """``data`` is the render's PNG bytes; empty for the default toon."""

    source: str                 # "cached" | "fetched" | "default"
    reason: str = ""            # why the default stands in
    data: bytes = b""
    toon: LastToon | None = None

    @property
    def stamp(self) -> str:
        return f"default:{self.reason}" if self.source == "default" else self.source


def default(reason: str, toon: LastToon | None = None) -> ToonPick:
    return ToonPick("default", reason, b"", toon)


def read_settings(config_dir: str) -> dict | None:
    """settings.json as a dict; None when it is missing, unreadable or not
    a JSON object."""
    try:
        with open(os.path.join(config_dir, "settings.json"), "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


def last_toon(settings: dict) -> LastToon | None:
    """The record with the newest played_at across every account."""
    doc = settings.get("recent_toons")
    if not isinstance(doc, dict) or doc.get("_v") != 2:
        return None
    accounts = doc.get("accounts")
    if not isinstance(accounts, dict):
        return None
    best, best_at = None, None
    for account in accounts.values():
        toons = account.get("toons") if isinstance(account, dict) else None
        if not isinstance(toons, list):
            continue
        for rec in toons:
            if not isinstance(rec, dict):
                continue
            name, game, at = rec.get("toon_name"), rec.get("game"), rec.get("played_at")
            if not isinstance(name, str) or not name or game not in ("ttr", "cc"):
                continue
            if not isinstance(at, (int, float)) or isinstance(at, bool):
                continue
            if best_at is None or at > best_at:
                dna = rec.get("dna")
                best = LastToon(name, game, dna if isinstance(dna, str) else "")
                best_at = at
    return best


def valid_png(data: bytes) -> bool:
    return 0 < len(data) <= MAX_PNG_BYTES and data.startswith(PNG_SIGNATURE)


def _read_png(path: str) -> bytes:
    try:
        with open(path, "rb") as fh:
            data = fh.read(MAX_PNG_BYTES + 1)
    except OSError:
        return b""
    return data if valid_png(data) else b""


def cached_render(config_dir: str, toon: LastToon) -> bytes:
    """The waving render the app has on disk for ``toon``, or b""."""
    root = os.path.join(config_dir, "rendition_cache")
    try:
        from utils.toon_render_store import ToonRenderStore
        hit = ToonRenderStore(root, poses=(POSE,)).lookup(toon.game, toon.name, POSE)
    except Exception:  # noqa: BLE001 (a malformed manifest: try the old file)
        hit = None
    if hit is not None:
        data = _read_png(hit[0])
        if data:
            return data
    if toon.dna and _DNA_RE.match(toon.dna):
        return _read_png(os.path.join(root, f"{toon.dna}__{POSE}__512.png"))
    return b""


def fetch_render(dna: str, timeout: float = FETCH_TIMEOUT_S, opener=None) -> tuple[bytes, str]:
    """(PNG bytes, "") from the render service, or (b"", reason)."""
    url = RENDER_URL.format(dna=dna)
    request = urllib.request.Request(url, headers={"User-Agent": "ToonTownMultiTool-Updater"})
    try:
        with (opener or urllib.request.urlopen)(request, timeout=timeout) as response:
            data = response.read(MAX_PNG_BYTES + 1)
    except TimeoutError:
        return b"", TIMEOUT
    except Exception as error:  # noqa: BLE001
        text = str(getattr(error, "reason", error)).lower()
        return b"", TIMEOUT if "timed out" in text else FETCH_FAILED
    return (data, "") if valid_png(data) else (b"", BAD_IMAGE)


def pick(config_dir: str, *, network: bool = True, fetch=fetch_render) -> ToonPick:
    """Section 5, in order. Blocking (the fetch): run it off the GUI thread."""
    settings = read_settings(config_dir) if config_dir else None
    if settings is None:
        return default(NO_CONFIG)
    toon = last_toon(settings)
    if toon is None:
        return default(NO_TOON)
    if toon.game != "ttr":
        return default(CC_TOON, toon)
    data = cached_render(config_dir, toon)
    if data:
        return ToonPick("cached", "", data, toon)
    if not toon.dna or not _DNA_RE.match(toon.dna):
        return default(NO_DNA, toon)
    if not network:
        return default(FETCH_FAILED, toon)
    data, reason = fetch(toon.dna)
    if data:
        return ToonPick("fetched", "", data, toon)
    return default(reason or FETCH_FAILED, toon)
