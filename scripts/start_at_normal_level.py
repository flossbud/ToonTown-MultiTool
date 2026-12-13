"""Start a program at the normal level from one that runs as administrator.

A CI helper (scripts/rollcall_windows_check.ps1, the update phase). GitHub's
Windows runner runs everything as administrator, and a MultiTool that runs as
administrator runs no update (utils/update_level.py). The update phase needs
the app side of the hand-over at the level a player starts it at.

The token: this process's own, through Windows' Safer API at the normal-user
level (the Administrators group made deny-only, the administrator privileges
removed), then marked Medium integrity. A restricted copy of the caller's own
token needs no extra privilege for CreateProcessAsUser. The token is read
back before the start: a copy Windows still calls elevated, or one at High
integrity or above, starts nothing and exits 3 with
"NO NORMAL LEVEL ON THIS RUNNER".

    python scripts/start_at_normal_level.py [--cwd DIR] [--timeout S] -- PROGRAM ARGS...

The child gets this process's standard output and error. Exit code: the
child's; 3 as above; 4 when it could not be started; 5 on a timeout (the
child is ended).
"""
from __future__ import annotations

import argparse
import ctypes
import subprocess
import sys
from ctypes import wintypes as W

NO_NORMAL_LEVEL = "NO NORMAL LEVEL ON THIS RUNNER"

SAFER_SCOPEID_USER = 2
SAFER_LEVELID_NORMALUSER = 0x20000
SAFER_LEVEL_OPEN = 1
TOKEN_ELEVATION = 20                 # TOKEN_INFORMATION_CLASS
TOKEN_INTEGRITY_LEVEL = 25
SE_GROUP_INTEGRITY = 0x20
MEDIUM_SID = "S-1-16-8192"
HIGH_RID = 0x3000
STARTF_USESTDHANDLES = 0x100
HANDLE_FLAG_INHERIT = 1
INFINITE = 0xFFFFFFFF
WAIT_TIMEOUT = 0x102


class SID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", W.DWORD)]


class TOKEN_MANDATORY_LABEL(ctypes.Structure):
    _fields_ = [("Label", SID_AND_ATTRIBUTES)]


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [("cb", W.DWORD), ("lpReserved", W.LPWSTR), ("lpDesktop", W.LPWSTR),
                ("lpTitle", W.LPWSTR), ("dwX", W.DWORD), ("dwY", W.DWORD),
                ("dwXSize", W.DWORD), ("dwYSize", W.DWORD), ("dwXCountChars", W.DWORD),
                ("dwYCountChars", W.DWORD), ("dwFillAttribute", W.DWORD),
                ("dwFlags", W.DWORD), ("wShowWindow", W.WORD), ("cbReserved2", W.WORD),
                ("lpReserved2", ctypes.c_void_p), ("hStdInput", W.HANDLE),
                ("hStdOutput", W.HANDLE), ("hStdError", W.HANDLE)]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", W.HANDLE), ("hThread", W.HANDLE),
                ("dwProcessId", W.DWORD), ("dwThreadId", W.DWORD)]


def _apis():
    a = ctypes.WinDLL("advapi32", use_last_error=True)
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    a.SaferCreateLevel.argtypes = [W.DWORD, W.DWORD, W.DWORD, ctypes.POINTER(W.HANDLE),
                                   ctypes.c_void_p]
    a.SaferCreateLevel.restype = W.BOOL
    a.SaferComputeTokenFromLevel.argtypes = [W.HANDLE, W.HANDLE, ctypes.POINTER(W.HANDLE),
                                             W.DWORD, ctypes.c_void_p]
    a.SaferComputeTokenFromLevel.restype = W.BOOL
    a.SaferCloseLevel.argtypes = [W.HANDLE]
    a.SaferCloseLevel.restype = W.BOOL
    a.ConvertStringSidToSidW.argtypes = [W.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    a.ConvertStringSidToSidW.restype = W.BOOL
    a.GetLengthSid.argtypes = [ctypes.c_void_p]
    a.GetLengthSid.restype = W.DWORD
    a.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
    a.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
    a.GetSidSubAuthority.argtypes = [ctypes.c_void_p, W.DWORD]
    a.GetSidSubAuthority.restype = ctypes.POINTER(W.DWORD)
    a.SetTokenInformation.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD]
    a.SetTokenInformation.restype = W.BOOL
    a.GetTokenInformation.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD,
                                      ctypes.POINTER(W.DWORD)]
    a.GetTokenInformation.restype = W.BOOL
    a.CreateProcessAsUserW.argtypes = [W.HANDLE, W.LPCWSTR, W.LPWSTR, ctypes.c_void_p,
                                       ctypes.c_void_p, W.BOOL, W.DWORD, ctypes.c_void_p,
                                       W.LPCWSTR, ctypes.POINTER(STARTUPINFOW),
                                       ctypes.POINTER(PROCESS_INFORMATION)]
    a.CreateProcessAsUserW.restype = W.BOOL
    k.GetStdHandle.argtypes = [W.DWORD]
    k.GetStdHandle.restype = W.HANDLE
    k.SetHandleInformation.argtypes = [W.HANDLE, W.DWORD, W.DWORD]
    k.SetHandleInformation.restype = W.BOOL
    k.WaitForSingleObject.argtypes = [W.HANDLE, W.DWORD]
    k.WaitForSingleObject.restype = W.DWORD
    k.GetExitCodeProcess.argtypes = [W.HANDLE, ctypes.POINTER(W.DWORD)]
    k.GetExitCodeProcess.restype = W.BOOL
    k.TerminateProcess.argtypes = [W.HANDLE, W.UINT]
    k.TerminateProcess.restype = W.BOOL
    k.CloseHandle.argtypes = [W.HANDLE]
    k.CloseHandle.restype = W.BOOL
    k.LocalFree.argtypes = [ctypes.c_void_p]
    k.LocalFree.restype = ctypes.c_void_p
    return a, k


