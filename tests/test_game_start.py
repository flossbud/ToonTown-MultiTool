"""utils/game_start.py: a game never gets an elevated MultiTool's rights.

A fake of the Windows calls drives every path here. On a real Windows the
shell's way was checked by hand from a process above the desktop: the child
Medium, the cookie in its environment only, both streams captured, no
console window, a key posted to its window delivered, alive after its
starter ended.
"""
import ast
import pathlib
import subprocess

import pytest

from utils import game_start as G

ME = "S-1-5-21-1-2-3-1001"
MEDIUM, HIGH, SYSTEM = 0x2000, 0x3000, 0x4000


class FakeApi:
    """The Windows calls, recorded. A step named in `fail` raises."""

    def __init__(self, *, own=None, shell=None, child_il=MEDIUM, shell_pid=4242,
                 fail=(), create_error=None):
        self.own = own or G.TokenFacts(True, HIGH, ME, 1)
        self.shell = shell or G.TokenFacts(False, MEDIUM, ME, 1)
        self.child_il = child_il
        self._shell_pid = shell_pid
        self.fail = set(fail)
        self.create_error = create_error
        self.calls = []
        self.closed = []
        self.exit = None

    def _step(self, name, *args):
        self.calls.append((name,) + args)
        if name in self.fail:
            raise OSError(5, f"{name} failed")

    def own_facts(self):
        self._step("own_facts")
        return self.own

    def shell_pid(self):
        self._step("shell_pid")
        return self._shell_pid

    def shell_token(self, pid):
        self._step("shell_token", pid)
        return "TOKEN"

    def token_facts(self, token):
        self._step("token_facts", token)
        return self.shell

    def create_with_token(self, token, argv, cwd, env, stdout, stderr):
        self._step("create_with_token", token, tuple(argv), cwd, dict(env or {}))
        if self.create_error is not None:
            raise self.create_error
        return "HPROC", "HTHREAD", 777

    def process_integrity(self, h):
        self._step("process_integrity", h)
        return self.child_il

    def process_integrity_by_pid(self, pid):
        self.calls.append(("process_integrity_by_pid", pid))
        return self.own.integrity

    def resume(self, h):
        self._step("resume", h)

    def terminate(self, h):
        self.calls.append(("terminate", h))
        if "terminate" in self.fail:
            raise OSError(5, "terminate failed")
        self.exit = 1

    def close(self, h):
        self.closed.append(h)

    def wait(self, h, ms):
        self.calls.append(("wait", h, ms))
        return self.exit is not None

    def exit_code(self, h):
        return self.exit

    def shell_open(self, target):
        self._step("shell_open", target)

    def popen_own(self, argv, **kw):
        self.calls.append(("popen_own", tuple(argv), kw["cwd"]))

        class P:
            pid = 555

        return P()


def names(api):
    return [c[0] for c in api.calls]


def start(api, argv=("C:/Games/TTR/TTREngine64.exe",), **kw):
    kw.setdefault("cwd", "C:/Games/TTR")
    kw.setdefault("env", {"TT_PLAYCOOKIE": "secret", "SYSTEMROOT": "C:/Windows"})
    return G.start_game(list(argv), _api=api, **kw)


# -- not elevated: as before -------------------------------------------------

def test_not_elevated_the_game_starts_as_before(capsys):
    api = FakeApi(own=G.TokenFacts(False, MEDIUM, ME, 1))
    proc = start(api)
    assert proc.pid == 555
    assert ("popen_own", ("C:/Games/TTR/TTREngine64.exe",), "C:/Games/TTR") in api.calls
    assert "shell_pid" not in names(api) and "create_with_token" not in names(api)
    assert "[Launch] game start=own integrity=Medium pid=555" in capsys.readouterr().out


# -- elevated: the desktop shell's token ---------------------------------------

