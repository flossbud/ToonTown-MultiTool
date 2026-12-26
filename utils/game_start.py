"""Start a game, or a game's own launcher, without handing it this
program's administrator rights.

On Windows a MultiTool that runs as administrator (the player started it
that way, or it restarted itself to drive a game that runs as
administrator) must not pass that token on: the program it starts is named
by settings any program of the player can write, and it lives in a folder
any program can write (TTR's installer makes its folder writable by
Everyone). So this is the one place that starts a game on Windows, and it
has exactly two ways:

- this program is not elevated (its token reads not elevated and below
  High): Popen as before, the game at this program's own level;
- this program is elevated: the token of the desktop shell (the Explorer of
  this same user, in this same session) through CreateProcessWithTokenW.
  The game starts suspended; its integrity is read before its first
  instruction runs, and a game above the shell's level is ended unrun.

Whatever cannot be read or done raises GameStartRefused. There is no path
from a failure to a start with this program's own token. On a machine with
UAC off the shell itself runs as administrator: the game then gets what a
double-click on the desktop gives it there, and the stamp says High. That
shell's token is a plain one (TokenElevationType Default). A shell whose
token is the elevated half of a split token (Full: Explorer restarted as
administrator with UAC on) is refused, and so is a "shell" window that
belongs to this program itself: neither is the player's desktop.

Links and files the app opens take the same door (open_as_desktop_user):
when elevated they go to the desktop shell, which opens them as the player;
when that fails they are not opened.

macOS requests separate responsibility for the game at spawn. Other
platforms keep host_popen, including the Flatpak env-fd.
"""
from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass

from utils.host_spawn import host_popen


SECURITY_MANDATORY_MEDIUM_RID = 0x2000
SECURITY_MANDATORY_HIGH_RID = 0x3000

_IL_NAMES = {0x0000: "Untrusted", 0x1000: "Low", 0x2000: "Medium",
             0x2100: "Medium+", 0x3000: "High", 0x4000: "System",
             0x5000: "Protected"}

_NOTE = "(MultiTool runs as administrator; a game never gets its rights)"
_NOTE_OPEN = "(MultiTool runs as administrator; what it opens never gets its rights)"

# The reasons a card can show (GameStartRefused.reason).
NO_SHELL = "no desktop shell is running"
OTHER_USER = "the desktop belongs to another user"
NO_PRIVILEGE = "Windows did not let MultiTool start it as the desktop user"
NO_SECLOGON = "the Secondary Logon service is off"
UNREADABLE_SELF = "MultiTool could not read its own rights"
UNREADABLE_SHELL = "the desktop shell's rights could not be read"
TOO_HIGH = "the game would have run with more rights than the desktop"
DESKTOP_ELEVATED = "the desktop itself runs as administrator"
START_FAILED = "Windows refused to start it"


