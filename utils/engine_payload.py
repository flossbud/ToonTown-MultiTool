"""Browser selection before the first Qt import. No environment override.

The Mac runtime hook is the single caller of activate(). Both the ghost
process and the app use the same executable. The file and version checks
detect packaging mistakes, including a partially copied application.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import stat
import sys

_VERSIONS = {
    "legacy": ("6.9.3", "6.9.3", "130.0.6723.192", "140.0.7339.207"),
    "current": ("6.12.1", "6.140.0", "140.0.7339.264", "157.0.8103.50"),
}
_MINIMUM = "MultiTool needs macOS 12.1 or later. Update macOS 12 to its latest version."
_INCOMPLETE = "MultiTool couldn’t load its browser components. Please reinstall MultiTool."
_HELPER = ("PySide6/Qt/lib/QtWebEngineCore.framework/Versions/A/Helpers/"
           "QtWebEngineProcess.app/Contents/MacOS/QtWebEngineProcess")
_selected = None
_observed = ""


class UnsupportedSystem(ValueError):
    pass


def choose(args):
    # Product-version APIs may report 10.16 in compatibility mode. Use
    # the running kernel even for a direct launch of Contents/MacOS/...
    try:
        release = os.uname().release
        if not isinstance(release, str) or not re.fullmatch(r"[0-9]+\.[0-9]+(?:\.[0-9]+)?", release):
            raise UnsupportedSystem
        version = tuple(map(int, release.split(".")[:2]))
    except (AttributeError, ValueError, OSError) as exc:
        raise UnsupportedSystem from exc
    if version < (21, 2):
        raise UnsupportedSystem
    current = version >= (23, 4)
    # Only these two complete CI command lines may change the choice.
    if (len(args) == 2 and args[0] in ("--self-check", "--self-check-web")
            and args[1].startswith("--engine-payload=")):
        name = args[1].partition("=")[2]
        if name not in _VERSIONS:
            raise ValueError("unknown engine")
        if name == "current" and not current:
            raise UnsupportedSystem
        return name
    return "current" if current else "legacy"


def _text(value):
    return value if isinstance(value, str) else bytes(value).decode("ascii")


def stamp(name, qt, core):
    observed = (qt, _text(core.qWebEngineVersion()), _text(core.qWebEngineChromiumVersion()),
                _text(core.qWebEngineChromiumSecurityPatchVersion()))
    if observed != _VERSIONS[name]:
        raise RuntimeError("unexpected browser component version")
    return f"payload={name} Qt={qt} WebEngine={observed[1]} Chromium={observed[2]} patch={observed[3]}"


def verify(name, folder=None):
    import PySide6
    import shiboken6
    from PySide6 import QtCore, QtWebEngineCore, QtWebEngineWidgets

    if folder is not None:
        for module in (PySide6, shiboken6, QtCore, QtWebEngineCore, QtWebEngineWidgets):
            if not Path(module.__file__).absolute().is_relative_to(folder):
                raise RuntimeError("mixed browser modules")
        # Check the actual loaded Qt prefix too. The Python package and
        # the framework can come from different trees.
        prefix = QtCore.QLibraryInfo.path(QtCore.QLibraryInfo.LibraryPath.PrefixPath)
        if not Path(prefix).resolve().is_relative_to(folder.resolve()):
            raise RuntimeError("unexpected Qt prefix")
    if PySide6.__version__ != _VERSIONS[name][0] or shiboken6.__version__ != _VERSIONS[name][0]:
        raise RuntimeError("unexpected Python binding version")
    return stamp(name, QtCore.qVersion(), QtWebEngineCore)


def _alert(message):
    from AppKit import NSAlert, NSApplication
    NSApplication.sharedApplication()
    alert = NSAlert.alloc().init()
    alert.setMessageText_(message)
    alert.addButtonWithTitle_("OK")
    alert.runModal()


def _complete(path, size):
    # An existing but truncated image can crash the loader before Python
    # gets a chance to handle ImportError. Check lengths before any import.
    info = path.stat()
    return stat.S_ISREG(info.st_mode) and info.st_size == size


def activate(args, base):
    global _selected, _observed
    checking = args[:1] in (["--self-check"], ["--self-check-web"])
    reason = ""
    try:
        name = choose(args)
        folder = Path(base) / "Engines" / name
        files = json.loads((folder / "payload.files").read_text(encoding="utf-8"))
        if not files or any(not _complete(folder / path, size) for path, size in files.items()):
            raise RuntimeError("incomplete engine")
        sys.path.insert(0, str(folder))
        _observed = verify(name, folder)
        _selected = name
        return
    except UnsupportedSystem:
        message = _MINIMUM
    except Exception as exc:
        message = _INCOMPLETE
        reason = f"{type(exc).__name__}: {exc}"
    if sys.stderr is not None:
        print(message, file=sys.stderr, flush=True)
        if checking and reason:
            print(f"[Startup] engine: {reason}", file=sys.stderr, flush=True)
    try:
        # A build machine has nobody to press OK: the job would only hang.
        if not checking:
            _alert(message)
    finally:
        raise SystemExit(1)


def legacy_notice_needed():
    return (sys.platform == "darwin" and _selected == "legacy"
            and os.environ.get("TTMT_SELF_CHECK") != "1")


def description():
    """Version proof for packaged checks and normal engine stamps."""
    if getattr(sys, "frozen", False):
        if sys.platform == "darwin":
            if not _observed:
                raise RuntimeError("missing Mac engine selection")
            return _observed
        if sys.platform == "win32":
            return verify("current")
    return ""


def check_renderer(pid):
    if _selected is None:
        return
    # Only the web self-check has a running renderer to inspect. Get its
    # actual executable from the kernel, independent of Qt's search path.
    import ctypes
    lib = ctypes.CDLL("/usr/lib/libproc.dylib")
    path = lib.proc_pidpath
    path.argtypes = (ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32)
    path.restype = ctypes.c_int
    buf = ctypes.create_string_buffer(4096)
    if pid <= 0 or path(pid, buf, len(buf)) <= 0:
        raise RuntimeError("no running WebEngine renderer")
    exe = Path(os.fsdecode(buf.value)).resolve()
    expected = Path(sys._MEIPASS) / "Engines" / _selected / _HELPER
    if exe != expected.resolve():
        raise RuntimeError("renderer from wrong engine")
    print(f"[WebPanels] renderer={exe}", flush=True)


def check_panel_teardown():
    """Use a real Cocoa panel on the mounted DMG, without showing a site."""
    if _selected is None:
        return
    import objc
    import shiboken6
    from PySide6.QtCore import QEvent, QObject, Qt
    from PySide6.QtGui import QPlatformSurfaceEvent
    from PySide6.QtWidgets import QWidget
    from utils.overlay.macos_backend import MacOSOverlayBackend, _libobjc

    backend = MacOSOverlayBackend()
    panel = QWidget(None, Qt.Tool | Qt.FramelessWindowHint)
    panel.winId()
    native = backend._nswindow(panel)
    if native is None:
        raise RuntimeError("missing native panel")
    pointer = objc.pyobjc_id(native)
    restored = []

    class Observer(QObject):
        def eventFilter(self, obj, event):
            if (event.type() == QEvent.PlatformSurface
                    and event.surfaceEventType() == QPlatformSurfaceEvent.SurfaceAboutToBeDestroyed):
                restored.append(_libobjc().object_getClassName(pointer))
            return False

    observer = Observer()
    # Qt visits filters in reverse installation order. Inspect immediately
    # after the real teardown filter and before Cocoa frees the object.
    panel.windowHandle().installEventFilter(observer)
    if not backend._free_panel(panel, native):
        raise RuntimeError("could not prepare native panel")
    del native
    shiboken6.delete(panel)
    if restored != [b"QNSPanel"]:
        raise RuntimeError("native panel class was not restored")
    print("[WebPanels] panel teardown OK", flush=True)