def test_elevated_the_game_gets_the_desktop_shells_token(capsys):
    api = FakeApi()
    proc = start(api)
    assert names(api) == ["own_facts", "shell_pid", "shell_token", "token_facts",
                          "create_with_token", "process_integrity", "resume"]
    created = next(c for c in api.calls if c[0] == "create_with_token")
    assert created[1] == "TOKEN" and created[3] == "C:/Games/TTR"
    assert created[4]["TT_PLAYCOOKIE"] == "secret"           # by environment
    assert all("secret" not in a for a in created[2])         # never on the line
    assert "popen_own" not in names(api)
    assert proc.pid == 777
    assert "[Launch] game start=shell integrity=Medium pid=777" in capsys.readouterr().out
    assert "TOKEN" in api.closed and "HTHREAD" in api.closed


def test_high_integrity_without_the_elevated_flag_counts_as_elevated():
    """A token raised to High but not 'elevated' (seen on the VM) still
    takes the shell's way, never Popen."""
    api = FakeApi(own=G.TokenFacts(False, HIGH, ME, 1))
    start(api)
    assert "popen_own" not in names(api) and "create_with_token" in names(api)


def test_uac_off_the_shell_is_high_and_the_game_is_allowed_high(capsys):
    api = FakeApi(shell=G.TokenFacts(True, HIGH, ME, 1), child_il=HIGH)
    start(api)
    assert "resume" in names(api)
    assert "game start=shell integrity=High" in capsys.readouterr().out


def test_uac_off_is_a_plain_token_and_stays_allowed(capsys):
    """UAC off: the shell's token is a plain one (Default), High."""
    api = FakeApi(shell=G.TokenFacts(True, HIGH, ME, 1, G.ELEVATION_DEFAULT), child_il=HIGH)
    start(api)
    assert "resume" in names(api)
    assert "game start=shell integrity=High" in capsys.readouterr().out


# -- not the player's desktop (security audit, S1 check, finding 2) -----------

def test_a_shell_running_as_the_elevated_half_of_a_split_token_is_refused(capsys):
    """UAC on and Explorer restarted as administrator: its token is the
    elevated half (Full). Not the player's desktop."""
    api = FakeApi(shell=G.TokenFacts(True, HIGH, ME, 1, G.ELEVATION_FULL), child_il=HIGH)
    with pytest.raises(G.GameStartRefused) as e:
        start(api)
    assert e.value.reason == G.DESKTOP_ELEVATED
    assert "create_with_token" not in names(api) and "popen_own" not in names(api)
    assert api.closed == ["TOKEN"]
    assert "[Launch] not started: the desktop itself runs as administrator" in capsys.readouterr().out


def test_a_shell_window_of_this_program_is_refused():
    """A program that made MultiTool's own window the shell window (Explorer
    stopped, SetShellWindow) would have it copy its own token."""
    import os
    api = FakeApi(shell_pid=os.getpid())
    with pytest.raises(G.GameStartRefused) as e:
        start(api)
    assert e.value.reason == G.NO_SHELL
    assert "shell_token" not in names(api) and "create_with_token" not in names(api)


def test_a_limited_shell_token_is_the_normal_case():
    api = FakeApi(shell=G.TokenFacts(False, MEDIUM, ME, 1, G.ELEVATION_LIMITED))
    assert start(api).pid == 777


@pytest.mark.parametrize("shell, shell_pid, opened", [
    (G.TokenFacts(False, MEDIUM, ME, 1, G.ELEVATION_LIMITED), 4242, True),
    (G.TokenFacts(True, HIGH, ME, 1, G.ELEVATION_DEFAULT), 4242, True),      # UAC off
    (G.TokenFacts(False, MEDIUM, "S-1-5-21-9", 1, G.ELEVATION_LIMITED), 4242, True),  # another user's desktop
    (G.TokenFacts(True, HIGH, ME, 1, G.ELEVATION_FULL), 4242, False),
    (None, "self", False),
])
def test_links_take_the_same_shell_check(shell, shell_pid, opened, capsys):
    import os
    api = FakeApi(shell=shell, shell_pid=os.getpid() if shell_pid == "self" else shell_pid)
    assert G.open_as_desktop_user("https://example.org/a", _api=api) is opened
    assert ("shell_open" in names(api)) is opened
    out = capsys.readouterr().out
    if not opened:
        assert "[Launch] not opened: https://example.org/…" in out and "not started" not in out
    assert api.closed == (["TOKEN"] if shell_pid != "self" else [])


