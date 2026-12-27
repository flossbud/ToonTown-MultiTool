"""Release checks that also run on a host without macOS."""
from pathlib import Path
import re
import runpy
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
MAC = ROOT / "packaging/macos"
WORKFLOWS = ROOT / ".github/workflows"


@pytest.mark.parametrize("engine,version,count", [
    ("legacy", "6.9.3", 4), ("current", "6.12.1", 6), ("windows", "6.12.1", 6),
])
def test_each_qt_dependency_uses_a_pinned_wheel(engine, version, count):
    pin = ROOT / "packaging" / f"qt-{engine}.txt"
    lines = [s for s in pin.read_text().splitlines() if s and not s.startswith("#")]
    assert len(lines) == count
    assert all(re.fullmatch(r"[\w-]+==" + re.escape(version) +
                            r"(?:\.140)? --hash=sha256:[a-f0-9]{64}", s) for s in lines)
    assert {s.split("==")[0] for s in lines} >= {"PySide6", "shiboken6"}


def test_mac_only_excludes_shared_qt_and_selects_after_scrub(tmp_path, monkeypatch):
    spec = (ROOT / "ToonTownMultiTool.spec").read_text()
    for platform in ("win32", "linux", "darwin"):
        monkeypatch.setattr(sys, "platform", platform)
        ns = dict(SPECPATH=str(ROOT), workpath=str(tmp_path), Analysis=lambda *a, **kw: kw)
        exec(spec.split("# --- Qt WebEngine")[0], ns)
        opts = ns["a"]
        assert opts["runtime_hooks"][0].endswith("rthook_startup_environment.py")
        if platform == "darwin":
            assert opts["runtime_hooks"][1].endswith("rthook_engine.py")
            assert {"PySide6", "shiboken6"} <= set(opts["excludes"])
        else:
            assert not opts["excludes"]
            assert len(opts["runtime_hooks"]) == 1
    assert 'LSMinimumSystemVersion' in spec
    assert 'TTMT_LSMINVER="12.1"' in (MAC / "build_env.sh").read_text()


def test_selector_passes_the_actual_arguments_and_bundle_root(monkeypatch):
    from utils import engine_payload

    received = []
    monkeypatch.setattr(engine_payload, "activate", lambda *args: received.append(args))
    monkeypatch.setattr(sys, "_MEIPASS", "shared", raising=False)
    for args in ([], ["--ghost-renderer"], ["--self-check-web", "--engine-payload=legacy"]):
        monkeypatch.setattr(sys, "argv", ["program", *args])
        runpy.run_path(str(MAC / "rthook_engine.py"))
        assert received.pop() == (args, "shared")


@pytest.fixture
def macho(monkeypatch):
    monkeypatch.syspath_prepend(str(MAC))
    import payload_macho
    return payload_macho


def test_macho_reader_refuses_missing_or_new_commands(macho):
    import struct

    def command(*words):
        return struct.pack("<" + "I" * len(words), *words)

    with pytest.raises(ValueError, match="stamp"):
        macho.headers(b"", 0)
    with pytest.raises(ValueError, match="command"):
        macho.headers(command(0x99, 8), 1)
    with pytest.raises(ValueError, match="platform"):
        macho.headers(command(50, 24, 2, 0x000e0400, 0, 0), 1)


def test_macho_reader_refuses_unrecognised_fixups(macho):
    import struct
    with pytest.raises(ValueError, match="fixup"):
        list(macho.chained(struct.pack("<7I", 0, 0, 0, 0, 0, 4, 0)))


def test_the_two_cpus_need_the_same_inventory(macho, tmp_path):
    left, right = tmp_path / "left", tmp_path / "right"
    left.mkdir()
    right.mkdir()
    (left / "plugin").touch()
    with pytest.raises(ValueError, match="plugin"):
        macho.compare(left, right)
    (right / "plugin").touch()
    macho.compare(left, right)
    (right / "link").symlink_to("plugin")
    with pytest.raises(ValueError, match="link"):
        macho.compare(left, right)


def test_census_refuses_a_changed_exception_or_missing_symbol(macho, tmp_path):
    import payload_census as gate

    assert len(gate.EXCEPTIONS) == 65
    with pytest.raises(ValueError, match="stamp"):
        gate.check_minimum("other.dylib", "arm64", "14.4", (15, 0, 0), False)
    name = "PySide6/QtCore.abi3.so"
    gate.check_minimum(name, "arm64", "14.4", (26, 0, 0), True)
    with pytest.raises(ValueError, match="stamp"):
        gate.check_minimum(name, "x86_64", "14.4", (26, 0, 1), True)
    with pytest.raises(ValueError, match="stamp"):
        gate.check_minimum(name, "arm64", "12.1", (26, 0, 0), True)
    with pytest.raises(ValueError, match="stamp"):
        gate.check_minimum("Contents/MacOS/ToonTownMultiTool", "arm64", "12.0", (12, 1, 0), False)
    with pytest.raises(ValueError, match="symbol"):
        gate.check_imports({"_missing"}, set(), "renderer")


def test_ci_checks_the_chosen_engine_on_each_cpu_and_keeps_linux_separate():
    for workflow in ("build-windows", "test-windows"):
        commands = (WORKFLOWS / (workflow + ".yml")).read_text()
        assert "--require-hashes -r packaging/qt-windows.txt" in commands
    mac = (WORKFLOWS / "build-macos.yml").read_text()
    assert mac.index("payload_macho.py") < mac.index("lipo_merge.sh")
    assert mac.index("lipo_merge.sh") < mac.index("engine_files.py") < mac.index("sign.sh")
    assert "legacy current" in mac and "--require-hashes" in mac
    test = (WORKFLOWS / "test-macos.yml").read_text()
    assert 'payload: [legacy, current]' in test and "--require-hashes" in test
    assert "for cpu in arm64 x86_64" in test
    assert "renderer=" in test and "panel teardown OK" in test
    assert "--engine-payload=" in test
    assert 'qt-current.txt' not in (WORKFLOWS / "build-linux.yml").read_text()
    assert "xxsubtype" in (ROOT / "ToonTownMultiTool.spec").read_text()


def test_signing_requires_exactly_the_two_helper_paths():
    check = (MAC / "check_loader.sh").read_text()
    for name in ("legacy", "current"):
        assert f'Engines/{name}/$helper' in check
        assert f'"${name}_seen" != 1' in check
    assert "*/QtWebEngineProcess.app/" not in check
    assert "Mach-O*" in check and "policy=" in check
    assert "Library carries" in check


def test_signed_app_verification_rejects_the_stock_qt_hook(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.syspath_prepend(str(MAC))
    import engine_files
    archive = SimpleNamespace(toc={"main": (), "rthook_engine": ()},
                              open_embedded_archive=lambda name: SimpleNamespace(toc={}))
    monkeypatch.setitem(sys.modules, "PyInstaller.archive.readers",
                        SimpleNamespace(CArchiveReader=lambda _: archive))
    engine_files.verify_archive(Path("app"))
    archive.toc["pyi_rth_pyside6"] = ()
    with pytest.raises(ValueError, match="hooks"):
        engine_files.verify_archive(Path("app"))
