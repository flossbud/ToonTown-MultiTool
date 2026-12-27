"""Guard the permissions, shell inputs and downloads used to build a release."""

import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess

import pytest

yaml = pytest.importorskip("yaml")  # Linux build dependency
ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
FILES = sorted(path for path in WORKFLOWS.glob("*.yml")
               if path.stem.startswith(("build-", "test-")) or path.stem in {"ci", "release"})


def _steps(file):
    for job in yaml.safe_load(file.read_text())["jobs"].values():
        yield from job.get("steps", ())


@pytest.mark.parametrize("file", FILES, ids=lambda p: p.stem)
def test_only_the_publish_job_can_write(file):
    workflow = yaml.safe_load(file.read_text())
    assert workflow.get("permissions") == {"contents": "read"}
    for name, job in workflow["jobs"].items():
        if (file.stem, name) == ("release", "publish"):
            assert job["permissions"] == {"contents": "write"}
        else:
            assert all(mode in ("read", "none") for mode in job.get("permissions", {}).values())


def test_release_tags_are_data_in_every_shell():
    for file in FILES:
        for step in _steps(file):
            assert not re.search(r"\$\{\{[^}]*\b(?:ref_name|version_label)\b",
                                 step.get("run", "")), (file.name, step.get("name"))
    render = next(s for s in _steps(WORKFLOWS / "release.yml")
                  if s.get("name", "").startswith("Render SMOKETEST"))
    assert render["env"]["TAG"] == "${{ github.ref_name }}"
    assert "$TAG" in render["run"]


def test_dmg_tool_has_a_fixed_version():
    script = (ROOT / "packaging/macos/build_dmg.sh").read_text()
    assert re.search(r"pip install .*dmgbuild==\d+\.\d+\.\d+\b", script)


@pytest.mark.skipif(os.name != "posix" or not shutil.which("shasum"), reason="needs bash and shasum")
@pytest.mark.parametrize("damaged,extracted", [
    ("x86_64", []), ("aarch64", ["x86"]), ("neither", ["x86", "arm"]),
])
def test_each_interpreter_is_verified_before_unpacking(tmp_path, damaged, extracted):
    # Exercise the actual step with local payloads. Only curl and tar are fakes.
    fetch = next(s["run"] for s in _steps(WORKFLOWS / "build-macos.yml")
                 if s.get("name", "").startswith("Fetch python-build-standalone"))
    pins = (ROOT / "packaging/macos/build_env.sh").read_text()
    env = dict(os.environ, GITHUB_ENV=str(tmp_path / "output"))
    for arch, var in [("x86_64", "PBS_SHA256_X86"), ("aarch64", "PBS_SHA256_ARM")]:
        assert re.search(rf'{var}="[0-9a-f]{{64}}"', pins)
        env[var] = hashlib.sha256(arch.encode()).hexdigest()
    script = r"""
curl() {
    [[ "$1" == "-fsSL" && "$2" == "-o" ]] || exit 12
    case "$4" in
        *-x86_64-*) arch=x86_64 ;;
        *-aarch64-*) arch=aarch64 ;;
        *) exit 13 ;;
    esac
    if [[ "$arch" == "$BAD" ]]; then printf broken; else printf %s "$arch"; fi > "$3"
}
tar() { basename "${!#}" >> unpacked; }
""" + fetch
    result = subprocess.run(["bash", "-e", "-c", script], cwd=tmp_path,
                            env=dict(env, BAD=damaged, PBS_RELEASE="test", PBS_PYTHON="3"))
    assert (result.returncode == 0) == (damaged == "neither")
    log = tmp_path / "unpacked"
    assert (log.read_text().splitlines() if log.exists() else []) == extracted


INNO = WORKFLOWS.parents[1] / "scripts" / "install_inno.ps1"


def test_every_job_that_compiles_the_installer_uses_the_checked_compiler():
    # The version resource of the genuine 6.7.1 reads 0.0.0.0 (CI run
    # 52152077106), so no workflow may judge the compiler by it.
    users = 0
    for path in WORKFLOWS.glob("*.yml"):
        assert "ProductVersion" not in path.read_text(encoding="utf-8"), path.name
        for job in yaml.safe_load(path.read_text(encoding="utf-8")).get("jobs", {}).values():
            runs = "\n".join(s.get("run", "") for s in job.get("steps", []))
            assert "choco install innosetup" not in runs, path.name
            if "installer.iss" in runs:
                users += 1
                assert runs.index("./scripts/install_inno.ps1") < runs.index("installer.iss"), path.name
    assert users == 2


def test_inno_checks_the_installed_package_and_the_actual_compiler_inputs():
    command = INNO.read_text(encoding="utf-8")
    assert "$env:INNO_VERSION = '6.7.1'" in command
    assert "choco list innosetup --exact --limit-output" in command
    assert "ProductVersion" not in command
    assert "Get-FileHash -LiteralPath" in command and "-Algorithm SHA256" in command
    pinned = re.findall(r"'([\w.]+)'\s*=\s*'([0-9a-f]{64})'", command)
    binaries = {"ISCmplr.dll", "ISPP.dll", "islzma.dll", "Setup.e32", "SetupLdr.e32"}
    assert {name for name, _ in pinned} == (
        binaries | {name + ".issig" for name in binaries}
        | {"ISCC.exe", "Default.isl", "ISPPBuiltins.iss"})
    assert len(pinned) == 13
    # Version resources in both files are 0.0.0.0 in the official 6.7.1.
    assert dict(pinned)["ISCC.exe"] == "eb6f4410c8db367a5f74127e8025ad2ccacc0afabbe783959d237df3050f97fb"
    assert dict(pinned)["ISCmplr.dll"] == "1a6ff68241e7f3b18543bb875283788913abbdd7b9d7403ac094598d044def7a"


@pytest.mark.skipif(not shutil.which("pwsh"), reason="needs PowerShell 7")
def test_inno_gate_rejects_a_different_package_or_one_changed_file(tmp_path):
    # Only choco and its installed files are stand-ins. Run the actual
    # PowerShell comparison with known bytes instead of installing anything.
    code = INNO.read_text(encoding="utf-8")
    files = tmp_path / "Inno Setup 6"
    files.mkdir()
    for name, expected in re.findall(r"'([\w.]+)'\s*=\s*'([0-9a-f]{64})'", code):
        body = name.encode()
        (files / name).write_bytes(body)
        code = code.replace(expected, hashlib.sha256(body).hexdigest())
    driver = tmp_path / "gate.ps1"
    driver.write_text(r"""
$ErrorActionPreference = 'Stop'
function choco {
    if ($args[0] -eq 'list') { "InnoSetup|$env:STUB_VERSION" }
    $global:LASTEXITCODE = 0
}
""" + code)
    for version, changed in (("6.7.1", False), ("6.7.10", False), ("6.7.1", True)):
        if changed:
            (files / "ISPP.dll").write_bytes(b"other")
        env = dict(os.environ, STUB_VERSION=version)
        env["ProgramFiles(x86)"] = str(tmp_path)
        result = subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-File", str(driver)],
                                capture_output=True, text=True, env=env, timeout=30)
        assert (result.returncode == 0) == (version == "6.7.1" and not changed), result
        if version == "6.7.1":
            assert "ISCC.exe" in result.stdout and "SetupLdr.e32" in result.stdout
