"""A MultiTool that runs as administrator runs no update (utils/update_level):
every door refuses, the new version is still shown with one line and no key
that downloads or installs, and nothing is written to or deleted from the
download folder. The audit's proof C3: state ready, file swapped,
restart_now ran the swapped bytes. A level that cannot be read counts as
elevated."""
from __future__ import annotations

import ast
import inspect
import json
import os
import sys
import textwrap

import pytest

from utils import update_download, update_flow, update_level
from utils.install_method import InstallMethod
from utils.settings_keys import UPDATE_PENDING_INSTALL

from tests.test_update_flow import Downloader, Settings, _info  # noqa: F401

DIGEST = "sha256:" + "ab" * 32


def _release(tag="v0.8.0-alpha.2"):
    info = _info(tag)
    info["assets"][0]["digest"] = DIGEST
    return info


@pytest.fixture
def elevated(monkeypatch):
    """This process reads as administrator (game_start.running_elevated)."""
    monkeypatch.setattr("utils.game_start.running_elevated", lambda *a, **k: True)


@pytest.fixture
def downloads(tmp_path, monkeypatch):
    """The download folder, with three files a normal program put there."""
    d = tmp_path / "ttmt-update"
    d.mkdir()
    for name in ("ToonTownMultiTool-Setup-v0.8.0-alpha.2.exe", "a.part", "other.txt"):
        (d / name).write_bytes(b"x" * 10)
    monkeypatch.setattr(update_download, "download_dir", lambda: str(d))
    return d


def _names(d):
    return sorted(os.listdir(d))


def _flow(qapp, **kwargs):
    settings = Settings()
    downloader = Downloader()
    windows = []

    def start_window(path, *, app_pid, from_version, sha256=""):
        windows.append(path)
        return True

    flow = update_flow.UpdateFlow(
        settings, install_method=InstallMethod.WINDOWS_INSTALLER, local_tag="v0.8.0-alpha.1",
        downloader=downloader, start_update_window=start_window, **kwargs)
    flow.settings, flow.downloader, flow.windows = settings, downloader, windows
    return flow


# ── the sheet ────────────────────────────────────────────────────────────

def test_the_new_version_is_shown_with_one_line_and_no_key_that_installs(
        qapp, elevated, downloads):
    before = _names(downloads)
    flow = _flow(qapp)
    flow.on_update_available(_release())
    view = flow.view()
    assert flow.state == update_flow.OFFER
    assert "v0.8.0-alpha.2" in view.micro
    assert view.body == update_level.SHEET_LINE
    actions = {a[1] for a in (view.primary, view.secondary, view.link) if a}
    assert not actions & {"update_now", "try_again", "restart_now", "next_launch"}
    assert flow.asset is None and not flow.managed()
    assert _names(downloads) == before


def test_a_normal_copy_still_offers_the_update(qapp, downloads, monkeypatch):
    monkeypatch.setattr("utils.game_start.running_elevated", lambda *a, **k: False)
    flow = _flow(qapp)
    flow.on_update_available(_release())
    assert flow.view().primary == ("Update now", "update_now")


def test_an_unreadable_level_counts_as_elevated(qapp, downloads, monkeypatch):
    """game_start.running_elevated answers True when the token cannot be read;
    the flow asks it, never a cached False."""
    import utils.game_start as gs

    class Broken:
        def own_facts(self):
            raise OSError("no token")

    monkeypatch.setattr(gs.sys, "platform", "win32")
    monkeypatch.setattr(gs, "_Win32Api", Broken)
    assert update_level.elevated() is True


# ── every door ───────────────────────────────────────────────────────────

def test_update_now_and_try_again_download_nothing(qapp, elevated, downloads):
    flow = _flow(qapp)
    flow.on_update_available(_release())
    flow.update_now()
    flow.state, flow.asset = update_flow.FAILED, _release()["assets"][0]
    flow.try_again()
    assert flow.downloader.started == []


def test_restart_now_starts_nothing_even_with_a_file_ready(qapp, elevated, downloads):
    """Proof C3's door: a ready state and a file in the folder."""
    flow = _flow(qapp)
    flow.on_update_available(_release())
    for state in (update_flow.READY, update_flow.FAILED):
        flow.state = state
        flow.installer_path = str(downloads / "ToonTownMultiTool-Setup-v0.8.0-alpha.2.exe")
        flow.restart_now()
    assert flow.windows == []


