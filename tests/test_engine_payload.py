"""The frozen launcher chooses a single engine before it imports Qt."""
import sys
from types import SimpleNamespace

import pytest

from utils import engine_payload as payload


@pytest.mark.parametrize("kernel, expected", [
    ("21.2", "legacy"), ("21.6.0", "legacy"), ("22.6", "legacy"),
    ("23.0", "legacy"), ("23.3.0", "legacy"), ("23.4.0", "current"),
    ("23.6", "current"), ("24.0", "current"), ("25.0.0", "current"),
    ("26.2.1", "current"),
])
def test_start_check_and_ghost_agree(monkeypatch, kernel, expected):
    monkeypatch.setenv("SYSTEM_VERSION_COMPAT", "1")
    monkeypatch.setenv("TTMT_ENGINE_PAYLOAD", "legacy" if expected == "current" else "current")
    monkeypatch.setattr(payload.os, "uname", lambda: SimpleNamespace(release=kernel), raising=False)
    for args in ([], ["--self-check"], ["--self-check-web"], ["--ghost-renderer"],
                 ["--engine-payload=legacy"], ["--engine-payload=current"],
                 ["--ghost-renderer", "--self-check", "--engine-payload=legacy"]):
        assert payload.choose(args) == expected


@pytest.mark.parametrize("kernel", [
    None, "", "10.16", "12.0.1", "21.0.0", "21.1", "23", "23.4-beta", "23.4.", "24.b",
    "23.4.0.1", "２４.０", " 23.4", "23.4\n",
])
def test_old_or_unknown_kernel_stops_before_qt(monkeypatch, kernel):
    monkeypatch.setattr(payload.os, "uname", lambda: SimpleNamespace(release=kernel), raising=False)
    with pytest.raises(payload.UnsupportedSystem):
        payload.choose(["--self-check", "--engine-payload=legacy"])


@pytest.mark.parametrize("check", ["--self-check", "--self-check-web"])
def test_only_a_check_can_use_the_other_compatible_payload(monkeypatch, check):
    monkeypatch.setattr(payload.os, "uname", lambda: SimpleNamespace(release="24.6"), raising=False)
    assert payload.choose([check, "--engine-payload=legacy"]) == "legacy"
    with pytest.raises(ValueError):
        payload.choose([check, "--engine-payload=missing"])
    monkeypatch.setattr(payload.os, "uname", lambda: SimpleNamespace(release="23.3.0"))
    with pytest.raises(payload.UnsupportedSystem):
        payload.choose([check, "--engine-payload=current"])


def test_bad_system_read_stops_with_an_alert_and_stderr(monkeypatch, capsys):
    def broken():
        raise OSError
    monkeypatch.setattr(payload.os, "uname", broken, raising=False)
    alerts = []
    monkeypatch.setattr(payload, "_alert", alerts.append)
    with pytest.raises(SystemExit) as stopped:
        payload.activate([], None)
    assert stopped.value.code != 0
    assert alerts == ["MultiTool needs macOS 12.1 or later. Update macOS 12 to its latest version."]
    assert alerts[0] in capsys.readouterr().err


@pytest.mark.parametrize("broken", ["missing", "empty", "partial", "import"])
def test_missing_browser_stops_even_with_the_other_payload_intact(monkeypatch, tmp_path, broken, capsys):
    monkeypatch.setattr(payload.os, "uname", lambda: SimpleNamespace(release="24.0"), raising=False)
    monkeypatch.setattr(sys, "path", sys.path[:])
    alerts, tried = [], []
    monkeypatch.setattr(payload, "_alert", alerts.append)
    def verify(name, folder):
        tried.append(name)
        if name == "current":
            raise ImportError("private folder")
    monkeypatch.setattr(payload, "verify", verify)
    for name in ("legacy", "current"):
        folder = tmp_path / "Engines" / name
        if name == "current" and broken == "missing":
            continue
        folder.mkdir(parents=True)
        if name == "current" and broken == "empty":
            continue
        (folder / "payload.files").write_text("first\nlast\n")
        (folder / "first").touch()
        if name != "current" or broken != "partial":
            (folder / "last").touch()
    with pytest.raises(SystemExit) as stopped:
        payload.activate([], tmp_path)
    assert stopped.value.code != 0
    assert tried == (["current"] if broken == "import" else [])
    assert alerts == ["MultiTool couldn’t load its browser components. Please reinstall MultiTool."]
    err = capsys.readouterr().err
    assert alerts[0] in err and "private folder" not in err


def test_web_engine_version_is_checked_independently_of_qt():
    core = SimpleNamespace(qWebEngineVersion=lambda: "6.140.0",
                           qWebEngineChromiumVersion=lambda: "140.0.7339.264",
                           qWebEngineChromiumSecurityPatchVersion=lambda: "157.0.8103.50")
    assert "payload=current" in payload.stamp("current", "6.12.1", core)
    with pytest.raises(RuntimeError):
        payload.stamp("legacy", "6.9.3", core)
    with pytest.raises(RuntimeError):
        payload.stamp("current", "6.11.3", core)
    core.qWebEngineChromiumSecurityPatchVersion = lambda: "155.0.8059.85"
    with pytest.raises(RuntimeError):
        payload.stamp("current", "6.12.1", core)


@pytest.mark.parametrize("platform, engine, expected", [
    ("linux", "legacy", False), ("win32", "legacy", False), ("darwin", "current", False),
    ("darwin", None, False), ("darwin", "legacy", True),
])
def test_only_a_packaged_legacy_mac_sees_the_notice(monkeypatch, platform, engine, expected):
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(payload, "_selected", engine)
    monkeypatch.delenv("TTMT_SELF_CHECK", raising=False)
    assert payload.legacy_notice_needed() is expected
    monkeypatch.setenv("TTMT_SELF_CHECK", "1")
    assert not payload.legacy_notice_needed()


def test_frozen_stamp_is_present_even_with_panels_off(monkeypatch, capsys):
    from utils.webpanels.panels import create_web_panels

    monkeypatch.setattr(payload, 'description', lambda: 'payload=legacy Qt=6.9.3')
    create_web_panels(None, environ={"TTMT_WEB_PANELS": "0"})
    assert '[WebPanels] engine=none (switched off) payload=legacy Qt=6.9.3' in capsys.readouterr().out


def test_check_renderer_reads_actual_executable(monkeypatch, tmp_path, capsys):
    import ctypes

    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    monkeypatch.setattr(payload, "_selected", 'current')

    def kernel(pid, buf, limit):
        assert pid == 211
        buf.value = str(actual).encode()
        return len(buf.value)

    monkeypatch.setattr(ctypes, "CDLL", lambda lib: SimpleNamespace(proc_pidpath=kernel))
    actual = tmp_path / 'Engines' / 'legacy' / payload._HELPER
    with pytest.raises(RuntimeError, match="wrong engine"):
        payload.check_renderer(211)
    actual = tmp_path / 'Engines' / 'current' / payload._HELPER
    payload.check_renderer(211)
    assert str(actual) in capsys.readouterr().out


def test_packaged_checks_use_the_real_versions_and_renderer():
    from pathlib import Path

    main = (Path(__file__).resolve().parents[1] / "main.py").read_text()
    for name in ("_run_self_check", "_run_self_check_web"):
        code = main.split(f"def {name}(", 1)[1].split("\ndef ", 1)[0]
        assert 'engine_payload.description()' in code
    assert 'engine_payload.check_renderer(page.renderProcessPid())' in code