# -- a resume that fails (security audit, S1 check, finding 3) -----------------

def test_a_failed_resume_ends_the_game_and_closes_both_handles(capsys):
    """Never left suspended with the play cookie in its environment."""
    api = FakeApi(fail={"resume"})
    with pytest.raises(G.GameStartRefused) as e:
        start(api)
    assert e.value.reason == G.START_FAILED
    assert ("terminate", "HPROC") in api.calls
    assert {"HTHREAD", "HPROC"} <= set(api.closed)
    assert "popen_own" not in names(api)
    assert "[Launch] not started: Windows refused to start it" in capsys.readouterr().out


def test_a_game_that_can_be_neither_resumed_nor_ended_is_said_to_be_left(capsys):
    api = FakeApi(fail={"resume", "terminate"})
    with pytest.raises(G.GameStartRefused) as e:
        start(api)
    assert e.value.reason == G.START_FAILED
    assert {"HTHREAD", "HPROC"} <= set(api.closed)
    out = capsys.readouterr().out
    assert "[Launch] the game could not be resumed or ended: it is left suspended (pid" in out


# -- fail closed: every refusal, and never Popen --------------------------------

@pytest.mark.parametrize("step, reason", [
    ("shell_pid", G.NO_SHELL),
    ("shell_token", G.UNREADABLE_SHELL),
    ("token_facts", G.UNREADABLE_SHELL),
    ("create_with_token", G.START_FAILED),
])
def test_elevated_a_failed_step_refuses_and_never_starts_it_otherwise(step, reason, capsys):
    api = FakeApi(fail={step})
    with pytest.raises(G.GameStartRefused) as e:
        start(api)
    assert e.value.reason == reason
    assert "popen_own" not in names(api) and "resume" not in names(api)
    out = capsys.readouterr().out
    assert f"[Launch] not started: {reason} (MultiTool runs as administrator" in out
    assert "secret" not in out


def test_no_desktop_shell_window_refuses():
    api = FakeApi(shell_pid=0)
    with pytest.raises(G.GameStartRefused) as e:
        start(api)
    assert e.value.reason == G.NO_SHELL
    assert "popen_own" not in names(api)


@pytest.mark.parametrize("error, reason", [
    (PermissionError(1314, "privilege"), G.NO_PRIVILEGE),
    (ConnectionError(1058, "seclogon"), G.NO_SECLOGON),
])
def test_the_start_itself_refused_says_why(error, reason):
    api = FakeApi(create_error=error)
    with pytest.raises(G.GameStartRefused) as e:
        start(api)
    assert e.value.reason == reason
    assert "popen_own" not in names(api)


@pytest.mark.parametrize("shell", [
    G.TokenFacts(False, MEDIUM, "S-1-5-21-9-9-9-1002", 1),   # another user's desktop
    G.TokenFacts(False, MEDIUM, ME, 2),                      # another session
])
def test_a_desktop_that_is_not_ours_refuses(shell):
    api = FakeApi(shell=shell)
    with pytest.raises(G.GameStartRefused) as e:
        start(api)
    assert e.value.reason == G.OTHER_USER
    assert "create_with_token" not in names(api) and "popen_own" not in names(api)
    assert "TOKEN" in api.closed


def test_our_own_rights_unreadable_refuses():
    api = FakeApi(fail={"own_facts"})
    with pytest.raises(G.GameStartRefused) as e:
        start(api)
    assert e.value.reason == G.UNREADABLE_SELF
    assert "popen_own" not in names(api)


