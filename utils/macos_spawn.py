"""The Darwin spawn ABI. No GUI, launchers or account state imported here.

A child can have its protected operations attributed to the responsible app.
Request separate responsibility on the actual spawn. The setter is private
SPI and must resolve and succeed. There is no ordinary spawn on failure.
"""
from __future__ import annotations

import ctypes as c
import errno
import os
import posixpath
import shutil
import signal
import subprocess
import sys
import threading
from contextlib import ExitStack

METHOD = "[Launch] macOS game start uses posix_spawn with separate responsibility"
UNAVAILABLE = "[Launch] macOS game start unavailable, separate responsibility unsupported"

# Darwin spawn.h and sys/spawn.h. Both attributes and actions are opaque
# pointers. Their setters (including the one used by LLDB's
# PosixSpawnResponsible.h) take the address of that pointer.
_HANDLE = c.POINTER(c.c_void_p)
_VECTOR = c.POINTER(c.c_char_p)
_SETSIGDEF = 0x0004
_CLOEXEC_DEFAULT = 0x4000
_SIGNATURES = {
    "posix_spawnattr_init": [_HANDLE],
    "posix_spawnattr_destroy": [_HANDLE],
    "posix_spawnattr_setflags": [_HANDLE, c.c_short],
    "posix_spawnattr_setsigdefault": [_HANDLE, c.POINTER(c.c_uint32)],
    "responsibility_spawnattrs_setdisclaim": [_HANDLE, c.c_bool],
    "posix_spawn_file_actions_init": [_HANDLE],
    "posix_spawn_file_actions_destroy": [_HANDLE],
    "posix_spawn_file_actions_addchdir_np": [_HANDLE, c.c_char_p],
    "posix_spawn_file_actions_adddup2": [_HANDLE, c.c_int, c.c_int],
    "posix_spawn_file_actions_addopen": [_HANDLE, c.c_int, c.c_char_p, c.c_int, c.c_uint16],
    "posix_spawn": [c.POINTER(c.c_int), c.c_char_p, _HANDLE, _HANDLE, _VECTOR, _VECTOR],
}


def _bytes(value):
    value = os.fsencode(value)
    if b"\0" in value:
        raise ValueError("NUL in launch data")
    return value


def _vector(values):
    return (c.c_char_p * (len(values) + 1))(*values, None)


class SpawnFailure(OSError):
    """Only fixed operation names and errno cross the diagnostic boundary."""
    def __init__(self, step, number, *, missing=False):
        self.step = step
        self.missing = missing
        super().__init__(number, "macOS could not prepare or start the child")


class DarwinSpawn:
    def __init__(self, library=None):
        if library is None:
            if sys.platform != "darwin":
                raise OSError("macOS required")
            library = c.CDLL("/usr/lib/libSystem.B.dylib")
        for name, signature in _SIGNATURES.items():
            try:
                fn = getattr(library, name)
            except AttributeError:
                raise SpawnFailure(name, errno.ENOSYS, missing=True) from None
            fn.argtypes, fn.restype = signature, c.c_int
            setattr(self, name, fn)

    def _check(self, step, *args):
        # The Darwin spawn functions return the error number directly.
        status = getattr(self, step)(*args)
        if status:
            raise SpawnFailure(step, status)

    def spawn(self, argv, cwd, env, stdout_fd, stderr_fd):
        args = [_bytes(arg) for arg in argv]
        if not args or not args[0]:
            raise ValueError("An executable is required")
        directory = _bytes(cwd)
        records = []
        for name, value in env.items():
            name = _bytes(name)
            if not name or b"=" in name:
                raise ValueError("Invalid launch environment name")
            records.append(name + b"=" + _bytes(value))
        executable = args[0]
        if b"/" not in executable:
            # Some Clash launches start a named Wine runtime. Resolve the
            # image only. Preserve argv[0] as the launcher supplied it.
            search = os.pathsep.join(os.get_exec_path(env))
            executable = shutil.which(executable, path=search)
            if not executable or not posixpath.isabs(executable):
                raise SpawnFailure("resolve-runtime", errno.ENOENT)

        attr, actions, pid = c.c_void_p(), c.c_void_p(), c.c_int()
        a, f = c.byref(attr), c.byref(actions)
        self._check("posix_spawnattr_init", a)
        try:
            # Match Popen's restore_signals for the signals Darwin has.
            defaults = c.c_uint32((1 << (13 - 1)) | (1 << (25 - 1)))  # SIGPIPE, SIGXFSZ
            self._check("posix_spawnattr_setsigdefault", a, c.byref(defaults))
            self._check("posix_spawnattr_setflags", a, _CLOEXEC_DEFAULT | _SETSIGDEF)
            self._check("responsibility_spawnattrs_setdisclaim", a, True)
            self._check("posix_spawn_file_actions_init", f)
            try:
                self._check("posix_spawn_file_actions_addchdir_np", f, directory)
                # Only descriptors explicitly chosen here survive exec.
                for dest, source in enumerate((None, stdout_fd, stderr_fd)):
                    if source is None:
                        mode = os.O_WRONLY if dest else os.O_RDONLY
                        self._check("posix_spawn_file_actions_addopen", f, dest, b"/dev/null", mode, 0)
                    else:
                        self._check("posix_spawn_file_actions_adddup2", f, source, dest)
                self._check("posix_spawn", c.byref(pid), executable, f, a,
                            _vector(args), _vector(records))
                return pid.value
            finally:
                self.posix_spawn_file_actions_destroy(f)
        finally:
            self.posix_spawnattr_destroy(a)


