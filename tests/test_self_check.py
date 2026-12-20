import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_self_check_exits_zero():
    """`python main.py --self-check` must import every module, build the
    main window, and exit 0 on a supported interpreter."""
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    result = subprocess.run(
        [sys.executable, "main.py", "--self-check"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, (
        f"--self-check failed (exit {result.returncode})\n"
        f"STDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )
    assert "[GC] collector on the GUI thread: 1/10/300 s, no freeze" in result.stdout


def test_platform_only_modules_excludes_linux_only_modules_off_linux():
    """utils.kwallet_jeepney and utils.xlib_backend both do unguarded
    top-level imports of Linux-only libraries (jeepney/D-Bus and Xlib), so
    the self-check import sweep must skip them on Windows and macOS."""
    from main import _platform_only_modules

    for mod in ("utils.kwallet_jeepney", "utils.xlib_backend"):
        assert mod in _platform_only_modules("win32")
        assert mod in _platform_only_modules("darwin")
        assert mod not in _platform_only_modules("linux")


def test_platform_only_modules_excludes_win32_backend_off_windows():
    """The pre-existing win32_backend exclusion must survive the refactor."""
    from main import _platform_only_modules

    assert "utils.win32_backend" in _platform_only_modules("linux")
    assert "utils.win32_backend" in _platform_only_modules("darwin")
    assert "utils.win32_backend" not in _platform_only_modules("win32")


def test_platform_only_modules_excludes_the_rollcall_windows_calls_off_windows():
    from main import _platform_only_modules

    assert "utils.rollcall.winplat" in _platform_only_modules("linux")
    assert "utils.rollcall.winplat" in _platform_only_modules("darwin")
    assert "utils.rollcall.winplat" not in _platform_only_modules("win32")


def test_frozen_windows_checks_the_reader_even_when_no_restart_would_be_offered(monkeypatch, capsys):
    from contextlib import contextmanager
    from types import SimpleNamespace
    from unittest.mock import Mock

    import main
    from utils.win32_install_protection import Object, WindowsFiles

    program_files = r"C:\Program Files"
    portable = r"D:\portable"
    monkeypatch.setattr(main, "sys", SimpleNamespace(
        platform="win32", frozen=True, executable=portable + r"\ToonTownMultiTool.exe",
        stdout=sys.stdout, stderr=sys.stderr, argv=[]))
    monkeypatch.setitem(sys.modules, "win32com.shell", SimpleNamespace(
        shell=SimpleNamespace(SHGetFolderPath=lambda hwnd, folder, token, flags: program_files),
        shellcon=SimpleNamespace(CSIDL_PROGRAM_FILES=38)))
    monkeypatch.setenv("TTMT_SELF_CHECK", "1")
    for name in ("_import_all_modules", "QApplication", "gui_gc", "SettingsManager",
                 "apply_theme", "resolve_theme", "_main_window_class", "app_name"):
        monkeypatch.setattr(main, name, Mock())

    reads = []
    failure = None

    @contextmanager
    def inspect(path):
        reads.append(path)
        if failure and path == failure:
            raise ModuleNotFoundError("missing native dependency")
        # A successful read of a user-owned portable folder is enough.
        yield Object(path, 16, "S-1-5-21-1-2-3-1000", [])

    monkeypatch.setattr(WindowsFiles, "inspect", staticmethod(inspect))
    assert main._run_self_check() == 0
    assert reads == ["C:\\", program_files, portable]
    assert "[Elevation] Windows install reader OK" in capsys.readouterr().out

    for failure in list(reads):
        assert main._run_self_check() == 1
        captured = capsys.readouterr()
        assert "ModuleNotFoundError" in captured.err
        assert "self-check OK" not in captured.out