@pytest.mark.parametrize("child_il", [HIGH, SYSTEM, None])
def test_a_suspended_game_above_the_shell_is_ended_unrun(child_il):
    api = FakeApi(child_il=child_il)
    with pytest.raises(G.GameStartRefused):
        start(api)
    assert ("terminate", "HPROC") in api.calls
    assert "resume" not in names(api)
    assert "HPROC" in api.closed and "HTHREAD" in api.closed


# -- what the launchers keep -----------------------------------------------------

def test_the_shell_started_process_answers_like_popen():
    api = FakeApi()
    proc = start(api)
    assert proc.poll() is None
    with pytest.raises(subprocess.TimeoutExpired):
        proc.wait(0.01)
    proc.kill()
    assert ("terminate", "HPROC") in api.calls
    assert proc.poll() == 1 and proc.wait() == 1 and proc.returncode == 1


def test_the_environment_block():
    block = G._env_block({"b": "2", "A": "1"})
    assert block == "A=1\0b=2\0\0"
    assert G._env_block(None) is None
    with pytest.raises(ValueError):
        G._env_block({"A=B": "x"})


def test_off_windows_it_is_host_popen_as_before(monkeypatch):
    seen = []
    monkeypatch.setattr(G.sys, "platform", "linux")
    monkeypatch.setattr(G, "host_popen", lambda argv, **kw: seen.append((argv, kw)) or "P")
    assert G.start_game(["/games/TTREngine"], cwd="/games", env={"A": "1"},
                        stdout=None, stderr=None) == "P"
    assert seen == [(["/games/TTREngine"], {"cwd": "/games", "env": {"A": "1"},
                                            "forward_xauthority": True,
                                            "stdout": None, "stderr": None})]


@pytest.mark.parametrize("reason, card", [
    (G.NO_SHELL, "Not started: no desktop shell is running."),
    (G.OTHER_USER, "Not started: the desktop belongs to another user."),
    (G.NO_PRIVILEGE, "Not started: Windows did not let MultiTool start it as the desktop user."),
    (G.NO_SECLOGON, "Not started: the Secondary Logon service is off."),
    (G.UNREADABLE_SELF, "Not started: MultiTool could not read its own rights."),
    (G.UNREADABLE_SHELL, "Not started: the desktop shell's rights could not be read."),
    (G.TOO_HIGH, "Not started: the game would have run with more rights than the desktop."),
    (G.START_FAILED, "Not started: Windows refused to start it."),
    (G.DESKTOP_ELEVATED, "Not started: the desktop itself runs as administrator."),
])
def test_the_card_says_what_happened_in_the_reason_alone(reason, card):
    assert G.card_text(reason) == card


# -- one door, by construction ------------------------------------------------------

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _calls(path, *names_):
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)
            if name in names_:
                found.append(node)
    return tree, found


@pytest.mark.parametrize("path", ["services/ttr_launcher.py", "services/cc_launcher.py"])
def test_the_launchers_start_games_only_through_start_game(path):
    _tree, found = _calls(path, "Popen", "host_popen", "CreateProcess")
    assert found == []
    _tree, starts = _calls(path, "start_game")
    assert len(starts) == 1


def test_game_start_has_popen_only_in_the_not_elevated_way():
    tree, found = _calls("utils/game_start.py", "Popen")
    owner = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            for inner in ast.walk(node):
                owner.setdefault(id(inner), node.name)
    assert found and {owner[id(n)] for n in found} == {"popen_own"}


