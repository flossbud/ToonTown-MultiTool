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


ME, ADMINS = "S-1-5-21-1-2-3-1001", "S-1-5-32-544"


@pytest.mark.parametrize("owner, problem", [(ME, ""),
                                            (ADMINS, "the Administrators group owns it"),
                                            ("S-1-5-21-1-2-3-1002", "another user owns it"),
                                            (None, "its owner cannot be read")],
                         ids=["the-user", "administrators", "another-user", "unreadable"])
def test_on_windows_the_folder_is_this_users_only(temp, monkeypatch, owner, problem):
    """Owned by the Administrators group says who made it, not who can write
    in it (S11.5)."""
    temp.folder.mkdir()
    monkeypatch.setattr(update_download.sys, "platform", "win32")
    monkeypatch.setattr(update_download, "_owner_sid", lambda p: owner)
    monkeypatch.setattr(update_download, "_own_sid", lambda: ME)
    assert update_download.folder_problem(str(temp.folder)) == problem


from utils.version import APP_VERSION

OLD = f"ttmt-update.old-v{APP_VERSION}"


class FakeWinFolder:
    """update_download._WinFolder on the test's folder: the handle is the
    path, the owner comes from the test's _owner_sid, and the access list
    set is recorded."""
    calls: list = []

    def open(self, path):
        FakeWinFolder.calls.append(("open", path))
        return path

    def attributes(self, handle):
        st = os.lstat(handle)
        if stat.S_ISLNK(st.st_mode):
            return 0x400
        return 0x10 if stat.S_ISDIR(st.st_mode) else 0x20

    def owner(self, handle):
        return update_download._owner_sid(handle)

    def set_private(self, handle, sids):
        FakeWinFolder.calls.append(("set", handle, tuple(sids)))

    def close(self, handle):
        FakeWinFolder.calls.append(("close", handle))


def _windows(monkeypatch, owner=lambda p: ME):
    FakeWinFolder.calls = []
    monkeypatch.setattr(update_download.sys, "platform", "win32")
    monkeypatch.setattr(update_download, "_own_sid", lambda: ME)
    monkeypatch.setattr(update_download, "_owner_sid", owner)
    monkeypatch.setattr(update_download, "_WinFolder", FakeWinFolder)


def _admin_made(temp, monkeypatch):
    """Windows, and the folder there now was made by an elevated copy (it
    holds that copy's Setup.exe); a folder made now is this user's."""
    temp.folder.mkdir()
    (temp.folder / "Setup.exe").write_bytes(b"old")
    _windows(monkeypatch, owner=lambda p: (
        ADMINS if os.path.exists(os.path.join(p, "Setup.exe")) else ME))


def test_a_folder_an_elevated_copy_made_is_set_aside_and_a_new_one_made(
        temp, monkeypatch, capsys):
    _admin_made(temp, monkeypatch)
    (temp.temp / f"{OLD}-1").mkdir()
    path = update_download.download_dir()
    assert path == str(temp.folder) and os.listdir(path) == []
    aside = temp.temp / f"{OLD}-2"
    assert os.listdir(aside) == ["Setup.exe"] and (aside / "Setup.exe").read_bytes() == b"old"
    out = capsys.readouterr().out
    assert (f"[update] the download folder {temp.folder} was made by a copy running as "
            f"administrator: set aside as {aside}, nothing in it used; a new one is made") in out


def test_a_folder_that_cannot_be_set_aside_is_not_used(temp, monkeypatch, capsys):
    _admin_made(temp, monkeypatch)

    def refuse(*a, **k):
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(update_download.os, "rename", refuse)
    with pytest.raises(update_download.FolderUnusable):
        update_download.download_dir()
    assert os.listdir(temp.folder) == ["Setup.exe"]
    assert (f"[update] the download folder {temp.folder} is not used (the Administrators "
            f"group owns it)") in capsys.readouterr().out


def test_a_copy_running_as_administrator_sets_nothing_aside(temp, monkeypatch):
    _admin_made(temp, monkeypatch)
    monkeypatch.setattr("utils.game_start.running_elevated", lambda *a, **k: True)
    with pytest.raises(update_download.FolderUnusable):
        update_download.download_dir()
    assert os.listdir(temp.folder) == ["Setup.exe"]
    assert not (temp.temp / f"{OLD}-1").exists()