def method_line():
    try:
        DarwinSpawn()
    except (AttributeError, OSError):
        return UNAVAILABLE
    return METHOD


def _capture_fd(stream, stack):
    if stream is None:
        return None
    fd = stream.fileno()
    if fd < 3:
        # A windowed parent can have closed standard descriptors. Preserve
        # their contents before the file actions replace descriptors 0..2.
        import fcntl
        fd = fcntl.fcntl(fd, fcntl.F_DUPFD_CLOEXEC, 3)
        stack.callback(os.close, fd)
    return fd


class GameProcess:
    """A single reaper even when the official-launcher button drops its handle.

    Only a non-blocking waitpid runs under the signal lock. The pid cannot
    be recycled between a successful running check and kill by another
    thread reaping it. A waiting launcher never holds the lock.
    """
    def __init__(self, argv, cwd, env, stdout, stderr):
        self.args = argv
        self.returncode = None
        self._lock = threading.Lock()
        self._done = threading.Event()
        api = DarwinSpawn()
        with ExitStack() as stack:
            self.pid = api.spawn(argv, cwd or os.getcwd(), os.environ if env is None else env,
                                 _capture_fd(stdout, stack), _capture_fd(stderr, stack))
        try:
            threading.Thread(target=self._reap, daemon=True, name="game-wait").start()
        except RuntimeError:
            # No other thread or caller has the handle yet.
            try:
                os.kill(self.pid, signal.SIGKILL)
            finally:
                os.waitpid(self.pid, 0)
            raise

    def _collect(self):
        if self.returncode is None:
            try:
                pid, status = os.waitpid(self.pid, os.WNOHANG)
            except ChildProcessError:
                # SIGCHLD may have been inherited as ignored. The system
                # already reaped this child, so use Popen's unknown-status
                # convention and never signal this PID again.
                self.returncode = 0
            else:
                if not pid:
                    return None
                self.returncode = os.waitstatus_to_exitcode(status)
            self._done.set()
        return self.returncode

    def _reap(self):
        while self.poll() is None:
            self._done.wait(0.05)

    def poll(self):
        with self._lock:
            return self._collect()

    def wait(self, timeout=None):
        if not self._done.wait(timeout) and self.poll() is None:
            raise subprocess.TimeoutExpired(self.args, timeout)
        return self.returncode

    def _signal(self, number):
        with self._lock:
            if self._collect() is None:
                try:
                    os.kill(self.pid, number)
                except ProcessLookupError:
                    self._collect()

    def kill(self):
        self._signal(signal.SIGKILL)

    def terminate(self):
        self._signal(signal.SIGTERM)
