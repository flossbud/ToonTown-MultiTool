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
    two = tmp_path / SITE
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
