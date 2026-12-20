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
