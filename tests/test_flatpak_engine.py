"""Checks for the Linux wheel payload, build record and running renderer."""
from pathlib import Path
import re
import sys

import pytest

yaml = pytest.importorskip("yaml")
ROOT = Path(__file__).resolve().parents[1]
APP = "io.github.flossbud.ToonTownMultiTool"
PLATFORM = "org.kde.Platform/x86_64/6.12"
SDK = "org.kde.Sdk/x86_64/6.12"


def test_flatpak_chain_of_custody():
    workflows = ROOT / ".github/workflows"
    build = yaml.safe_load((workflows / "build-linux.yml").read_text())["jobs"]["build-flatpak"]
    test = yaml.safe_load((workflows / "test-linux.yml").read_text())["jobs"]["test-flatpak"]
    image = build["container"]["image"]
    assert re.fullmatch(r"ghcr.io/flathub-infra/flatpak-github-actions@sha256:[0-9a-f]{64}", image)
    steps = build["steps"]
    builder, = [s for s in steps if "flatpak-builder@" in s.get("uses", "")]
    assert re.fullmatch(r"flatpak/flatpak-github-actions/flatpak-builder@[0-9a-f]{40}", builder["uses"])
    assert builder["with"]["upload-artifact"] is False
    assert builder["with"]["cache"] is False
    assert builder["with"]["repository-name"] == "flathub"
    gate, = [s for s in steps if "check_flatpak_runtime.py" in s.get("run", "")]
    assert builder["with"]["build-dir"] + "/files/manifest.json" in gate["run"]
    assert steps.index(builder) < steps.index(gate) < next(
        i for i, s in enumerate(steps) if "actions/upload-artifact" in s.get("uses", ""))
    runs = "\n".join(s.get("run", "") for s in test["steps"])
    assert PLATFORM in runs and "check_flatpak_runtime.py --user" in runs
    assert "QTWEBENGINE_DISABLE_SANDBOX" not in runs and "--no-sandbox" not in runs
    assert " --self-check\n" in runs and " --self-check-web" in runs and "grep" in runs
    assert "[Flatpak] renderer verified" in runs
    assert "flatpak_engine.verify(page.renderProcessPid())" in (ROOT / "main.py").read_text(encoding="utf-8")
    manifest = yaml.safe_load((ROOT / builder["with"]["manifest-path"]).read_text())
    assert manifest["runtime-version"] == "6.12"
    assert (manifest["sdk"], manifest["runtime"]) == ("org.kde.Sdk", "org.kde.Platform")
    module, = [m for m in manifest["modules"] if m["name"] == "python-deps"]
    assert {"type": "file", "path": "../packaging/qt-linux.txt"} in module["sources"]
    qt, = [cmd for cmd in module["build-commands"] if "-r qt-linux.txt" in cmd]
    for flag in ("--ignore-installed", "--only-binary=:all:", "--require-hashes"):
        assert flag in qt
    pins = (ROOT / "packaging/qt-linux.txt").read_text().splitlines()
    actual = {}
    for line in pins:
        if line and not line.startswith("#"):
            name, version = re.fullmatch(r"([\w-]+)==([\d.]+) --hash=sha256:[a-f0-9]{64}", line).groups()
            assert name not in actual
            actual[name] = version
    assert actual == {
        "PySide6": "6.12.1", "PySide6-Essentials": "6.12.1", "PySide6-Addons": "6.12.1",
        "shiboken6": "6.12.1", "PySide6-Pdf": "6.12.1.140", "PySide6-WebEngine": "6.12.1.140",
    }


@pytest.fixture
def receipt(monkeypatch):
    from scripts import check_flatpak_runtime as gate
    recorded = {
        "runtime-version": "6.12", "runtime": "org.kde.Platform", "sdk": "org.kde.Sdk",
        "runtime-commit": "03b61ebf8fe621defc8368c736a75a8f2690f9b9e251080a9e33a39ff4783dd7",
        "sdk-commit": "5cf4fed44bfcc5ee8ad6c23b9668011c8fabf072fe49d15fa3293a5d539220d7",
    }
    installed = {PLATFORM: recorded["runtime-commit"], SDK: recorded["sdk-commit"]}
    installed["date"] = "    Date: 2026-12-26 01:02:03 +0000"

    def info(scope, ref, *args):
        if args == ("--show-runtime",):
            assert (scope, ref) == ("--user", APP)
            return PLATFORM
        assert scope in ("--system", "--user")
        return {("--show-origin",): "flathub", ("--show-commit",): installed[ref],
                (): installed["date"]}[args]

    monkeypatch.setattr(gate, "info", info)
    return gate, recorded, installed


