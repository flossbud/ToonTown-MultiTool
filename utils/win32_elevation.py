"""Windows-only elevated relaunch helper. A higher-integrity game blocks our
synthetic input (UIPI); relaunching elevated raises our integrity to match.
os.execv / ShellExecute without the 'runas' verb keep the current integrity, so
elevation specifically requires ShellExecuteEx with verb='runas'."""
from __future__ import annotations

import base64
import json
import ntpath
import os
import subprocess
import sys
from typing import NamedTuple

ELEVATION_RESTART_FLAG = "--elevation-restart=uipi"

# Windows starts an elevated process with a fresh environment, so a variable
# set for this one start would vanish from the elevated copy. These ride along
# on the command line, and restore_forwarded_env() puts them back first thing.
# Only these: what a player's own start may set. Never a trace switch, a file
# name or a debug switch: the elevated copy's key hook sees keys a normal
# program cannot, and it must not write them where a normal program said.
ENV_FORWARD_FLAG = "--elevation-env"
ENV_FORWARDED = ("TTMT_UI_SCALE", "TTMT_NEXT_UI", "TTMT_GRANDSTAND")
_ENV_PARAM_MAX_CHARS = 8000

# The process that started the elevated copy, so the copy can tell its
# predecessor (still exiting, still holding the single-copy lock) from any
# other running copy. See utils/instance_guard.py.
HANDOVER_FLAG = "--handover-from"

# The predecessor stays until the elevated copy has looked at it (the check
# below needs it alive), then quits; at most this long.
_HANDOVER_EVENT = "Local\\ToonTownMultiTool-restart-checked-{pid}"
_HANDOVER_WAIT_MS = 5000

# One-shot/internal modes that must NOT be forwarded into the relaunched GUI.
_ONE_SHOT_FLAGS = {"--self-check", "--self-check-keyring", "--apply-installer-config"}
# Flags that consume a following value (so we drop the value too).
_ONE_SHOT_WITH_VALUE = {"--apply-installer-config"}


def build_relaunch_params(argv) -> list:
    """Filter one-shot modes out of argv (argv = sys.argv[1:]) and append the
    elevation-restart flag exactly once. Handles both space-separated
    (`--apply-installer-config PATH`) and equals (`--flag=value`) forms. A
    space-separated value is dropped ONLY when the following token looks like a
    value (not another `-` flag), so an immediately-following unrelated flag is
    never swallowed."""
    out = []
    i, n = 0, len(argv)
    while i < n:
        tok = argv[i]
        base = tok.split("=", 1)[0]
        if base in (ENV_FORWARD_FLAG, HANDOVER_FLAG):
            i += 1              # a stale copy; the caller adds a fresh one
            continue
        if base in _ONE_SHOT_FLAGS:
            if (base in _ONE_SHOT_WITH_VALUE and "=" not in tok
                    and i + 1 < n and not argv[i + 1].startswith("-")):
                i += 1          # also drop the space-separated value token
            i += 1
            continue
        out.append(tok)
        i += 1
    if ELEVATION_RESTART_FLAG not in out:
        out.append(ELEVATION_RESTART_FLAG)
    return out


def env_forward_param(environ) -> str | None:
    """`--elevation-env=<data>` carrying this process's ENV_FORWARDED
    variables, or None when there are none (or far too many to fit a
    command line)."""
    carried = {k.upper(): v for k, v in environ.items() if k.upper() in ENV_FORWARDED}
    if not carried:
        return None
    data = base64.urlsafe_b64encode(
        json.dumps(carried, sort_keys=True).encode("utf-8")).decode("ascii")
    if len(data) > _ENV_PARAM_MAX_CHARS:
        return None
    return f"{ENV_FORWARD_FLAG}={data}"


def restore_forwarded_env(argv=None, environ=None, checked=None) -> int:
    """Put back the variables an unelevated parent forwarded, and take the
    flag out of argv. Must run before anything reads a TTMT_* variable.
    Only ENV_FORWARDED names are accepted, so the command line cannot be used
    to set anything else, and only from a checked restart (restart_check):
    otherwise the flag is taken out unread. ``checked`` is that check's
    answer (True/False) when the caller already has it. Returns how many
    variables were restored; never raises."""
    argv = sys.argv if argv is None else argv
    environ = os.environ if environ is None else environ
    restored = 0
    tokens = [t for t in argv[1:] if t.split("=", 1)[0] == ENV_FORWARD_FLAG]
    why = "not a checked restart"
    if tokens and checked is None:
        checked, why = restart_checked(argv[1:])
    for tok in tokens:
        argv.remove(tok)
        if not checked:
            print(f"[Elevation] forwarded settings dropped unread ({why})")
            continue
        try:
            carried = json.loads(base64.urlsafe_b64decode(tok.split("=", 1)[1]))
            for key, value in carried.items():
                if (isinstance(key, str) and isinstance(value, str)
                        and key.upper() in ENV_FORWARDED):
                    environ[key.upper()] = value
                    restored += 1
        except Exception:
            pass
    return restored


