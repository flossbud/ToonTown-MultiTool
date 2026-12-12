"""The windows the player had moved out of the layout by hand, kept across
a restart (the arranger's floating windows).

Each entry is a window id and the process that owned it, so a restart puts
a window back out of the layout only when the same game still has it: an id
the window system handed to another process, or a game that closed while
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
    """The recorded (window id, process id) pairs; [] when there is no file
    or it cannot be read."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return []
    except Exception as e:  # noqa: BLE001
        print(f"[Arrange] the hand-moved record could not be read: {e!r}", flush=True)
        return []
    out = []
    for entry in (data.get("floating") if isinstance(data, dict) else None) or []:
        try:
            wid, pid = str(entry["window"]), int(entry["process"])
        except (KeyError, TypeError, ValueError):
            continue
        if wid and pid > 0 and (wid, pid) not in out:
            out.append((wid, pid))
    return out


def save(path: str, entries) -> bool:
    """Write the pairs (atomically); False when it could not be written."""
    payload = {"version": 1,
               "floating": [{"window": str(w), "process": int(p)} for w, p in entries]}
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
