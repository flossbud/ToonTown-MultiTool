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


@pytest.mark.parametrize("all_users, programs, desktop", [
    (True, "0139d44e-6afe-49f2-8690-3dafcae6ffb8", "c4aa340d-f20f-4863-afef-f87ef2e6ba25"),
    (False, "a77f5d77-2e2b-44c3-a6a2-aba601054a51", "b4bfcc3a-db2c-424c-b029-7fe99a87c641"),
])
def test_shortcuts_use_the_shell_folders(winplat, tmp_path, monkeypatch, all_users, programs, desktop):
    for var in ("PROGRAMDATA", "PUBLIC", "APPDATA", "USERPROFILE", "HOME"):
        monkeypatch.setenv(var, str(tmp_path / "ignored"))

    def folder(guid, flags, token, output):
        assert flags == 0 and token is None
        output._obj.value = str(tmp_path / str(UUID(bytes_le=bytes(guid._obj))))
        return 0

    shell = ctypes.WinDLL("shell32")
    shell.SHGetKnownFolderPath.side_effect = folder
    paths = winplat.WindowsMachine().shortcut_paths("App", all_users)
    group = tmp_path / programs / "App"
    assert paths == [str(tmp_path / desktop / "App.lnk"), str(group / "App.lnk"),
                     str(group / "Uninstall App.lnk"), str(group)]
    assert ctypes.WinDLL("ole32").CoTaskMemFree.call_count == 2


def test_unavailable_shell_folders_skip_shortcut_cleanup(winplat):
    ctypes.WinDLL("shell32").SHGetKnownFolderPath.return_value = 1
    assert winplat.WindowsMachine().shortcut_paths("App", True) == []


@pytest.mark.parametrize("all_users", [True, False])
def test_uninstaller_decides_scope_even_with_the_other_record_first(
        qapp, tmp_path, monkeypatch, all_users):
    from dataclasses import replace

    monkeypatch.setattr(E, "STEP_DWELL_S", 0)
    machine = FakeMachine(tmp_path, record=replace(RECORD, all_users=not all_users))
    machine.records = [machine.record, replace(RECORD, all_users=all_users)]
    selected = []
    machine.shortcut_paths = lambda name, common: selected.append(common) or []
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
        assert selected == [all_users]
        assert machine.deleted_keys == [("ToonTown MultiTool", all_users)]
    finally:
        engine._timer.stop()
        os.environ.pop("TTMT_CONFIG_DIR", None)


def test_inno_passes_its_own_install_mode():
    source = (ROOT / "packaging/windows/installer.iss").read_text(encoding="utf8")
    body = source.split("function RcHandOverUninstall", 1)[1].split("function InitializeUninstall", 1)[0]
    assert "if IsAdminInstallMode then\n    Params := Params + ' --uninstall-all-users';" in body
