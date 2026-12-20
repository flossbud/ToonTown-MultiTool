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