def _fail(what: str) -> OSError:
    return OSError(f"{what} failed (error {ctypes.get_last_error()})")


def _normal_token(a, k) -> W.HANDLE:
    level = W.HANDLE()
    if not a.SaferCreateLevel(SAFER_SCOPEID_USER, SAFER_LEVELID_NORMALUSER,
                              SAFER_LEVEL_OPEN, ctypes.byref(level), None):
        raise _fail("SaferCreateLevel")
    token = W.HANDLE()
    try:
        if not a.SaferComputeTokenFromLevel(level, None, ctypes.byref(token), 0, None):
            raise _fail("SaferComputeTokenFromLevel")
    finally:
        a.SaferCloseLevel(level)
    sid = ctypes.c_void_p()
    if not a.ConvertStringSidToSidW(MEDIUM_SID, ctypes.byref(sid)):
        raise _fail("ConvertStringSidToSidW")
    try:
        label = TOKEN_MANDATORY_LABEL(SID_AND_ATTRIBUTES(sid, SE_GROUP_INTEGRITY))
        size = ctypes.sizeof(label) + a.GetLengthSid(sid)
        if not a.SetTokenInformation(token, TOKEN_INTEGRITY_LEVEL, ctypes.byref(label), size):
            raise _fail("SetTokenInformation (integrity)")
    finally:
        k.LocalFree(sid)
    return token


def _token_level(a, token) -> tuple[bool, int]:
    """(elevated, integrity RID) as Windows reads the token."""
    elevated, got = W.DWORD(), W.DWORD()
    if not a.GetTokenInformation(token, TOKEN_ELEVATION, ctypes.byref(elevated),
                                 ctypes.sizeof(elevated), ctypes.byref(got)):
        raise _fail("GetTokenInformation (elevation)")
    buf = ctypes.create_string_buffer(256)
    if not a.GetTokenInformation(token, TOKEN_INTEGRITY_LEVEL, buf, len(buf), ctypes.byref(got)):
        raise _fail("GetTokenInformation (integrity)")
    sid = ctypes.cast(buf, ctypes.POINTER(TOKEN_MANDATORY_LABEL)).contents.Label.Sid
    count = a.GetSidSubAuthorityCount(sid).contents.value
    return bool(elevated.value), int(a.GetSidSubAuthority(sid, count - 1).contents.value)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cwd", default=None)
    ap.add_argument("--timeout", type=float, default=0.0)
    ap.add_argument("command", nargs=argparse.REMAINDER)
    args = ap.parse_args(argv)
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        ap.error("no program to start")
    a, k = _apis()
    try:
        token = _normal_token(a, k)
        elevated, rid = _token_level(a, token)
    except OSError as e:
        print(f"[normal-level] {NO_NORMAL_LEVEL}: {e}", flush=True)
        return 3
    print(f"[normal-level] token: elevated={elevated} integrity=0x{rid:04x}", flush=True)
    if elevated or rid >= HIGH_RID:
        print(f"[normal-level] {NO_NORMAL_LEVEL}: the copy still reads as administrator",
              flush=True)
        k.CloseHandle(token)
        return 3
    si = STARTUPINFOW()
    si.cb = ctypes.sizeof(si)
    si.dwFlags = STARTF_USESTDHANDLES
    # STD_INPUT_HANDLE, STD_OUTPUT_HANDLE, STD_ERROR_HANDLE: (DWORD)-10, -11, -12.
    handles = [k.GetStdHandle(n) for n in (0xFFFFFFF6, 0xFFFFFFF5, 0xFFFFFFF4)]
    for h in handles:
        if h:
            k.SetHandleInformation(h, HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT)
    si.hStdInput, si.hStdOutput, si.hStdError = handles
    pi = PROCESS_INFORMATION()
    line = ctypes.create_unicode_buffer(subprocess.list2cmdline(command))
    sys.stdout.flush()
    ok = a.CreateProcessAsUserW(token, None, line, None, None, True, 0, None,
                                args.cwd, ctypes.byref(si), ctypes.byref(pi))
    err = ctypes.get_last_error()
    k.CloseHandle(token)
    if not ok:
        print(f"[normal-level] not started: CreateProcessAsUser error {err}", flush=True)
        return 4
    k.CloseHandle(pi.hThread)
    try:
        wait = INFINITE if args.timeout <= 0 else int(args.timeout * 1000)
        if k.WaitForSingleObject(pi.hProcess, wait) == WAIT_TIMEOUT:
            k.TerminateProcess(pi.hProcess, 1)
            print(f"[normal-level] pid {pi.dwProcessId} did not exit within "
                  f"{args.timeout:g} s (ended)", flush=True)
            return 5
        code = W.DWORD()
        k.GetExitCodeProcess(pi.hProcess, ctypes.byref(code))
        return int(code.value)
    finally:
        k.CloseHandle(pi.hProcess)


if __name__ == "__main__":
    sys.exit(main())
