"""Exercise only the packaging and signature gates with fake Apple tools."""
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys

import pytest

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Bash packaging scripts")
MAC = Path(__file__).resolve().parents[1] / "packaging/macos"


@pytest.fixture
def bundle(tmp_path):
    app = tmp_path / "Example App.app"
    (tmp_path / "python").symlink_to(sys.executable)
    main = app / "Contents/MacOS/ToonTownMultiTool"
    helper = app / "Contents/Frameworks/Browser.framework/Helpers/QtWebEngineProcess.app/Contents/MacOS/QtWebEngineProcess"
    for exe in (main, helper):
        exe.parent.mkdir(parents=True)
        exe.write_text("Mach-O universal binary [arm64:Mach-O 64-bit executable arm64]")
    (main.parent / "library").write_text("Mach-O 64-bit dynamically linked shared library")
    (main.parent / "resource").write_text("ASCII text")
    for file in MAC.glob("*.plist"):
        shutil.copy(file, tmp_path)
    expected = plistlib.loads((MAC / "webengine-entitlements.plist").read_bytes())
    (tmp_path / "extra").write_bytes(plistlib.dumps(dict(expected, unexpected=True)))
    (tmp_path / "integer").write_bytes(plistlib.dumps(dict.fromkeys(expected, 1)))
    for name, body in {
        "csrutil": "exit 0",
        "file": 'cat "${!#}"',
        "lipo": 'echo "x86_64 arm64"',
        "codesign": r'''
echo "$*" >> "$RUNNER_TEMP/calls"
[[ $1 == -d ]] || exit 0
binary=${!#}
plist=entitlements.plist
case "$binary" in */QtWebEngineProcess) plist=webengine-entitlements.plist;; esac
if [[ $* == *"-a x86_64"* && $binary == */QtWebEngineProcess ]]; then
    if [[ $FAULT == runtime && $* == *--verbose* ]]; then echo 'flags=0x2(adhoc)'; exit 0; fi
    if [[ $FAULT == extra || $FAULT == integer ]]; then plist=$FAULT; fi
    if [[ $FAULT == xml && $* == *--xml* ]]; then exit 1; fi
fi
if [[ $* == *--verbose* ]]; then echo 'flags=0x10002(adhoc,runtime)'
else cat "$RUNNER_TEMP/$plist"; fi
'''
    }.items():
        tool = tmp_path / name
        tool.write_text("#!/bin/bash\n" + body)
        tool.chmod(0o755)
    return app, main, helper


def _run(bundle, fault=""):
    app, _, _ = bundle
    root = app.parent
    if fault == "sign":
        script = MAC / "sign.sh"
    else:
        # Never compile or run a loader experiment in a unit test.
        prefix = (MAC / "check_loader.sh").read_text().split("clang -dynamiclib", 1)[0]
        script = root / "check_loader.sh"
        script.write_text(prefix + '\nexit "$bad_signature"\n')
    env = dict(os.environ, PATH=str(root) + os.pathsep + os.environ["PATH"],
               RUNNER_TEMP=str(root), FAULT=fault)
    run = subprocess.run(["bash", str(script), str(app)], env=env, text=True,
                         capture_output=True, timeout=15)
    return run, (root / "calls").read_text().splitlines()


def test_only_the_app_and_browser_receive_entitlements(bundle):
    run, calls = _run(bundle, "sign")
    assert run.returncode == 0, run.stderr
    signed = [c for c in calls if "--entitlements" in c]
    assert len(signed) == 2
    assert signed[0].endswith("QtWebEngineProcess.app")
    assert signed[1].endswith("Example App.app")
    assert any(c.endswith("Browser.framework") and "--entitlements" not in c for c in calls)


@pytest.mark.parametrize("fault", ["", "xml", "runtime", "extra", "integer", "unexpected"])
def test_inventory_checks_every_executable_and_both_slices(bundle, fault):
    _, main, helper = bundle
    unknown = helper.parent / "unreviewed"
    if fault == "unexpected":
        unknown.write_text("Mach-O 64-bit executable x86_64")
    run, calls = _run(bundle, fault)
    assert (run.returncode == 0) == (fault in ("", "xml")), run.stdout + run.stderr
    for target in (main, helper):
        for arch in ("arm64", "x86_64"):
            seen = [c for c in calls if str(target) in c and f"-a {arch}" in c]
            assert any("--verbose" in c for c in seen)
            assert any("--entitlements" in c for c in seen)
    assert not any(c.endswith("/library") for c in calls)
    if fault == "unexpected":
        assert str(unknown) in run.stdout + run.stderr
