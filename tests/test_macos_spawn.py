"""Darwin spawn ABI and failure checks, without a game or privacy grant."""
import ctypes as c
import os

import pytest

from utils import macos_spawn as m


class Call:
    def __init__(self, api, name):
        self.api = api
        self.name = name

    def __call__(self, *args):
        self.api.calls.append(self.name)
        if self.api.failure == self.name:
            return self.api.number
        if self.name == "posix_spawnattr_init":
            args[0]._obj.value = 29
        if self.name == "responsibility_spawnattrs_setdisclaim":
            assert args[0]._obj.value == 29 and args[1] is True
        if self.name == "posix_spawn":
            args[0]._obj.value = 114
            self.api.arguments = [list(vec) for vec in args[4:]]
        return 0


class Library:
    def __init__(self, failure=None):
        self.calls = []
        self.failure = failure
        self.number = 22

    def __getattr__(self, name):
        if name == "responsibility_spawnattrs_setdisclaim" and self.failure == "symbol":
            raise AttributeError(name)
        return Call(self, name)


def test_darwin_sets_the_attribute_before_passing_environment():
    lib = Library()
    api = m.DarwinSpawn(lib)
    assert api.spawn(["/bin/game", "two words"], "/tmp", {"MARK": "env only"}, 7, 8) == 114
    assert lib.arguments == [[b"/bin/game", b"two words", None], [b"MARK=env only", None]]
    assert lib.calls.index("responsibility_spawnattrs_setdisclaim") < lib.calls.index("posix_spawn")
    assert lib.calls.count("posix_spawn_file_actions_adddup2") == 2
    assert "posix_spawn_file_actions_addchdir_np" in lib.calls
    assert lib.calls[-2:] == ["posix_spawn_file_actions_destroy", "posix_spawnattr_destroy"]
    assert api.responsibility_spawnattrs_setdisclaim.argtypes == [c.POINTER(c.c_void_p), c.c_bool]


@pytest.mark.parametrize("step", ["symbol", "posix_spawnattr_init", "posix_spawnattr_setflags",
    "responsibility_spawnattrs_setdisclaim", "posix_spawn_file_actions_init",
    "posix_spawn_file_actions_addchdir_np", "posix_spawn_file_actions_adddup2", "posix_spawn"])
def test_darwin_does_not_retry_or_disclose_on_failure(step):
    lib = Library(step)
    with pytest.raises((OSError, AttributeError)) as raised:
        m.DarwinSpawn(lib).spawn(["/bin/game"], "/tmp", {"MARK": "env only"}, 7, 8)
    assert lib.calls.count("posix_spawn") == int(step == "posix_spawn")
    assert "env only" not in str(raised.value)
    assert "arguments" not in vars(lib)


@pytest.mark.parametrize("argv,cwd,env", [
    (["/bin/game\0"], "/", {}), (["/bin/game"], "/tmp\0", {}),
    (["/bin/game"], "/", {"bad\0": "value"}), (["/bin/game"], "/", {"ok": "bad\0"}),
    (["/bin/game"], "/", {"bad=name": "value"}),
])
def test_bad_arguments_do_not_reach_the_system(argv, cwd, env):
    lib = Library()
    with pytest.raises(ValueError):
        m.DarwinSpawn(lib).spawn(argv, cwd, env, 7, 8)
    assert lib.calls == []


@pytest.mark.parametrize("step", ["symbol", "responsibility_spawnattrs_setdisclaim",
                                  "posix_spawn_file_actions_adddup2", "posix_spawn"])
def test_game_refused_without_retry_or_secret(monkeypatch, tmp_path, capsys, step):
    from utils import game_start as g
    lib = Library(step)
    monkeypatch.setattr(g.sys, "platform", "darwin")
    monkeypatch.setattr(m.c, "CDLL", lambda _: lib)
    monkeypatch.setattr(g, "host_popen", lambda *a, **k: pytest.fail("ordinary child"))
    with (tmp_path / "capture").open("wb") as stream:
        with pytest.raises(g.GameStartRefused) as caught:
            g.start_game(["/bin/game"], cwd="/", env={"TTR_PLAYCOOKIE": "marker-token"},
                         stdout=stream, stderr=stream)
    assert lib.calls.count("posix_spawn") == int(step == "posix_spawn")
    assert "arguments" not in vars(lib)
    assert "official launcher" in caught.value.reason
    assert "marker-token" not in capsys.readouterr().out + str(caught.value)


class LinuxAdapter:
    """Same process wrapper, substituting the Linux system spawn at the ABI boundary."""
    def spawn(self, argv, cwd, env, stdout_fd, stderr_fd):
        assert cwd == os.getcwd()
        moves = [(os.POSIX_SPAWN_DUP2, fd, dest)
                 for dest, fd in ((1, stdout_fd), (2, stderr_fd)) if fd is not None]
        return os.posix_spawn(argv[0], argv, env, file_actions=moves)


@pytest.fixture
def launch(monkeypatch):
    from utils import game_start as g
    if not hasattr(os, "posix_spawn"):
        pytest.skip("requires POSIX children")
    monkeypatch.setattr(g.sys, "platform", "darwin")
    monkeypatch.setattr(m, "DarwinSpawn", LinuxAdapter)
    monkeypatch.setattr(g, "host_popen", lambda *a, **k: pytest.fail("ordinary child"))
    return g.start_game