# ── S12.4: private at each use, and what was open to others is set aside ─

def test_on_windows_the_access_list_is_set_at_each_use_on_the_folder_it_opened(
        temp, monkeypatch):
    _windows(monkeypatch)
    path = update_download.download_dir()
    update_download.download_dir()
    sets = [c for c in FakeWinFolder.calls if c[0] == "set"]
    assert sets == [("set", path, (ME, "S-1-5-18", ADMINS))] * 2
    assert FakeWinFolder.calls.count(("close", path)) == 2


@pytest.mark.parametrize("change, why", [
    ("junction", "it is a link or a junction"),
    ("owner", "another user owns it"),
    ("open", "it cannot be opened"),
    ("set", "it cannot be made private"),
])
def test_on_windows_a_folder_the_handle_does_not_confirm_is_not_used(
        temp, monkeypatch, capsys, change, why):
    """What the path said is read again on the open handle: a junction put
    there between the two, or an owner that changed, is not used."""
    _windows(monkeypatch)
    temp.folder.mkdir()

    class Changed(FakeWinFolder):
        def open(self, path):
            if change == "open":
                raise OSError("Access is denied")
            return super().open(path)

        def attributes(self, handle):
            return 0x410 if change == "junction" else super().attributes(handle)

        def owner(self, handle):
            return "S-1-5-21-1-2-3-1002" if change == "owner" else ME

        def set_private(self, handle, sids):
            if change == "set":
                raise OSError("Access is denied")
            super().set_private(handle, sids)

    monkeypatch.setattr(update_download, "_WinFolder", Changed)
    with pytest.raises(update_download.FolderUnusable):
        update_download.download_dir()
    assert why in capsys.readouterr().out
    assert not [c for c in FakeWinFolder.calls if c[0] == "set"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes")
@pytest.mark.parametrize("mode", [0o777, 0o755, 0o770, 0o701])
def test_an_old_folder_open_to_others_is_set_aside_with_what_is_in_it(
        temp, capsys, mode):
    """A folder made under umask 0 by an older version: what is in it may
    not be ours alone, so it is not kept with its contents (S12.4)."""
    temp.folder.mkdir()
    (temp.folder / "Setup.exe").write_bytes(b"planted")
    os.chmod(temp.folder, mode)
    path = update_download.download_dir()
    assert path == str(temp.folder) and os.listdir(path) == []
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o700
    aside = temp.temp / f"{OLD}-1"
    assert os.listdir(aside) == ["Setup.exe"]
    assert (f"[update] the download folder {temp.folder} was open to other users: "
            f"set aside as {aside}, nothing in it used; a new one is made") \
        in capsys.readouterr().out


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes")
def test_a_private_folder_is_kept_with_what_is_in_it(temp):
    """0700 (or narrower: made 0700 again): a partial download resumes."""
    temp.folder.mkdir()
    (temp.folder / "Setup.exe.part").write_bytes(b"half")
    os.chmod(temp.folder, 0o500)
    assert update_download.download_dir() == str(temp.folder)
    assert os.listdir(temp.folder) == ["Setup.exe.part"]
    assert stat.S_IMODE(os.stat(temp.folder).st_mode) == 0o700


# ── S12.4: a set-aside folder goes once another version runs ─────────────

def _aside(temp, name, files=("Setup.exe",)):
    folder = temp.temp / name
    folder.mkdir()
    for f in files:
        (folder / f).write_bytes(b"x")
    return folder


def test_folders_another_version_set_aside_are_removed(temp, capsys):
    other = _aside(temp, "ttmt-update.old-v0.7.9-1")
    legacy = _aside(temp, "ttmt-update.old-2")
    mine = _aside(temp, f"{OLD}-1")
    unrelated = _aside(temp, "ttmt-update.old-v0.7.9-x")
    assert update_download.remove_set_aside(f"v{APP_VERSION}") == 2
    assert not other.exists() and not legacy.exists()
    assert mine.exists() and unrelated.exists()
    assert ("[update] removed 2 download folder(s) set aside by an older version, v0.7.9"
            in capsys.readouterr().out)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX links")
def test_a_link_with_that_name_is_removed_as_a_link_and_nothing_is_followed(temp):
    os.symlink(temp.elsewhere, temp.temp / "ttmt-update.old-v0.7.9-1",
               target_is_directory=True)
    inside = _aside(temp, "ttmt-update.old-v0.7.9-2", files=())
    os.symlink(temp.elsewhere, inside / "keep", target_is_directory=True)
    assert update_download.remove_set_aside(f"v{APP_VERSION}") == 2
    assert sorted(os.listdir(temp.elsewhere)) == NAMES
    assert not os.path.lexists(temp.temp / "ttmt-update.old-v0.7.9-1")
    assert not inside.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX owners")
def test_another_users_folder_with_that_name_is_left(temp, monkeypatch):
    other = _aside(temp, "ttmt-update.old-v0.7.9-1")
    someone = os.getuid() + 1
    monkeypatch.setattr(update_download.os, "getuid", lambda: someone)
    assert update_download.remove_set_aside(f"v{APP_VERSION}") == 0
    assert other.exists()


def test_a_copy_running_as_administrator_removes_nothing(temp, monkeypatch, capsys):
    other = _aside(temp, "ttmt-update.old-v0.7.9-1")
    monkeypatch.setattr("utils.game_start.running_elevated", lambda *a, **k: True)
    assert update_download.remove_set_aside(f"v{APP_VERSION}") == 0
    assert other.exists()
    assert "removing old download folders refused" in capsys.readouterr().out


def test_the_start_removes_them_after_the_waiting_update_check():
    import ast
    main_py = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "main.py")
    tree = ast.parse(open(main_py, encoding="utf-8").read())
    # Earlier __main__ blocks handle the environment and bootstrap.
    src, = (ast.unparse(n) for n in tree.body if isinstance(n, ast.If)
            and "__main__" in ast.dump(n.test) and "_install_pending_update()" in ast.unparse(n))
    assert src.index("_install_pending_update()") < src.index("_remove_old_download_folders()")
    func = [n for n in tree.body if isinstance(n, ast.FunctionDef)
            and n.name == "_remove_old_download_folders"][0]
    assert "update_download.remove_set_aside(f'v{APP_VERSION}')" in ast.unparse(func)