# ── Is this the restart MultiTool asked for? ──────────────────────────────
#
# --elevation-env (and the stamp's "restarted ... for a game") are believed
# only when: Windows; this process runs as administrator; both the restart
# flag and --handover-from are on the command line; and the predecessor it
# names is alive, is this same program, started before this process, and is
# this process's parent (a run from source in a venv: the venv's python.exe
# launcher in between). Anything else: dropped unread.

_restart_result: tuple | None = None


def _same_path(a, b) -> bool:
    return bool(a) and bool(b) and os.path.normcase(os.path.abspath(a)) == \
        os.path.normcase(os.path.abspath(b))


def predecessor_named(argv):
    """The pid after --handover-from, or None."""
    for tok in argv:
        name, _, value = tok.partition("=")
        if name == HANDOVER_FLAG:
            try:
                pid = int(value)
            except ValueError:
                return None
            return pid if pid > 0 else None
    return None


def restart_check(argv, *, platform, facts, own_pid, launcher=None) -> tuple:
    """Pure over ``facts``: (True, "checked") or (False, why)."""
    if platform != "win32":
        return False, "not Windows"
    if ELEVATION_RESTART_FLAG not in argv:
        return False, "no restart flag"
    pred = predecessor_named(argv)
    if pred is None:
        return False, "no predecessor named"
    try:
        if not facts.elevated():
            return False, "not elevated"
        parents = facts.parents()
        parent = parents.get(own_pid)
        if parent != pred:
            through_launcher = (launcher and parent and parents.get(parent) == pred
                                and _same_path(facts.image(parent), launcher))
            if not through_launcher:
                return False, "the predecessor is not this process's parent"
        if not facts.alive(pred):
            return False, "the predecessor has ended"
        if not _same_path(facts.image(own_pid), facts.image(pred)):
            return False, "the predecessor is another program"
        t_pred, t_own = facts.created(pred), facts.created(own_pid)
        if t_pred is None or t_own is None or not t_pred < t_own:
            return False, "the predecessor did not start before this process"
    except Exception as e:  # noqa: BLE001
        return False, f"could not be checked: {e}"
    return True, "checked"


def restart_checked(argv=None) -> tuple:
    """restart_check for this process, read once; then tells the predecessor
    it may quit. Never raises."""
    global _restart_result
    if _restart_result is None:
        argv = list(sys.argv[1:]) if argv is None else list(argv)
        try:
            facts = _WinFacts() if sys.platform == "win32" else None
            launcher = None if getattr(sys, "frozen", False) else sys.executable
            _restart_result = restart_check(argv, platform=sys.platform, facts=facts,
                                            own_pid=os.getpid(), launcher=launcher)
        except Exception as e:  # noqa: BLE001
            _restart_result = (False, f"could not be checked: {e}")
        pred = predecessor_named(argv)
        if sys.platform == "win32" and pred is not None:
            _signal_handover(pred)
    return _restart_result


class _WinFacts:
    """The Windows reads restart_check needs. Tests use a fake."""

    def elevated(self) -> bool:
        from utils.win32_integrity import own_integrity_level
        il = own_integrity_level()
        return il is not None and il >= 0x3000

    def parents(self) -> dict:
        from utils import win32_process
        return win32_process.parents()

    def image(self, pid):
        from utils import win32_process
        return win32_process.image_path(pid)

    def alive(self, pid) -> bool:
        from utils import win32_process
        return win32_process.alive(pid)

    def created(self, pid):
        from utils import win32_process
        return win32_process.created(pid)


def _handover_event():
    """The predecessor's side: an unset event the elevated copy sets once it
    has looked at this process. None when it cannot be made."""
    try:
        import ctypes
        from ctypes import wintypes as w
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateEventW.restype = w.HANDLE
        k.CreateEventW.argtypes = [ctypes.c_void_p, w.BOOL, w.BOOL, w.LPCWSTR]
        return k.CreateEventW(None, True, False, _HANDOVER_EVENT.format(pid=os.getpid())) or None
    except Exception:  # noqa: BLE001
        return None


def _wait_handover(event, ms=_HANDOVER_WAIT_MS) -> None:
    if not event:
        return
    try:
        import ctypes
        from ctypes import wintypes as w
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
        k.CloseHandle.argtypes = [w.HANDLE]
        k.WaitForSingleObject(event, ms)
        k.CloseHandle(event)
    except Exception:  # noqa: BLE001
        pass


