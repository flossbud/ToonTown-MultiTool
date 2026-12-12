"""A MultiTool that runs as administrator runs no update.

The downloaded installer sits in a folder a normal program can write, so a
copy at administrator level that checks it and then starts it leaves a gap
in which another program can swap the file (and a second check only moves
the gap). So an elevated copy neither downloads, nor deletes, nor starts an
installer: the check for updates still runs and the new version is shown,
with SHEET_LINE and no key that downloads or installs. The waiting update
installs at the next normal start.

Every door calls ``refused`` as its first statement (update_download.fetch
and discard, update_flow.discard_downloads, rollcall.handoff.
start_update_window, the classic window's UpdateRunner), so no caller can
reach a download, a delete or a start without it
(tests/test_update_elevated_runs_nothing.py reads that from the source).
A level that cannot be read counts as elevated (game_start.running_elevated).
"""
from __future__ import annotations

SHEET_LINE = "MultiTool is running as administrator. Start it normally to update."
LOG_LINE = ("[update] MultiTool runs as administrator: no update is downloaded, "
            "deleted or started (start it normally to update)")


def elevated() -> bool:
    """This process runs as administrator, or its level cannot be read
    (any failure counts as elevated)."""
    try:
        from utils.game_start import running_elevated
        return bool(running_elevated())
    except Exception:  # noqa: BLE001
        return True


def refused(what: str, *, log=print) -> bool:
    """True, with one log line naming ``what``, when this process may not
    touch an update: the caller returns at once."""
    if not elevated():
        return False
    log(f"{LOG_LINE}: {what} refused")
    return True
