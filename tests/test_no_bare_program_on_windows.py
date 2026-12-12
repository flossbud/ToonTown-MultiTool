"""No program is started by a bare name on Windows.

Windows looks a bare program name ("flatpak", "git", "dpkg") up in the
app's folder, the working folder and PATH, places a program without
administrator rights can write to; from an elevated MultiTool that program
runs as administrator (security audit, S1 check, finding 1).

Two halves:
- the host_* helpers (utils/host_spawn.py), through which most Linux tools
  are started, refuse a bare name on Windows, and in_flatpak() is never True
  off Linux (on Windows its marker would be C:\\.flatpak-info, a folder any
  user can make);
- every start by a literal bare name straight through subprocess / os is in
  the reviewed list below, sits behind a platform gate in its own function,
  and the gate is run in a Windows world with every process start recording.
A new bare-name start fails the list until it is reviewed and gated.
"""
from __future__ import annotations

import ast
import os
import pathlib
import re
import subprocess
import sys
from types import SimpleNamespace

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent

DIRECT = {("subprocess", n) for n in ("Popen", "run", "call", "check_call", "check_output",
                                      "getoutput", "getstatusoutput")}
DIRECT |= {("os", n) for n in ("system", "popen", "execv", "execvp", "execl", "execlp",
                               "spawnv", "spawnvp", "spawnl", "spawnlp", "startfile")}
HOST = {"host_run", "host_popen", "host_check_output"}

# (file, program): the gate, for every literal bare-name start straight
# through subprocess / os. host_* starts are covered by the helpers.
REVIEWED = {
    ("main.py", "xdotool"): "sys.platform != 'linux': return",
    ("utils/launchpad_window.py", "xdotool"): "sys.platform != 'linux': return",
    ("services/launcher_runners.py", "flatpak"): "Linux only (both helpers and the runner)",
    ("services/launcher_runners.py", "xdg-open"): "Linux only",
    ("utils/install_method.py", "pacman"): "returns before off Linux",
    ("utils/install_method.py", "dpkg"): "returns before off Linux",
    ("utils/build_info.py", "git"): "not on Windows",
    ("utils/source_release_state.py", "git"): "not on Windows",
    ("utils/motion.py", "gsettings"): "platform.system() == 'Linux'",
    ("utils/motion.py", "kreadconfig5"): "platform.system() == 'Linux'",
    ("utils/macos_permissions.py", "open"): "sys.platform == 'darwin'",
}
GATE_WORDS = ("sys.platform", "platform.system", "system ==", "in_flatpak")


def _product_files():
    yield ROOT / "main.py"
    for d in ("utils", "services", "tabs"):
        yield from sorted((ROOT / d).rglob("*.py"))


