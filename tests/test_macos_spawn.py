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
            return 22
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
