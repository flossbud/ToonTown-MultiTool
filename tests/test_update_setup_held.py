"""The update window starts only the Setup the app checked, and nobody can
change it from that check until the run ends.

For an all-users install the window's Setup raises itself to administrator,
and the consent is for the file the window was given: the downloaded
installer, in a folder any program of the user can write. Between the app's
check and that consent (the app quits first; seconds) a program of the user
could replace it, and the prompt would look the same (S11.4, the S4 note's
U5). Now the app passes the installer's SHA-256 down (/RCSHA256= to Setup,
--sha256 to the window); the window opens the file so that nobody can
write, rename or replace it, checks it through that handle, and holds it
until the run ends.
"""
from __future__ import annotations

import hashlib
import os
import re

import pytest

from utils.rollcall import engine_inno as E
from utils.rollcall import handoff

from tests.test_rollcall_engine_inno import FLAVOR, RECORD, FakeMachine, last, tick

DATA = b"the checked installer" * 50
SHA = hashlib.sha256(DATA).hexdigest()


# ── the app's side ───────────────────────────────────────────────────────────

def test_the_app_passes_the_checksum_to_setup():
    args = handoff.update_args(app_pid=7, from_version="v1.0.0", ready_file="r", sha256=SHA)
    assert f"/RCSHA256={SHA}" in args


@pytest.mark.parametrize("bad", ["abc", SHA.upper() + "0", SHA[:-1] + "g", SHA + " /X", "x" * 64])
def test_a_value_that_is_not_a_checksum_is_never_passed(bad):
    with pytest.raises(ValueError):
        handoff.update_args(app_pid=7, from_version="v1.0.0", ready_file="r", sha256=bad)


def test_restart_and_update_passes_the_release_s_checksum(qapp, tmp_path, monkeypatch):
    from utils import update_download, update_flow
    from utils.install_method import InstallMethod
    folder = tmp_path / "dl"
    folder.mkdir()
    monkeypatch.setattr(update_download, "download_dir", lambda: str(folder))
    monkeypatch.setattr("utils.update_level.elevated", lambda: False)
    name = "ToonTownMultiTool-Setup-v0.8.0-alpha.2.exe"
    (folder / name).write_bytes(DATA)
    calls = []

    class Settings(dict):
        loaded_keys = frozenset()

        def set(self, k, v):
            self[k] = v

    flow = update_flow.UpdateFlow(
        Settings(), install_method=InstallMethod.WINDOWS_INSTALLER, local_tag="v0.8.0-alpha.1",
        downloader=update_download.UpdateDownloader(), running_elevated=lambda: False,
        start_update_window=lambda path, **k: calls.append(k) or True)
    flow.on_update_available({"tag_name": "v0.8.0-alpha.2", "body": "", "html_url": "",
                              "assets": [{"name": name, "size": len(DATA),
                                          "browser_download_url": "https://github.com/flossbud/"
                                          "ToonTown-MultiTool/releases/download/v0.8.0-alpha.2/"
                                          + name, "digest": "sha256:" + SHA}]})
    flow.restart_now()
    assert calls and calls[0]["sha256"] == SHA


def test_setup_hands_it_to_the_update_window_only_when_it_is_a_checksum():
    iss = open(os.path.join(os.path.dirname(__file__), "..", "packaging", "windows",
                            "installer.iss"), encoding="utf-8").read()
    window = re.search(r"\nfunction RcRunWindow\b.*?\nend;", iss, re.S).group(0)
    assert "if RcIsSha256(RcParam('RCSHA256')) then" in window
    assert "' --sha256 ' + RcParam('RCSHA256')" in window
    check = re.search(r"\nfunction RcIsSha256\b.*?\nend;", iss, re.S).group(0)
    assert "RcIsHex(Value, 64)" in check
    hexed = re.search(r"\nfunction RcIsHex\b.*?\nend;", iss, re.S).group(0)
    assert "Length(Value) <> Len" in hexed and "'0123456789abcdef'" in hexed


def test_the_window_reads_it_from_its_flags(qapp, tmp_path):
    try:
        engine = E.build_engine("update", ["--setup", "S.exe", "--sha256", SHA],
                                machine=FakeMachine(tmp_path))
        engine._timer.stop()
        assert engine._setup_sha256 == SHA
    finally:
        os.environ.pop("TTMT_CONFIG_DIR", None)


