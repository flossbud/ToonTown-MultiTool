"""Test policies against file contents. CI inspects both finished packages."""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github/workflows"


def test_linux_builder_uses_the_pinned_interpreter_and_the_flatpak_wheels():
    yaml = pytest.importorskip("yaml")
    jobs = yaml.safe_load((WORKFLOWS / "build-linux.yml").read_text())["jobs"]
    job = jobs["build-appimage"]
    assert re.fullmatch(r"quay.io/pypa/manylinux_2_34_x86_64@sha256:[0-9a-f]{64}", job["container"]["image"])
    commands = "\n".join(step.get("run", "") for step in job["steps"])
    assert "x86_64-unknown-linux-gnu-install_only.tar.gz" in commands
    assert re.search(r"[0-9a-f]{64}  python.tar.gz", commands)
    assert commands.index("sha256sum -c") < commands.index("tar -x") < commands.index("python3.12 -m venv")
    strip = commands.index("scripts/strip_linux_python.py /tmp/python/lib/libpython3.12.so.1.0")
    assert commands.index("tar -x") < strip < commands.index("pyinstaller --noconfirm")
    assert "--require-hashes --only-binary=:all: -r packaging/qt-linux.txt" in commands
    assert "pip check" in commands
    # The start-up program inside the AppImage is a checked file too.
    assert "2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d  runtime-x86_64" in commands
    assert "--runtime-file runtime-x86_64 AppDir" in commands
    assert commands.index("export CC=gcc") < commands.index("/tmp/other-deps.txt\npython -m pip check")
    assert "check_linux_bundle.py --runtime" in commands
    assert commands.index("check_linux_bundle.py") < commands.index("--appimage-extract-and-run")
    assert "cmp dist/ToonTownMultiTool squashfs-root/" in commands
    deb = "\n".join(s.get("run", "") for s in jobs["build-deb"]["steps"])
    assert "cmp dist/ToonTownMultiTool" in deb
    control = (ROOT / "scripts/build-deb.sh").read_text()
    assert "linux-libraries.txt" in control
    assert "exclude_system_libraries" in (ROOT / "ToonTownMultiTool.spec").read_text()


def test_older_python_remains_a_source_lane_only():
    yaml = pytest.importorskip("yaml")
    jobs = yaml.safe_load((WORKFLOWS / "test-linux.yml").read_text())["jobs"]
    assert "debian:11" in jobs["test-linux-source"]["strategy"]["matrix"]["image"]
    for name in ("test-appimage", "test-deb"):
        matrix = jobs[name]["strategy"]["matrix"]["image"]
        assert {"debian:12", "ubuntu:22.04", "ubuntu:24.04"} <= set(matrix)
        assert not {"debian:11", "ubuntu:20.04"} & set(matrix)
        runs = "\n".join(s.get("run", "") for s in jobs[name]["steps"])
        assert "--self-check\n" in runs and "--self-check-web" in runs
        if name == "test-appimage":
            assert "almalinux:9" in matrix and "linux-libraries.txt" in runs
        else:
            assert "xvfb ./ToonTownMultiTool-*.deb" in runs and "$QT_LIBS" not in runs


def test_appimage_runs_on_an_ubuntu_host_without_xcb_cursor(tmp_path):
    yaml = pytest.importorskip("yaml")
    job = yaml.safe_load((WORKFLOWS / "test-linux.yml").read_text())["jobs"]["test-appimage"]
    steps = job["steps"]
    apt = next(i for i, step in enumerate(steps) if "xargs apt-get install" in step.get("run", ""))
    probe = next(step for step in steps if "ldconfig -p" in step.get("run", ""))
    checks = [i for i, step in enumerate(steps) if "--self-check" in step.get("run", "")]
    assert "libxcb-cursor0" not in steps[apt]["run"]
    assert len({image for image in job["strategy"]["matrix"]["image"] if image.startswith("ubuntu")}) >= 2
    assert "ubuntu" in probe["if"] and apt < steps.index(probe) < min(checks)
    shell = shutil.which("sh")
    if not shell:
        pytest.skip("the workflow uses a Linux shell")
    for cache, expected in (("libxcb.so.1", 0), ("libxcb-cursor.so.0", 1)):
        script = 'ldconfig() { echo "$CACHE"; }\n' + probe["run"]
        result = subprocess.run([shell, "-ec", script], cwd=tmp_path, env=dict(os.environ, CACHE=cache))
        assert result.returncode == expected


