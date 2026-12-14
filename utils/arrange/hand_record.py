"""The windows the player had moved by hand, kept across a restart: the
arranger's floating windows (out of the layout) and the windows dragged to
another screen, which joined that screen's layout (their home: its id is
kept beside the window).

Each entry is a window id and the process that owned it, so a restart puts
a window back as it was only when the same game still has it: an id the
window system handed to another process, or a game that closed while
MultiTool was down, matches nothing and is dropped.

App state, not a user option: a file of its own beside toon_session.json,
never settings.json. Written when the set changes and at quit.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading

FILE_NAME = "arrange_state.json"

_lock = threading.Lock()


def default_path() -> str:
    from utils.build_flavor import config_dir
    return os.path.join(config_dir(), FILE_NAME)


def load(path: str) -> list[tuple[str, int]]:
    """The recorded floating (window id, process id) pairs; [] when there is
    no file or it cannot be read."""
    return load_all(path)[0]


def load_all(path: str) -> tuple[list[tuple[str, int]], list[tuple[str, int, str]]]:
    """(the floating (window id, process id) pairs, the homes (window id,
    process id, screen id)); empty when there is no file or it cannot be
    read. A file of version 1 has no homes."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return [], []
    except Exception as e:  # noqa: BLE001
        print(f"[Arrange] the hand-moved record could not be read: {e!r}", flush=True)
        return [], []
    if not isinstance(data, dict):
        return [], []
    floating: list[tuple[str, int]] = []
    for entry in data.get("floating") or []:
        try:
            wid, pid = str(entry["window"]), int(entry["process"])
        except (KeyError, TypeError, ValueError):
            continue
        if wid and pid > 0 and (wid, pid) not in floating:
            floating.append((wid, pid))
    homes: list[tuple[str, int, str]] = []
    for entry in data.get("homes") or []:
        try:
            wid, pid, screen = str(entry["window"]), int(entry["process"]), str(entry["screen"])
        except (KeyError, TypeError, ValueError):
            continue
        if wid and pid > 0 and screen and (wid, pid) not in floating \
                and all(h[0] != wid for h in homes):
            homes.append((wid, pid, screen))
    return floating, homes


def save(path: str, entries, homes=()) -> bool:
    """Write the floating pairs and the homes (atomically); False when it
    could not be written. Version 2: a version-1 reader takes the floating
    list and passes over the homes."""
    payload = {"version": 2,
               "floating": [{"window": str(w), "process": int(p)} for w, p in entries],
               "homes": [{"window": str(w), "process": int(p), "screen": str(sc)}
                         for w, p, sc in homes]}
    directory = os.path.dirname(path) or "."
    with _lock:
        try:
            os.makedirs(directory, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".arrange_state-", dir=directory)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(payload, f, indent=2)
                os.replace(tmp, path)
            except Exception:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
            return True
        except Exception as e:  # noqa: BLE001
            print(f"[Arrange] the hand-moved record could not be written: {e!r}", flush=True)
            return False
