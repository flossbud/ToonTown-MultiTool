"""An all-users uninstall runs its window from a folder only administrators
can change.

The uninstaller of an all-users install runs as administrator and starts
the uninstall window, still as administrator, from a copy outside {app}.
That copy was made in %TEMP%, where the user has full rights: a program of
theirs could put a DLL into it, or move the folder away and put its own in
its place, before the window started (area 2 finding 6). Now, in admin
mode, the copy goes into a new folder made in one step with rights for
SYSTEM and administrators only, under {win}\\Temp, where other users may
add but not rename or delete. A per-user uninstall runs at the user's own
level and keeps %TEMP%.
"""
from __future__ import annotations

import os
import re

ISS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "packaging", "windows",
                   "installer.iss")


def _text():
    return open(ISS, encoding="utf-8").read()


def _routine(name):
    text = _text()
    m = re.search(rf"\nfunction {name}\b[^\n]*\n", text)
    assert m, name
    end = re.search(r"\n(?:function|procedure)\s", text[m.end():])
    return text[m.start():m.end() + (end.start() if end else len(text))]


def test_an_all_users_uninstall_copies_the_window_into_an_admin_only_folder():
    body = _routine("RcHandOverUninstall")
    # S12.3: an elevated uninstaller (IsAdmin: UAC off, a per-user install
    # too) copies into an admin-only folder as well.
    admin, per_user = body.split("if IsAdminInstallMode or IsAdmin then", 1)[1].split("else", 1)
    assert "RcAdminCopyDir" in admin and "RcTempDir" not in admin
    assert "DelTree" not in admin                  # an existing folder is never reused
    assert "RcTempDir" in per_user


def test_the_folder_is_new_and_under_the_windows_temp_folder():
    assert "RcNewAdminOnlyDir('ttmt-rollcall-uninstall-')" in _routine("RcAdminCopyDir")
    body = _routine("RcNewAdminOnlyDir")
    assert "ExpandConstant('{win}') + '\\Temp\\' + Prefix" in body
    assert "RcMakeAdminOnlyDir(Dest)" in body
    assert "ForceDirectories" not in body and "CreateDir(" not in body


def test_it_is_made_in_one_step_with_rights_for_system_and_administrators_only():
    body = _routine("RcMakeAdminOnlyDir")
    assert "RcSddlToDescriptor(RC_ADMIN_ONLY" in body
    descriptor = re.search(r"RC_ADMIN_ONLY = '(O:[^']*)'", _text()).group(1)
    assert descriptor.startswith("O:BAD:")          # owner: the Administrators group
    sddl = descriptor[len("O:BA"):]
    assert sddl.startswith("D:P")                   # protected: nothing from the parent
    aces = re.findall(r"\(([^)]*)\)", sddl)
    full = [a.split(";")[-1] for a in aces if a.split(";")[2] == "FA"]
    assert sorted(full) == ["BA", "SY"]
    others = [a for a in aces if a.split(";")[2] != "FA"]
    assert others == ["A;OICI;0x1200a9;;;BU"]      # users: read and run, nothing else
    assert "RcCreateDirectory(Path, Attributes)" in body
    assert "CreateDirectoryW@kernel32.dll" in _text()