SAMPLE = """  Class:                             ELF64
  Machine:                           Advanced Micro Devices X86-64
  0x0000000000000001 (NEEDED)             Shared library: [libxcb.so.1]
  0x0000000000000001 (NEEDED)             Shared library: [libQt6Core.so.6]
Version needs section '.gnu.version_r' contains 3 entries:
  0x0010: Name: GLIBC_2.34  Flags: none  Version: 2
  0x0020: Name: GLIBCXX_3.4.29  Flags: none  Version: 3
  0x0030: Name: CXXABI_1.3.13  Flags: none  Version: 4
  GNU  Properties: x86 ISA needed: x86-64-baseline, x86-64-v2
  qt-project!   description data: 01 06 0c 02 bf 02"""


@pytest.mark.parametrize("old,new", [
    ("GLIBC_2.34", "GLIBC_2.35"), ("GLIBC_2.34", "GLIBC_PRIVATE"),
    ("GLIBC_2.34", "GLIBC_ABI_DT_RELR"), ("GLIBCXX_3.4.29", "GLIBCXX_3.4.30"),
    ("CXXABI_1.3.13", "CXXABI_1.3.14"), ("x86-64-v2", "x86-64-v3"),
    ("0c 02", "0c 04"), ("X86-64", "AArch64"), ("ELF64", "ELF32"),
])
def test_abi_or_cpu_over_the_floor_fails(old, new):
    from scripts.check_linux_bundle import inspect_elf

    with pytest.raises(ValueError, match="example.so"):
        inspect_elf("example.so", SAMPLE.replace(old, new))


@pytest.mark.parametrize("field", ["dynsym", "SONAME", "NEEDED", "Build ID", None])
def test_only_debug_data_may_change_in_libpython(tmp_path, monkeypatch, field):
    from scripts.strip_linux_python import strip_debug

    library = tmp_path / "libpython3.12.so.1.0"
    library.write_bytes(b"input")
    metadata = {"dynsym": "Symbol table '.dynsym' contains 2 entries:\nPy_Initialize",
                "SONAME": "(SONAME) Library soname: [libpython3.12.so.1.0]",
                "NEEDED": "(NEEDED) Shared library: [libc.so.6]",
                "Build ID": "Build ID: 1234"}

    def readelf(command, **kwargs):
        assert command[0] == "readelf"
        assert {"--dyn-syms", "--dynamic", "--notes", "--wide"} <= set(command)
        changed = Path(command[-1]).read_bytes() == b"output"
        return "\n".join(value + ("!" if changed and key == field else "")
                         for key, value in metadata.items()).encode()

    def objcopy(command, **kwargs):
        assert command[:2] == ["objcopy", "--strip-debug"]
        assert Path(command[2]) == library and kwargs["check"]
        Path(command[3]).write_bytes(b"output")

    monkeypatch.setattr(subprocess, "check_output", readelf)
    monkeypatch.setattr(subprocess, "run", objcopy)
    if field:
        with pytest.raises(ValueError, match="changed"):
            strip_debug(library)
        assert library.read_bytes() == b"input"
    else:
        strip_debug(library)
        assert library.read_bytes() == b"output"


def test_an_empty_report_about_libpython_is_no_proof(tmp_path, monkeypatch):
    from scripts.strip_linux_python import strip_debug

    library = tmp_path / "libpython3.12.so.1.0"
    library.write_bytes(b"input")
    monkeypatch.setattr(subprocess, "check_output", lambda *args, **kwargs: b"")
    monkeypatch.setattr(subprocess, "run",
                        lambda command, **kwargs: Path(command[-1]).write_bytes(b"output"))
    with pytest.raises(ValueError, match="Incomplete"):
        strip_debug(library)
    assert library.read_bytes() == b"input"


