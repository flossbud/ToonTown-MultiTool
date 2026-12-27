"""Inspect each entry point before any GUI, TLS or app loader initialization."""
import ast
import os
from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
HOOK = "packaging/rthook_startup_environment.py"
BLOCKED = ("QML_IMPORT_PATH", "QML2_IMPORT_PATH", "QML_PREFIX", "QT_PLUGIN_PATH", "QT_EXAMPLE", "QTWEBENGINEPROCESS_PATH",
           "QTWEBENGINE_CHROMIUM_FLAGS", "OPENSSL_CONF", "OPENSSL_MODULES",
           "SSL_CERT_DIR", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE",
           "SSLKEYLOGFILE", "PYTHON_KEYRING_BACKEND", "KEYCHAIN_PATH",
           "KEYRING_PROPERTY_APPID", "KEYRING_PROPERTY_OTHER", "APP_KEYRING_PROPERTY_APPID",
           "DYLD_LIBRARY_PATH", "TTMT_UNKNOWN", "TTMT_CC_DEBUG", "TTMT_VAULT_TRACE",
           "TTMT_OVERLAY_TRACE", "TTMT_CLICK_DIAG", "TTMT_MACOS_INJECT",
           "TTMT_WEB_PANELS_LIVE_TEST", "TTMT_MACOS_VAULT", "TTMT_SELF_CHECK")
TOOLS = ("DEVELOPER_DIR", "SDKROOT", "TOOLCHAINS", "xcrun_verbose", "xcrun_log", "xcrun_nocache")
MAC_KEEP = ("TTMT_CONFIG_DIR", "TTMT_VAULT_KEEP_LEGACY", "TTMT_INPUT_TRACE",
            "TTMT_INPUT_TRACE_FILE", "TTMT_UI_SCALE", "TTMT_NEXT_UI",
            "TTMT_GRANDSTAND", "TTMT_WEB_PANELS")


@pytest.mark.parametrize("platform", ["win32", "darwin"])
@pytest.mark.parametrize("entry", ["main.py", "rollcall_main.py", HOOK])
def test_executable_scrubs_before_first_customer(entry, platform):
    # Run the actual startup prefix in a clean interpreter. Leave the user's
    # Qt and OpenSSL alone. No Qt, TLS, native loaders or app are run here.
    source = (ROOT / entry).read_text(encoding="utf-8")
    tree = ast.parse(source)
    call = next(n for n in ast.walk(tree) if isinstance(n, ast.Call)
                and isinstance(n.func, ast.Name) and n.func.id == "scrub_startup_environment")
    prefix = source.splitlines(keepends=True)[:call.end_lineno]
    code = f"""
import os, sys
sys.path.insert(0, os.getcwd())
assert 'ssl' not in sys.modules and '_hashlib' not in sys.modules
platform = {platform!r}
blocked = {BLOCKED!r} + ({TOOLS!r} if platform == "darwin" else ())
keep = {MAC_KEEP!r}
for name in blocked + keep:
    os.environ[name] = 'private-value'
os.environ['HOME_TEST'] = 'retained'
def before(event, args):
    if event == 'import' and args[0].split('.')[0] in ('PySide6','ssl','_ssl','_hashlib','requests','OpenSSL'):
        assert 'OPENSSL_CONF' not in os.environ, args[0]
    if event in ('ctypes.dlopen', 'subprocess.Popen'):
        assert 'QT_PLUGIN_PATH' not in os.environ, event
sys.addaudithook(before)
if platform == 'win32':
    from utils import game_start
    def unreadable():
        raise OSError("no token")
    game_start._Win32Api = unreadable
sys.platform = platform
exec({''.join(prefix)!r})
assert not set(blocked).intersection(os.environ), set(blocked).intersection(os.environ)
for name in keep:
    assert (name in os.environ) == (sys.platform == 'darwin'), name
assert os.environ['HOME_TEST'] == 'retained'
os.environ['QT_PLUGIN_PATH'] = 'owned-by-pyinstaller'
scrub_startup_environment()
assert os.environ['QT_PLUGIN_PATH'] == 'owned-by-pyinstaller'
"""
    run = subprocess.run([sys.executable, "-I", "-S", "-c", code], cwd=ROOT,
                         text=True, capture_output=True, timeout=15)
    assert run.returncode == 0, run.stderr
    assert run.stdout.count("[Startup] environment scrub") == 1
    assert "OPENSSL_CONF" in run.stdout and "private-value" not in run.stdout + run.stderr


