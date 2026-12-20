"""--elevation-env is believed only from the restart MultiTool asked for
(security audit, E3 check, 2): Windows, this process elevated, the restart
flag and --handover-from both there, and the predecessor alive, this same
program, started before this process and its parent. Anything else: the
flag is taken out unread."""
from __future__ import annotations

import ast
import pathlib

import pytest

from tests.test_protected_restart import machine  # noqa: F401
from utils import win32_elevation as E

ROOT = pathlib.Path(__file__).resolve().parent.parent
ME, PRED, ATTACKER, LAUNCHER = 900, 500, 666, 700
EXE = r"C:\Program Files\ToonTown MultiTool\ToonTownMultiTool.exe"
ARGV = [E.ELEVATION_RESTART_FLAG, f"{E.HANDOVER_FLAG}={PRED}"]


class Facts:
    def __init__(self, *, elevated=True, parents=None, images=None, alive=(PRED,),
                 created=None, fail=None):
        self._elevated = elevated
        self._parents = parents if parents is not None else {ME: PRED, PRED: 1}
        self._images = images if images is not None else {ME: EXE, PRED: EXE}
        self._alive = set(alive)
        self._created = created if created is not None else {PRED: 100, ME: 200}
        self._fail = fail

    def _maybe_fail(self, name):
        if self._fail == name:
            raise OSError(5, name)

    def elevated(self):
        self._maybe_fail("elevated")
        return self._elevated

    def parents(self):
        self._maybe_fail("parents")
        return dict(self._parents)

    def image(self, pid):
        return self._images.get(pid)

    def alive(self, pid):
        return pid in self._alive

    def created(self, pid):
        return self._created.get(pid)


def check(argv=ARGV, facts=None, platform="win32", launcher=None):
    return E.restart_check(argv, platform=platform, facts=facts or Facts(), own_pid=ME,
                           launcher=launcher)


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(E, "_restart_result", None)


def test_the_restart_multitool_asked_for_is_checked():
    assert check() == (True, "checked")


@pytest.mark.parametrize("label, kw, why", [
    ("off Windows", dict(platform="linux"), "not Windows"),
    ("no restart flag", dict(argv=[f"{E.HANDOVER_FLAG}={PRED}"]), "no restart flag"),
    ("no predecessor", dict(argv=[E.ELEVATION_RESTART_FLAG]), "no predecessor named"),
    ("a bad predecessor", dict(argv=[E.ELEVATION_RESTART_FLAG, f"{E.HANDOVER_FLAG}=x"]),
     "no predecessor named"),
    ("not elevated", dict(facts=Facts(elevated=False)), "not elevated"),
    ("another program started it",
     dict(facts=Facts(parents={ME: ATTACKER, ATTACKER: 1, PRED: 1})),
     "the predecessor is not this process's parent"),
    ("the predecessor ended", dict(facts=Facts(alive=())), "the predecessor has ended"),
    ("the predecessor is another program",
     dict(facts=Facts(images={ME: EXE, PRED: r"C:\Users\Public\x.exe"})),
     "the predecessor is another program"),
    ("its image cannot be read", dict(facts=Facts(images={ME: EXE})),
     "the predecessor is another program"),
    ("a reused pid", dict(facts=Facts(created={PRED: 300, ME: 200})),
     "the predecessor did not start before this process"),
    ("start times unreadable", dict(facts=Facts(created={ME: 200})),
     "the predecessor did not start before this process"),
])
def test_anything_else_is_not_believed(label, kw, why):
    assert check(**kw) == (False, why)


def test_a_failed_read_is_not_believed():
    ok, why = check(facts=Facts(fail="parents"))
    assert not ok and why.startswith("could not be checked")


def test_a_source_run_from_a_venv_has_its_launcher_in_between():
    """A venv's python.exe starts the real interpreter as its child."""
    venv = r"C:\rig\venv\Scripts\python.exe"
    base = r"C:\Python312\python.exe"
    facts = Facts(parents={ME: LAUNCHER, LAUNCHER: PRED, PRED: 1},
                  images={ME: base, PRED: base, LAUNCHER: venv})
    assert check(facts=facts, launcher=venv) == (True, "checked")
    assert check(facts=facts, launcher=None)[0] is False                  # frozen: no hop
    other = Facts(parents={ME: LAUNCHER, LAUNCHER: PRED, PRED: 1},
                  images={ME: base, PRED: base, LAUNCHER: r"C:\Users\Public\x.exe"})
    assert check(facts=other, launcher=venv)[0] is False


