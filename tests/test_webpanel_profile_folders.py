"""Only the old site folder is eligible for a pending Disconnect sweep."""
from pathlib import Path

import pytest

from utils.webpanels import profile_folders as folders

SITE = "toonhq"


def test_reconnect_before_quit_survives_the_next_start(tmp_path):
    current = folders.ProfileFolders()
    old = current.open(tmp_path, SITE)
    (old / "session").write_text("old")
    current.disconnect(tmp_path, SITE)
    marker = Path(str(old) + ".disconnect")
    assert marker.is_file() and old.is_file() and old.read_bytes() == b""
    with pytest.raises(OSError):
        (old / "storage").mkdir(parents=True)
    new = current.open(tmp_path, SITE)
    assert old != new and marker.exists()
    (new / "session").write_text("new")
    following = folders.ProfileFolders()
    assert following.open(tmp_path, SITE) == new
    assert not marker.exists() and not old.exists()
    assert (new / "session").read_text() == "new"


def test_blocked_erase_never_loads_the_old_sign_in(tmp_path, monkeypatch):
    current = folders.ProfileFolders()
    old = current.open(tmp_path, SITE)
    (old / "cookies").touch()
    other = current.open(tmp_path, 'ttrtracker')
    marker = Path(str(old) + ".disconnect")
    with monkeypatch.context() as m:
        m.setattr(folders.time, 'sleep', lambda _: None)

        def busy(folder):
            assert marker.exists()
            raise PermissionError('Windows file in use')

        m.setattr(folders.shutil, "rmtree", busy)
        with pytest.raises(PermissionError):
            current.disconnect(tmp_path, SITE)
        with pytest.raises(PermissionError):
            current.open(tmp_path, SITE)
        with pytest.raises(PermissionError):
            folders.ProfileFolders().open(tmp_path, SITE)
        assert marker.exists() and (old / "cookies").exists() and other.is_dir()
    assert folders.ProfileFolders().open(tmp_path, SITE) != old
    assert not old.exists() and not marker.exists() and other.is_dir()


def test_sweep_catches_a_late_directory_and_never_reads_it(tmp_path):
    old = tmp_path / (SITE + "." + "a" * 16)
    marker = Path(str(old) + ".disconnect")
    marker.touch()
    old.mkdir()
    (old / "cookies").touch()
    lookalike = tmp_path / (SITE + ".notes")
    lookalike.mkdir()
    new = folders.ProfileFolders().open(tmp_path, SITE)
    assert new != old and not any(new.iterdir())
    assert not marker.exists() and not old.exists() and lookalike.is_dir()


def test_legacy_pending_marker_also_prevents_migration(tmp_path):
    old = tmp_path / SITE
    old.mkdir()
    (old / "session").touch()
    marker = tmp_path / (SITE + ".disconnect")
    marker.touch()
    new = folders.ProfileFolders().open(tmp_path, SITE)
    assert not old.exists() and not marker.exists() and not any(new.iterdir())


def test_a_new_browser_never_guesses_between_two_active_profiles(tmp_path):
    current = folders.ProfileFolders()
    one = current.open(tmp_path, SITE)
    two = tmp_path / (SITE + "." + "b" * 16)
    two.mkdir()
    with pytest.raises(OSError, match="ambiguous"):
        current.open(tmp_path, SITE)
    assert one.is_dir() and two.is_dir()


def test_never_follow_a_link_into_another_folder(tmp_path):
    target = tmp_path / "somewhere"
    target.mkdir()
    kept = target / "kept"
    kept.touch()
    try:
        (tmp_path / SITE).symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip("symlink privilege needed")
    current = folders.ProfileFolders()
    with pytest.raises(OSError):
        current.open(tmp_path, SITE)
    with pytest.raises(OSError):
        current.disconnect(tmp_path, SITE)
    assert kept.exists()


def test_old_build_recreated_a_fixed_folder_keep_the_profile_with_an_id(tmp_path):
    current = folders.ProfileFolders().open(tmp_path, SITE)
    (current / "session").write_text("keep")
    legacy = tmp_path / SITE
    legacy.mkdir()
    (legacy / "session").write_text("old build")
    following = folders.ProfileFolders()
    assert following.open(tmp_path, SITE) == current
    assert (current / "session").read_text() == "keep"
    assert not legacy.exists()


def test_unfinished_disconnect_before_marker_must_finish_before_open(tmp_path, monkeypatch):
    current = folders.ProfileFolders()
    old = current.open(tmp_path, SITE)
    (old / "cookies").touch()

    def unavailable(*args):
        raise PermissionError("directory temporarily unavailable")

    with monkeypatch.context() as m:
        m.setattr(current, "_entries", unavailable)
        with pytest.raises(PermissionError):
            current.disconnect(tmp_path, SITE)
        with pytest.raises(PermissionError):
            current.open(tmp_path, SITE)
    assert current.open(tmp_path, SITE) != old
    assert not (old / "cookies").exists()


def test_no_room_for_marker_still_erases_and_blocks_late_writes(tmp_path, monkeypatch):
    current = folders.ProfileFolders()
    old = current.open(tmp_path, SITE)
    (old / "cookies").touch()
    touch = Path.touch

    def full(path, **kwargs):
        if path.suffix == ".disconnect":
            raise OSError("full")
        touch(path, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(Path, "touch", full)
        current.disconnect(tmp_path, SITE)
    assert old.is_file() and not old.read_bytes()
    assert not (old / "cookies").exists()
    with pytest.raises(OSError):
        (old / "storage").mkdir(parents=True)
    assert folders.ProfileFolders().open(tmp_path, SITE) != old
    assert not old.exists()


def test_main_closes_profiles_before_releasing_the_lock_on_both_exits():
    source = (Path(__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8")
    before, after = source.split("_exit_code = app.exec()")
    assert "close_profiles()" in before.split("engine.shutdown()")[1].split("_guard.release()")[0]
    assert "close_profiles()" in after.split("_guard.release()")[0]


def test_partial_erase_retries_the_marker_if_disk_was_full(tmp_path, monkeypatch):
    current = folders.ProfileFolders()
    old = current.open(tmp_path, SITE)
    (old / "cookies").touch()
    marker = Path(str(old) + ".disconnect")
    touch = Path.touch
    removed = []

    def full(path, **kwargs):
        if path == marker and not removed:
            raise OSError("no room")
        touch(path, **kwargs)

    def partial(folder):
        removed.append(folder)
        raise PermissionError("file in use")

    with monkeypatch.context() as m:
        m.setattr(Path, "touch", full)
        m.setattr(folders.time, "sleep", lambda _: None)
        m.setattr(folders.shutil, "rmtree", partial)
        with pytest.raises(PermissionError):
            current.disconnect(tmp_path, SITE)
    assert marker.exists()
    assert folders.ProfileFolders().open(tmp_path, SITE) != old
    assert not old.exists()
