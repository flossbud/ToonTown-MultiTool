"""The classic window's downloads (.deb, Flatpak, the Windows installer)
go through the one checked door, update_download.fetch, into a folder made
for that run.

Before, they had their own download: a known file name in the shared temp
folder (/tmp/<name> on Linux, which another user can make first) and a
size within 1 %, no hash (area 2 findings 4 and 5).
"""
from __future__ import annotations

import hashlib
import os
import stat
import sys
from unittest.mock import MagicMock

import pytest

from utils.install_method import InstallMethod
from utils.update_runner import UpdateRunner

PREFIX = "https://github.com/flossbud/ToonTown-MultiTool/releases/download/"
BYTES = b"the real package " * 64


def _asset(name="ToonTownMultiTool-v2.4.0.deb", data=BYTES, digest=None):
    return {"name": name, "browser_download_url": PREFIX + "v2.4.0/" + name,
            "size": len(data),
            "digest": "sha256:" + (digest or hashlib.sha256(data).hexdigest())}


class _Resp:
    status_code = 200

    def __init__(self, data):
        self._data = data
        self.headers = {"Content-Length": str(len(data))}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def raise_for_status(self):
        pass

    def iter_content(self, chunk_size=1):
        for i in range(0, len(self._data), chunk_size):
            yield self._data[i:i + chunk_size]


@pytest.fixture
def served(monkeypatch):
    """requests.get answers BYTES (or what the test sets) for any address."""
    box = {"data": BYTES, "asked": []}

    def get(url, *a, **k):
        box["asked"].append(url)
        return _Resp(box["data"])

    monkeypatch.setattr("requests.get", get)
    monkeypatch.setattr("utils.update_level.elevated", lambda: False)
    return box


@pytest.fixture
def base(tmp_path):
    """A temp folder of the test's own (conftest keeps a home in tmp_path)."""
    folder = tmp_path / "base"
    folder.mkdir()
    return folder


def test_a_download_lands_in_a_new_private_folder_of_its_own(served, base):
    runner = UpdateRunner(None)
    first = runner._download_asset(_asset(), out_dir=str(base))
    second = runner._download_asset(_asset(), out_dir=str(base))
    assert first and second
    for path in (first, second):
        folder = os.path.dirname(path)
        assert os.path.dirname(folder) == str(base)
        assert os.path.basename(folder).startswith("ttmt-update-")
        assert open(path, "rb").read() == BYTES
        if sys.platform != "win32":
            assert stat.S_IMODE(os.stat(folder).st_mode) == 0o700
    assert os.path.dirname(first) != os.path.dirname(second)


def test_a_file_planted_under_the_known_name_is_neither_used_nor_touched(served, base):
    name = "ToonTownMultiTool-v2.4.0.deb"
    planted = base / name
    planted.write_bytes(b"x" * len(BYTES))                     # the right size
    (base / (name + ".part")).write_bytes(b"y" * (len(BYTES) - 1))
    path = UpdateRunner(None)._download_asset(_asset(name), out_dir=str(base))
    assert path and open(path, "rb").read() == BYTES
    assert planted.read_bytes() == b"x" * len(BYTES)


def test_bytes_that_do_not_match_the_release_are_refused_and_leave_nothing(served, base):
    served["data"] = b"another package! " * 64                  # same size, other bytes
    assert UpdateRunner(None)._download_asset(_asset(), out_dir=str(base)) is None
    assert os.listdir(base) == []


def test_another_address_is_refused_without_a_folder_or_the_network(served, base):
    asset = dict(_asset(), browser_download_url="http://127.0.0.1:8000/evil.deb")
    assert UpdateRunner(None)._download_asset(asset, out_dir=str(base)) is None
    assert os.listdir(base) == [] and served["asked"] == []


@pytest.mark.parametrize("method,name", [(InstallMethod.DEB, "ToonTownMultiTool-v2.4.0.deb"),
                                         (InstallMethod.FLATPAK, "ToonTownMultiTool-v2.4.0.flatpak")])
def test_the_run_folder_goes_when_the_install_command_ends(served, monkeypatch, base,
                                                           method, name):
    monkeypatch.setattr("utils.install_method.detect", lambda: method)
    monkeypatch.setattr("utils.host_spawn.in_flatpak", lambda: True)
    monkeypatch.setattr("utils.host_spawn.host_visible_cache_dir", lambda n: str(base))
    monkeypatch.setattr("utils.update_runner.flatpak_install_scope", lambda: "--user")
    monkeypatch.setattr("tempfile.tempdir", str(base))
    ran = []
    monkeypatch.setattr("utils.update_runner.run_in_terminal",
                        lambda cmd, on_exit: ran.append((cmd, on_exit)) or True)
    runner = UpdateRunner(MagicMock())
    monkeypatch.setattr(runner, "_restart_app", lambda: None)
    runner.run_update({"tag_name": "v2.4.0", "assets": [_asset(name)]})
    (cmd, on_exit), = ran
    path = cmd[-1]
    assert os.path.isfile(path) and os.path.basename(os.path.dirname(path)).startswith("ttmt-update-")
    on_exit(0)
    assert not os.path.exists(os.path.dirname(path))
