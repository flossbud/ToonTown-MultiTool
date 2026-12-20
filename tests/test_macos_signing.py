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
            < commands.index(run + ' > "$DIAG/startup.txt"') < commands.index(run + "-web"))
    probe = commands.index('bash packaging/macos/check_loader.sh "$APP"')
    assert commands.index(run + "-web") < probe < commands.index("exit $code")


def test_loader_diagnosis_distinguishes_the_signed_control_from_the_app():
    check = (ROOT / "packaging/macos/check_loader.sh").read_text(encoding="utf-8")
    assert "csrutil status" in check
    assert "getpid()" in check and "_NSGetExecutablePath" in check
    assert 'fopen(MARKER, "a")' in check
    assert ('DYLD_INSERT_LIBRARIES="$probe/check.dylib" "$probe/control"' in check
            and 'DYLD_INSERT_LIBRARIES="$probe/check.dylib" "$probe/hardened"' in check)
    assert check.index("codesign --force -s - --options runtime") < check.index(
        'DYLD_INSERT_LIBRARIES="$probe/check.dylib" "$probe/hardened"')
    assert 'DYLD_INSERT_LIBRARIES="$probe/check.dylib" TTMT_NO_VENV_REEXEC=1 ' in check
    assert '"$APP/Contents/MacOS/ToonTownMultiTool" --self-check' in check
    assert "codesign -d --verbose=4" in check and "codesign -d --entitlements -" in check
    assert "com.apple.security.cs.allow-dyld-environment-variables" in check
    assert "QtWebEngineProcess" in check and "--ghost-renderer" in check
    assert "::warning::" in check and "::error::Signed app" in check


def test_webengine_signed_before_its_framework_with_only_jit_and_adhoc_loading():
    mac = ROOT / "packaging/macos"
    sign = (mac / "sign.sh").read_text(encoding="utf-8")
    assert (sign.index("QtWebEngineProcess.app")
            < sign.index('--options runtime', sign.index("QtWebEngineProcess.app"))
            < sign.index('webengine-entitlements.plist')
            < sign.index('sign_one "$fw"'))
    assert plistlib.loads((mac / "webengine-entitlements.plist").read_bytes()) == {
        "com.apple.security.cs.allow-jit": True,
        "com.apple.security.cs.disable-library-validation": True,
    }


def test_signature_check_requests_xml_and_requires_a_dictionary_for_the_app():
    check = (ROOT / "packaging/macos/check_loader.sh").read_text(encoding="utf-8")
    assert "codesign -d --entitlements - --xml" in check
    assert "codesign -d --entitlements :-" in check
    assert "isinstance(values, dict)" in check
    assert 'if [ "$binary" = "$probe/hardened" ]' in check
