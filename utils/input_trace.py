"""Env-gated diagnostic trace for the input / movement-grabber pipeline.

Enable by setting TTMT_INPUT_TRACE=1 before launching the app. One line per
event is appended to TTMT_INPUT_TRACE_FILE (default /tmp/ttmt-input-trace.log),
each tagged with a millisecond timestamp. Completely inert when the env var is
unset (the module-level flag short-circuits) and never raises.

Never on in a process that runs as administrator, wherever the switch came
from (this start, the user's registry environment): its key hook sees keys
a normal program cannot, and the file is where a normal program said.

This exists to capture an actual runtime event trace at the grabber and
InputService boundaries when a bug cannot be reproduced from code alone.
"""
from __future__ import annotations

import os
import sys
import time


def _runs_as_administrator() -> bool:
    """Windows: elevated, or a level that cannot be read."""
    if sys.platform != "win32":
        return False
    try:
        from utils.game_start import running_elevated
        return running_elevated()
    except Exception:                                       # noqa: BLE001
        return True


REQUESTED = bool(os.environ.get("TTMT_INPUT_TRACE"))
ENABLED = REQUESTED and not _runs_as_administrator()
IGNORED_LINE = ("[Elevation] key trace off: MultiTool runs as administrator "
                "(TTMT_INPUT_TRACE ignored)")
IGNORED = REQUESTED and not ENABLED
_PATH = os.environ.get("TTMT_INPUT_TRACE_FILE", "/tmp/ttmt-input-trace.log")
_t0 = time.monotonic()


def trace(tag: str, msg: str) -> None:
    """Append one trace line. No-op unless TTMT_INPUT_TRACE is set."""
    if not ENABLED:
        return
    try:
        line = f"{(time.monotonic() - _t0) * 1000:10.1f}ms [{tag}] {msg}\n"
        with open(_PATH, "a") as f:
            f.write(line)
    except Exception:
        pass
