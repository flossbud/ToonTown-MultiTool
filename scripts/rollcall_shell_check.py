"""Compare the two common shell folders in a fresh Windows process.

The parent already asked the shell before changing its environment. A cache
in that process could hide what a newly started uninstaller sees.
"""
import ctypes
import ntpath
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from uuid import UUID


DESKTOP = "c4aa340d-f20f-4863-afef-f87ef2e6ba25"
PROGRAMS = "0139d44e-6afe-49f2-8690-3dafcae6ffb8"


def known_folder(folder):
    guid = (ctypes.c_ubyte * 16).from_buffer_copy(UUID(folder).bytes_le)
    path = ctypes.c_wchar_p()
    try:
        result = ctypes.WinDLL("shell32").SHGetKnownFolderPath(
            ctypes.byref(guid), 0, None, ctypes.byref(path))
        return path.value if result == 0 else None
    finally:
        ctypes.WinDLL("ole32").CoTaskMemFree(path)


def report(desktop, decoy_desktop, programs, decoy_programs):
    for name, folder, original, decoy in (
            ("PublicDesktop", DESKTOP, desktop, decoy_desktop),
            ("CommonPrograms", PROGRAMS, programs, decoy_programs)):
        actual = known_folder(folder)
        if not actual:
            result = "unavailable"
        elif ntpath.normcase(actual) == ntpath.normcase(original):
            result = "original"
        elif ntpath.normcase(actual) == ntpath.normcase(decoy):
            result = "decoy"
        else:
            result = "other"
        print(f"{name}={result}")


def measure_transient(root):
    desktop = root / "Desktop"
    programs = root / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    desktop.mkdir()
    programs.mkdir(parents=True)
    args = [sys.executable, "-I", "-B", __file__,
            known_folder(DESKTOP) or "", str(desktop), known_folder(PROGRAMS) or "", str(programs)]
    for name in ("PUBLIC", "PROGRAMDATA", "ALLUSERSPROFILE"):
        print(f"Override {name} only", flush=True)
        subprocess.run(args, env={**os.environ, name: str(root)}, check=True)


def measure_saved(reg, key, decoy, snapshot):
    try:
        reg.QueryValueEx(key, "PUBLIC")
    except FileNotFoundError:
        pass
    else:
        print("Skipped saved PUBLIC measurement, user value already exists")
        return
    reg.SetValueEx(key, "PUBLIC", 0, reg.REG_SZ, decoy)
    try:
        actual = snapshot().get("PUBLIC", "")
        print(f"saved PUBLIC wins={ntpath.normcase(actual) == ntpath.normcase(decoy)}")
    finally:
        reg.DeleteValue(key, "PUBLIC")


def runner_environment():
    # Use the same non-inheriting CreateEnvironmentBlock as the product,
    # here for the runner's own token. Do not log the block.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from utils.game_start import _Win32Api

    api = _Win32Api()
    token = api._open_token(api.k32.GetCurrentProcess(), api.TOKEN_QUERY | api.TOKEN_DUPLICATE)
    try:
        return api.profile_environment(token)
    finally:
        api.close(token)


def measure():
    if os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        print("Measurements require a disposable hosted runner")
        return
    import winreg

    with tempfile.TemporaryDirectory() as temp:
        # TEMP can be a short name (RUNNER~1) that the shell may answer in full.
        temp = str(Path(temp).resolve())
        measure_transient(Path(temp))
        access = winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, access) as key:
            measure_saved(winreg, key, temp, runner_environment)


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--measure"]:
            measure()
        else:
            report(*sys.argv[1:])
    except Exception as exc:
        print(f"Shell observation unavailable ({type(exc).__name__})")
        sys.exit(1)