def test_commits_in_receipt_must_match_deployment_and_floor(receipt, capsys):
    gate, record, installed = receipt
    gate.check(record)
    gate.check_user()
    output = capsys.readouterr().out
    assert all(installed[r] in output for r in (PLATFORM, SDK))
    for k in record:
        with pytest.raises(ValueError):
            gate.check(dict(record, **{k: "wrong"}))
    installed[SDK] = record["sdk-commit"] = "a" * 64
    gate.check(record)
    assert "::warning::" in capsys.readouterr().out
    for date in ["Date: 2026-12-25 22:18:08 +0000", ""]:
        installed["date"] = date
        with pytest.raises(ValueError):
            gate.check(record)
    installed[PLATFORM] = "bad"
    with pytest.raises(ValueError):
        gate.check_user()


@pytest.fixture
def live(tmp_path, monkeypatch):
    if sys.platform != "linux":
        pytest.skip("Linux procfs evidence")
    from utils import flatpak_engine as engine
    info = tmp_path / ".flatpak-info"
    info.write_text(f"[Application]\nname={APP}\nruntime=runtime/{PLATFORM}\n")
    qt = tmp_path / "PySide6/Qt"
    helper = qt / "libexec/QtWebEngineProcess"
    helper.parent.mkdir(parents=True)
    helper.touch()
    for p, count in (("self", 1), ("42", 2)):
        folder = tmp_path / p
        (folder / "ns").mkdir(parents=True)
        for ns in ("pid", "net"):
            (folder / "ns" / ns).symlink_to(f"{ns}:[{count}]")
        (folder / "maps").write_text(
            f"a-b r-xp 0 00:00 1 {qt}/lib/libQt6Core.so.6\n"
            f"a-b r-xp 0 00:00 2 {qt}/lib/libQt6WebEngineCore.so.6\n")
        (folder / "status").write_text(f"Seccomp_filters:\t{count}\nSeccomp:\t2\nNoNewPrivs:\t1\n")
        (folder / "cmdline").write_bytes(b"helper\x00--type=zygote\x00")
    (tmp_path / "42/exe").symlink_to(helper)
    monkeypatch.delenv("QTWEBENGINE_DISABLE_SANDBOX", raising=False)
    monkeypatch.delenv("QTWEBENGINE_CHROMIUM_FLAGS", raising=False)
    return lambda uid=1000: engine.check(42, qt, tmp_path, tmp_path, info, uid)


def test_live_renderer_gate(live, tmp_path, monkeypatch):
    live()
    with pytest.raises(RuntimeError):
        live(uid=0)
    monkeypatch.setenv("QTWEBENGINE_DISABLE_SANDBOX", "1")
    with pytest.raises(RuntimeError):
        live()
    monkeypatch.delenv("QTWEBENGINE_DISABLE_SANDBOX")
    (tmp_path / "42/exe").unlink()
    (tmp_path / "42/exe").symlink_to("/usr/libexec/QtWebEngineProcess")
    with pytest.raises(RuntimeError):
        live()


@pytest.mark.parametrize("path,replace", [
    (".flatpak-info", "[Application]\nname=" + APP + "\nruntime=runtime/org.kde.Platform/x86_64/6.7"),
    ("self/maps", "a-b r-xp 0 00:00 1 /usr/lib/libQt6Gui.so.6\n"),
    ("42/maps", ""), ("42/status", "Seccomp:\t2\nNoNewPrivs:\t1\nSeccomp_filters:\t1\n"),
    ("42/status", "Seccomp:\t2\nNoNewPrivs:\t0\nSeccomp_filters:\t2\n"),
    ("42/status", "Seccomp:\t2\nNoNewPrivs:\t1\n"),
    ("42/cmdline", "helper\x00--no-sandbox\x00"),
])
def test_reject_mixed_or_inconclusive_evidence(live, tmp_path, path, replace):
    target = tmp_path / path
    if path == "self/maps":
        target.write_text(target.read_text() + replace)
    else:
        target.write_text(replace)
    with pytest.raises(RuntimeError):
        live()


def test_flatpak_forbids_the_namespaces_and_the_line_says_so(live, tmp_path):
    # What a real Flatpak gives: the filter, and the app's own namespaces.
    assert "own-namespaces=pid,net" in live()
    for ns in ("pid", "net"):
        target = tmp_path / "42/ns" / ns
        target.unlink()
        target.symlink_to((tmp_path / "self/ns" / ns).readlink())
    assert "filters=1->2 own-namespaces=none" in live()


def test_version_mismatch_stops_before_reporting_a_success(monkeypatch):
    from types import SimpleNamespace
    from utils import flatpak_engine as engine
    qt = SimpleNamespace(qVersion=lambda: "6.12.1")
    web = SimpleNamespace(
        qWebEngineVersion=lambda: b"6.140.0",
        qWebEngineChromiumVersion=lambda: b"140.0.7339.264",
        qWebEngineChromiumSecurityPatchVersion=lambda: b"155.0.8059.85",
    )
    monkeypatch.setitem(sys.modules, "PySide6", SimpleNamespace(
        __version__="6.12.1", QtCore=qt, QtWebEngineCore=web))
    monkeypatch.setitem(sys.modules, "shiboken6", SimpleNamespace(__version__="6.12.1"))
    with pytest.raises(RuntimeError, match="Unexpected Flatpak engine"):
        engine.verify(42)