def test_next_launch_records_nothing(qapp, elevated, downloads):
    flow = _flow(qapp)
    flow.on_update_available(_release())
    flow.state, flow.installer_path = update_flow.READY, str(downloads / "x.exe")
    flow.next_launch()
    assert flow.settings.get(UPDATE_PENDING_INSTALL) is None


def test_no_update_and_skip_delete_nothing(qapp, elevated, downloads):
    before = _names(downloads)
    flow = _flow(qapp)
    flow.on_no_update()
    flow.on_update_available(_release())
    flow.skip()
    update_flow.discard_downloads()
    update_download.discard(_release()["assets"][0])
    assert _names(downloads) == before


def test_the_download_itself_refuses(elevated, downloads, monkeypatch):
    import requests

    def no_network(*a, **k):
        raise AssertionError("no request may be made")

    monkeypatch.setattr(requests, "get", no_network)
    path, reason = update_download.fetch(_release()["assets"][0])
    assert (path, reason) == (None, update_download.REASON_ELEVATED)


def test_the_update_window_is_not_started(elevated, tmp_path):
    from utils.rollcall import handoff
    setup = tmp_path / "Setup.exe"
    setup.write_bytes(b"MZ")
    started = []
    assert handoff.start_update_window(str(setup), app_pid=1, from_version="v1",
                                       popen=started.append) is False
    assert started == []


def test_the_classic_window_downloads_and_runs_nothing(elevated, monkeypatch):
    import requests
    import subprocess

    from utils.update_runner import UpdateRunner
    monkeypatch.setattr(requests, "get", lambda *a, **k: pytest.fail("a request"))
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("a start"))
    monkeypatch.setattr("utils.install_method.detect", lambda: InstallMethod.WINDOWS_INSTALLER)
    runner = UpdateRunner(object())
    failed = []
    runner.failed.connect(failed.append)
    runner.run_update(_release())
    runner._handle_windows(_release())
    assert runner._download_asset(_release()["assets"][0]) is None
    assert failed == []


def test_the_classic_dialog_shows_the_line_and_no_update_key(qapp):
    from PySide6.QtWidgets import QLabel, QPushButton

    from utils.widgets.update_dialog import UpdateDialog
    dlg = UpdateDialog(_release(), local_version_string="0.8.0-alpha.1", elevated=True)
    keys = [b.text() for b in dlg.findChildren(QPushButton)]
    texts = [lab.text() for lab in dlg.findChildren(QLabel)]
    assert "Update now" not in keys
    assert update_level.SHEET_LINE in texts
    normal = UpdateDialog(_release(), local_version_string="0.8.0-alpha.1")
    assert "Update now" in [b.text() for b in normal.findChildren(QPushButton)]


def test_the_waiting_update_at_start_is_left(elevated, downloads):
    settings = Settings()
    settings.set(UPDATE_PENDING_INSTALL, json.dumps({"tag": "v0.8.0-alpha.2"}))
    started = []
    before = _names(downloads)
    assert update_flow.install_pending_at_startup(
        settings, local_tag="v0.8.0-alpha.1",
        start_update_window=lambda *a, **k: started.append(1)) is False
    assert started == [] and _names(downloads) == before


# ── from the source: no door without the check ───────────────────────────

def _first_statement(fn):
    src = textwrap.dedent(inspect.getsource(fn))
    body = ast.parse(src).body[0].body
    if (body and isinstance(body[0], ast.Expr)
            and isinstance(getattr(body[0], "value", None), ast.Constant)
            and isinstance(body[0].value.value, str)):
        body = body[1:]                        # the docstring
    return body[0]


def _is_guard(stmt) -> bool:
    """``if update_level.refused(...): return ...`` (or a bare refused)."""
    if not isinstance(stmt, ast.If) or not isinstance(stmt.body[0], ast.Return):
        return False
    call = stmt.test
    return (isinstance(call, ast.Call)
            and getattr(call.func, "attr", getattr(call.func, "id", "")) == "refused")


def _doors():
    from utils.rollcall import handoff
    from utils.update_runner import UpdateRunner
    return {
        "update_download.fetch": update_download.fetch,
        "update_download.discard": update_download.discard,
        "update_download.remove_set_aside": update_download.remove_set_aside,
        "update_flow.discard_downloads": update_flow.discard_downloads,
        "handoff.start_update_window": handoff.start_update_window,
        "UpdateRunner.run_update": UpdateRunner.run_update,
        "UpdateRunner._handle_windows": UpdateRunner._handle_windows,
        "UpdateRunner._download_asset": UpdateRunner._download_asset,
    }