@pytest.mark.parametrize("platform", ["linux", "win32"])
def test_normal_windows_and_linux_keep_the_environment(monkeypatch, platform):
    from utils import game_start, startup_environment as startup
    monkeypatch.setattr(startup, "_started", False)
    monkeypatch.setattr(game_start, "running_elevated", lambda: False)
    monkeypatch.setattr(sys, "platform", platform)
    for key in BLOCKED:
        monkeypatch.setenv(key, "original")
    startup.scrub_startup_environment()
    assert all(os.environ.get(key) == "original" for key in BLOCKED)


@pytest.mark.parametrize("spec,platform", [
    ("ToonTownMultiTool.spec", "darwin"), ("ToonTownMultiTool.spec", "win32"),
    ("rollcall.spec", "win32"),
])
def test_environment_hook_precedes_automatic_qt_hooks(monkeypatch, spec, platform, tmp_path):
    monkeypatch.setattr(sys, "platform", platform)
    hooks = []

    class Analyzed(Exception):
        pass

    def analyze(*a, **kw):
        hooks.extend(kw["runtime_hooks"])
        raise Analyzed()

    with pytest.raises(Analyzed):
        exec((ROOT / spec).read_text(encoding="utf-8"),
             dict(Analysis=analyze, SPECPATH=str(ROOT), workpath=str(tmp_path)))
    assert hooks and (ROOT / hooks[0]).resolve() == ROOT / HOOK


def test_smoke_driver_is_not_part_of_the_app():
    name = "windows_source_smoke"
    for root in ("utils", "services", "tabs"):
        for path in (ROOT / root).rglob("*.py"):
            assert name not in path.read_text(encoding="utf-8")
    for filename in ("main.py", "rollcall_main.py", HOOK, "ToonTownMultiTool.spec", "rollcall.spec"):
        assert name not in (ROOT / filename).read_text(encoding="utf-8")


def test_ci_checks_frozen_startup_and_isolates_smoke_inputs():
    workflows = ROOT / ".github/workflows"
    for job in ("test-macos", "test-windows", "build-windows"):
        source = (workflows / (job + ".yml")).read_text(encoding="utf-8")
        assert "[Startup] environment scrub complete" in source
    source = (workflows / "test-windows.yml").read_text(encoding="utf-8")
    assert source.count("scripts/windows_source_smoke.py") == 2
    assert "$env:TTMT_CONFIG_DIR" not in source
    assert "$env:TTMT_OVERLAY_TRACE" not in source


@pytest.mark.parametrize("mode", ["float", "launchpad"])
def test_ci_driver_installs_fixed_settings_after_real_scrub(monkeypatch, tmp_path, mode):
    import runpy
    import keyring.core
    from keyring.backends import fail, null
    from utils import game_start, startup_environment
    # An already selected backend ignores PYTHON_KEYRING_BACKEND.
    monkeypatch.setattr(keyring.core, "_keyring_backend", fail.Keyring())
    driver = ROOT / "scripts/windows_source_smoke.py"
    run = runpy.run_path
    seen = []
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(sys, "argv", [str(driver), mode])
    monkeypatch.setattr(os, "environ", dict(RUNNER_TEMP=str(tmp_path), TTMT_UNKNOWN="leak"))
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(game_start, "running_elevated", lambda: True)
    monkeypatch.setattr(startup_environment, "_started", False)

    def inspect(path, run_name):
        assert run_name == "__main__" and Path(path) == ROOT / "main.py"
        startup_environment.scrub_startup_environment()
        assert isinstance(keyring.get_keyring(), null.Keyring)
        assert "utils.credentials_manager" in sys.modules
        assert "PYTHON_KEYRING_BACKEND" not in os.environ
        assert "TTMT_UNKNOWN" not in os.environ
        assert os.environ["TTMT_OVERLAY_TRACE"] == "1"
        assert os.environ["TTMT_NEXT_UI"] == ("0" if mode == "float" else "1")
        assert Path(os.environ["TTMT_CONFIG_DIR"]) == tmp_path / f"ttmt-{mode}-cfg"
        seen.append(True)

    monkeypatch.setattr(runpy, "run_path", inspect)
    run(str(driver), run_name="__main__")
    assert seen == [True]
