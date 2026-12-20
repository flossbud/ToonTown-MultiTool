"""Select the native store before any app keyring read, including migration."""

import os
from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("platform,available", [
    ("win32", True), ("darwin", True), ("win32", False), ("darwin", False),
    ("linux", True),
])
def test_player_config_is_only_consulted_on_linux(tmp_path, platform, available):
    # The same harmless configuration is a positive control on Linux.
    # Importing this test module just selects an empty, in-memory store.
    (tmp_path / "test_store.py").write_text("from keyring.backends.null import Keyring\n")
    for folder in ("Python Keyring", "python_keyring"):
        config = tmp_path / folder / "keyringrc.cfg"
        config.parent.mkdir()
        config.write_text(f"[backend]\nkeyring-path={tmp_path}\ndefault-keyring=test_store.Keyring\n",
                          encoding="utf-8")
    env = dict(os.environ, TTMT_CONFIG_DIR=str(tmp_path / "app"), HOME=str(tmp_path),
               XDG_CONFIG_HOME=str(tmp_path), LOCALAPPDATA=str(tmp_path))
    env.pop("PYTHON_KEYRING_BACKEND", None)
    code = """
import os, sys, types
sys.path.insert(0, os.getcwd())
reads = []
def watch(event, args):
    if event == 'open' and str(args[0]).endswith('keyringrc.cfg'):
        reads.append(event)
sys.addaudithook(watch)
import keyring
assert not reads and "test_store" not in sys.modules
from keyring.backends import fail, null
class WindowsStore(null.Keyring):
    priority = 5
class MacStore(null.Keyring):
    priority = 5
for name, attr, backend in [("Windows", "WinVaultKeyring", WindowsStore),
                            ("macOS", "Keyring", MacStore)]:
    mod = types.ModuleType("keyring.backends." + name)
    setattr(mod, attr, backend)
    sys.modules[mod.__name__] = mod if sys.argv[2] == "True" else None
sys.platform = sys.argv[1]
from utils.credentials_manager import CredentialsManager
CredentialsManager._init_macos_vault = lambda self: None
manager = CredentialsManager()
selected = keyring.get_keyring()
if sys.platform == "linux":
    assert reads and "test_store" in sys.modules and type(selected) is null.Keyring
else:
    assert "test_store" not in sys.modules and not reads
    expected = WindowsStore if sys.platform == "win32" else MacStore
    assert type(selected) is (expected if sys.argv[2] == "True" else fail.Keyring)
    enumerations = []
    keyring.backend.get_all_keyring = lambda: enumerations.append(1) or []
    assert manager._available_explicit_backends() == [selected]
    manager.get_backend_diagnostics()
    assert not enumerations
"""
    result = subprocess.run([sys.executable, "-I", "-c", code, platform, str(available)],
                            cwd=ROOT, env=env, capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr
