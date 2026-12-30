"""The frozen launcher chooses a single engine before it imports Qt."""
import json
from pathlib import Path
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
    assert payload.choose([check, "--engine-payload=legacy", "--extra"]) == "current"
    with pytest.raises(ValueError):
        payload.choose([check, "--engine-payload=missing"])
    monkeypatch.setattr(payload.os, "uname", lambda: SimpleNamespace(release="23.3.0"), raising=False)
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
            (folder / "payload.files").write_text("{}")
            continue
        (folder / "payload.files").write_text('{"first":0,"last":0}')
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


def test_frozen_mac_stamp_is_present_even_with_panels_off(monkeypatch, capsys):
    from utils.webpanels.panels import create_web_panels

    monkeypatch.setattr(sys, "platform", "darwin")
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
    main = (Path(__file__).resolve().parents[1] / "main.py").read_text()
    for name in ("_run_self_check", "_run_self_check_web"):
        code = main.split(f"def {name}(", 1)[1].split("\ndef ", 1)[0]
        assert 'engine_payload.description()' in code
    assert 'engine_payload.check_renderer(page.renderProcessPid())' in code


@pytest.mark.parametrize("off", [True, False])
def test_windows_can_start_without_loading_a_missing_browser(monkeypatch, capsys, off):
    from utils.webpanels import engine_qt, panels

    # An unsuccessful import leaves no entry in sys.modules. A disabled
    # browser should never even get that first import attempt.
    modules = {}
    windows = SimpleNamespace(platform="win32", frozen=True, modules=modules)
    monkeypatch.setattr(payload, "sys", windows)
    monkeypatch.setattr(panels, "sys", windows, raising=False)
    attempts = []

    def unavailable(*args, **kwargs):
        attempts.append(1)
        raise ImportError("unavailable")

    monkeypatch.setattr(engine_qt, "create_engine", unavailable)
    monkeypatch.setattr(payload, "verify", unavailable)
    app = panels.create_web_panels(None, environ={"TTMT_WEB_PANELS": "0"} if off else {})
    assert app.engine == "none" and len(attempts) == (0 if off else 1)
    assert "engine=none" in capsys.readouterr().out
    modules["PySide6.QtWebEngineCore"] = object()
    assert "payload=unknown (ImportError)" in panels._payload_stamp()
    with pytest.raises(ImportError):  # Packaged verification is still strict.
        payload.description()


@pytest.mark.parametrize("check", ["--self-check", "--self-check-web"])
def test_failed_packaged_check_reports_reason_without_modal_alert(monkeypatch, tmp_path, check, capsys):
    monkeypatch.setattr(payload.os, "uname", lambda: SimpleNamespace(release="24.0"), raising=False)
    alerts = []
    monkeypatch.setattr(payload, "_alert", alerts.append)
    with pytest.raises(SystemExit) as stopped:
        payload.activate([check], tmp_path)
    assert stopped.value.code == 1 and not alerts
    assert "FileNotFoundError" in capsys.readouterr().err


@pytest.mark.parametrize("breakage", ["mixed", "prefix", "binding"])
def test_verification_refuses_a_mixed_payload(monkeypatch, tmp_path, breakage):
    # Test the imported module files and the loaded framework separately.
    root = tmp_path / "current"
    other = tmp_path / "legacy"
    core = SimpleNamespace(__file__=root / "core", QLibraryInfo=SimpleNamespace(
        path=lambda _: other if breakage == "prefix" else root,
        LibraryPath=SimpleNamespace(PrefixPath=1)))
    binding = SimpleNamespace(__file__=root / "init", __version__="6.12.1",
                              QtCore=core, QtWebEngineCore=core, QtWebEngineWidgets=core)
    shim = SimpleNamespace(__file__=(other if breakage == "mixed" else root) / "shim",
                           __version__="6.9.3" if breakage == "binding" else "6.12.1")
    monkeypatch.setitem(sys.modules, "PySide6", binding)
    monkeypatch.setitem(sys.modules, "shiboken6", shim)
    with pytest.raises(RuntimeError, match=breakage):
        payload.verify("current", root)


_WEB = Path("PySide6/Qt/lib/QtWebEngineCore.framework/Versions/A/Resources")
_REQUIRED = {"Info.plist", "PrivacyInfo.xcprivacy", "icudtl.dat",
             "qtwebengine_resources.pak", "qtwebengine_resources_100p.pak",
             "qtwebengine_resources_200p.pak", "qtwebengine_locales/en-US.pak",
             "v8_context_snapshot.arm64.bin", "v8_context_snapshot.x86_64.bin"}
_UNUSED = {"qtwebengine_devtools_resources.pak", "qtwebengine_devtools_resources.debug.pak",
           "qtwebengine_locales/fr.pak", "qtwebengine_locales/en-GB.pak",
           "qtwebengine_resources.debug.pak", "v8_context_snapshot.debug.bin"}


@pytest.fixture
def mac_wheels(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "packaging/macos"))
    import engine_files

    source = tmp_path / "wheels"
    for name in ("PySide6/__init__.py", "shiboken6/__init__.py", "PySide6/support/deprecated.py",
                 "PySide6/Qt/translations/qt_fr.qm", "PySide6/QtCore.abi3.so", payload._HELPER,
                 *(_WEB / file for file in _REQUIRED | _UNUSED)):
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"complete")
    return engine_files, source


@pytest.mark.parametrize("name", ["legacy", "current"])
def test_browser_data_trim_and_both_inventories_match_the_spec(mac_wheels, tmp_path, name):
    engine_files, source = mac_wheels
    app = tmp_path / "Contents"
    spec = (Path(__file__).resolve().parents[1] / "ToonTownMultiTool.spec").read_text()
    ns = {}
    exec(spec[spec.index("import re as _re"):spec.index("_HOST_GRAPHICS =")], ns)
    for file in _REQUIRED | _UNUSED:
        assert bool(ns["_WEB_UNUSED"].search(str(_WEB / file))) == (file in _UNUSED)
    for engine in ("current", "legacy"):
        engine_files.copy_payload(source, app, engine, (payload._HELPER,))
    root = app / "Frameworks/Engines" / name

    def check():
        files = json.loads((root / "payload.files").read_text())
        assert {p.relative_to(root / _WEB).as_posix() for p in (root / _WEB).rglob("*")
                if p.is_file()} == _REQUIRED
        assert {key for key in files if key.startswith(_WEB.as_posix() + "/")} == {
            (_WEB / item).as_posix() for item in _REQUIRED}
        assert "PySide6/Qt/translations/qt_fr.qm" in files
        assert all((root / key).stat().st_size == size for key, size in files.items())

    check()
    (root / payload._HELPER).write_bytes(b"signed")
    engine_files.signed_sizes(app)
    check()


@pytest.mark.parametrize("missing", sorted(_REQUIRED))
def test_missing_browser_data_stops_the_mac_build(mac_wheels, tmp_path, missing):
    engine_files, source = mac_wheels
    (source / _WEB / missing).unlink()
    with pytest.raises(ValueError, match="WebEngine"):
        engine_files.copy_payload(source, tmp_path / "Contents", "legacy", (payload._HELPER,))


@pytest.mark.parametrize("extra", ["qtwebengine_extra.pak", "model.tflite", "more/icudtl.dat"])
def test_unexpected_browser_data_stops_the_mac_build(mac_wheels, tmp_path, extra):
    engine_files, source = mac_wheels
    (source / _WEB / extra).parent.mkdir(exist_ok=True)
    (source / _WEB / extra).write_bytes(b"new")
    with pytest.raises(ValueError, match="WebEngine"):
        engine_files.copy_payload(source, tmp_path / "Contents", "current", (payload._HELPER,))


@pytest.mark.parametrize("damage", ["shorter", "longer", "directory"])
def test_damaged_library_is_caught_before_import(monkeypatch, tmp_path, damage, mac_wheels):
    engine_files, source = mac_wheels
    app = tmp_path / "Contents"
    for name in ("current", "legacy"):
        engine_files.copy_payload(source, app, name, ("PySide6/QtCore.abi3.so", payload._HELPER))
    library = app / "Frameworks/Engines/current/PySide6/QtCore.abi3.so"
    library.write_bytes(b"complete with signature")
    engine_files.signed_sizes(app)
    alerts, imports = [], []
    monkeypatch.setattr(payload.os, "uname", lambda: SimpleNamespace(release="24.0"), raising=False)
    monkeypatch.setattr(payload, "_alert", alerts.append)
    monkeypatch.setattr(payload, "verify", lambda name, folder: imports.append(name))
    monkeypatch.setattr(sys, "path", sys.path[:])
    monkeypatch.setattr(payload, "_selected", None)
    monkeypatch.setattr(payload, "_observed", "")
    payload.activate([], app / "Frameworks")
    assert imports == ["current"]
    imports.clear()
    if damage == "directory":
        library.unlink()
        library.mkdir()
        # Keep the recorded byte count correct to isolate the file type check.
        engine_files.signed_sizes(app)
    elif damage == "longer":
        library.write_bytes(library.read_bytes() + b"x")
    else:
        library.write_bytes(library.read_bytes()[:-1])
    with pytest.raises(SystemExit) as stopped:
        payload.activate([], app / "Frameworks")
    assert stopped.value.code == 1 and alerts == [payload._INCOMPLETE] and imports == []
