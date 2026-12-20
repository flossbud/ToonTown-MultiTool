"""Tests for is_launcher_available and discover_cc_installs."""

import sys
import pytest
from services.wine_runtimes import (
    is_launcher_available,
    discover_cc_installs,
    WineInstall,
)


def test_native_is_always_available():
    assert is_launcher_available("native") is True


def test_unknown_launcher_returns_false():
    assert is_launcher_available("nonsense") is False


@pytest.mark.skipif(sys.platform == "win32", reason="Linux only")
def test_wine_availability_uses_host_command_exists(monkeypatch):
    """When the host check returns no, availability is False."""
    monkeypatch.setattr(
        "services.wine_runtimes._host_command_exists",
        lambda name: False,
    )
    assert is_launcher_available("wine") is False


@pytest.mark.skipif(sys.platform == "win32", reason="Linux only")
def test_wine_availability_true_when_host_finds_wine(monkeypatch):
    """When the host check returns yes, availability is True."""
    monkeypatch.setattr(
        "services.wine_runtimes._host_command_exists",
        lambda name: True,
    )
    assert is_launcher_available("wine") is True


@pytest.mark.skipif(sys.platform == "win32", reason="Linux only")
def test_bottles_availability_uses_bottles_cli_first(monkeypatch):
    """If bottles-cli is found on the host, no flatpak probe is performed."""
    calls = []

    def fake_exists(name):
        calls.append(name)
        return name == "bottles-cli"

    monkeypatch.setattr(
        "services.wine_runtimes._host_command_exists", fake_exists
    )
    assert is_launcher_available("bottles") is True
    assert calls == ["bottles-cli"]


@pytest.mark.skipif(sys.platform == "win32", reason="Linux only")
def test_bottles_availability_falls_back_to_flatpak(monkeypatch):
    """When bottles-cli is absent but flatpak reports the app, availability is True."""
    monkeypatch.setattr(sys, "platform", "linux")
    calls = []

    def fake_exists(name):
        calls.append(name)
        return name == "flatpak"

    monkeypatch.setattr(
        "services.wine_runtimes._host_command_exists", fake_exists
    )

    class _Res:
        def __init__(self, returncode=0, stdout=b"com.usebottles.bottles\n", stderr=b""):
            self.returncode = returncode
            self.stdout = stdout
            self.stderr = stderr

    def fake_host_run(*args, **kwargs):
        return _Res()

    monkeypatch.setattr("utils.host_spawn.host_run", fake_host_run)
    assert is_launcher_available("bottles") is True
    assert "bottles-cli" in calls and "flatpak" in calls


def test_discover_cc_installs_dedupes_and_sorts(tmp_path, monkeypatch):
    """Bottles entry is preferred over a plain-wine duplicate of the same realpath."""
    home = tmp_path / "home"
    bottles_root = home / ".var/app/com.usebottles.bottles/data/bottles/bottles"
    bottles_root.mkdir(parents=True)
    bottle = bottles_root / "X"
    install_dir = bottle / "drive_c/users/steamuser/AppData/Local/Corporate Clash"
    install_dir.mkdir(parents=True)
    (install_dir / "CorporateClash.exe").write_text("")
    (bottle / "bottle.yml").write_text("Name: X\n")
    # Plain-wine symlink pointing at the same exe
    plain_root = home / ".local/share/wineprefixes/aliased"
    aliased_install = plain_root / "drive_c/users/me/AppData/Local/Corporate Clash"
    aliased_install.mkdir(parents=True)
    import os
    os.symlink(install_dir / "CorporateClash.exe", aliased_install / "CorporateClash.exe")
    (plain_root / "dosdevices").mkdir()
    (plain_root / "dosdevices" / "c:").symlink_to(plain_root / "drive_c")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr("os.path.expanduser",
                        lambda p: p.replace("~", str(home)))
    installs = discover_cc_installs()
    assert len(installs) == 1
    assert installs[0].launcher == "bottles"


@pytest.mark.skipif(sys.platform == "win32", reason="Linux only")
def test_faugus_availability_true_when_faugus_run_on_path(monkeypatch):
    calls = []

    def fake_exists(name):
        calls.append(name)
        return name == "faugus-run"

    monkeypatch.setattr(
        "services.wine_runtimes._host_command_exists", fake_exists
    )
    assert is_launcher_available("faugus") is True
    assert calls == ["faugus-run"]


@pytest.mark.skipif(sys.platform == "win32", reason="Linux only")
def test_faugus_availability_falls_back_to_flatpak_info(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    def fake_exists(name):
        return name == "flatpak"

    monkeypatch.setattr(
        "services.wine_runtimes._host_command_exists", fake_exists
    )

    class _Res:
        def __init__(self, rc=0):
            self.returncode = rc
            self.stdout = b""
            self.stderr = b""

    def fake_host_run(argv, **kw):
        if "io.github.Faugus.faugus-launcher" in argv:
            return _Res(0)
        return _Res(1)

    monkeypatch.setattr("utils.host_spawn.host_run", fake_host_run)
    assert is_launcher_available("faugus") is True


@pytest.mark.skipif(sys.platform == "win32", reason="Linux only")
def test_faugus_availability_filesystem_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(
        "services.wine_runtimes._host_command_exists", lambda n: False
    )
    home = tmp_path / "home"
    (home / ".var/app/io.github.Faugus.faugus-launcher").mkdir(parents=True)
    monkeypatch.setattr("os.path.expanduser",
                        lambda p: p.replace("~", str(home)))
    assert is_launcher_available("faugus") is True


@pytest.mark.skipif(sys.platform == "win32", reason="Linux only")
def test_faugus_availability_false_when_nothing_present(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "services.wine_runtimes._host_command_exists", lambda n: False
    )
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr("os.path.expanduser",
                        lambda p: p.replace("~", str(home)))
    assert is_launcher_available("faugus") is False


@pytest.mark.parametrize("launcher,command", [
    ("wine", "wine"), ("lutris", "wine"), ("bottles", "bottles-cli"),
    ("faugus", "faugus-run"),
])
@pytest.mark.parametrize("present", [False, True])
def test_darwin_checks_runtime_in_process_only(monkeypatch, launcher, command, present):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr("utils.host_spawn.host_check_output",
                        lambda *a, **kw: pytest.fail("which started"))
    monkeypatch.setattr("utils.host_spawn.host_run",
                        lambda *a, **kw: pytest.fail("flatpak started"))
    lookups = []

    def which(name):
        lookups.append(name)
        return "/path/" + name if present or name == "flatpak" else None

    monkeypatch.setattr("shutil.which", which)
    assert is_launcher_available(launcher) is present
    assert lookups == [command]
