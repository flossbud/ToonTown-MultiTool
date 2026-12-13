"""The update download folder is used only while it is a plain folder of
this user (utils/update_download.folder_problem). A link or junction put at
%TEMP%\\ttmt-update (or /tmp/ttmt-update) sent every write and delete of an
update elsewhere: the audit's proof C3 lost three files of a linked folder
after one "no update". Now nothing is listed, written or deleted there, one
log line says so, and a download fails as "folder"."""
from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
from types import SimpleNamespace

import pytest

from utils import update_download, update_flow
from utils.install_method import InstallMethod
from utils.settings_keys import UPDATE_PENDING_INSTALL

from tests.test_update_flow import Downloader, Settings, _info  # noqa: F401

NAMES = ["Setup.exe", "a.part", "notes.txt"]


@pytest.fixture
def temp(tmp_path, monkeypatch):
    """The temp folder, a folder of the player's elsewhere with three files,
    and a fresh 'said once' for the log line."""
    t = tmp_path / "temp"
    t.mkdir()
    elsewhere = tmp_path / "keep"
    elsewhere.mkdir()
    for n in NAMES:
        (elsewhere / n).write_bytes(b"x" * 8)
    monkeypatch.setattr(update_download.tempfile, "gettempdir", lambda: str(t))
    monkeypatch.setattr(update_download, "_said_unusable", False)
    monkeypatch.setattr("utils.game_start.running_elevated", lambda *a, **k: False)
    return SimpleNamespace(temp=t, folder=t / "ttmt-update", elsewhere=elsewhere)


def _asset():
    a = _info()["assets"][0]
    a["name"] = "Setup.exe"
    a["digest"] = "sha256:" + "ab" * 32
    return a


def _link(temp):
    os.symlink(temp.elsewhere, temp.folder, target_is_directory=True)


def _no_network(monkeypatch):
    import requests
    monkeypatch.setattr(requests, "get", lambda *a, **k: pytest.fail("a request was made"))


# ── a link in its place ──────────────────────────────────────────────────

def test_no_update_deletes_nothing_through_a_link(temp, capsys):
    """Proof C3's path: one "no update" and the linked folder's files went."""
    _link(temp)
    update_flow.discard_downloads()
    assert sorted(os.listdir(temp.elsewhere)) == NAMES
    out = capsys.readouterr().out
    assert out.count("[update] the download folder") == 1 and "link or a junction" in out


def test_the_flow_on_no_update_deletes_nothing_through_a_link(temp, qapp):
    _link(temp)
    flow = update_flow.UpdateFlow(Settings(), install_method=InstallMethod.WINDOWS_INSTALLER,
                                  local_tag="v0.8.0-alpha.1", downloader=Downloader())
    flow.on_no_update()
    assert sorted(os.listdir(temp.elsewhere)) == NAMES


def test_nothing_is_written_or_fetched_through_a_link(temp, monkeypatch):
    _link(temp)
    _no_network(monkeypatch)
    assert update_download.fetch(_asset()) == (None, update_download.REASON_FOLDER)
    update_download.discard(_asset())
    assert update_download.partial_size(_asset()) == 0
    assert sorted(os.listdir(temp.elsewhere)) == NAMES


def test_the_offer_reads_nothing_there_and_a_download_fails_as_folder(temp, qapp):
    _link(temp)
    (temp.elsewhere / "Setup.exe").write_bytes(b"y" * 8)
    flow = update_flow.UpdateFlow(Settings(), install_method=InstallMethod.WINDOWS_INSTALLER,
                                  local_tag="v0.8.0-alpha.1", downloader=Downloader())
    flow.on_update_available(_info())
    assert flow.state == update_flow.OFFER and flow.installer_path == ""
    flow.state, flow.fail_reason = update_flow.FAILED, update_download.REASON_FOLDER
    assert flow.view().headline == "The download folder can’t be used."


def test_a_waiting_update_is_not_run_from_a_linked_folder(temp):
    """The linked folder holds the very file the release names (size and
    SHA-256 right): before the fix it was run from there."""
    _link(temp)
    settings = Settings()
    settings.set(UPDATE_PENDING_INSTALL, json.dumps({"tag": "v0.8.0-alpha.2"}))
    release = _info()
    body = (temp.elsewhere / "Setup.exe").read_bytes()
    release["assets"][0].update(name="Setup.exe", size=len(body),
                                digest="sha256:" + hashlib.sha256(body).hexdigest())
    started = []
    assert update_flow.install_pending_at_startup(
        settings, local_tag="v0.8.0-alpha.1", fetch_release=lambda tag: release,
        start_update_window=lambda *a, **k: started.append(a)) is False
    assert started == [] and sorted(os.listdir(temp.elsewhere)) == NAMES


# ── the other refusals ───────────────────────────────────────────────────

def test_a_file_in_its_place_is_not_used(temp):
    temp.folder.write_bytes(b"x")
    with pytest.raises(update_download.FolderUnusable):
        update_download.download_dir()


def test_another_users_folder_is_not_used(temp, monkeypatch):
    temp.folder.mkdir()
    other = os.getuid() + 1
    monkeypatch.setattr(update_download.os, "getuid", lambda: other)
    assert update_download.folder_problem(str(temp.folder)) == "another user owns it"


def test_a_windows_junction_is_not_used(temp, monkeypatch):
    """A junction (mklink /J) is a reparse point that os.lstat does not follow."""
    temp.folder.mkdir()
    real = os.lstat(str(temp.folder))
    monkeypatch.setattr(update_download.os, "lstat", lambda p: SimpleNamespace(
        st_mode=real.st_mode, st_uid=real.st_uid, st_file_attributes=0x400))
    assert update_download.folder_problem(str(temp.folder)) == "it is a link or a junction"


@pytest.mark.parametrize("owner, ok", [("S-1-5-21-1-2-3-1001", True),
                                       ("S-1-5-32-544", True),
                                       ("S-1-5-21-1-2-3-1002", False),
                                       (None, False)],
                         ids=["the-user", "administrators", "another-user", "unreadable"])
def test_on_windows_the_folder_is_the_users_or_made_by_an_elevated_copy(
        temp, monkeypatch, owner, ok):
    temp.folder.mkdir()
    monkeypatch.setattr(update_download.sys, "platform", "win32")
    monkeypatch.setattr(update_download, "_owner_sid", lambda p: owner)
    monkeypatch.setattr(update_download, "_own_sid", lambda: "S-1-5-21-1-2-3-1001")
    assert (update_download.folder_problem(str(temp.folder)) == "") is ok


def test_a_plain_folder_is_made_private_and_used(temp):
    path = update_download.download_dir()
    assert path == str(temp.folder)
    if sys.platform != "win32":
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o700
    (temp.folder / "x.part").write_bytes(b"1")
    update_flow.discard_downloads()
    assert os.listdir(path) == []
