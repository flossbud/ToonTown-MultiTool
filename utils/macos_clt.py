"""Find system Python without running the shim that prompts for installation."""

from __future__ import annotations

import os
import subprocess

_TOOL_ENV = {"PATH": "/usr/bin:/bin"}

# Only the administrator-installed interpreter. Even without environment
# overrides the selected Xcode bundle may be writable by the player.
_CLT_PYTHON = "/Library/Developer/CommandLineTools/usr/bin/python3"

# Single source of truth for the user-facing CLT-missing reason (consumed by the
# delivery-readiness reasons and the permissions UX). Plain prose, no em-dash.
REASON_CLT_MISSING = "Mouse click sync needs Xcode Command Line Tools"


def _path_executable(p: str | None) -> bool:
    return bool(p) and os.path.isfile(p) and os.access(p, os.X_OK)


def clt_state() -> tuple[bool, str | None, str | None]:
    """Check for Command Line Tools without launching a selector or shim."""
    if _path_executable(_CLT_PYTHON):
        return True, None, _CLT_PYTHON
    return False, REASON_CLT_MISSING, None


def open_clt_installer() -> bool:
    """User-INITIATED only: trigger Apple's official Command Line Tools installer GUI.
    (Detection must NEVER run this - it pops a system dialog.) Returns False on failure."""
    try:
        subprocess.Popen(["/usr/bin/xcode-select", "--install"], env=dict(_TOOL_ENV))
        return True
    except Exception:
        return False
