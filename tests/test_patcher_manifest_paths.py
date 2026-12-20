"""The patchers write only inside the game folder.

A manifest names the files to check and replace. A name that is absolute (a
leading slash or backslash, a drive letter) or that leaves the game folder
once normalised (``..``) is refused: the patch fails, nothing is read or
written, and the game does not start.
"""
from __future__ import annotations

import os

import pytest

OUTSIDE = ["../evil.dll", "..\\evil.dll", "sub/../../evil.dll", "/etc/evil",
           "\\Windows\\evil.dll", "C:\\Windows\\evil.dll", "c:/evil", ".."]
INSIDE = [("phase_3.mf", "phase_3.mf"), ("sub/dir/x.bin", os.path.join("sub", "dir", "x.bin")),
          ("sub\\x.bin", os.path.join("sub", "x.bin")), ("sub/../x.bin", "x.bin")]


@pytest.mark.parametrize("name", OUTSIDE)
def test_ttr_refuses_a_name_outside_the_game_folder(tmp_path, name):
    import services.ttr_patcher as p
    manifest = {name: {"hash": "0" * 40}}
    with pytest.raises(ValueError, match="outside the game folder"):
        p.select_stale(manifest, str(tmp_path))


@pytest.mark.parametrize("name,rel", INSIDE)
def test_ttr_keeps_names_inside_the_game_folder(tmp_path, name, rel):
    import services.ttr_patcher as p
    stale = p.select_stale({name: {"hash": "0" * 40}}, str(tmp_path))
    assert [n for n, _ in stale] == [name]
    assert p.game_file_path(str(tmp_path), name) == os.path.join(str(tmp_path), rel)


def test_ttr_patch_fails_and_writes_nothing_for_a_name_outside(service_job, tmp_path, monkeypatch, qapp):
    import services.ttr_patcher as p
    p._verified_manifests.clear()
    entry = {"hash": "0" * 40}
    monkeypatch.setattr(p, "fetch_manifest", lambda: {"../evil.dll": entry})
    monkeypatch.setattr(p, "resolve_mirror", lambda: "https://mirror.invalid/")
    placed = []
    monkeypatch.setattr(p, "fetch_verified", lambda e, m: b"x")
    monkeypatch.setattr(p, "place_file", lambda data, dest: placed.append(dest))
    patcher = service_job(p.TTRPatcher)
    failed = []
    patcher.failed.connect(failed.append)
    patcher.verify_and_patch(str(tmp_path / "game"))
    from PySide6.QtCore import QCoreApplication
    import time
    deadline = time.time() + 3
    while not failed and time.time() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.02)
    assert failed and "outside the game folder" in failed[0]
    assert placed == []


@pytest.mark.parametrize("name", OUTSIDE)
def test_clash_refuses_a_name_outside_the_game_folder(tmp_path, name):
    import services.cc_patcher as p
    with pytest.raises(ValueError, match="outside the game folder"):
        p.select_stale([{"filePath": name, "sha1": "0" * 40}], str(tmp_path))


@pytest.mark.parametrize("name,rel", INSIDE)
def test_clash_keeps_names_inside_the_game_folder(tmp_path, name, rel, monkeypatch):
    import services.cc_patcher as p
    monkeypatch.setattr(p, "in_flatpak", lambda: False)
    assert p._local_path(str(tmp_path), name) == os.path.join(str(tmp_path), rel)
    assert len(p.select_stale([{"filePath": name, "sha1": "0" * 40}], str(tmp_path))) == 1


@pytest.mark.parametrize("name", [
    "sub/D:x.dll", "sub\\D:\\x.dll", "nested/sub/file:stream",
    "sub/./other:thing", "sub/c:other/../real.dll",
])
def test_neither_patcher_accepts_a_colon_in_any_component(monkeypatch, name):
    import ntpath
    from types import SimpleNamespace
    from services import cc_patcher, ttr_patcher

    root = r"C:\Games\Install"
    # Exercise both the host path implementation and Windows joins on any OS.
    for path_module in (os.path, ntpath):
        monkeypatch.setattr(ttr_patcher, "os", SimpleNamespace(path=path_module))
        for destination in (ttr_patcher.game_file_path, cc_patcher._local_path):
            with pytest.raises(ValueError, match="outside the game folder"):
                destination(root, name)
            assert destination(root, "sub/game.dll") == path_module.join(root, "sub", "game.dll")
