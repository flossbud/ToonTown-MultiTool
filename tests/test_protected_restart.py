"""Run the same restart policy on both sides of the offer, without a real UAC prompt."""

from contextlib import contextmanager
import ntpath
from pathlib import Path
import sys

import pytest

from utils import win32_elevation as elevation, win32_integrity


ROOT = "C:\\"
PARENT = ROOT + "Program Files"
APP = PARENT + r"\ToonTown MultiTool"
EXE = APP + r"\ToonTownMultiTool.exe"
INSIDE = APP + r"\_internal"
DLL = INSIDE + r"\python312.dll"
LOOSE = APP + r"\loose.pyd"
ADMIN = "S-1-5-32-544"
SYSTEM = "S-1-5-18"
USERS = "S-1-5-32-545"
PLAYER = "S-1-5-21-1-2-3-1000"
AUTH = "S-1-5-11"


class Machine:
    def __init__(self):
        self.image = EXE
        self.machine_install = APP
        self.entries = {APP: [EXE, INSIDE, LOOSE], INSIDE: [DLL]}
        self.owners = {ROOT: SYSTEM}
        self.permissions = {ROOT: [(0, 0, 4, AUTH)]}
        self.redirect = {}
        self.flags = {}
        self.opened = set()
        self.filesystem = True

    def current_image(self):
        return self.image

    def installations(self):
        return [self.machine_install] if self.machine_install else []

    def fixed_and_secured(self, root):
        assert root == ROOT
        return self.filesystem

    @contextmanager
    def inspect(self, path):
        from utils.win32_install_protection import Object
        assert path not in self.opened
        self.opened.add(path)
        try:
            flags = 16 if path in (ROOT, PARENT, APP, INSIDE) else 0
            yield Object(self.redirect.get(path, path), self.flags.get(path, flags),
                         self.owners.get(path, ADMIN),
                         self.permissions.get(path, [(0, 0, 0x1200a9, USERS),
                                                     (0, 0, 0x1f01ff, ADMIN)]))
        finally:
            self.opened.remove(path)

    def children(self, folder):
        assert folder in self.opened
        return [ntpath.basename(path) for path in self.entries[folder]]


@pytest.fixture
def machine(monkeypatch):
    machine = Machine()
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", EXE)
    monkeypatch.setattr(win32_integrity, "own_integrity_level", lambda: 0x2000)
    monkeypatch.setattr(win32_integrity, "own_elevation_type", lambda: 3)
    monkeypatch.setattr(elevation, "_install_reader", lambda: machine, raising=False)
    monkeypatch.setattr(elevation, "_handover_event", lambda: None)
    monkeypatch.setattr(elevation, "_shell_execute_runas",
                        lambda *args: pytest.fail("refusal opened a consent prompt"))
    return machine


def denied():
    assert not elevation.can_restart_elevated()
    assert not elevation.relaunch_elevated(on_success_shutdown=lambda: pytest.fail("shutdown"))


