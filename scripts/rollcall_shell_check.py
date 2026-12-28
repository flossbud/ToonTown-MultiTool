"""Compare the two common shell folders in a fresh Windows process.

The parent already asked the shell before changing its environment. A cache
in that process could hide what a newly started uninstaller sees.
"""
import ctypes
import ntpath
import sys
from uuid import UUID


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
            ("PublicDesktop", "c4aa340d-f20f-4863-afef-f87ef2e6ba25", desktop, decoy_desktop),
            ("CommonPrograms", "0139d44e-6afe-49f2-8690-3dafcae6ffb8", programs, decoy_programs)):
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


if __name__ == "__main__":
    report(*sys.argv[1:])