@pytest.mark.parametrize("name", sorted(_doors()))
def test_each_door_starts_with_the_level_check(name):
    assert _is_guard(_first_statement(_doors()[name])), name


# (module, function) calls that delete, write, start or fetch.
_EFFECTS = {("os", "unlink"), ("os", "remove"), ("os", "replace"), ("os", "rename"),
            ("os", "startfile"), ("shutil", "rmtree"), ("subprocess", "Popen"),
            ("subprocess", "run"), ("requests", "get"), ("http", "get"),
            ("P", "remove")}


def _effects(node) -> set:
    found = set()
    for n in ast.walk(node):
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) \
                and (f.value.id, f.attr) in _EFFECTS:
            found.add(f"{f.value.id}.{f.attr}")
        if isinstance(f, ast.Name) and f.id == "popen":
            found.add("popen")
        if isinstance(f, ast.Name) and f.id == "open" and any(
                isinstance(a, ast.Constant) and isinstance(a.value, str) and a.value[:1] in "wa"
                for a in list(n.args[1:]) + [k.value for k in n.keywords if k.arg == "mode"]):
            found.add("open-for-writing")
        if isinstance(f, ast.Name) and f.id == "open" and any(
                isinstance(a, ast.Name) and a.id == "mode" for a in n.args[1:]):
            found.add("open-for-writing")
    return found


def _body(f):
    b = f.body
    if b and isinstance(b[0], ast.Expr) and isinstance(b[0].value, ast.Constant) \
            and isinstance(b[0].value.value, str):
        b = b[1:]
    return b


@pytest.mark.parametrize("module", ["utils.update_download", "utils.update_flow",
                                    "utils.rollcall.handoff", "utils.update_runner"])
def test_what_writes_deletes_starts_or_fetches_is_behind_a_door(module):
    """Every function of these modules that deletes, writes, starts or
    fetches is a door (the level check first), or is used only by such
    functions of its own module (a call, or a default argument), and by no
    other module of the app."""
    import importlib
    import subprocess
    mod = importlib.import_module(module)
    tree = ast.parse(inspect.getsource(mod))
    funcs = {n.name: n for n in ast.walk(tree)
             if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    guarded = {n for n, f in funcs.items() if _body(f) and _is_guard(_body(f)[0])}
    users = {n: set() for n in funcs}
    for name, f in funcs.items():
        for c in ast.walk(f):
            ref = c.id if isinstance(c, ast.Name) else c.attr if isinstance(c, ast.Attribute) else None
            if ref in users and ref != name:
                users[ref].add(name)

    def covered(name, seen=()):
        if name in guarded:
            return True
        if not users[name] or name in seen:
            return False
        return all(covered(u, seen + (name,)) for u in users[name])

    path = module.replace(".", "/") + ".py"
    bad = []
    for name, f in funcs.items():
        if not _effects(f) or covered(name):
            continue
        bad.append((name, sorted(_effects(f)), sorted(users[name])))
    assert bad == [], bad
    # The helpers that only the doors use are not called from elsewhere.
    for name, f in funcs.items():
        if not _effects(f) or name in guarded or not name.startswith("_"):
            continue
        short = module.rsplit(".", 1)[1]
        pattern = rf"\b{short}\.{name}\b|from {module.replace('.', '[.]')} import .*\b{name}\b"
        hits = subprocess.run(["git", "grep", "-l", "-E", pattern, "--", "*.py", ":!tests"],
                              capture_output=True, text=True).stdout.split()
        assert [h for h in hits if h != path] == [], (name, hits)


@pytest.mark.parametrize("how", ["raises", "cannot-import"])
def test_a_level_read_that_fails_in_any_way_counts_as_elevated(monkeypatch, how):
    """update_level.elevated() has its own guard (S11.5): never an exception,
    True on any failure."""
    from utils import update_level
    if how == "raises":
        def boom():
            raise OSError("token")
        monkeypatch.setattr("utils.game_start.running_elevated", boom)
    else:
        monkeypatch.setitem(sys.modules, "utils.game_start", None)
    assert update_level.elevated() is True
