"""Only typed COM calls may cross to the desktop shell."""

import ast
from pathlib import Path
import sys
import types
from unittest.mock import Mock

import pytest

from utils.game_start import _Win32Api


ROOT = Path(__file__).resolve().parents[1]


def _unsafe_shell_calls(code):
    # The implicit import can happen inside pythoncom, with no reference
    # to the generated client in our own source.
    tree = ast.parse(code)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [n.name for n in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [f"{node.module}.{n.name}" for n in node.names]
        elif isinstance(node, ast.Attribute):
            names = [node.attr]
        elif isinstance(node, ast.Name):
            names = [node.id]
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            names = [node.value]
        else:
            continue
        if any(name.startswith("win32com.client") or name.split(".")[-1] in
               ("Invoke", "VT_VARIANT") for name in names):
            yield node.lineno
    # VT_VARIANT is 12, including an array or by-reference parameter.
    for method in ast.walk(tree):
        if isinstance(method, ast.FunctionDef) and method.name == "shell_open":
            for node in ast.walk(method):
                if (isinstance(node, ast.Constant) and isinstance(node.value, int)
                        and node.value & 0xFFF == 12):
                    yield node.lineno


@pytest.mark.parametrize("operation", [
    "shell.Invoke(5, 0, 1, True, target)",
    "invoke = shell.Invoke",
    "getattr(shell, 'Invoke')(5, 0, 1, True, target)",
    "argument = (pythoncom.VT_VARIANT, 1)",
    "from pythoncom import VT_VARIANT as parameter",
    "shell.InvokeTypes(5, 0, 1, result, ((12, 1),), target)",
    "shell.InvokeTypes(5, 0, 1, result, ((0x400c, 2),), target)",
])
def test_source_guard_refuses_implicit_client_loading(operation):
    source = "def shell_open(self, target):\n    " + operation
    assert list(_unsafe_shell_calls(source))


def test_no_generated_com_client_in_the_app():
    paths = [ROOT / "main.py", ROOT / "rollcall_main.py"]
    for folder in ("utils", "services", "tabs", "packaging"):
        paths.extend((ROOT / folder).rglob("*.py"))
    violations = []
    for path in paths:
        code = path.read_text(encoding="utf-8")
        if not any(word in code for word in ("win32com", "Invoke", "VT_VARIANT", "shell_open")):
            continue
        violations.extend((path.name, line) for line in _unsafe_shell_calls(code))
    assert not violations


@pytest.mark.parametrize("found", [True, False])
def test_shell_open_uses_typed_calls_and_ignores_the_player_cache(tmp_path, monkeypatch, found):
    # A client import would read the user's generated-wrapper cache. Use
    # plain bytes in its place, never a pickle or a live Explorer window.
    cache = tmp_path / "gen_py" / ("%d.%d" % sys.version_info[:2]) / "dicts.dat"
    cache.parent.mkdir(parents=True)
    cache.write_bytes(b"untouched")
    monkeypatch.setenv("TEMP", str(tmp_path))
    package = tmp_path / "win32com"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "client.py").write_text(
        f"assert open({str(cache)!r}, 'rb').read() == b'untouched'\n"
        "raise AssertionError('client read the player cache')\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    for name in ("win32com", "win32com.client"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    shell = types.SimpleNamespace(IID_IShellBrowser="shell-browser")
    monkeypatch.setitem(sys.modules, "win32com.shell", types.SimpleNamespace(shell=shell))
    monkeypatch.setitem(sys.modules, "pywintypes", types.SimpleNamespace(IID=str))
    com = types.SimpleNamespace(
        CoInitialize=Mock(), CoCreateInstance=Mock(), CLSCTX_LOCAL_SERVER=4,
        IID_IDispatch="dispatch", IID_IServiceProvider="provider",
        PARAMFLAG_FIN=1, PARAMFLAG_FOUT=2, DISPATCH_METHOD=1, DISPATCH_PROPERTYGET=2,
        VT_EMPTY=0, VT_I4=3, VT_BSTR=8, VT_DISPATCH=9, VT_VOID=24, VT_BYREF=0x4000,
    )
    monkeypatch.setitem(sys.modules, "pythoncom", com)
    windows = com.CoCreateInstance.return_value
    windows.GetIDsOfNames.return_value = 22
    desktop = Mock()
    windows.InvokeTypes.return_value = (desktop if found else None, 17)
    provider = desktop.QueryInterface.return_value
    view = provider.QueryService.return_value.QueryActiveShellView.return_value
    background = view.GetItemObject.return_value
    background.GetIDsOfNames.return_value = 23
    application = background.InvokeTypes.return_value
    application.GetIDsOfNames.return_value = 24
    target = "https://example.invalid/?a=1&b=two"
    if not found:
        with pytest.raises(OSError, match="no desktop shell window"):
            _Win32Api.shell_open(None, target)
        desktop.QueryInterface.assert_not_called()
        return
    _Win32Api.shell_open(None, target)
    com.CoCreateInstance.assert_called_once_with(
        "{9BA05972-F6A8-11CF-A442-00A0C90A8F39}", None, 4, "dispatch")
    windows.GetIDsOfNames.assert_called_once_with("FindWindowSW")
    windows.InvokeTypes.assert_called_once_with(
        22, 0, 1, (9, 0), ((3, 1), (0, 1), (3, 1), (0x4003, 2), (3, 1)),
        0, None, 8, 0, 1)
    desktop.QueryInterface.assert_called_once_with("provider")
    provider.QueryService.assert_called_once_with(
        "{4C96BE40-915C-11CF-99D3-00AA004AE837}", "shell-browser")
    view.GetItemObject.assert_called_once_with(0, "dispatch")
    background.GetIDsOfNames.assert_called_once_with("Application")
    background.InvokeTypes.assert_called_once_with(23, 0, 2, (9, 0), ())
    application.GetIDsOfNames.assert_called_once_with("ShellExecute")
    application.InvokeTypes.assert_called_once_with(
        24, 0, 1, (24, 0), ((8, 1), (8, 1), (8, 1), (8, 1), (3, 1)),
        target, "", "", "open", 1)