def test_shipped_libpython_cannot_still_contain_debug_sections(monkeypatch):
    from scripts.check_linux_bundle import inspect_elf, readelf

    def sections(command, **kwargs):
        assert "-S" in command
        return SAMPLE + "\n  [39] .debug_info PROGBITS 0000000000000000"

    monkeypatch.setattr(subprocess, "check_output", sections)
    with pytest.raises(ValueError, match="debug"):
        inspect_elf("subdir/libpython3.12.so.1.0", readelf("extracted-file"))


def test_bundle_verifies_every_elf_including_data_and_only_declares_external_libraries():
    from scripts.check_linux_bundle import audit

    layers = {"libpython3.12.so.1.0", "libQt6Core.so.6", "libQt6WebEngineCore.so.6",
              "libqxcb.so", "QtWebEngineProcess", "libxcb-cursor.so.0"}
    images = {f"dir/{name}": SAMPLE for name in layers}
    images["bootloader"] = SAMPLE
    assert audit(images.items()) == {"libxcb1"}
    tls = {"dir/libqopensslbackend.so": SAMPLE}
    assert audit({**images, **tls}.items()) == {"libxcb1", "libssl3"}
    with pytest.raises(ValueError, match="GLIBC"):
        audit([(n, t.replace("GLIBC_2.34", "GLIBC_2.28")) for n, t in images.items()])
    for name in layers:
        with pytest.raises(ValueError, match=re.escape(name)):
            audit([(n, t) for n, t in images.items() if not n.endswith("/" + name)])
    with pytest.raises(ValueError, match="Bundled host"):
        audit({**images, "libxcb.so.1": SAMPLE}.items())
    images["data/extra"] = SAMPLE.replace("GLIBC_2.34", "GLIBC_2.36")
    with pytest.raises(ValueError, match="data/extra"):
        audit(images.items())
    images["data/extra"] = SAMPLE.replace("libxcb.so.1", "libmissing.so")
    with pytest.raises(ValueError, match="libmissing"):
        audit(images.items())


@pytest.mark.skipif(not sys.platform.startswith("linux") or not shutil.which("readelf"),
                    reason="readelf on Linux only")
def test_archive_reader_includes_elf_without_a_binary_suffix_or_type():
    from scripts.check_linux_bundle import reports

    class FakeArchive:
        toc = {"data/elf": None, "ignore.txt": None}

        def extract(self, name):
            return Path(sys.executable).read_bytes() if name.endswith("elf") else b"hello"

    entries = dict(reports(Path(sys.executable), FakeArchive()))
    assert set(entries) == {"bootloader", "data/elf"}
    assert all("Machine:" in value for value in entries.values())


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux packager")
def test_deb_control_declares_only_the_audited_dependencies(tmp_path):
    # Only inspect the control text. The package build belongs to CI.
    stub = tmp_path / "dpkg-deb"
    stub.write_text('#!/bin/bash\ncat "${@: -2:1}/DEBIAN/control"\n')
    stub.chmod(0o755)
    binary = tmp_path / "ToonTownMultiTool"
    binary.write_bytes(b"placeholder")
    args = ["bash", "scripts/build-deb.sh", str(binary), "dev", str(tmp_path)]
    env = dict(os.environ, PATH=str(tmp_path) + os.pathsep + os.environ["PATH"])
    result = subprocess.run(args, cwd=ROOT, env=env, capture_output=True)
    assert result.returncode != 0
    (tmp_path / "linux-libraries.txt").write_text("libasound2 libstdc++6 libx11-6 libxcb1\n")
    result = subprocess.run(args, cwd=ROOT, env=env, check=True, capture_output=True, text=True)
    depends, = [line for line in result.stdout.splitlines() if line.startswith("Depends: ")]
    assert depends == "Depends: libasound2t64 | libasound2, libstdc++6, libx11-6, libxcb1"
    # `dpkg -i` checks only this one before it replaces a working version.
    assert "Pre-Depends: libc6 (>= 2.34)" in result.stdout.splitlines()
