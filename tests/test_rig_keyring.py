"""The app selects a native backend once. Test children override it afterwards."""

import os
from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
_FAKE_STORES = """
import os, sys, types
sys.path.insert(0, os.getcwd())
import keyring.core
from keyring.backends import null
class Native(null.Keyring):
    priority = 5
    def unexpected(self, *args):
        raise AssertionError("used native store")
    get_password = set_password = delete_password = unexpected
for module, cls in (("Windows", "WinVaultKeyring"), ("macOS", "Keyring")):
    fake = types.ModuleType("keyring.backends." + module)
    setattr(fake, cls, Native)
    sys.modules[fake.__name__] = fake
sys.platform = sys.argv[1]
"""


def _child(tmp_path, platform, code):
    env = dict(os.environ, TTMT_CONFIG_DIR=str(tmp_path / "app"), HOME=str(tmp_path),
               XDG_CONFIG_HOME=str(tmp_path), LOCALAPPDATA=str(tmp_path),
               PYTHON_KEYRING_BACKEND="keyring.backends.null.Keyring")
    result = subprocess.run([sys.executable, "-I", "-c", _FAKE_STORES + code, platform],
                            cwd=ROOT, env=env, capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
def test_render_store_stays_in_memory_when_the_app_imports(tmp_path, platform):
    _child(tmp_path, platform, """
from scripts.toon_render import MemoryKeyring
backend = MemoryKeyring.install()
from utils.credentials_manager import CredentialsManager
assert keyring.core.get_keyring() is backend
keyring.set_password("sample", "account", "marker")
assert backend.store == {("sample", "account"): "marker"}
assert keyring.get_password("sample", "account") == "marker"
""")


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
def test_child_rigs_keep_null_store_through_app_import(tmp_path, platform):
    _child(tmp_path, platform, """
from scripts.rig_keyring import install_null_keyring
install_null_keyring()
from utils.credentials_manager import CredentialsManager
assert type(keyring.core.get_keyring()) is null.Keyring
""")


@pytest.mark.parametrize("path,entry", [
    ("scripts/standin_app_main.py", "main"),
    ("scripts/input_release_win32_check.py", "role_app"),
    ("scripts/standin_win32_check.py", "role_app"),
    ("scripts/launchpad_lifetime_probe.py", "run"),
    ("tests/test_launchpad_window_lifecycle.py", "_SURVIVAL_SCRIPT"),
])
def test_child_selects_test_store_before_window_start(path, entry):
    import ast
    module = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    if entry == "_SURVIVAL_SCRIPT":
        script = next(node.value.value for node in module.body if isinstance(node, ast.Assign)
                      and getattr(node.targets[0], "id", "") == entry)
        body = ast.parse(script)
    else:
        body = next(node for node in module.body if isinstance(node, ast.FunctionDef)
                    and node.name == entry)
    calls = [node for node in ast.walk(body) if isinstance(node, ast.Call)]
    select = [node.lineno for node in calls if getattr(node.func, "id", "") == "install_null_keyring"]
    start = [node.lineno for node in calls if getattr(node.func, "id", "") == "QApplication"
             or getattr(node.func, "attr", "") == "run_path"]
    assert len(select) == 1 and select[0] < min(start)
