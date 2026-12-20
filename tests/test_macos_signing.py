"""Keep the signed DMG on the same path as the packaged runtime checks."""
import plistlib
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"


def test_hardened_runtime_does_not_accept_loader_environment_overrides():
    entitlements = plistlib.loads((ROOT / "packaging/macos/entitlements.plist").read_bytes())
    assert "com.apple.security.cs.allow-dyld-environment-variables" not in entitlements


def test_packaged_self_check_runs_on_the_verified_signed_app():
    build = (WORKFLOWS / "build-macos.yml").read_text(encoding="utf-8")
    assert (build.index("bash packaging/macos/sign.sh")
            < build.index("bash packaging/macos/build_dmg.sh")
            < build.index("name: macos-dmg"))

    workflow = (WORKFLOWS / "test-macos.yml").read_text(encoding="utf-8")
    name = "Packaged .app self-check (cocoa, hardened runtime)"
    assert workflow.index("name: macos-dmg") < workflow.index(name)
    step = workflow.split("- name: " + name, 1)[1].split("- name:", 1)[0]
    commands = [line.strip() for line in step.splitlines() if not line.strip().startswith("#")]
    run = 'TTMT_NO_VENV_REEXEC=1 "$APP/Contents/MacOS/ToonTownMultiTool" --self-check'
    assert (commands.index('APP=$(ls -d /tmp/ttmt_dmg/*.app | head -1)')
            < commands.index('codesign --verify --deep --strict --verbose=2 "$APP"')
            < commands.index(run) < commands.index(run + "-web"))
    probe = commands.index('"$APP/Contents/MacOS/ToonTownMultiTool" --self-check')
    assert commands.index(run + "-web") < probe < commands.index('if [ -e "$probe/loaded" ]; then')
    assert commands[probe - 1].startswith('DYLD_INSERT_LIBRARIES="$probe/check.dylib" ')
