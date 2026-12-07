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
   When no record anywhere has one (a config last written by 0.8.0-alpha.2,
   the public release most players update from), the order alpha.2 kept
   stands in, in this order:
   - legacy-order: ``recent_launches`` lists accounts last launched first,
     and each account's toons are kept last seen first; the first toon of
     the most recently launched account that has one.
   - primary: no launch order to go by: the first account's main toon
     (its ``primary``), else that account's last seen toon.
   The stamp says which rule chose (``pick=played_at|legacy-order|primary``).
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

# Which rule chose the toon (the stamp's pick=<rule>).
PICK_PLAYED_AT = "played_at"
PICK_LEGACY_ORDER = "legacy-order"
PICK_PRIMARY = "primary"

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
    rule: str = ""              # which rule chose ``toon`` (PICK_*)

    @property
    def stamp(self) -> str:
        base = f"default:{self.reason}" if self.source == "default" else self.source
        return f"{base} pick={self.rule}" if self.rule else base


def default(reason: str, toon: LastToon | None = None, rule: str = "") -> ToonPick:
    return ToonPick("default", reason, b"", toon, rule)


def read_settings(config_dir: str) -> dict | None:
    """settings.json as a dict; None when it is missing, unreadable or not
    a JSON object."""
    try:
        with open(os.path.join(config_dir, "settings.json"), "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _records(account) -> list:
    """An account's well-formed toon records, in the order they are kept."""
    toons = account.get("toons") if isinstance(account, dict) else None
    if not isinstance(toons, list):
        return []
    return [rec for rec in toons
            if isinstance(rec, dict) and isinstance(rec.get("toon_name"), str)
            and rec["toon_name"] and rec.get("game") in ("ttr", "cc")]


def _toon(rec: dict) -> LastToon:
    dna = rec.get("dna")
    return LastToon(rec["toon_name"], rec["game"], dna if isinstance(dna, str) else "")


def _played_at(rec: dict):
    at = rec.get("played_at")
    return at if isinstance(at, (int, float)) and not isinstance(at, bool) else None


def choose(settings: dict) -> tuple[LastToon | None, str]:
    """(the last toon, the rule that chose it), or (None, "")."""
    doc = settings.get("recent_toons")
    if not isinstance(doc, dict) or doc.get("_v") != 2:
        return None, ""
    accounts = doc.get("accounts")
    if not isinstance(accounts, dict):
        return None, ""
    best, best_at = None, None
    for account in accounts.values():
        for rec in _records(account):
            at = _played_at(rec)
            if at is not None and (best_at is None or at > best_at):
                best, best_at = rec, at
    if best is not None:
        return _toon(best), PICK_PLAYED_AT
    # No record has played_at: the orders 0.8.0-alpha.2 kept.
    launches = settings.get("recent_launches")
    if isinstance(launches, list):
        for account_id in launches:
            if not isinstance(account_id, str):
                continue
            records = _records(accounts.get(account_id))
            if records:
                return _toon(records[0]), PICK_LEGACY_ORDER
    for account in accounts.values():
        records = _records(account)
        if records:
            main = account.get("primary")
            chosen = next((r for r in records if r["toon_name"] == main), records[0])
            return _toon(chosen), PICK_PRIMARY
    return None, ""


def last_toon(settings: dict) -> LastToon | None:
    return choose(settings)[0]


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
    toon, rule = choose(settings)
    if toon is None:
        return default(NO_TOON)
    if toon.game != "ttr":
        return default(CC_TOON, toon, rule)
    data = cached_render(config_dir, toon)
    if data:
        return ToonPick("cached", "", data, toon, rule)
    if not toon.dna or not _DNA_RE.match(toon.dna):
        return default(NO_DNA, toon, rule)
    if not network:
        return default(FETCH_FAILED, toon, rule)
    data, reason = fetch(toon.dna)
    if data:
        return ToonPick("fetched", "", data, toon, rule)
    return default(reason or FETCH_FAILED, toon, rule)