def _signal_handover(pred) -> None:
    """The elevated copy's side: tell the predecessor it may quit."""
    try:
        import ctypes
        from ctypes import wintypes as w
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenEventW.restype = w.HANDLE
        k.OpenEventW.argtypes = [w.DWORD, w.BOOL, w.LPCWSTR]
        k.SetEvent.argtypes = [w.HANDLE]
        k.CloseHandle.argtypes = [w.HANDLE]
        h = k.OpenEventW(0x0002, False, _HANDOVER_EVENT.format(pid=int(pred)))  # EVENT_MODIFY_STATE
        if h:
            k.SetEvent(h)
            k.CloseHandle(h)
    except Exception:  # noqa: BLE001
        pass


def _relaunch_params(user_argv, environ) -> list:
    """Full parameter list for the elevated copy."""
    params = build_relaunch_params(user_argv)
    forwarded = env_forward_param(environ)
    if forwarded:
        params.append(forwarded)
    params.append(f"{HANDOVER_FLAG}={os.getpid()}")
    return params


# ── The level at startup ───────────────────────────────────────────────────
#
# MultiTool starts at the level it was started at: nothing asks for
# administrator access at start. A game started the normal way runs at the
# same level as an unelevated MultiTool, so nothing is blocked. Only a game the
# player runs as administrator themselves is above it; MultiTool offers the
# restart then, for that game (utils/elevation_offer.py).

# Helper and one-shot modes: never the interactive app.
_HELPER_FLAGS = _ONE_SHOT_FLAGS | {"--ghost-renderer"}
# The same modes never open a window (the single-copy guard skips them too).
NO_WINDOW_FLAGS = frozenset(_HELPER_FLAGS)

ELEVATED = "elevated"          # running as administrator
NOT_ELEVATED = "not elevated"
SKIPPED = "skipped"            # not read (not Windows, a helper mode)
UNKNOWN = "unknown"            # could not be read

# The reasons the stamp gives.
STARTED_ELEVATED = "started as administrator"
RESTARTED_FOR_A_GAME = "restarted as administrator for a game"
SPLIT_TOKEN = "administrator with a limited token"
NOT_AN_ADMINISTRATOR = "this Windows account is not an administrator"
SANDBOXED = "sandboxed process"
UNREADABLE = "could not read this process's integrity level"


class StartupElevation(NamedTuple):
    state: str
    reason: str

    def stamp(self) -> str:
        return f"[Elevation] {self.state} ({self.reason})"


_startup_result: StartupElevation | None = None


def decide_startup_elevation(platform, argv, read_integrity,
                             read_elevation_type, restart_ok=False) -> StartupElevation:
    """Pure: this process's level and why. ``argv`` is the user argv
    (sys.argv[1:]). The readers are only called when the answer depends on
    them. ``restart_ok``: restart_checked's answer; "restarted ... for a
    game" is said only then, never from the command line alone. Nothing here
    asks for anything."""
    from utils.win32_integrity import (
        SECURITY_MANDATORY_HIGH_RID, SECURITY_MANDATORY_MEDIUM_RID,
        TOKEN_ELEVATION_TYPE_LIMITED,
    )
    if platform != "win32":
        return StartupElevation(SKIPPED, "not Windows")
    for tok in argv:
        if tok.split("=", 1)[0] in _HELPER_FLAGS:
            return StartupElevation(SKIPPED, f"{tok.split('=', 1)[0]} mode")
    integrity = read_integrity()
    if integrity is None:
        return StartupElevation(UNKNOWN, UNREADABLE)
    if integrity >= SECURITY_MANDATORY_HIGH_RID:
        why = RESTARTED_FOR_A_GAME if restart_ok else STARTED_ELEVATED
        return StartupElevation(ELEVATED, why)
    if integrity < SECURITY_MANDATORY_MEDIUM_RID:
        return StartupElevation(NOT_ELEVATED, SANDBOXED)
    if read_elevation_type() != TOKEN_ELEVATION_TYPE_LIMITED:
        # A standard account can only elevate with ANOTHER account's password,
        # and the app would then run as that other user, without this user's
        # accounts, keysets and saved logins: it is never offered.
        return StartupElevation(NOT_ELEVATED, NOT_AN_ADMINISTRATOR)
    return StartupElevation(NOT_ELEVATED, SPLIT_TOKEN)


def startup_elevation(argv=None, platform=None) -> StartupElevation:
    """Read and remember this process's level at start. Never raises and
    never asks."""
    global _startup_result
    from utils import win32_integrity
    platform = sys.platform if platform is None else platform
    user_argv = list(sys.argv[1:]) if argv is None else list(argv)
    try:
        restart_ok = platform == "win32" and restart_checked(user_argv)[0]
        result = decide_startup_elevation(
            platform, user_argv,
            win32_integrity.own_integrity_level, win32_integrity.own_elevation_type,
            restart_ok=restart_ok)
    except Exception:  # noqa: BLE001
        result = StartupElevation(UNKNOWN, UNREADABLE)
    _startup_result = result
    return result