def test_child_status_and_capture(launch, tmp_path, capsys):
    with (tmp_path / "out").open("w+b") as out, (tmp_path / "err").open("w+b") as err:
        proc = launch(["/bin/sh", "-c", 'printf "%s" "$MARK"; printf error >&2; exit 17'],
                      cwd=os.getcwd(), env={"MARK": "dummy-value"}, stdout=out, stderr=err)
        assert proc.pid > 0 and proc.wait(3) == proc.wait(0) == proc.poll() == proc.returncode == 17
        out.seek(0)
        err.seek(0)
        assert out.read() == b"dummy-value" and err.read() == b"error"
    assert "dummy-value" not in capsys.readouterr().out
    with pytest.raises(ChildProcessError):
        os.waitpid(proc.pid, os.WNOHANG)


@pytest.mark.parametrize("method,signal", [("kill", 9), ("terminate", 15)])
def test_a_waiter_never_blocks_stop_and_no_signal_after_reap(launch, monkeypatch, method, signal):
    import subprocess
    import threading
    proc = launch(["/bin/sleep", "5"], env={})
    try:
        assert proc.poll() is None
        with pytest.raises(subprocess.TimeoutExpired):
            proc.wait(0.01)
        results = []
        waiter = threading.Thread(target=lambda: results.append(proc.wait()))
        waiter.start()
        getattr(proc, method)()
        waiter.join(2)
        assert results == [-signal] and proc.poll() == proc.returncode == -signal
        monkeypatch.setattr(os, "kill", lambda *_: pytest.fail("late signal"))
        proc.kill()
        proc.terminate()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def test_detached_button_child_is_reaped_after_the_caller_drops_it(launch):
    import time
    pid = launch(["/bin/true"], env={}).pid
    until = time.monotonic() + 3
    while time.monotonic() < until:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.01)
    with pytest.raises(ChildProcessError):
        os.waitpid(pid, os.WNOHANG)


def test_named_runtime_keeps_its_argv_and_child_only_directory(monkeypatch):
    lib = Library()
    monkeypatch.setattr(m.shutil, "which", lambda name, path: b"/opt/bin/wine")
    m.DarwinSpawn(lib).spawn(["wine", "/games/Clash"], "/games",
                             {"TT_PLAYCOOKIE": "test-only"}, None, None)
    assert lib.arguments == [[b"wine", b"/games/Clash", None], [b"TT_PLAYCOOKIE=test-only", None]]


def test_method_stamp_only_reports_the_separate_start_if_the_symbol_resolves(monkeypatch):
    monkeypatch.setattr(m.sys, "platform", "darwin")
    monkeypatch.setattr(m.c, "CDLL", lambda _: Library("symbol"))
    assert m.method_line() == m.UNAVAILABLE
    monkeypatch.setattr(m.c, "CDLL", lambda _: Library())
    assert m.method_line() == m.METHOD


@pytest.mark.parametrize("step,number", [
    ("posix_spawn", 2), ("posix_spawn", 13), ("posix_spawn", 86),
    ("posix_spawn_file_actions_addchdir_np", 2), ("posix_spawnattr_setflags", 22),
    ("responsibility_spawnattrs_setdisclaim", 22), ("symbol", None),
])
def test_mac_failure_identifies_only_the_step_and_number(monkeypatch, capsys, step, number):
    from utils import game_start as g
    lib = Library(step)
    monkeypatch.setattr(m.c, "CDLL", lambda _: lib)
    monkeypatch.setattr(m.sys, "platform", "darwin")
    monkeypatch.setattr(lib, "number", number, raising=False)
    with pytest.raises(g.GameStartRefused) as caught:
        g.start_game(["/private/fake-engine"], cwd="/private/work",
                     env={"TT_PLAYCOOKIE": "secret"})
    log = capsys.readouterr().out
    if step in ("symbol", "responsibility_spawnattrs_setdisclaim"):
        assert "this macOS does not offer" in caught.value.reason
    else:
        assert "the game could not be started" in caught.value.reason
        assert "this macOS" not in log
    if number is not None:
        assert f"{step} errno={number}" in log
    assert "official launcher" in caught.value.reason
    assert not any(s in log for s in ("fake-engine", "private/work", "secret", "TT_PLAYCOOKIE"))


@pytest.mark.skipif(not hasattr(os, "posix_spawn"), reason="POSIX only")
def test_child_reaped_by_the_system_finishes_wait_and_poll():
    # Isolate SIGCHLD from pytest and any unrelated children it may own.
    import subprocess
    import sys
    code = """
import signal
from tests.test_macos_spawn import LinuxAdapter
from utils import macos_spawn as m
m.DarwinSpawn = LinuxAdapter
signal.signal(signal.SIGCHLD, signal.SIG_IGN)
p = m.GameProcess(["/usr/bin/true"], None, {}, None, None)
assert p.wait(3) == p.poll() == p.returncode == 0
assert p.wait(0) == 0
p.kill()
"""
    run = subprocess.run([sys.executable, "-c", code], capture_output=True,
                         timeout=10, text=True)
    assert run.returncode == 0, run.stderr