# ── the window's side ────────────────────────────────────────────────────────

class Hold:
    def __init__(self, data):
        self.data, self.closed = data, False

    def sha256(self):
        return hashlib.sha256(self.data).hexdigest()

    def close(self):
        self.closed = True


class HoldingMachine(FakeMachine):
    def __init__(self, tmp_path, data=DATA, opens=True):
        super().__init__(tmp_path, record=RECORD)
        self.data, self.opens, self.holds = data, opens, []
        self.order = []

    def hold_file(self, path):
        self.order.append(("hold", path))
        if not self.opens:
            return None
        hold = Hold(self.data)
        self.holds.append(hold)
        return hold

    def start(self, exe, args, cwd=""):
        self.order.append(("start", exe))
        return super().start(exe, args, cwd)


@pytest.fixture
def run(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(E, "STEP_DWELL_S", 0.0)
    built = []

    def factory(machine, sha256=SHA):
        engine = E.InnoEngine(machine=machine, mode="update", flavor=FLAVOR,
                              setup_path="C:\\Temp\\Setup.exe", ready_file=str(tmp_path / "r"),
                              app_pid=1, log_path=str(tmp_path / "rollcall.log"),
                              setup_sha256=sha256)
        engine._timer.stop()
        events = []
        engine.failed.connect(lambda f: events.append(("failed", f)))
        engine.finished.connect(lambda: events.append(("finished",)))
        built.append(engine)
        engine.update()
        tick(engine, qapp)
        return engine, events

    yield factory
    os.environ.pop("TTMT_CONFIG_DIR", None)
    for engine in built:
        engine._timer.stop()


def test_the_checked_setup_is_held_from_before_its_start_until_the_run_ends(run, tmp_path, qapp):
    machine = HoldingMachine(tmp_path)
    engine, events = run(machine)
    assert machine.order[:2] == [("hold", "C:\\Temp\\Setup.exe"), ("start", "C:\\Temp\\Setup.exe")]
    hold, = machine.holds
    assert not hold.closed                              # Setup runs: still held
    setup = machine.started[-1]
    setup.say("hello 1 v 1 no", "step 0", "backup ok X", "step 1", "error test-failure",
              "restored X", "end")
    setup.code = 5
    tick(engine, qapp)
    assert last(events, "failed") and hold.closed       # the run ended: let go


def test_a_setup_that_changed_is_not_started(run, tmp_path):
    machine = HoldingMachine(tmp_path, data=b"another file" * 50)
    engine, events = run(machine)
    assert not machine.started
    failure = last(events, "failed")[1]
    assert failure.headline == "The update didn\u2019t finish."
    assert failure.body == "The update file changed after it was checked, so nothing was changed."
    assert failure.previous_intact
    assert all(h.closed for h in machine.holds)
    assert "no longer matches the update that was checked" in (tmp_path / "rollcall.log").read_text()


def test_a_setup_that_cannot_be_opened_to_check_is_not_started(run, tmp_path):
    machine = HoldingMachine(tmp_path, opens=False)
    engine, events = run(machine)
    assert not machine.started and last(events, "failed")


def test_an_older_app_that_passes_no_checksum_starts_setup_as_before(run, tmp_path):
    machine = HoldingMachine(tmp_path)
    engine, events = run(machine, sha256="")
    assert machine.started and machine.holds == []


def test_a_checksum_that_is_not_one_refuses(run, tmp_path):
    machine = HoldingMachine(tmp_path)
    engine, events = run(machine, sha256="zz")
    assert not machine.started and last(events, "failed")


def test_the_plain_machine_holds_a_real_file_and_reads_its_checksum(tmp_path):
    path = tmp_path / "Setup.exe"
    path.write_bytes(DATA)
    hold = E.Machine().hold_file(str(path))
    try:
        assert hold.sha256() == SHA
        assert hold.sha256() == SHA                     # read again from the top
    finally:
        hold.close()
    assert E.Machine().hold_file(str(tmp_path / "missing.exe")) is None
