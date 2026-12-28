"""Exercise only the packaging and signature gates with fake Apple tools."""
import json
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
    from utils.engine_payload import _HELPER
    roots = [app / "Contents/Frameworks/Engines" / engine for engine in ("legacy", "current")]
    helpers = [root / _HELPER for root in roots]
    for exe in (main, *helpers):
        exe.parent.mkdir(parents=True)
        exe.write_text("Mach-O universal binary [arm64:Mach-O 64-bit executable arm64]")
    for root in roots:
        (root / "payload.files").write_text(json.dumps({_HELPER: 1}))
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
if [[ $binary == */library ]]; then
    if [[ $FAULT == wheel ]]; then echo 'flags=0x20002(adhoc,linker-signed)' >&2
    else echo 'flags=0x10002(adhoc,runtime)' >&2; fi
    if [[ $FAULT == library ]]; then cat "$RUNNER_TEMP/entitlements.plist"; fi
    exit 0
fi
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
    return app, main, helpers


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
    env = dict(os.environ, PY_ARM=sys.executable, PATH=str(root) + os.pathsep + os.environ["PATH"],
               RUNNER_TEMP=str(root), FAULT=fault)
    run = subprocess.run(["bash", str(script), str(app)], env=env, text=True,
                         capture_output=True, timeout=15)
    return run, (root / "calls").read_text().splitlines()


def test_only_the_app_and_browser_receive_entitlements(bundle):
    run, calls = _run(bundle, "sign")
    assert run.returncode == 0, run.stderr
    signed = [c for c in calls if "--entitlements" in c]
    assert len(signed) == 3
    assert signed[-1].endswith("Example App.app")
    for helper in bundle[2]:
        assert any(c.endswith(str(helper.parents[2])) for c in signed[:-1])
        framework = next(p for p in helper.parents if p.suffix == ".framework")
        assert any(c.endswith(str(framework)) and "--entitlements" not in c for c in calls)
        root = framework.parents[3]
        sizes = json.loads((root / "payload.files").read_text())
        assert sizes == {helper.relative_to(root).as_posix(): helper.stat().st_size}


def test_every_loose_library_is_signed_by_its_own_path(bundle):
    app, main, helpers = bundle
    loose = [main.parent / "library", app / "Contents/Frameworks/libpython3.12.dylib"]
    for engine in ("legacy", "current"):
        root = app / "Contents/Frameworks/Engines" / engine / "PySide6"
        loose += [root / "QtCore.abi3.so", root / "Qt/plugins/platforms/libqcocoa.dylib"]
    for lib in loose:
        lib.parent.mkdir(parents=True, exist_ok=True)
        lib.write_text("Mach-O 64-bit dynamically linked shared library")
    run, calls = _run(bundle, "sign")
    assert run.returncode == 0, run.stderr
    signed = [c.split("--sign - ", 1)[1] for c in calls if "--sign - " in c and "--entitlements" not in c]
    assert sorted(t for t in signed if not t.endswith(".framework")) == sorted(map(str, loose))


@pytest.mark.parametrize("fault", ["", "xml", "runtime", "extra", "integer", "unexpected", "library", "wheel"])
def test_inventory_checks_every_executable_and_both_slices(bundle, fault):
    _, main, helpers = bundle
    unknown = helpers[0].parent / "unreviewed"
    if fault == "unexpected":
        unknown.write_text("Mach-O 64-bit executable x86_64")
    run, calls = _run(bundle, fault)
    assert (run.returncode == 0) == (fault in ("", "xml")), run.stdout + run.stderr
    for target in (main, *helpers):
        for arch in ("arm64", "x86_64"):
            seen = [c for c in calls if str(target) in c and f"-a {arch}" in c]
            assert any("--verbose" in c for c in seen)
            assert any("--entitlements" in c for c in seen)
    for arch in ("x86_64", "arm64"):
        assert any("--entitlements" in c and "-a " + arch in c and c.endswith("/library") for c in calls)
    if fault == "library":
        assert "Library carries entitlements" in run.stdout
    if fault == "wheel":
        assert "Library was not signed by sign.sh" in run.stdout
    if fault == "unexpected":
        assert str(unknown) in run.stdout + run.stderr


@pytest.mark.parametrize("engine", ["legacy", "current", "third"])
def test_both_and_only_both_helper_paths_are_required(bundle, engine):
    app, _, helpers = bundle
    from utils.engine_payload import _HELPER
    target = app / "Contents/Frameworks/Engines" / engine / _HELPER
    if engine == "third":
        target.parent.mkdir(parents=True)
        shutil.copy(helpers[0], target)
        error = "No entitlement policy"
    else:
        target.unlink()
        error = "Missing main executable or QtWebEngineProcess"
    run, _ = _run(bundle)
    assert run.returncode != 0 and error in run.stdout
