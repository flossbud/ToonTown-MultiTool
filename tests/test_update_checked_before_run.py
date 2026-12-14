"""A downloaded installer is checked against the release again right before
it is started.

Restart & update could start a file that had sat in the download folder for
hours in the READY state, and the classic window's installer waited behind a
confirmation for as long as the player liked: neither was hashed again
(area 2 finding 4; the auditor's proof C3 swapped the file while READY).
"""
from __future__ import annotations

import hashlib
import os

import pytest

from utils import update_download, update_flow
from utils.install_method import InstallMethod

DATA = b"the real installer " * 40
TAG = "v0.8.0-alpha.2"
NAME = f"ToonTownMultiTool-Setup-{TAG}.exe"
URL = f"https://github.com/flossbud/ToonTown-MultiTool/releases/download/{TAG}/{NAME}"


def _info():
    return {"tag_name": TAG, "body": "", "html_url": "https://github.com/r",
            "assets": [{"name": NAME, "browser_download_url": URL, "size": len(DATA),
                        "digest": "sha256:" + hashlib.sha256(DATA).hexdigest()}]}


class Settings:
    def __init__(self):
        self.settings, self.loaded_keys = {}, frozenset()

    def get(self, key, default=None):
        return self.settings.get(key, default)

    def set(self, key, value):
        self.settings[key] = value


@pytest.fixture
def downloads(tmp_path, monkeypatch):
    folder = tmp_path / "dl"
    folder.mkdir()
    monkeypatch.setattr(update_download, "download_dir", lambda: str(folder))
    monkeypatch.setattr("utils.update_level.elevated", lambda: False)
    return folder


def _ready_flow(qapp, downloads):
    started = []
    flow = update_flow.UpdateFlow(
        Settings(), install_method=InstallMethod.WINDOWS_INSTALLER, local_tag="v0.8.0-alpha.1",
        downloader=update_download.UpdateDownloader(), running_elevated=lambda: False,
        start_update_window=lambda path, **k: started.append(path) or True)
    (downloads / NAME).write_bytes(DATA)          # downloaded on an earlier run
    flow.on_update_available(_info())
    assert flow.state == update_flow.READY
    return flow, started


def test_restart_and_update_starts_the_file_that_still_matches(qapp, downloads):
    flow, started = _ready_flow(qapp, downloads)
    flow.restart_now()
    assert started == [str(downloads / NAME)]


def test_a_file_changed_while_ready_is_deleted_and_not_started(qapp, downloads, capsys):
    flow, started = _ready_flow(qapp, downloads)
    (downloads / NAME).write_bytes(b"X" * len(DATA))     # same size, other bytes
    flow.restart_now()
    assert started == []
    assert not (downloads / NAME).exists()
    assert flow.state == update_flow.FAILED
    view = flow.view()
    assert view.headline == "The download was damaged."
    assert view.primary == ("Try again", "try_again")
    assert ("[update] the downloaded installer no longer matches the release: deleted, "
            "nothing started") in capsys.readouterr().out


def test_a_file_gone_while_ready_is_not_started(qapp, downloads):
    flow, started = _ready_flow(qapp, downloads)
    os.unlink(downloads / NAME)
    flow.restart_now()
    assert started == [] and flow.state == update_flow.FAILED


def test_the_classic_installer_is_checked_after_the_confirmation(qapp, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QWidget

    from utils.update_runner import UpdateRunner
    monkeypatch.setattr("utils.update_level.elevated", lambda: False)
    monkeypatch.setattr("utils.install_method.detect", lambda: InstallMethod.WINDOWS_INSTALLER)
    path = tmp_path / NAME
    path.write_bytes(DATA)
    runner = UpdateRunner(QWidget())
    monkeypatch.setattr(runner, "_download_asset", lambda asset, out_dir=None: str(path))

    def confirm(parent, tag):
        path.write_bytes(b"X" * len(DATA))       # changed while the question was up
        return True

    monkeypatch.setattr("utils.widgets.launchpad.popups.can_ask", lambda parent: True)
    monkeypatch.setattr("utils.widgets.launchpad.popups.confirm_install_update", confirm)
    popened, handed, failed = [], [], []
    monkeypatch.setattr("subprocess.Popen",
                        lambda argv, *a, **k: popened.append(argv))
    monkeypatch.setattr("utils.rollcall.handoff.start_update_window",
                        lambda path, **kw: handed.append(path) or True)
    runner.failed.connect(failed.append)
    runner.run_update(_info())
    assert popened == [] and handed == []
    assert failed == ["The download didn’t match the release, so nothing was installed."]


def test_the_classic_installer_that_still_matches_is_started(qapp, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QApplication, QWidget

    from utils.update_runner import UpdateRunner
    monkeypatch.setattr("utils.update_level.elevated", lambda: False)
    monkeypatch.setattr("utils.install_method.detect", lambda: InstallMethod.WINDOWS_INSTALLER)
    path = tmp_path / NAME
    path.write_bytes(DATA)
    runner = UpdateRunner(QWidget())
    monkeypatch.setattr(runner, "_download_asset", lambda asset, out_dir=None: str(path))
    monkeypatch.setattr("utils.widgets.launchpad.popups.can_ask", lambda parent: True)
    monkeypatch.setattr("utils.widgets.launchpad.popups.confirm_install_update",
                        lambda parent, tag: True)
    monkeypatch.setattr(QApplication, "quit", staticmethod(lambda *a: None))
    popened, handed = [], []
    monkeypatch.setattr("subprocess.Popen",
                        lambda argv, *a, **k: popened.append(argv))
    monkeypatch.setattr("utils.rollcall.handoff.start_update_window",
                        lambda path, **kw: handed.append((path, kw)) or True)
    runner.run_update(_info())
    # Handed to the update window (S12.2), which holds and checks it again.
    assert popened == []
    assert handed and handed[0][0] == str(path)
    assert handed[0][1]["sha256"] == hashlib.sha256(DATA).hexdigest()
