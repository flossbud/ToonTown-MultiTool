"""Mac buttons are GUI-thread slots and use the desktop URL handler only."""
import ast
import inspect
import sys
import textwrap
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QDesktopServices

from utils import macos_permissions as permissions
from utils.widgets.update_dialog import UpdateDialog


@pytest.fixture
def calls(monkeypatch):
    urls = []
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr("subprocess.Popen", lambda *a, **k: pytest.fail("child"))
    monkeypatch.setattr("webbrowser.open", lambda *a, **k: pytest.fail("browser"))
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: urls.append(url.toString()) or False)
    return urls


@pytest.mark.parametrize("perm", ["input_monitoring", "accessibility"])
def test_permission_falls_back_once_and_stops(calls, perm):
    permissions.open_settings(perm)
    assert calls == [permissions.settings_url(perm), permissions.SETTINGS_PRIVACY_ROOT]


def test_permission_stops_after_success(calls, monkeypatch):
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: calls.append(url.toString()) or True)
    permissions.open_settings("accessibility")
    assert calls == [permissions.settings_url("accessibility")]


def test_release_uses_desktop_only_for_a_web_link(calls):
    for url in ("file:///tmp/not-a-release", "https://example.org/news?v=1#x"):
        UpdateDialog._open_release_url(SimpleNamespace(_release={"html_url": url}))
    assert calls == ["https://example.org/news?v=1#x"]


def test_no_process_or_browser_call_on_mac_button_paths():
    for slot in (permissions.open_settings, UpdateDialog._open_release_url):
        tree = ast.parse(textwrap.dedent(inspect.getsource(slot)))
        for node in ast.walk(tree):
            if isinstance(node, ast.If) and ast.unparse(node.test) == "sys.platform == 'darwin'":
                node.orelse = []
        assert not any(isinstance(n, ast.Name) and n.id in
                       {"Popen", "subprocess", "webbrowser"} for n in ast.walk(tree))