class GameStartRefused(RuntimeError):
    """The game was not started: starting it would have handed it rights it
    must not have, or the safe way could not be taken. ``reason`` is one of
    the short phrases above."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


# TokenElevationType
ELEVATION_DEFAULT, ELEVATION_FULL, ELEVATION_LIMITED = 1, 2, 3


@dataclass(frozen=True)
class TokenFacts:
    elevated: bool          # TokenElevation
    integrity: int          # integrity RID
    user: str               # the user's SID, as a string
    session: int
    elevation_type: int = ELEVATION_DEFAULT   # TokenElevationType


def integrity_name(rid) -> str:
    if rid is None:
        return "unknown"
    return _IL_NAMES.get(rid, hex(rid))


def is_elevated(facts: TokenFacts) -> bool:
    """Elevated for this module: the token says so, or it reads High or
    above (an elevated token with UAC off, a service, SYSTEM)."""
    return bool(facts.elevated) or facts.integrity >= SECURITY_MANDATORY_HIGH_RID


def _same_desktop_user(own: TokenFacts, shell: TokenFacts) -> bool:
    return own.user == shell.user and own.session == shell.session


def _desktop_shell(api, refuse=None):
    """The desktop shell's pid, its token (a primary copy: the caller
    closes it) and its facts. Refuses a "shell" window that is this
    program's own and a shell running as the elevated half of a split token
    (both: not the player's desktop). ``refuse`` is _refuse for a game."""
    deny = refuse or _refuse
    try:
        shell_pid = api.shell_pid()
    except Exception as e:                                   # noqa: BLE001
        deny(NO_SHELL, e)
    if not shell_pid:
        deny(NO_SHELL)
    if int(shell_pid) == os.getpid():
        deny(NO_SHELL, "the shell window is MultiTool's own")
    try:
        token = api.shell_token(shell_pid)
    except Exception as e:                                   # noqa: BLE001
        deny(UNREADABLE_SHELL, e)
    try:
        shell = api.token_facts(token)
    except Exception as e:                                   # noqa: BLE001
        api.close(token)
        deny(UNREADABLE_SHELL, e)
    if shell.elevation_type == ELEVATION_FULL:
        api.close(token)
        deny(DESKTOP_ELEVATED)
    return shell_pid, token, shell


def card_text(reason: str) -> str:
    """The launch card's failed text for a refused start: the reason alone
    (the log line also says that MultiTool runs as administrator)."""
    return f"Not started: {reason}."


def _refuse(reason: str, detail=None, elevated: bool = True):
    line = f"[Launch] not started: {reason}"
    if elevated:
        line += f" {_NOTE}"
    if detail:
        line += f" [{detail}]"
    print(line)
    raise GameStartRefused(reason)


# --- the start ------------------------------------------------------------

def _mac_game(argv, cwd, env, stdout, stderr):
    """One failure policy. Never retry as an ordinary child of MultiTool."""
    from utils.macos_spawn import GameProcess, SpawnFailure
    reason = "the game could not be started"
    step = "prepare-start"
    number = None
    try:
        child = GameProcess(argv, cwd, env, stdout, stderr)
    except SpawnFailure as error:
        step, number = error.step, error.errno
        if error.missing or step == "responsibility_spawnattrs_setdisclaim":
            reason = "this macOS does not offer the separate start MultiTool needs"
    except OSError as error:
        number = error.errno
    except Exception:
        pass
    else:
        print(f"[Launch] game start=posix_spawn separate responsibility pid={child.pid}")
        return child
    # Refuse outside the handler. Do not chain an exception which could
    # carry an argument, path or environment record.
    detail = f"{step} errno={number}" if isinstance(number, int) else step
    _refuse(reason + ". You can still use the official launcher", detail, elevated=False)


def start_game(argv, *, cwd=None, env=None, stdout=None, stderr=None,
               forward_xauthority=True, shell_profile_keys=(), _api=None):
    """Start ``argv`` (a game, or a game's own launcher) and return a
    Popen-like object (pid, poll, wait, kill, returncode).

    Windows and macOS can raise GameStartRefused. Elsewhere: host_popen.
    Roll Call alone requests shell_profile_keys. Its helper gets the full
    same-user profile block and only the requested fields are kept for UI."""
    argv = [str(a) for a in argv]
    if sys.platform == "darwin" and _api is None:
        return _mac_game(argv, cwd, env, stdout, stderr)
    if sys.platform != "win32" and _api is None:
        return host_popen(argv, cwd=cwd, env=env,
                          forward_xauthority=forward_xauthority,
                          stdout=stdout, stderr=stderr)
    try:
        api = _api if _api is not None else _Win32Api()
        own = api.own_facts()
    except Exception as e:                                   # noqa: BLE001
        _refuse(UNREADABLE_SELF, e, elevated=False)
    if is_elevated(own):
        proc, il = _start_as_shell_user(api, own, argv, cwd, env, stdout, stderr, shell_profile_keys)
        how = "shell"
    else:
        proc = api.popen_own(argv, cwd=cwd, env=env, stdout=stdout, stderr=stderr)
        il = api.process_integrity_by_pid(proc.pid)
        how = "own"
    print(f"[Launch] game start={how} integrity={integrity_name(il)} pid={proc.pid}")
    return proc


def _start_as_shell_user(api, own, argv, cwd, env, stdout, stderr, profile_keys=()):
    """The elevated way: the desktop shell's token, started suspended,
    checked, then resumed. Returns (process, its integrity)."""
    _shell_pid, token, shell = _desktop_shell(api)
    try:
        if not _same_desktop_user(own, shell):
            _refuse(OTHER_USER)
        if profile_keys and is_elevated(shell):
            _refuse(DESKTOP_ELEVATED)
        try:
            if profile_keys:
                env = api.profile_environment(token)
            started = api.create_with_token(token, argv, cwd, env, stdout, stderr)
        except PermissionError as e:
            _refuse(NO_PRIVILEGE, e)
        except ConnectionError as e:
            _refuse(NO_SECLOGON, e)
        except Exception as e:                               # noqa: BLE001
            _refuse(START_FAILED, e)
    finally:
        api.close(token)
    hprocess, hthread, pid = started
    try:
        child_il = api.process_integrity(hprocess)
    except Exception as e:                                   # noqa: BLE001
        child_il = None
        detail = e
    else:
        detail = None
    if child_il is None or child_il > shell.integrity:
        api.terminate(hprocess)
        api.close(hthread)
        api.close(hprocess)
        _refuse(TOO_HIGH if child_il is not None else UNREADABLE_SHELL,
                detail or f"game {integrity_name(child_il)}, "
                          f"desktop {integrity_name(shell.integrity)}")
    try:
        api.resume(hthread)
    except Exception as e:                                   # noqa: BLE001
        # Never left suspended with the play cookie in its environment.
        ended = True
        try:
            api.terminate(hprocess)
        except Exception:                                    # noqa: BLE001
            ended = False
        for step in (lambda: api.close(hthread), lambda: api.close(hprocess)):
            try:
                step()
            except Exception:                                # noqa: BLE001
                pass
        if not ended:
            print(f"[Launch] the game could not be resumed or ended: it is left "
                  f"suspended (pid {pid})", flush=True)
        _refuse(START_FAILED, e)
    api.close(hthread)
    proc = ShellStartedProcess(api, hprocess, pid, argv)
    if profile_keys:
        proc.profile_fields = {key: env[key] for key in profile_keys if key in env}
    return proc, child_il


class ShellStartedProcess:
    """What the launchers keep of a game started with the shell's token: the
    Popen calls they use, over the process handle. The handle stays open for
    the object's life, so poll() from one thread and wait() from another
    never meet a closed handle."""

    def __init__(self, api, hprocess, pid, args):
        self._api = api
        self._h = hprocess
        self.pid = pid
        self.args = args
        self.returncode = None

    def poll(self):
        if self.returncode is None and self._api.wait(self._h, 0):
            self.returncode = self._api.exit_code(self._h)
        return self.returncode

    def wait(self, timeout=None):
        if self.returncode is not None:
            return self.returncode
        ms = None if timeout is None else max(0, int(timeout * 1000))
        if not self._api.wait(self._h, ms):
            raise subprocess.TimeoutExpired(self.args, timeout)
        self.returncode = self._api.exit_code(self._h)
        return self.returncode

    def kill(self):
        if self.poll() is None:
            self._api.terminate(self._h)

    terminate = kill

    def __del__(self):
        h, self._h = getattr(self, "_h", None), None
        if h:
            try:
                self._api.close(h)
            except Exception:                               # noqa: BLE001
                pass


# --- links and files --------------------------------------------------------

def running_elevated(_api=None) -> bool:
    """True when this program must not open things with its own token:
    Windows, and elevated or unreadable (unreadable counts as elevated, so
    a failure never opens a page as administrator).

    Two readings of "elevated" on purpose; do not make them one. This one
    (TokenElevation, or integrity High or above; unreadable counts) guards
    what must never run with administrator power: the game-start door, the
    links and files opened through the shell, and every update door
    (utils/update_level). E3's offer to restart as administrator reads
    integrity alone (utils/win32_integrity.is_running_elevated). They
    disagree only on a token no player has: a restricted copy of an
    administrator token marked Medium, which Windows still calls elevated
    (GitHub's runner, scripts/start_at_normal_level.py). Each fails safe for
    what it guards: a false "elevated" here costs a feature (the shell's
    token, no update), a false "not elevated" there only shows the offer."""
    if sys.platform != "win32" and _api is None:
        return False
    try:
        api = _api if _api is not None else _Win32Api()
        return is_elevated(api.own_facts())
    except Exception:                                       # noqa: BLE001
        return True


def open_as_desktop_user(target: str, _api=None) -> bool:
    """Open a URL or a file through the desktop shell, as the player (the
    Explorer of this desktop opens it). False when that cannot be done; it
    is then not opened. The shell is checked as for a game (_desktop_shell),
    but may be another user's: what it opens runs as the desktop's user."""
    try:
        api = _api if _api is not None else _Win32Api()
        _pid, token, _facts = _desktop_shell(api, refuse=_not_opened)
        api.close(token)
        api.shell_open(target)
    except Exception as e:                                  # noqa: BLE001
        print(f"[Launch] not opened: {_redact(target)} {_NOTE_OPEN} [{e}]")
        return False
    return True


def _not_opened(reason: str, detail=None, elevated: bool = True):
    raise OSError(reason + (f": {detail}" if detail else ""))


def _redact(target: str) -> str:
    """A link or a path for the log: the scheme and host, or the file name."""
    if "://" in target:
        scheme, rest = target.split("://", 1)
        return f"{scheme}://{rest.split('/', 1)[0]}/…"
    return target.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


# --- Windows ----------------------------------------------------------------

class _Win32Api:
    """The Windows calls, in one place (ctypes; pywin32 only for the
    shell's COM objects). Tests replace this object."""

    TOKEN_QUERY = 0x0008
    TOKEN_DUPLICATE = 0x0002
    TOKEN_ASSIGN_PRIMARY = 0x0001
    TOKEN_ADJUST_DEFAULT = 0x0080
    TOKEN_ADJUST_SESSIONID = 0x0100
    TOKEN_ADJUST_PRIVILEGES = 0x0020
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    TokenUser, TokenSessionId, TokenElevation, TokenIntegrityLevel = 1, 12, 20, 25
    TokenElevationType = 18
    SecurityImpersonation, TokenPrimary = 2, 1
    CREATE_SUSPENDED = 0x00000004
    CREATE_NEW_PROCESS_GROUP = 0x00000200
    CREATE_UNICODE_ENVIRONMENT = 0x00000400
    CREATE_NO_WINDOW = 0x08000000
    STARTF_USESTDHANDLES = 0x00000100
    WAIT_OBJECT_0, WAIT_TIMEOUT, INFINITE = 0, 0x102, 0xFFFFFFFF
    ERROR_PRIVILEGE_NOT_HELD = 1314
    RPC_ERRORS = (1722, 1753, 1058, 1068)   # server unavailable, no endpoint, service disabled / dependency

    def __init__(self):
        import ctypes
        from ctypes import wintypes as w
        self._c = ctypes
        self._w = w
        self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.a32 = ctypes.WinDLL("advapi32", use_last_error=True)
        self.u32 = ctypes.WinDLL("user32", use_last_error=True)
        k, a, u = self.k32, self.a32, self.u32
        H, D, B = w.HANDLE, w.DWORD, w.BOOL
        k.GetCurrentProcess.restype = H
        k.OpenProcess.argtypes = [D, B, D]
        k.OpenProcess.restype = H
        k.CloseHandle.argtypes = [H]
        k.ResumeThread.argtypes = [H]
        k.ResumeThread.restype = D
        k.TerminateProcess.argtypes = [H, ctypes.c_uint]
        k.WaitForSingleObject.argtypes = [H, D]
        k.WaitForSingleObject.restype = D
        k.GetExitCodeProcess.argtypes = [H, ctypes.POINTER(D)]
        a.OpenProcessToken.argtypes = [H, D, ctypes.POINTER(H)]
        a.GetTokenInformation.argtypes = [H, ctypes.c_int, ctypes.c_void_p, D, ctypes.POINTER(D)]
        a.DuplicateTokenEx.argtypes = [H, D, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                       ctypes.POINTER(H)]
        a.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
        a.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
        a.GetSidSubAuthority.argtypes = [ctypes.c_void_p, D]
        a.GetSidSubAuthority.restype = ctypes.POINTER(D)
        a.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(w.LPWSTR)]
        a.LookupPrivilegeValueW.argtypes = [w.LPCWSTR, w.LPCWSTR, ctypes.c_void_p]
        a.AdjustTokenPrivileges.argtypes = [H, B, ctypes.c_void_p, D, ctypes.c_void_p,
                                            ctypes.c_void_p]
        a.CreateProcessWithTokenW.argtypes = [H, D, w.LPCWSTR, w.LPWSTR, D, ctypes.c_void_p,
                                              w.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p]
        u.GetShellWindow.restype = w.HWND
        u.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(D)]
        k.LocalFree.argtypes = [ctypes.c_void_p]

    # tokens

    def _err(self, what):
        code = self._c.get_last_error()
        return OSError(code, f"{what} failed (error {code})")

    def _open_token(self, hprocess, access):
        tok = self._w.HANDLE()
        if not self.a32.OpenProcessToken(hprocess, access, self._c.byref(tok)):
            raise self._err("OpenProcessToken")
        return tok.value

    def _info(self, token, cls):
        c, w = self._c, self._w
        need = w.DWORD()
        self.a32.GetTokenInformation(token, cls, None, 0, c.byref(need))
        buf = c.create_string_buffer(max(need.value, 4))
        if not self.a32.GetTokenInformation(token, cls, buf, len(buf), c.byref(need)):
            raise self._err("GetTokenInformation")
        return buf

    def _sid_at(self, buf):
        return self._c.cast(buf, self._c.POINTER(self._c.c_void_p))[0]

    def _integrity(self, token):
        sid = self._sid_at(self._info(token, self.TokenIntegrityLevel))
        n = self.a32.GetSidSubAuthorityCount(sid)[0]
        return int(self.a32.GetSidSubAuthority(sid, n - 1)[0])

    def token_facts(self, token) -> TokenFacts:
        c, w = self._c, self._w
        elevated = c.cast(self._info(token, self.TokenElevation),
                          c.POINTER(w.DWORD))[0]
        elevation_type = c.cast(self._info(token, self.TokenElevationType),
                                c.POINTER(w.DWORD))[0]
        session = c.cast(self._info(token, self.TokenSessionId), c.POINTER(w.DWORD))[0]
        user_buf = self._info(token, self.TokenUser)
        text = w.LPWSTR()
        if not self.a32.ConvertSidToStringSidW(self._sid_at(user_buf), c.byref(text)):
            raise self._err("ConvertSidToStringSidW")
        try:
            user = text.value
        finally:
            self.k32.LocalFree(text)
        return TokenFacts(bool(elevated), self._integrity(token), user, int(session),
                          int(elevation_type))

    def own_facts(self) -> TokenFacts:
        tok = self._open_token(self.k32.GetCurrentProcess(), self.TOKEN_QUERY)
        try:
            return self.token_facts(tok)
        finally:
            self.k32.CloseHandle(tok)

    def process_integrity(self, hprocess) -> int:
        tok = self._open_token(hprocess, self.TOKEN_QUERY)
        try:
            return self._integrity(tok)
        finally:
            self.k32.CloseHandle(tok)

    def process_integrity_by_pid(self, pid):
        h = self.k32.OpenProcess(self.PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not h:
            return None
        try:
            return self.process_integrity(h)
        except OSError:
            return None
        finally:
            self.k32.CloseHandle(h)

    # the shell

    def shell_pid(self) -> int:
        hwnd = self.u32.GetShellWindow()
        if not hwnd:
            return 0
        pid = self._w.DWORD()
        self.u32.GetWindowThreadProcessId(hwnd, self._c.byref(pid))
        return int(pid.value)

    def shell_token(self, pid):
        """A primary copy of the shell process's token."""
        c, w = self._c, self._w
        h = self.k32.OpenProcess(self.PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not h:
            raise self._err("OpenProcess(shell)")
        try:
            tok = self._open_token(h, self.TOKEN_DUPLICATE | self.TOKEN_QUERY)
        finally:
            self.k32.CloseHandle(h)
        try:
            primary = w.HANDLE()
            access = (self.TOKEN_QUERY | self.TOKEN_DUPLICATE | self.TOKEN_ASSIGN_PRIMARY
                      | self.TOKEN_ADJUST_DEFAULT | self.TOKEN_ADJUST_SESSIONID)
            if not self.a32.DuplicateTokenEx(tok, access, None, self.SecurityImpersonation,
                                             self.TokenPrimary, c.byref(primary)):
                raise self._err("DuplicateTokenEx")
            return primary.value
        finally:
            self.k32.CloseHandle(tok)

    def profile_environment(self, token):
        """Snapshot what Windows supplies for this shell token without
        inheriting any variables from the administrator process."""
        c, w = self._c, self._w
        userenv = c.WinDLL("userenv", use_last_error=True)
        userenv.CreateEnvironmentBlock.argtypes = [c.POINTER(c.c_void_p), w.HANDLE, w.BOOL]
        userenv.CreateEnvironmentBlock.restype = w.BOOL
        userenv.DestroyEnvironmentBlock.argtypes = [c.c_void_p]
        userenv.DestroyEnvironmentBlock.restype = w.BOOL
        block = c.c_void_p()
        if not userenv.CreateEnvironmentBlock(c.byref(block), token, False):
            raise self._err("CreateEnvironmentBlock")
        try:
            env = {}
            cursor = block.value
            while (entry := c.wstring_at(cursor)):
                # Skip a leading '=' when finding the name/value separator
                # of a per-drive working directory. Count UTF-16 code units.
                split = entry.index("=", 1)
                env[entry[:split].upper()] = entry[split + 1:]
                cursor += len(entry.encode("utf-16-le", "surrogatepass")) + 2
            return env
        finally:
            userenv.DestroyEnvironmentBlock(block)

    def _enable_privileges(self, names):
        """Enable privileges this token holds (an elevated administrator
        holds SeImpersonatePrivilege); a missing one is left to the start
        to report."""
        c, w = self._c, self._w

        class LUID(c.Structure):
            _fields_ = [("Low", w.DWORD), ("High", c.c_long)]

        class LA(c.Structure):
            _fields_ = [("Luid", LUID), ("Attributes", w.DWORD)]

        class TP(c.Structure):
            _fields_ = [("Count", w.DWORD), ("Privileges", LA * 1)]

        tok = self._open_token(self.k32.GetCurrentProcess(),
                               self.TOKEN_ADJUST_PRIVILEGES | self.TOKEN_QUERY)
        try:
            for name in names:
                tp = TP()
                tp.Count = 1
                if not self.a32.LookupPrivilegeValueW(None, name,
                                                      c.byref(tp.Privileges[0].Luid)):
                    continue
                tp.Privileges[0].Attributes = 0x2      # SE_PRIVILEGE_ENABLED
                self.a32.AdjustTokenPrivileges(tok, False, c.byref(tp), 0, None, None)
        finally:
            self.k32.CloseHandle(tok)

    def create_with_token(self, token, argv, cwd, env, stdout, stderr):
        """CreateProcessWithTokenW, suspended. Returns (hProcess, hThread,
        pid). PermissionError: the privilege is not held; ConnectionError:
        the Secondary Logon service cannot be reached."""
        import msvcrt
        c, w = self._c, self._w

        class SI(c.Structure):
            _fields_ = [("cb", w.DWORD), ("lpReserved", w.LPWSTR), ("lpDesktop", w.LPWSTR),
                        ("lpTitle", w.LPWSTR), ("dwX", w.DWORD), ("dwY", w.DWORD),
                        ("dwXSize", w.DWORD), ("dwYSize", w.DWORD),
                        ("dwXCountChars", w.DWORD), ("dwYCountChars", w.DWORD),
                        ("dwFillAttribute", w.DWORD), ("dwFlags", w.DWORD),
                        ("wShowWindow", w.WORD), ("cbReserved2", w.WORD),
                        ("lpReserved2", c.c_void_p), ("hStdInput", w.HANDLE),
                        ("hStdOutput", w.HANDLE), ("hStdError", w.HANDLE)]

        class PI(c.Structure):
            _fields_ = [("hProcess", w.HANDLE), ("hThread", w.HANDLE),
                        ("dwProcessId", w.DWORD), ("dwThreadId", w.DWORD)]

        self._enable_privileges(("SeImpersonatePrivilege", "SeIncreaseQuotaPrivilege"))
        si = SI()
        si.cb = c.sizeof(SI)
        null_fd = None
        if stdout is not None or stderr is not None:
            null_fd = os.open(os.devnull, os.O_RDONLY)
            si.dwFlags |= self.STARTF_USESTDHANDLES
            si.hStdInput = msvcrt.get_osfhandle(null_fd)
            si.hStdOutput = msvcrt.get_osfhandle(stdout.fileno()) if stdout is not None else None
            si.hStdError = msvcrt.get_osfhandle(stderr.fileno()) if stderr is not None else None
        pi = PI()
        cmdline = c.create_unicode_buffer(subprocess.list2cmdline(argv))
        block = _env_block(env)
        env_buf = c.create_unicode_buffer(block) if block is not None else None
        # The game is a console program (TTREngine64.exe is subsystem 3).
        # DETACHED_PROCESS, the Popen way, is refused here (error 87), and
        # without a flag the Secondary Logon service gives it a console
        # window beside the game; CREATE_NO_WINDOW gives it none.
        flags = (self.CREATE_SUSPENDED | self.CREATE_NEW_PROCESS_GROUP
                 | self.CREATE_UNICODE_ENVIRONMENT | self.CREATE_NO_WINDOW)
        try:
            ok = self.a32.CreateProcessWithTokenW(
                token, 0, None, cmdline, flags,
                c.cast(env_buf, c.c_void_p) if env_buf is not None else None,
                cwd, c.byref(si), c.byref(pi))
            code = c.get_last_error()
        finally:
            if null_fd is not None:
                os.close(null_fd)
        if not ok:
            if code == self.ERROR_PRIVILEGE_NOT_HELD:
                raise PermissionError(code, "CreateProcessWithTokenW: privilege not held")
            if code in self.RPC_ERRORS:
                raise ConnectionError(code, "CreateProcessWithTokenW: Secondary Logon unreachable")
            raise OSError(code, f"CreateProcessWithTokenW failed (error {code})")
        return pi.hProcess, pi.hThread, int(pi.dwProcessId)

    # processes

    def resume(self, hthread):
        if self.k32.ResumeThread(hthread) == 0xFFFFFFFF:
            raise self._err("ResumeThread")

    def terminate(self, hprocess):
        self.k32.TerminateProcess(hprocess, 1)

    def wait(self, hprocess, ms) -> bool:
        r = self.k32.WaitForSingleObject(hprocess, self.INFINITE if ms is None else ms)
        return r == self.WAIT_OBJECT_0

    def exit_code(self, hprocess) -> int:
        code = self._w.DWORD()
        self.k32.GetExitCodeProcess(hprocess, self._c.byref(code))
        return int(code.value)

    def close(self, handle):
        if handle:
            self.k32.CloseHandle(handle)

    def popen_own(self, argv, *, cwd, env, stdout, stderr):
        """The not-elevated way, as the launchers did it: out of a parent
        Job (so closing MultiTool does not end the game), no console.
        Reached only after the token was read as not elevated."""
        flags = (subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
                 | subprocess.CREATE_BREAKAWAY_FROM_JOB)
        try:
            return subprocess.Popen(argv, cwd=cwd, env=env, stdout=stdout,
                                    stderr=stderr, creationflags=flags)
        except OSError as e:
            if getattr(e, "winerror", None) != 5:
                raise
            return subprocess.Popen(argv, cwd=cwd, env=env, stdout=stdout, stderr=stderr,
                                    creationflags=flags & ~subprocess.CREATE_BREAKAWAY_FROM_JOB)

    def shell_open(self, target: str):
        """IShellDispatch2::ShellExecute on the desktop's own shell object:
        Explorer opens it, as the player (Raymond Chen, "How can I launch
        an unelevated process from my elevated process and vice versa?")."""
        import pythoncom
        import pywintypes
        from win32com.shell import shell

        try:
            pythoncom.CoInitialize()
        except pythoncom.com_error:
            pass
        # Use raw IDispatch and concrete types throughout. Even pythoncom's
        # untyped argument conversion imports the generated client, which
        # unpickles a cache in the player's temporary folder.
        windows = pythoncom.CoCreateInstance(
            pywintypes.IID("{9BA05972-F6A8-11CF-A442-00A0C90A8F39}"), None,
            pythoncom.CLSCTX_LOCAL_SERVER, pythoncom.IID_IDispatch)
        dispatch = (pythoncom.VT_DISPATCH, 0)
        integer = (pythoncom.VT_I4, pythoncom.PARAMFLAG_FIN)
        empty = (pythoncom.VT_EMPTY, pythoncom.PARAMFLAG_FIN)
        hwnd_out = (pythoncom.VT_I4 | pythoncom.VT_BYREF, pythoncom.PARAMFLAG_FOUT)
        desktop, _hwnd = windows.InvokeTypes(
            windows.GetIDsOfNames("FindWindowSW"), 0, pythoncom.DISPATCH_METHOD, dispatch,
            (integer, empty, integer, hwnd_out, integer),
            0, None, 8, 0, 1)  # CSIDL_DESKTOP, SWC_DESKTOP, SWFO_NEEDDISPATCH
        if desktop is None:
            raise OSError("no desktop shell window")
        provider = desktop.QueryInterface(pythoncom.IID_IServiceProvider)
        browser = provider.QueryService(
            pywintypes.IID("{4C96BE40-915C-11CF-99D3-00AA004AE837}"),   # SID_STopLevelBrowser
            shell.IID_IShellBrowser)
        view = browser.QueryActiveShellView()
        background = view.GetItemObject(0, pythoncom.IID_IDispatch)   # SVGIO_BACKGROUND
        app = background.InvokeTypes(
            background.GetIDsOfNames("Application"), 0, pythoncom.DISPATCH_PROPERTYGET,
            dispatch, ())
        string = (pythoncom.VT_BSTR, pythoncom.PARAMFLAG_FIN)
        app.InvokeTypes(
            app.GetIDsOfNames("ShellExecute"), 0, pythoncom.DISPATCH_METHOD,
            (pythoncom.VT_VOID, 0), (string, string, string, string, integer),
            target, "", "", "open", 1)


def _env_block(env):
    """A CREATE_UNICODE_ENVIRONMENT block, or None to pass none."""
    if env is None:
        return None
    parts = []
    for key, value in sorted(env.items(), key=lambda kv: str(kv[0]).upper()):
        key, value = str(key), str(value)
        if not key or "=" in key[1:] or "\0" in key or "\0" in value:
            raise ValueError(f"environment name or value not allowed: {key!r}")
        parts.append(f"{key}={value}\0")
    return "".join(parts) + "\0"