def _program(call):
    if not call.args:
        return None
    a = call.args[0]
    if isinstance(a, (ast.List, ast.Tuple)) and a.elts:
        first = a.elts[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            return first.value
    if isinstance(a, ast.Constant) and isinstance(a.value, str):
        return (a.value.split() or [""])[0]
    return None


def _bare(prog):
    return prog is not None and "/" not in prog and "\\" not in prog


def _starts():
    """(file, program, kind, call, parents) for every literal bare-name start."""
    out = []
    for path in _product_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        parents = {}
        for node in ast.walk(tree):
            for child in ast.iter_child_nodes(node):
                parents[child] = node
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            f = node.func
            if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
                key, name = (f.value.id, f.attr), f.attr
            elif isinstance(f, ast.Name):
                key, name = ("", f.id), f.id
            else:
                continue
            kind = "direct" if key in DIRECT else "host" if name in HOST else None
            prog = _program(node) if kind else None
            if _bare(prog):
                out.append((str(path.relative_to(ROOT)), prog, kind, node, parents))
    return out


def _gated(call, parents) -> bool:
    """An if around the call, or an if-return before it in its function,
    tests the platform."""
    node, fn = call, None
    while node in parents:
        node = parents[node]
        if isinstance(node, ast.If) and any(w in ast.unparse(node.test) for w in GATE_WORDS):
            return True
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            fn = node
            break
    if fn is None:
        return False
    for stmt in fn.body:
        if stmt.lineno >= call.lineno:
            break
        if (isinstance(stmt, ast.If) and any(w in ast.unparse(stmt.test) for w in GATE_WORDS)
                and any(isinstance(s, (ast.Return, ast.Raise)) for s in stmt.body)):
            return True
        for inner in ast.walk(stmt):
            if (isinstance(inner, ast.If) and inner.lineno < call.lineno
                    and any(w in ast.unparse(inner.test) for w in GATE_WORDS)
                    and any(isinstance(s, (ast.Return, ast.Raise)) for s in inner.body)
                    and stmt.lineno <= inner.lineno and not any(
                        c is call for c in ast.walk(inner))):
                return True
    return False


def test_every_bare_name_start_is_reviewed():
    found = {(f, p) for f, p, kind, _c, _p in _starts() if kind == "direct"}
    assert found == set(REVIEWED), (
        f"not reviewed: {sorted(found - set(REVIEWED))}; gone: {sorted(set(REVIEWED) - found)}")


@pytest.mark.parametrize("site", sorted(REVIEWED))
def test_each_reviewed_start_sits_behind_a_platform_gate(site):
    calls = [(c, p) for f, prog, kind, c, p in _starts() if (f, prog) == site and kind == "direct"]
    assert calls
    for call, parents in calls:
        assert _gated(call, parents), f"{site[0]}:{call.lineno} {site[1]!r} has no platform gate"


# ── in a Windows world ─────────────────────────────────────────────────────

@pytest.fixture
def windows(monkeypatch):
    """sys.platform is win32, every Linux marker exists, and any process
    start is recorded and refused."""
    started = []

    def refuse(*a, **k):
        started.append(a[0] if a else k.get("args"))
        raise AssertionError(f"a process was started: {started[-1]!r}")

    for name in ("Popen", "run", "call", "check_call", "check_output"):
        monkeypatch.setattr(subprocess, name, refuse)
    monkeypatch.setattr(sys, "platform", "win32")
    real_exists = os.path.exists
    monkeypatch.setattr(os.path, "exists",
                        lambda p: True if p in ("/.flatpak-info", "/etc/arch-release")
                        else real_exists(p))
    monkeypatch.setenv("FLATPAK_ID", "io.example.App")
    monkeypatch.setenv("APPIMAGE", "/tmp/x.AppImage")
    return started


def test_in_flatpak_is_never_true_off_linux(windows):
    from utils import host_spawn
    assert host_spawn.in_flatpak() is False


@pytest.mark.parametrize("helper", sorted(HOST))
def test_the_host_helpers_refuse_a_bare_name_on_windows(windows, helper):
    from utils import host_spawn
    with pytest.raises(FileNotFoundError):
        getattr(host_spawn, helper)(["flatpak-spawn", "--host", "x"])
    assert windows == []


def test_the_host_helpers_pass_a_full_path_on_windows(windows):
    from utils import host_spawn
    with pytest.raises(AssertionError, match="a process was started"):
        host_spawn.host_run([r"C:\Games\TTR\TTREngine64.exe"])
    assert windows == [[r"C:\Games\TTR\TTREngine64.exe"]]


def test_the_install_check_starts_nothing_on_windows(windows, monkeypatch):
    from utils import install_method
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    assert install_method._detect_uncached() is install_method.InstallMethod.SOURCE
    assert windows == []


def test_the_ttr_launcher_button_starts_nothing_on_windows(windows):
    from services import launcher_runners as lr
    assert lr.run_official_ttr_launcher() is False
    assert lr._flatpak_installed("com.toontownrewritten.Launcher") is False
    assert lr._xdg_open_desktop_file() is False
    assert windows == []


def test_the_build_number_reads_no_git_on_windows(windows, monkeypatch):
    from utils import build_info
    monkeypatch.setitem(sys.modules, "utils._build_info", None)    # a source run
    monkeypatch.setattr(build_info, "_cached", None)
    assert build_info._load()["sha"] == "unknown"
    assert windows == []


def test_the_release_check_runs_no_git_on_windows(windows):
    from utils import source_release_state
    assert source_release_state._default_runner(["rev-parse", "HEAD"]) == (-1, "")
    assert windows == []


def test_reduced_motion_reads_nothing_on_windows(windows, monkeypatch):
    import platform
    from utils import motion
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    motion._os_reduced_motion_impl()
    assert windows == []


def test_the_macos_settings_link_starts_nothing_on_windows(windows):
    from utils import macos_permissions
    macos_permissions.open_settings("accessibility")
    assert windows == []


@pytest.mark.parametrize("owner", ["main.MultiToonTool", "utils.launchpad_window.LaunchpadWindow"])
def test_the_window_id_capture_starts_nothing_on_windows(windows, owner):
    module_name, _, cls_name = owner.rpartition(".")
    cls = getattr(__import__(module_name, fromlist=[cls_name]), cls_name)
    cls._capture_multitool_window_id(SimpleNamespace(settings_manager=None))
    assert windows == []


# ── a command line built as one string ─────────────────────────────────────
# cmd.exe takes a whole line, and a line names its programs by itself: the
# start above sees only a variable (the temp-copy cleaner, rollcall/
# protocol.py, was such a line: "cmd.exe /d /c "ping -n 3 ..."", started
# with the temp copy's parent as its working folder). Any string of the app
# that starts a command, or a command after & | (, with a Windows program by
# a bare name and an argument after it is listed here.
_WIN_PROGRAMS = (r"(?:cmd|ping|powershell|pwsh|reg|schtasks|taskkill|timeout|rundll32|"
                 r"msiexec|wscript|cscript|whoami|net|sc|icacls|takeown|explorer|start)"
                 r"(?:\.exe)?")
_IN_A_LINE = re.compile(rf"(?:^|[&|(]\s*){_WIN_PROGRAMS}\s+[-/\"\d]", re.I)


def _strings(tree):
    docs = set()
    for n in ast.walk(tree):
        body = getattr(n, "body", None)
        if (isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                and body and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)):
            docs.add(id(body[0].value))
    for n in ast.walk(tree):
        if isinstance(n, ast.JoinedStr):
            yield n, "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in n.values)
        elif isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs:
            yield n, n.value


def test_no_command_line_names_a_windows_program_by_a_bare_name():
    found = []
    for path in _product_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node, text in _strings(tree):
            if _IN_A_LINE.search(text):
                found.append(f"{path.relative_to(ROOT)}:{node.lineno}: {text[:80]!r}")
    assert found == []


def test_the_line_check_sees_the_old_cleaner():
    old = ('cmd.exe /d /c "ping -n 3 127.0.0.1 >nul & (for /l %i in (1,1,60) do @if exist '
           '"C:\\T\\c\\" (rmdir /s /q "C:\\T\\c" 2>nul & if exist "C:\\T\\c\\" ping -n 2 x))"')
    assert _IN_A_LINE.search(old)
    assert _IN_A_LINE.search("ping -n 2 127.0.0.1 >nul")
    assert not _IN_A_LINE.search('"C:\\Windows\\System32\\cmd.exe" /d /c ""C:\\W\\PING.EXE" -n 3"')
    assert not _IN_A_LINE.search("Start all toons")