def test_a_plain_folder_is_made_private_and_used(temp):
    path = update_download.download_dir()
    assert path == str(temp.folder)
    if sys.platform != "win32":
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o700
    (temp.folder / "x.part").write_bytes(b"1")
    update_flow.discard_downloads()
    assert os.listdir(path) == []


def test_download_attributes_bundles_the_pywin32_time_dependency():
    # GetFileInformationByHandle returns timestamps even when we only use
    # the flags. Its native import must be visible to PyInstaller here.
    import dis
    imports = [op.argval for op in dis.get_instructions(update_download._WinFolder.attributes)
               if op.opname == "IMPORT_NAME"]
    assert "win32timezone" in imports


@pytest.mark.parametrize("reason", ["admin", pytest.param("open", marks=pytest.mark.skipif(
    sys.platform == "win32", reason="POSIX modes"))])
def test_worker_queues_the_set_aside_message_without_printing(temp, monkeypatch, capsys, reason):
    import queue
    from utils import worker_output

    if reason == "admin":
        _admin_made(temp, monkeypatch)
        template = update_download.SET_ASIDE_LINE
    else:
        temp.folder.mkdir()
        temp.folder.chmod(0o777)
        template = update_download.SET_ASIDE_OPEN_LINE
    messages = queue.Queue()
    token = worker_output.outbox.set(messages)
    try:
        assert update_download.download_dir() == str(temp.folder)
    finally:
        worker_output.outbox.reset(token)
    expected = template.format(path=temp.folder, aside=temp.temp / f"{OLD}-1")
    assert not capsys.readouterr().out
    assert messages.get_nowait() == ("log", expected)
    assert messages.empty()
