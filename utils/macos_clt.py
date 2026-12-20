"""Find system Python without running the shim that prompts for installation."""

from __future__ import annotations

import os
import subprocess

_TOOL_ENV = {"PATH": "/usr/bin:/bin"}

# Canonical standalone-CLT install location. `xcode-select --install` always
# populates this path, regardless of which developer dir is currently active.
CLT_DEFAULT_DIR = "/Library/Developer/CommandLineTools"

# Single source of truth for the user-facing CLT-missing reason (consumed by the
# delivery-readiness reasons and the permissions UX). Plain prose, no em-dash.
REASON_CLT_MISSING = "Mouse click sync needs Xcode Command Line Tools"


def _xcode_select_p() -> str | None:
    """Active developer dir, or None. `xcode-select -p` does not trigger the installer."""
    try:
        r = subprocess.run(
            ["/usr/bin/xcode-select", "-p"],
            env=dict(_TOOL_ENV),
            capture_output=True,
            text=True,
            timeout=5,
        )
        return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None
    except Exception:
        return None


def _path_executable(p: str | None) -> bool:
    return bool(p) and os.path.isfile(p) and os.access(p, os.X_OK)


def _resolved_python(devdir: str) -> str:
    """The non-shim python3 under a developer dir (CLT or full Xcode)."""
    return os.path.join(devdir, "usr", "bin", "python3")


def clt_state() -> tuple[bool, str | None, str | None]:
    """(available: bool, reason: str | None, python_path: str | None). Never runs python3.

    Prefer standalone CLT. Only ask for the system-selected developer
    folder if needed. Both selector calls discard DEVELOPER_DIR and all
    other inherited overrides before any Python executable is chosen.
    """
    python = _resolved_python(CLT_DEFAULT_DIR)
    if _path_executable(python):
        return True, None, python
    devdir = _xcode_select_p()
    if devdir and os.path.isabs(devdir):
        python = _resolved_python(devdir)
        if _path_executable(python):
            return True, None, python
    return False, REASON_CLT_MISSING, None


def open_clt_installer() -> bool:
    """User-INITIATED only: trigger Apple's official Command Line Tools installer GUI.
    (Detection must NEVER run this - it pops a system dialog.) Returns False on failure."""
    try:
        subprocess.Popen(["/usr/bin/xcode-select", "--install"], env=dict(_TOOL_ENV))
        return True
    except Exception:
        return False
