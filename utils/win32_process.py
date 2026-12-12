"""Windows process facts by pid, through PROCESS_QUERY_LIMITED_INFORMATION
(granted across integrity levels, so a normal-level MultiTool can read a
game that runs as administrator): the program's full path, whether it is
still running, when it started, and every process's parent. Each returns
None / False / {} when it cannot be read and never raises. Windows only."""
from __future__ import annotations

import ctypes
import sys

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SYNCHRONIZE = 0x00100000
_k32 = None


def _k():
    global _k32
    if _k32 is None:
        from ctypes import wintypes as w
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = w.HANDLE
        k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
        k.CloseHandle.argtypes = [w.HANDLE]
        k.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR,
                                                 ctypes.POINTER(w.DWORD)]
        k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
        k.WaitForSingleObject.restype = w.DWORD
        k.GetProcessTimes.argtypes = [w.HANDLE] + [ctypes.POINTER(w.FILETIME)] * 4
        k.CreateToolhelp32Snapshot.restype = w.HANDLE
        k.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
        _k32 = k
    return _k32


def _open(pid, extra=0):
    if sys.platform != "win32":
        return None
    try:
        return _k().OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | extra, False, int(pid)) or None
    except Exception:                                       # noqa: BLE001
        return None


def image_path(pid):
    """The process's full program path, or None."""
    h = _open(pid)
    if h is None:
        return None
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.c_ulong(1024)
        if not _k().QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return None
        return buf.value or None
    except Exception:                                       # noqa: BLE001
        return None
    finally:
        _k().CloseHandle(h)


def alive(pid) -> bool:
    h = _open(pid, SYNCHRONIZE)
    if h is None:
        return False
    try:
        return _k().WaitForSingleObject(h, 0) == 0x102      # WAIT_TIMEOUT
    except Exception:                                       # noqa: BLE001
        return False
    finally:
        _k().CloseHandle(h)


def created(pid):
    """The process's start time (FILETIME as an int), or None."""
    h = _open(pid)
    if h is None:
        return None
    try:
        from ctypes import wintypes as w
        times = [w.FILETIME() for _ in range(4)]
        if not _k().GetProcessTimes(h, *[ctypes.byref(t) for t in times]):
            return None
        return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
    except Exception:                                       # noqa: BLE001
        return None
    finally:
        _k().CloseHandle(h)


def parents() -> dict:
    """{pid: parent pid} for every process, or {}."""
    if sys.platform != "win32":
        return {}
    from ctypes import wintypes as w

    class ENTRY(ctypes.Structure):
        _fields_ = [("dwSize", w.DWORD), ("cntUsage", w.DWORD),
                    ("th32ProcessID", w.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", w.DWORD), ("cntThreads", w.DWORD),
                    ("th32ParentProcessID", w.DWORD), ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", w.DWORD), ("szExeFile", w.WCHAR * 260)]

    try:
        k = _k()
        k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [w.HANDLE, ctypes.POINTER(ENTRY)]
        snap = k.CreateToolhelp32Snapshot(0x2, 0)          # TH32CS_SNAPPROCESS
        if not snap or snap == ctypes.c_void_p(-1).value:
            return {}
    except Exception:                                       # noqa: BLE001
        return {}
    out = {}
    try:
        e = ENTRY()
        e.dwSize = ctypes.sizeof(ENTRY)
        ok = k.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            out[int(e.th32ProcessID)] = int(e.th32ParentProcessID)
            ok = k.Process32NextW(snap, ctypes.byref(e))
    except Exception:                                       # noqa: BLE001
        return {}
    finally:
        k.CloseHandle(snap)
    return out