def test_start_game_reaches_popen_own_only_after_reading_not_elevated():
    """In start_game, popen_own is called in the else of `if is_elevated(own)`."""
    tree = ast.parse((ROOT / "utils/game_start.py").read_text(encoding="utf-8"))
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "start_game")
    branch = next(n for n in ast.walk(fn) if isinstance(n, ast.If)
                  and isinstance(n.test, ast.Call) and getattr(n.test.func, "id", "") == "is_elevated")
    in_body = [c for n in branch.body for c in ast.walk(n)
               if isinstance(c, ast.Call) and getattr(c.func, "attr", "") == "popen_own"]
    in_else = [c for n in branch.orelse for c in ast.walk(n)
               if isinstance(c, ast.Call) and getattr(c.func, "attr", "") == "popen_own"]
    assert in_body == [] and len(in_else) == 1



def test_a_link_the_shell_cannot_take_is_refused_and_logged_without_its_path(capsys):
    class NoCom:
        def shell_open(self, target):
            raise ImportError("No module named 'pythoncom'")     # RollCall's build

    assert G.open_as_desktop_user("https://example.com/a/secret?x=1", _api=NoCom()) is False
    assert G.open_as_desktop_user(r"C:\Users\p\AppData\Local\Temp\update.log", _api=NoCom()) is False
    out = capsys.readouterr().out
    assert "[Launch] not opened: https://example.com/… (MultiTool runs as administrator" in out
    assert "not opened: update.log" in out
    assert "secret" not in out and "AppData" not in out


def test_settings_helper_gets_only_the_shell_profile_and_reports_only_requested_fields(monkeypatch):
    monkeypatch.setenv("PARENT_ONLY", "never pass me")
    api = FakeApi()
    profile = {"TTMT_CONFIG_DIR": "custom", "USERPROFILE": "player", "PATH": "from-profile"}
    api.profile_environment = lambda token: profile if token == "TOKEN" else pytest.fail()
    proc = G.start_game(["rollcall.exe"], shell_profile_keys=("TTMT_CONFIG_DIR", "XDG_CONFIG_HOME"),
                        _api=api)
    creation, = (c for c in api.calls if c[0] == "create_with_token")
    assert creation[-1] == profile and "PARENT_ONLY" not in creation[-1]
    assert proc.profile_fields == {"TTMT_CONFIG_DIR": "custom"}


@pytest.mark.parametrize("shell", [
    G.TokenFacts(False, MEDIUM, "different-user", 1),
    G.TokenFacts(True, HIGH, ME, 1),
])
def test_settings_helper_never_builds_a_profile_for_another_user_or_high_token(shell):
    api = FakeApi(shell=shell)
    api.profile_environment = lambda token: pytest.fail("no profile read")
    with pytest.raises(G.GameStartRefused):
        G.start_game(["rollcall.exe"], shell_profile_keys=("TTMT_CONFIG_DIR",), _api=api)
    assert "create_with_token" not in names(api)


def test_windows_builds_the_profile_without_inheritance_and_frees_the_block(monkeypatch):
    import ctypes
    from ctypes import wintypes
    from types import SimpleNamespace

    api = object.__new__(G._Win32Api)
    api._c, api._w = ctypes, wintypes
    freed = []
    rows = ["Path=player", "ttmt_config_dir=New 🎉🎉", "=C:=C:\\games", ""]
    memory = {}
    cursor = 1024
    for row in rows:
        memory[cursor] = row
        cursor += len(row.encode("utf-16-le")) + 2

    def create(dest, token, inherit):
        assert token == 27 and inherit is False
        dest._obj.value = 1024
        return True

    def destroy(block):
        freed.append(block.value)
        return True

    dll = SimpleNamespace(CreateEnvironmentBlock=create, DestroyEnvironmentBlock=destroy)
    monkeypatch.setattr(ctypes, "WinDLL", lambda *a, **kw: dll, raising=False)
    monkeypatch.setattr(ctypes, "wstring_at", memory.__getitem__)
    assert api.profile_environment(27) == {"PATH": "player", "TTMT_CONFIG_DIR": "New 🎉🎉",
                                           "=C:": "C:\\games"}
    assert freed == [1024]
    memory[1024] = "malformed"
    with pytest.raises(ValueError):
        api.profile_environment(27)
    assert freed == [1024, 1024]
