"""Check the installed Windows program before offering or attempting runas.

No Qt objects, registry commands or user environment paths. The caller owns
the ExitStack so handles survive until ShellExecuteEx has opened the program.
"""
from __future__ import annotations

from contextlib import contextmanager
import ntpath
import os
from typing import NamedTuple


_APP_IDS = ("{D3B6B7EE-20F5-4D45-AD15-F772F3B1DCAC}", "{5E8681D7-D757-44E3-9ED9-F8FC0D9744F9}")
_TRUSTED = {
    "S-1-5-18",          # Local System
    "S-1-5-32-544",      # Builtin Administrators
    "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464",  # TrustedInstaller
}
_DIRECTORY = 0x10
_REPARSE_POINT = 0x400
_ADD_SUBDIRECTORY = 0x04
# Generic write/all include write bits, so reject either without expanding.
# DELETE on the child OR FILE_DELETE_CHILD on the parent enables replacement.
_UNSAFE = (0x40000000 | 0x10000000 |      # GENERIC_WRITE, GENERIC_ALL
           0x80000 | 0x40000 | 0x10000 |  # WRITE_OWNER, WRITE_DAC, DELETE
           0x100 | 0x40 | 0x10 |          # WRITE_ATTRIBUTES, DELETE_CHILD, WRITE_EA
           _ADD_SUBDIRECTORY | 0x02)       # APPEND_DATA/add directory, WRITE_DATA/add file


class Refused(Exception):
    """Only fixed reasons, never a path or an OS exception's message."""


class Object(NamedTuple):
    path: str
    attributes: int
    owner: str
    acl: list | None


def _check(info, path, *, root=False):
    if ntpath.normcase(info.path) != ntpath.normcase(path) or info.attributes & _REPARSE_POINT:
        raise Refused("redirected install path")
    if info.owner not in _TRUSTED:
        raise Refused("untrusted install owner")
    if info.acl is None:
        raise Refused("missing access list")
    # A user may be able to create a sibling directory on the volume root.
    # Never excuse that right at Program Files or in the installed program.
    mask = _UNSAFE & ~_ADD_SUBDIRECTORY if root else _UNSAFE
    for kind, flags, rights, sid in info.acl:
        if kind not in (0, 1):  # ACCESS_ALLOWED_ACE, ACCESS_DENIED_ACE
            raise Refused("unsupported access rule")
        if flags & 0x08 or kind == 1:  # INHERIT_ONLY or a deny
            continue
        if sid not in _TRUSTED and rights & mask:
            raise Refused("writable install path")
    return bool(info.attributes & _DIRECTORY)


def _part(name):
    if (not name or name.endswith((" ", ".")) or any(c in name for c in ":/\\\0")
            or name in (".", "..")):
        raise Refused("ambiguous install path")
    return name


def checked_image(reader, stack, executable, cancelled):
    """Return only the verified running image. A read failure refuses the run."""
    image = reader.current_image()
    if not image or ntpath.normcase(image) != ntpath.normcase(executable):
        raise Refused("running image not verified")
    drive, tail = ntpath.splitdrive(image)
    if (len(drive) != 2 or drive[1] != ":" or not drive[0].isascii()
            or not drive[0].isalpha() or not tail.startswith("\\")):
        raise Refused("not a local installation")
    parts = [_part(p) for p in tail[1:].split("\\")]
    if len(parts) < 2 or parts[-1].lower() != "toontownmultitool.exe":
        raise Refused("unexpected program path")
    folder = ntpath.dirname(image)
    if not any(ntpath.normcase(path.rstrip("\\")) == ntpath.normcase(folder)
               for path in reader.installations()):
        raise Refused("no matching all-users installation")
    root = drive + "\\"
    if not reader.fixed_and_secured(root):
        raise Refused("unsupported install volume")

    def inspect(path):
        if cancelled():
            raise Refused("check cancelled")
        info = stack.enter_context(reader.inspect(path))
        return _check(info, path, root=path == root)

    path = root
    for name in parts:
        if not inspect(path):
            raise Refused("not an install directory")
        path = ntpath.join(path, name)
    if inspect(image):
        raise Refused("not a program file")

    # Windows uses a one-folder build. Even a single independently writable
    # library under _internal would invalidate an otherwise protected install.
    pending = [folder]
    while pending:
        directory = pending.pop()
        for entry in reader.children(directory):
            child = ntpath.join(directory, _part(entry))
            if child != image and inspect(child):
                pending.append(child)
    return image


class WindowsFiles:
    @staticmethod
    def current_image():
        from utils.win32_process import image_path
        return image_path(os.getpid())

    @staticmethod
    def installations():
        import winreg
        for app_id in _APP_IDS:
            path = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{app_id}_is1"
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0,
                                    winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
                    value, kind = winreg.QueryValueEx(key, "Inno Setup: App Path")
            except FileNotFoundError:
                continue
            if kind == winreg.REG_SZ:
                yield value

    @staticmethod
    def fixed_and_secured(root):
        import win32api
        import win32file
        return (win32file.GetDriveType(root) == 3 and  # DRIVE_FIXED
                bool(win32api.GetVolumeInformation(root)[3] & 8))  # FILE_PERSISTENT_ACLS

    @staticmethod
    def children(path):
        return os.listdir(path)

    @staticmethod
    @contextmanager
    def inspect(path):
        import win32file
        import win32security as security
        # GetFileInformationByHandle converts the file times in native code.
        # Its import of win32timezone is invisible to PyInstaller.
        import win32timezone  # noqa: F401
        # READ_CONTROL and FILE_READ_ATTRIBUTES alone do not enforce sharing.
        # Include FILE_READ_DATA (FILE_LIST_DIRECTORY for folders) so omitting
        # FILE_SHARE_DELETE pins each object against renames and deletion.
        handle = win32file.CreateFile(path, 0x20081, 3, None, 3, 0x02200000, None)
        try:
            facts = win32file.GetFileInformationByHandle(handle)
            if not facts[0] & _DIRECTORY and facts[7] != 1:
                raise Refused("linked install file")
            final = win32file.GetFinalPathNameByHandle(handle, 0)
            sd = security.GetSecurityInfo(handle, security.SE_FILE_OBJECT,
                                          security.OWNER_SECURITY_INFORMATION |
                                          security.DACL_SECURITY_INFORMATION)
            owner = security.ConvertSidToStringSid(sd.GetSecurityDescriptorOwner())
            acl = sd.GetSecurityDescriptorDacl()
            if acl is None:
                raise Refused("missing access list")
            rules = []
            for i in range(acl.GetAceCount()):
                (kind, flags), rights, sid = acl.GetAce(i)
                rules.append((kind, flags, rights, security.ConvertSidToStringSid(sid)))
            yield Object(final.removeprefix("\\\\?\\"), facts[0], owner, rules)
        finally:
            handle.Close()


def check_packaged_reader(executable):
    """Exercise the real reader even in a portable build or an elevated CI job.

    A refusal is normal for those installs. Only test the read itself, without
    consulting installation records, applying the policy or requesting consent.
    """
    from win32com.shell import shell, shellcon

    programs = shell.SHGetFolderPath(0, shellcon.CSIDL_PROGRAM_FILES, 0, 0)
    root = ntpath.splitdrive(programs)[0] + "\\"
    reader = WindowsFiles()
    for folder in (root, programs, ntpath.dirname(executable)):
        with reader.inspect(folder) as info:
            if not isinstance(info, Object) or not info.attributes & _DIRECTORY:
                raise RuntimeError("Windows install reader did not return directory information")
