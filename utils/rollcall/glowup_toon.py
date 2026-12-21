"""Which toon the updater shows (updater handoff, section 5): the toon this
PC last played, waving where available, or the bundled default.

Everything here only reads, and every step may find its file missing or
malformed; each miss ends at the default toon with the reason, which goes
into the window's stamp:

1. settings.json in the app's config dir, keys ``recent_toons`` and
   ``recent_launches``, through utils/last_toon.py: the one rule the extras
   chooser's host toon uses too (the newest played_at; for a config last
   written by 0.8.0-alpha.2, the orders it kept; then the first account's
   main toon). The stamp says which rule chose
   (``pick=played_at|legacy-order|primary``).
2. The app's render cache, read only. Look in the selected account first.
   Only an unambiguous name with no account entry may use the old name
   folder. The last local option is the outfit-specific flat file
   ``<dna>__waving__512.png``. If Rendition refused waving, stay within
   that outfit or show the default. Skip both the flat file and the fetch.
3. The render service, once, with a short timeout. Never written to the
   cache: the updater leaves the app's files as it found them.

Standard library only (plus the store module, which is plain Python): the
updater is a lean program of its own.
"""
from __future__ import annotations

import json
import os
import urllib.request
from dataclasses import dataclass, field

from utils import last_toon as _last
from utils.toon_poses import POSE_NAMES
from utils.toon_render_store import AccountToon
from utils.ttr_dna import is_render_dna

RENDER_URL = "https://rendition.toontownrewritten.com/render/{dna}/waving/512x512.png"
FETCH_TIMEOUT_S = 2.0
POSE = "waving"
# The welcome prefers Cake topper to Crying if Waving is unavailable.
WELCOME_POSES = ("cake-topper",) + tuple(p for p in POSE_NAMES if p != "cake-topper")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_PNG_BYTES = 8 * 1024 * 1024

# Which rule chose the toon (the stamp's pick=<rule>).
PICK_PLAYED_AT = _last.PLAYED_AT
PICK_LEGACY_ORDER = _last.LEGACY_ORDER
PICK_PRIMARY = _last.PRIMARY

# Why the default toon stands in (the stamp's default:<why>).
NOT_INSTALLED = "not-installed"
NO_CONFIG = "no-config"
NO_TOON = "no-toon"
CC_TOON = "cc-toon"
NO_DNA = "no-dna"
POSE_UNAVAILABLE = "pose-unavailable"
FETCH_FAILED = "fetch-failed"
TIMEOUT = "timeout"
BAD_IMAGE = "bad-image"


@dataclass(frozen=True)
class LastToon:
    name: str
    game: str
    dna: str
    owner: AccountToon | None = field(default=None, repr=False)
    shared_name: bool = False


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


def choose(settings: dict) -> tuple[LastToon | None, str]:
    """(the last toon, the rule that chose it), or (None, "")."""
    found = _last.pick(settings.get("recent_toons"), settings.get("recent_launches"))
    if found is None:
        return None, ""
    account_id, rec, rule = found
    name, game, dna = rec["toon_name"], rec["game"], rec.get("dna")
    owner = AccountToon(name, account_id) if isinstance(account_id, str) and account_id else None
    shared = any(
        other["game"] == game and other["toon_name"] == name
        for aid, account in settings["recent_toons"]["accounts"].items()
        if aid != account_id
        for other in _last.records(account)
    )
    return LastToon(name, game, dna if isinstance(dna, str) else "", owner, shared), rule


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


def cached_render(config_dir: str, toon: LastToon) -> bytes | None:
    """Cached art, b"" for a miss, or None for a refusal with no substitute."""
    root = os.path.join(config_dir, "rendition_cache")
    try:
        from utils.toon_render_store import ToonRenderStore
        store = ToonRenderStore(root, poses=WELCOME_POSES)
        identity = toon.owner
        if identity is None or not store.has_entry(toon.game, identity):
            identity = None if toon.shared_name else toon.name
        if identity is not None:
            for path, _tier, _shown in store.render_options(toon.game, identity, POSE):
                if path is None:
                    return None
                data = _read_png(path)
                if data:
                    return data
    except Exception:  # noqa: BLE001 (a malformed manifest: try the old file)
        pass
    if is_render_dna(toon.dna):
        return _read_png(os.path.join(root, f"{toon.dna}__{POSE}__512.png"))
    return b""


def fetch_render(dna: str, timeout: float = FETCH_TIMEOUT_S, opener=None) -> tuple[bytes, str]:
    """(PNG bytes, "") from the render service, or (b"", reason)."""
    if not is_render_dna(dna):
        return b"", NO_DNA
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
    if data is None:
        return default(POSE_UNAVAILABLE, toon, rule)
    if data:
        return ToonPick("cached", "", data, toon, rule)
    if not is_render_dna(toon.dna):
        return default(NO_DNA, toon, rule)
    if not network:
        return default(FETCH_FAILED, toon, rule)
    data, reason = fetch(toon.dna)
    if data:
        return ToonPick("fetched", "", data, toon, rule)
    return default(reason or FETCH_FAILED, toon, rule)
