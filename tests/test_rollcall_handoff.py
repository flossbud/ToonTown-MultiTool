"""The app's side of the update handoff: start Setup in update mode, return
True only once the update window says it is up."""
import hashlib
import os
import subprocess
import sys

from utils.rollcall import handoff
from utils.rollcall import protocol as P

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Proc:
    def __init__(self, code=None):
        self.returncode = code

    def poll(self):
        return self.returncode


def _ready_path(command):
    marker = "/RCREADY="
    start = command.index(marker) + len(marker)
    return command[start:].split(" ")[0].strip('"')


SETUP_BYTES = b"MZ"
SETUP_SHA = hashlib.sha256(SETUP_BYTES).hexdigest()


def _run(tmp_path, react, **kwargs):
    setup = tmp_path / "Setup.exe"
    setup.write_bytes(SETUP_BYTES)
    seen = {}

    def popen(command):
        seen["command"] = command
        return react(command)

    logs = []
    kwargs.setdefault("sha256", SETUP_SHA)
    ok = handoff.start_update_window(str(setup), app_pid=4242, from_version="v0.8.0-alpha.1",
                                     popen=popen, sleep=lambda s: None, log=logs.append,
                                     **kwargs)
    return ok, seen.get("command", ""), logs


def test_true_once_the_window_is_up(tmp_path):
    def react(command):
        P.write_ready(_ready_path(command), P.READY_UP)
        return Proc()

    ok, command, _ = _run(tmp_path, react)
    assert ok
    assert "/RCMODE=update" in command and "/RCPID=4242" in command
    assert "/RCFROM=v0.8.0-alpha.1" in command
    assert not os.path.exists(_ready_path(command))     # cleaned up


def test_false_when_setup_has_no_window(tmp_path):
    def react(command):
        P.write_ready(_ready_path(command), P.READY_NO_WINDOW)
        return Proc(3)

    assert _run(tmp_path, react)[0] is False


def test_false_when_setup_exits_without_a_word(tmp_path):
    assert _run(tmp_path, lambda command: Proc(1))[0] is False


def test_false_after_the_timeout(tmp_path):
    ticks = iter(range(1000))
    ok, _, logs = _run(tmp_path, lambda command: Proc(), clock=lambda: next(ticks),
                       timeout_s=5)
    assert ok is False and any("in time" in line for line in logs)


def test_false_without_an_installer(tmp_path):
    assert handoff.start_update_window(str(tmp_path / "missing.exe"), app_pid=1,
                                       from_version="v1", log=lambda s: None) is False


def test_setup_is_started_outside_the_app_folder(tmp_path, monkeypatch):
    # The app runs in its install folder; Setup inheriting that folder would
    # keep the update from moving the install aside.
    app_dir = tmp_path / "Programs" / "ToonTown MultiTool"
    app_dir.mkdir(parents=True)
    windows = tmp_path / "Windows"
    (windows / "System32").mkdir(parents=True)
    monkeypatch.chdir(app_dir)
    monkeypatch.setenv("SystemRoot", str(windows))
    seen = {}

    def fake_popen(command, **kwargs):
        seen.update(kwargs)
        return Proc(0)

    monkeypatch.setattr(handoff.subprocess, "Popen", fake_popen)
    handoff._popen("Setup.exe /RCMODE=update")
    assert seen["cwd"] == str(windows / "System32")

    monkeypatch.delenv("SystemRoot")
    monkeypatch.delenv("windir", raising=False)
    handoff._popen("Setup.exe /RCMODE=update")
    assert seen["cwd"] == handoff.tempfile.gettempdir()
    assert not seen["cwd"].startswith(str(app_dir))


def test_importing_it_pulls_in_nothing_heavy():
    code = ("import sys; import utils.rollcall.handoff; "
            "heavy = [m for m in sys.modules if m.split('.')[0] in "
            "('PySide6', 'shiboken6', 'requests', 'pynput', 'keyring')]; "
            "print(','.join(heavy))")
    out = subprocess.run([sys.executable, "-c", code], cwd=REPO, capture_output=True,
                         text=True, check=True).stdout.strip()
    assert out == ""


# ── the installer held from its check to its start (S12.2) ───────────────

def _up(command):
    P.write_ready(_ready_path(command), P.READY_UP)
    return Proc()


def test_the_installer_is_held_from_the_check_until_setup_has_started(tmp_path):
    order = []

    class Hold:
        def sha256(self):
            order.append("check")
            return SETUP_SHA

        def close(self):
            order.append("let go")

    def hold_file(path):
        order.append("open")
        return Hold()

    def react(command):
        order.append("start")
        return _up(command)

    ok, command, _ = _run(tmp_path, react, hold_file=hold_file)
    assert ok
    assert order == ["open", "check", "start", "let go"]
    assert f"/RCSHA256={SETUP_SHA}" in command


def test_a_file_that_is_not_the_release_s_is_not_started(tmp_path):
    """Swapped between the caller's own check and this one: what is started
    is what the hold read, and that is not the release's."""
    started = []
    ok, _, logs = _run(tmp_path, lambda c: started.append(c) or _up(c),
                       sha256="0" * 64)
    assert ok is False and started == []
    assert any("does not match its release: nothing started" in line for line in logs)


def test_no_checksum_starts_nothing(tmp_path):
    started = []
    ok, _, logs = _run(tmp_path, lambda c: started.append(c) or _up(c), sha256="")
    assert ok is False and started == []
    assert any("no checksum" in line for line in logs)


def test_a_file_that_cannot_be_held_starts_nothing(tmp_path):
    started = []
    ok, _, logs = _run(tmp_path, lambda c: started.append(c) or _up(c),
                       hold_file=lambda path: None)
    assert ok is False and started == []
    assert any("could not be opened to check it" in line for line in logs)


def test_the_hold_is_let_go_when_setup_does_not_start(tmp_path):
    closed = []

    class Hold:
        def sha256(self):
            return SETUP_SHA

        def close(self):
            closed.append(True)

    def refuse(command):
        raise OSError("no")

    ok, _, _ = _run(tmp_path, refuse, hold_file=lambda path: Hold())
    assert ok is False and closed == [True]


def test_the_hold_reads_the_file_it_holds(tmp_path):
    f = tmp_path / "Setup.exe"
    f.write_bytes(b"MZ" * 1000)
    hold = P.hold_file(str(f))
    try:
        assert hold.sha256() == hashlib.sha256(b"MZ" * 1000).hexdigest()
        assert hold.sha256() == hashlib.sha256(b"MZ" * 1000).hexdigest()   # from the top again
    finally:
        hold.close()
    assert P.hold_file(str(tmp_path / "missing.exe")) is None