class RestartDecision(NamedTuple):
    eligible: bool
    reason: str
    error_type: str = ""

    @classmethod
    def unverified(cls, exc):
        # No exception, message or path crosses to the window or its log.
        return cls(False, UNVERIFIED, type(exc).__name__)

    def stamp(self):
        status = "eligible" if self.eligible else "refused"
        cause = f": {self.error_type}" if self.error_type else ""
        return f"[Elevation] restart {status} ({self.reason}{cause})"


SOURCE = "running from source"
UNVERIFIED = "could not verify the installation"


def immediate_refusal():
    """A cheap no needs neither disk access nor a worker."""
    if sys.platform != "win32":
        return RestartDecision(False, "not Windows")
    if not getattr(sys, "frozen", False):
        return RestartDecision(False, SOURCE)
    from utils import win32_integrity
    try:
        result = decide_startup_elevation(
            "win32", [], win32_integrity.own_integrity_level,
            win32_integrity.own_elevation_type)
    except Exception:
        return RestartDecision(False, UNREADABLE)
    if result.reason != SPLIT_TOKEN:
        return RestartDecision(False, result.reason)
    return None


def _install_reader():
    from utils.win32_install_protection import WindowsFiles
    return WindowsFiles()


def restart_attempt(*, launch=False, argv=None, cancelled=lambda: False):
    """Return (decision, started). No Qt or callbacks into either window.

    An offer never authorizes a launch. The button repeats the entire check,
    keeping the inspected objects open through the consent prompt.
    """
    refusal = immediate_refusal()
    if refusal:
        return refusal, False
    from contextlib import ExitStack
    from utils.win32_install_protection import Refused, checked_image

    with ExitStack() as handles:
        try:
            image = checked_image(_install_reader(), handles, sys.executable, cancelled)
        except Refused as exc:
            return RestartDecision(False, str(exc)), False
        except Exception as exc:
            return RestartDecision.unverified(exc), False
        decision = RestartDecision(True, "protected all-users installation")
        if not launch:
            return decision, False
        params = _relaunch_params(list(sys.argv[1:] if argv is None else argv), os.environ)
        if cancelled():
            return RestartDecision(False, "check cancelled"), False
        event = _handover_event()
        started = _shell_execute_runas(image, params, ntpath.dirname(image))
    if started:
        _wait_handover(event)
    else:
        _wait_handover(event, 0)
    return decision, started


def can_restart_elevated() -> bool:
    return restart_attempt()[0].eligible


def _on_success_shutdown():
    """Default success path: quit the Qt app. Imported lazily so the module stays
    import-safe in headless tests."""
    from PySide6.QtWidgets import QApplication
    QApplication.quit()


def _shell_execute_runas(file, params, cwd) -> bool:
    """Spawn `file` elevated via the runas verb. Returns True on launch, False on
    UAC cancellation (ERROR_CANCELLED) or failure. Windows-only (imported lazily)."""
    try:
        import pythoncom
        import win32api
        import win32com.shell.shell as shell
        from win32comext.shell import shellcon
        # The worker has no Windows message pump.
        pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
        try:
            res = shell.ShellExecuteEx(
                nShow=1,
                fMask=shellcon.SEE_MASK_NOCLOSEPROCESS | 0x100,  # SEE_MASK_NOASYNC
                lpVerb="runas",
                lpFile=file,
                lpParameters=subprocess.list2cmdline(params),
                lpDirectory=cwd,
            )
        finally:
            pythoncom.CoUninitialize()
    except Exception:
        return False
    # SEE_MASK_NOCLOSEPROCESS hands us a process handle; we do not wait on the
    # elevated child, so release our handle (this does not terminate it).
    hproc = res.get("hProcess") if res else None
    ok = bool(hproc)
    if hproc:
        try:
            win32api.CloseHandle(hproc)
        except Exception:
            pass
    return ok


def relaunch_elevated(argv=None, on_success_shutdown=None, flush_settings=None) -> bool:
    """Flush settings, then ShellExecuteEx(runas). ONLY on success run the
    shutdown (stop routing + quit). On UAC cancel leave the current app intact.
    Returns True if the elevated instance was launched. `argv` defaults to the
    current process's user argv (sys.argv[1:])."""
    if sys.platform != "win32":
        return False
    if flush_settings is not None:
        try:
            flush_settings()
        except Exception:
            pass
    decision, started = restart_attempt(launch=True, argv=argv)
    print(decision.stamp())
    if started:
        (on_success_shutdown or _on_success_shutdown)()
    return started
