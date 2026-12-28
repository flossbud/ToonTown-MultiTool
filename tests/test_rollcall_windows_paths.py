"""Run the Windows folder lookups with stub DLL calls on any build host."""
from __future__ import annotations

import ctypes
import importlib.util
import os
from pathlib import Path
from unittest.mock import MagicMock
from uuid import UUID

import pytest

from utils.rollcall import engine_inno as E
from tests.test_rollcall_engine_inno import FakeMachine, RECORD, tick

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def winplat(monkeypatch):
    dlls = {}
    monkeypatch.setattr(ctypes, "WinDLL", lambda name, **kw: dlls.setdefault(name, MagicMock()),
                        raising=False)
    monkeypatch.setattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE, raising=False)
    spec = importlib.util.spec_from_file_location("stub_winplat", ROOT / "utils/rollcall/winplat.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("all_users", [True, False])
@pytest.mark.parametrize("elevated", [True, False])
def test_only_a_players_own_uninstall_looks_at_the_desktop_again(
        winplat, tmp_path, monkeypatch, all_users, elevated):
    # A fresh lookup can point outside the folders recorded during install.
    # At the player's own level that is wanted: OneDrive can have moved the
    # Desktop with the link on it. Elevated, no lookup and no delete at all.
    asked = []

    def folder(guid, flags, token, output):
        asked.append(str(UUID(bytes_le=bytes(guid._obj))))
        output._obj.value = str(tmp_path)
        return 0

    ctypes.WinDLL("shell32").SHGetKnownFolderPath.side_effect = folder
    ours, other = tmp_path / "App.lnk", tmp_path / "Uninstall App.lnk"
    ours.write_text("x")
    other.write_text("x")
    machine = winplat.WindowsMachine()
    monkeypatch.setattr(machine, "elevated", lambda: elevated, raising=False)
    machine.remove_dir_if_empty = MagicMock()
    engine = MagicMock(_m=machine, _elevated=elevated, _uninstall_all_users=all_users,
                       _phase_started=0)
    engine._flavor.app_name = "App"
    monkeypatch.setattr(E, "STEP_DWELL_S", 0)
    E.InnoEngine._follow_remove_shortcuts(engine)
    own = not elevated and not all_users
    assert asked == (["b4bfcc3a-db2c-424c-b029-7fe99a87c641"] if own else [])
    assert ours.exists() is not own
    assert other.exists()
    machine.remove_dir_if_empty.assert_not_called()
    engine._set_phase.assert_called_once_with("remove-cleanup")


def test_the_desktop_lookup_itself_refuses_when_elevated(winplat, monkeypatch):
    machine = winplat.WindowsMachine()
    monkeypatch.setattr(machine, "elevated", lambda: True, raising=False)
    machine.remove_desktop_link("App")
    ctypes.WinDLL("shell32").SHGetKnownFolderPath.assert_not_called()


def test_an_unreadable_desktop_is_left_alone(winplat, monkeypatch):
    ctypes.WinDLL("shell32").SHGetKnownFolderPath.return_value = 1
    machine = winplat.WindowsMachine()
    monkeypatch.setattr(machine, "elevated", lambda: False, raising=False)
    machine.remove_desktop_link("App")


@pytest.mark.parametrize("all_users", [True, False])
def test_uninstaller_decides_scope_even_with_the_other_record_first(
        qapp, tmp_path, monkeypatch, all_users):
    from dataclasses import replace

    monkeypatch.setattr(E, "STEP_DWELL_S", 0)
    machine = FakeMachine(tmp_path, record=replace(RECORD, all_users=not all_users))
    machine.records = [machine.record, replace(RECORD, all_users=all_users)]
    args = ["--app-dir", RECORD.directory, "--uninstaller", RECORD.uninstaller,
            "--log", str(tmp_path / "rollcall.log")]
    if all_users:
        args.append("--uninstall-all-users")
    engine = E.build_engine("uninstall", args, machine=machine)
    try:
        engine.uninstall(False)
        tick(engine, qapp)
        machine.started[-1].code = 0
        tick(engine, qapp, 4)
        assert machine.deleted_keys == [("ToonTown MultiTool", all_users)]
    finally:
        engine._timer.stop()
        os.environ.pop("TTMT_CONFIG_DIR", None)


def test_inno_passes_its_own_install_mode():
    source = (ROOT / "packaging/windows/installer.iss").read_text(encoding="utf8")
    body = source.split("function RcHandOverUninstall", 1)[1].split("function InitializeUninstall", 1)[0]
    assert "if IsAdminInstallMode then\n    Params := Params + ' --uninstall-all-users';" in body


@pytest.mark.parametrize("case", [
    "correct", "outside", "nested", "wrong-prefix", "junction", "file", "no-dacl",
    "system", "writable", "unprotected", "extra-ace", "unreadable", "cannot-convert",
])
def test_admin_folder_checks_location_and_exact_protected_access(winplat, tmp_path, case):
    from utils.rollcall import protocol as P

    machine = winplat.WindowsMachine()
    temp = tmp_path / "wintemp"
    machine.windows_temp = lambda: str(temp)
    name = P.RUN_DIR_PREFIX + "a" * 32
    path = {"outside": tmp_path / name, "nested": temp / "extra" / name,
            "wrong-prefix": temp / "other"}.get(case, temp / name)
    k32, a32 = winplat._k32, winplat._a32
    k32.CreateFileW.return_value = 123
    a32.IsWellKnownSid.return_value = True

    def attributes(handle, info):
        assert handle == 123
        info._obj.dwFileAttributes = {"junction": 0x410, "file": 0x80}.get(case, 0x10)
        return True

    def security(handle, kind, mask, owner, group, dacl, sacl, descriptor):
        if case == "unreadable":
            return 5
        descriptor._obj.value = 1
        return 0

    def reference(sddl, revision, output, size):
        assert sddl == P.ADMIN_ONLY_SDDL
        output._obj.value = 2
        return True

    def convert(descriptor, revision, mask, output, size):
        assert mask == 5
        if case == "cannot-convert":
            return False
        correct = P.ADMIN_ONLY_SDDL
        actual = {
            "no-dacl": "O:BA",
            "system": correct.replace("O:BA", "O:SY"),
            "writable": correct.replace("0x1200a9", "FA"),
            "unprotected": correct.replace("D:P", "D:"),
            "extra-ace": correct + "(A;OICI;FA;;;WD)",
        }.get(case, correct)
        output._obj.value = actual if descriptor.value == 1 else correct
        return True

    k32.GetFileInformationByHandle.side_effect = attributes
    a32.GetSecurityInfo.side_effect = security
    a32.ConvertStringSecurityDescriptorToSecurityDescriptorW.side_effect = reference
    a32.ConvertSecurityDescriptorToStringSecurityDescriptorW.side_effect = convert
    assert machine.admin_made_dir(str(path)) == (case == "correct")
    if case in {"outside", "nested", "wrong-prefix"}:
        k32.CreateFileW.assert_not_called()
    else:
        assert k32.CreateFileW.call_args.args[5] & 0x00200000
        k32.CloseHandle.assert_called_once_with(123)
    if case == "correct":
        assert a32.GetSecurityInfo.call_args.args[2] == 5
        assert k32.LocalFree.call_count == 4