def test_linux_refuses_a_restart_before_importing_the_windows_install_reader(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setitem(sys.modules, "utils.win32_install_protection", None)
    denied()


def test_no_source_or_portable_elevation(machine, monkeypatch):
    monkeypatch.setattr(sys, "frozen", False)
    denied()
    monkeypatch.setattr(sys, "frozen", True)
    machine.machine_install = None
    denied()
    machine.machine_install = r"D:\different"
    denied()
    assert not machine.opened


@pytest.mark.parametrize("component", [ROOT, PARENT, APP, EXE, INSIDE, DLL, LOOSE])
@pytest.mark.parametrize("danger", ["owner", "link", "write", "alternate", "no acl", "unknown ace"])
def test_whole_load_tree_and_parents_must_be_safe(machine, component, danger):
    if danger == "owner":
        machine.owners[component] = PLAYER
    elif danger == "link":
        machine.flags[component] = 0x400
    elif danger == "write":
        machine.permissions[component] = [(0, 16, 2, USERS)]
    elif danger == "alternate":
        machine.redirect[component] = ROOT + "elsewhere"
    elif danger == "no acl":
        machine.permissions[component] = None
    else:
        machine.permissions[component] = [(9, 0, 0, USERS)]
    denied()
    assert not machine.opened


@pytest.mark.parametrize("mask", [2, 4, 16, 64, 256, 0x10000, 0x40000, 0x80000, 0x10000000, 0x40000000])
def test_only_create_subdirectory_is_excused_and_only_at_root(machine, mask):
    for path in (PARENT, APP, DLL, ROOT):
        machine.permissions = {path: [(0, 0, mask, AUTH)]}
        if path == ROOT and mask == 4:
            assert elevation.can_restart_elevated()
        else:
            denied()


@pytest.mark.parametrize("sid", [PLAYER, USERS, AUTH, "S-1-1-0", "S-1-5-21-999"])
def test_untrusted_writers_including_other_groups_are_refused(machine, sid):
    machine.permissions[APP] = [(1, 0, 2, sid), (0, 0, 2, sid)]
    denied()


@pytest.mark.parametrize("image", [
    r"\\server\share\ToonTownMultiTool.exe", r"\\?\C:\Other\ToonTownMultiTool.exe",
    r"relative\ToonTownMultiTool.exe", r"C:\Other\..\ToonTownMultiTool.exe",
    r"C:\Other:stream\ToonTownMultiTool.exe", r"C:\Other\python.exe",
])
def test_no_alias_or_caller_selected_image(machine, monkeypatch, image):
    machine.image = image
    machine.machine_install = ntpath.dirname(image)
    monkeypatch.setattr(sys, "executable", image)
    denied()


def test_unverified_volume_image_or_walk_refused(machine, monkeypatch, capsys):
    machine.filesystem = False
    denied()
    machine.filesystem = True
    monkeypatch.setattr(sys, "executable", APP + r"\other.exe")
    denied()
    monkeypatch.setattr(sys, "executable", EXE)
    def unreadable(folder):
        raise PermissionError("private marker")
    machine.children = unreadable
    denied()
    assert not machine.opened
    lines = capsys.readouterr().out
    assert "[Elevation] restart refused (could not verify the installation: PermissionError)" in lines
    assert "private marker" not in lines and APP not in lines


def test_missing_native_import_keeps_player_advice_and_only_logs_the_type(machine):
    from utils import elevation_offer
    def missing(path):
        raise ModuleNotFoundError("private module at " + path)

    machine.inspect = missing
    refused = elevation.RestartDecision(False, elevation.UNVERIFIED)
    for launch in (False, True):
        decision, started = elevation.restart_attempt(launch=launch)
        assert not started and not decision.eligible
        assert decision.reason == refused.reason
        assert elevation_offer.message(decision) == elevation_offer.message(refused)
        assert elevation_offer.banner_text(decision) == elevation_offer.banner_text(refused)
        assert decision.stamp() == (
            "[Elevation] restart refused (could not verify the installation: ModuleNotFoundError)")


def test_recheck_after_settings_flush_even_for_a_previously_approved_install(machine):
    assert elevation.can_restart_elevated()
    assert not machine.opened
    assert not elevation.relaunch_elevated(
        flush_settings=lambda: machine.permissions.update({DLL: [(0, 0, 2, PLAYER)]}))
    assert not machine.opened


def test_all_handles_live_through_runas_and_no_inherited_working_directory(machine, monkeypatch):
    machine.permissions[PARENT] = [(0, 8, 0x1f01ff, PLAYER)]
    seen = []
    def launch(file, params, cwd):
        assert machine.opened == {ROOT, PARENT, APP, EXE, INSIDE, DLL, LOOSE}
        assert file == EXE and cwd == APP
        assert not any(arg.endswith(".py") for arg in params)
        seen.append("launch")
        return True
    monkeypatch.setattr(elevation, "_shell_execute_runas", launch)
    assert elevation.relaunch_elevated(argv=[], on_success_shutdown=lambda: seen.append("quit"))
    assert seen == ["launch", "quit"] and not machine.opened


def test_only_machine_records_for_both_installer_ids_are_read(monkeypatch):
    from utils.win32_install_protection import WindowsFiles
    from types import SimpleNamespace
    from contextlib import nullcontext
    ids = [line.split("=")[1] for line in
           (Path(__file__).parents[1] / "packaging/windows/guids.env").read_text().splitlines()
           if "_APPID=" in line]
    reads = []
    def open_key(hive, subkey, reserved, flags):
        assert hive == "machine" and flags == 0x101
        reads.append(subkey)
        return nullcontext(subkey)
    def read_value(key, name):
        assert name == "Inno Setup: App Path"
        return APP, 1
    monkeypatch.setitem(sys.modules, "winreg", SimpleNamespace(
        HKEY_LOCAL_MACHINE="machine", KEY_READ=1, KEY_WOW64_64KEY=256,
        REG_SZ=1, OpenKey=open_key, QueryValueEx=read_value))
    assert list(WindowsFiles().installations()) == [APP, APP]
    assert {key.split("\\")[-1] for key in reads} == {i + "_is1" for i in ids}


def test_native_reader_uses_the_same_pinned_handle_for_each_read(monkeypatch):
    from types import SimpleNamespace
    from utils.win32_install_protection import WindowsFiles, Refused
    calls = []
    handle = SimpleNamespace(Close=lambda: calls.append("closed"))

    def create(name, access, share, sa, disposition, flags, template):
        assert name == DLL and access == 0x20081
        assert share == 3 and disposition == 3 and flags == 0x02200000
        calls.append("open")
        return handle

    def read(h, *args):
        assert h is handle
        calls.append("read")
        return [0] * 7 + [1, 0, 42]

    def final(h, flags):
        assert h is handle and flags == 0
        calls.append("path")
        return "\\\\?\\" + DLL

    def security(h, obj, bits):
        assert h is handle and obj == 1 and bits == 5
        calls.append("security")
        acl = SimpleNamespace(GetAceCount=lambda: 1, GetAce=lambda i: ((0, 16), 1, USERS))
        return SimpleNamespace(GetSecurityDescriptorOwner=lambda: ADMIN,
                               GetSecurityDescriptorDacl=lambda: acl)

    native = SimpleNamespace(CreateFile=create, GetFileInformationByHandle=read,
                             GetFinalPathNameByHandle=final, GetDriveType=lambda root: 3)
    monkeypatch.setitem(sys.modules, "win32file", native)
    monkeypatch.setitem(sys.modules, "win32timezone", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "win32api", SimpleNamespace(
        GetVolumeInformation=lambda root: ("", 1, 255, 8, "NTFS")))
    monkeypatch.setitem(sys.modules, "win32security", SimpleNamespace(
        SE_FILE_OBJECT=1, OWNER_SECURITY_INFORMATION=1, DACL_SECURITY_INFORMATION=4,
        GetSecurityInfo=security, ConvertSidToStringSid=str))
    assert WindowsFiles.fixed_and_secured(ROOT)
    with WindowsFiles.inspect(DLL) as info:
        assert info.path == DLL and info.acl == [(0, 16, 1, USERS)]
        assert calls == ["open", "read", "path", "security"]
    assert calls[-1] == "closed"
    native.GetFileInformationByHandle = lambda h: [0] * 7 + [2, 0, 42]
    with pytest.raises(Refused), WindowsFiles.inspect(DLL):
        pytest.fail("accepted a hard link")
    assert calls[-2:] == ["open", "closed"]


def test_decision_and_startup_stamps_never_disclose_paths(machine, monkeypatch):
    assert elevation.startup_elevation([]).stamp() == (
        "[Elevation] not elevated (administrator with a limited token)")
    assert not machine.opened
    decision, started = elevation.restart_attempt()
    assert not started and decision.stamp() == (
        "[Elevation] restart eligible (protected all-users installation)")
    machine.owners[DLL] = PLAYER
    decision, started = elevation.restart_attempt()
    assert not started and decision.stamp() == "[Elevation] restart refused (untrusted install owner)"
    monkeypatch.setattr(win32_integrity, "own_elevation_type", lambda: 1)
    denied()