# ── restore_forwarded_env ──────────────────────────────────────────────────

def _param():
    return E.env_forward_param({"TTMT_UI_SCALE": "off"})


def test_not_checked_the_variables_are_dropped_unread(capsys):
    argv, child = ["main.py", _param()] + ARGV, {}
    assert E.restore_forwarded_env(argv, child, checked=False) == 0
    assert child == {} and argv == ["main.py"] + ARGV
    assert "[Elevation] forwarded settings dropped unread" in capsys.readouterr().out


def test_checked_the_variables_come_back():
    argv, child = ["main.py", _param()] + ARGV, {}
    assert E.restore_forwarded_env(argv, child, checked=True) == 1
    assert child == {"TTMT_UI_SCALE": "off"}


def test_on_its_own_it_checks_and_off_windows_drops(capsys):
    argv, child = ["main.py", _param()] + ARGV, {}
    assert E.restore_forwarded_env(argv, child) == 0
    assert child == {}
    assert "(not Windows)" in capsys.readouterr().out


def test_main_checks_first_and_hands_the_answer_in():
    """The check runs at every start (it also tells the predecessor it may
    quit), before anything reads a TTMT_ variable."""
    tree = ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
    calls = [ast.unparse(n) for n in tree.body if isinstance(n, ast.Expr)
             and isinstance(n.value, ast.Call)]
    first = next(c for c in calls if "restore_forwarded_env" in c)
    assert first == "_restore_forwarded_env(checked=_restart_checked()[0])"


# ── the predecessor waits until it has been looked at ─────────────────────

def test_the_predecessor_waits_for_the_check_before_it_quits(machine, monkeypatch):
    steps = []
    monkeypatch.setattr(E.sys, "platform", "win32")
    monkeypatch.setattr(E, "_handover_event", lambda: steps.append("event") or "EV")
    monkeypatch.setattr(E, "_shell_execute_runas",
                        lambda f, p, c: steps.append("runas") or True)
    monkeypatch.setattr(E, "_wait_handover",
                        lambda ev, ms=E._HANDOVER_WAIT_MS: steps.append(("wait", ev, ms)))
    E.relaunch_elevated(argv=[], on_success_shutdown=lambda: steps.append("quit"))
    assert steps == ["event", "runas", ("wait", "EV", 5000), "quit"]


def test_a_refused_restart_does_not_wait(machine, monkeypatch):
    steps = []
    monkeypatch.setattr(E.sys, "platform", "win32")
    monkeypatch.setattr(E, "_handover_event", lambda: "EV")
    monkeypatch.setattr(E, "_shell_execute_runas", lambda f, p, c: False)
    monkeypatch.setattr(E, "_wait_handover",
                        lambda ev, ms=E._HANDOVER_WAIT_MS: steps.append(("wait", ms)))
    assert E.relaunch_elevated(argv=[], on_success_shutdown=lambda: steps.append("quit")) is False
    assert steps == [("wait", 0)]


def test_the_elevated_copy_tells_the_predecessor_once(monkeypatch):
    told = []
    monkeypatch.setattr(E.sys, "platform", "win32")
    monkeypatch.setattr(E, "_WinFacts", lambda: Facts())
    monkeypatch.setattr(E.os, "getpid", lambda: ME)
    monkeypatch.setattr(E, "_signal_handover", told.append)
    assert E.restart_checked(ARGV) == (True, "checked")
    assert E.restart_checked(ARGV) == (True, "checked")
    assert told == [PRED]


def test_an_ordinary_start_tells_nobody(monkeypatch):
    told = []
    monkeypatch.setattr(E.sys, "platform", "win32")
    monkeypatch.setattr(E, "_WinFacts", lambda: Facts())
    monkeypatch.setattr(E, "_signal_handover", told.append)
    assert E.restart_checked([])[0] is False
    assert told == []


def test_the_process_reads_are_quiet_off_windows():
    from utils import win32_process
    assert win32_process.image_path(1) is None
    assert win32_process.alive(1) is False
    assert win32_process.created(1) is None
    assert win32_process.parents() == {}
