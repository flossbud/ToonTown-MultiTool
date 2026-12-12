"""Setup starts the app only at the level of the player who started Setup.

For an all-users install Setup raises itself to administrator. Its [Run]
entries then run elevated unless they say otherwise: after a classic
silent update (the classic window's Setup /SILENT /RELAUNCH=1), the
settings merge and the reopened app ran as administrator, the reopened
app with no offer the player took (S9.5). Inno's runasoriginaluser runs
an entry with the credentials of the user who started Setup; postinstall
entries have it by default. (A Setup the player started with "Run as
administrator" has no other credentials: then nothing changes.)
"""
from __future__ import annotations

import os
import re

ISS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "packaging", "windows",
                   "installer.iss")


def _run_entries():
    text = open(ISS, encoding="utf-8").read()
    body = re.search(r"^\[Run\]\s*$(.*?)^\[", text, re.S | re.M).group(1)
    # Join continuation lines ("\" at the end), drop comments.
    lines = [ln for ln in body.splitlines() if not ln.lstrip().startswith(";")]
    joined = re.sub(r"\\\s*\n\s*", " ", "\n".join(lines))
    return [ln.strip() for ln in joined.splitlines() if ln.strip().startswith("Filename:")]


def _flags(entry):
    m = re.search(r'Flags:\s*([^;]*)', entry)
    return set(m.group(1).split()) if m else set()


def test_every_entry_that_starts_the_app_runs_as_the_player():
    entries = [e for e in _run_entries() if "ToonTownMultiTool.exe" in e]
    assert len(entries) >= 3, entries
    for entry in entries:
        flags = _flags(entry)
        assert "runasoriginaluser" in flags or "postinstall" in flags, entry
        assert "runascurrentuser" not in flags, entry


def test_the_settings_merge_and_the_silent_reopen_say_so_themselves():
    entries = _run_entries()
    merge = [e for e in entries if "--apply-installer-config" in e]
    reopen = [e for e in entries if "WantSilentRelaunch" in e]
    assert len(merge) == 1 and len(reopen) == 1
    assert "runasoriginaluser" in _flags(merge[0])
    assert "runasoriginaluser" in _flags(reopen[0])
