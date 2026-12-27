"""Age only the junction in the Windows all-users sweep fixture."""

import ctypes
from ctypes import wintypes as w
from os import lstat
import sys

FILE_WRITE_ATTRIBUTES = 0x100
OPEN_EXISTING = 3
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
IO_REPARSE_TAG_MOUNT_POINT = 0xA0000003
UNIX_EPOCH_TICKS = 116444736000000000


def age_junction(api, link, target, ticks):
    before = lstat(link)
    if before.st_reparse_tag != IO_REPARSE_TAG_MOUNT_POINT:
        raise RuntimeError("Expected a directory junction")
    target_time = lstat(target).st_mtime_ns
    # Open the directory reparse point itself. Pass only the last-write time.
    stamp = w.FILETIME(ticks & 0xffffffff, ticks >> 32)
    handle = api.CreateFileW(link, FILE_WRITE_ATTRIBUTES, 7, None, OPEN_EXISTING,
                             FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT, None)
    if handle == w.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not api.SetFileTime(handle, None, None, ctypes.byref(stamp)):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        if not api.CloseHandle(handle):
            raise ctypes.WinError(ctypes.get_last_error())

    # Fresh reads after closing the writer. lstat reads the junction on Python 3.8+.
    after = lstat(link)
    if lstat(target).st_mtime_ns != target_time:
        raise RuntimeError("Aging the junction changed its target's last-write time")
    if (after.st_reparse_tag != IO_REPARSE_TAG_MOUNT_POINT
            or after.st_mtime_ns != (ticks - UNIX_EPOCH_TICKS) * 100
            or after.st_mtime_ns >= before.st_mtime_ns):
        raise RuntimeError("The junction did not acquire the requested older last-write time")
    print("Verified the aged junction and unchanged target")


if __name__ == '__main__':
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE)
    kernel.CreateFileW.restype = w.HANDLE
    kernel.SetFileTime.argtypes = (w.HANDLE, w.LPFILETIME, w.LPFILETIME, w.LPFILETIME)
    kernel.SetFileTime.restype = w.BOOL
    kernel.CloseHandle.argtypes = (w.HANDLE,)
    kernel.CloseHandle.restype = w.BOOL
    age_junction(kernel, sys.argv[1], sys.argv[2], int(sys.argv[3]))
