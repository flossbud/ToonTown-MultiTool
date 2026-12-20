"""Opt-in lab probe for Qt wrapper finalization and signal wiring.

Install after importing Qt, before starting the test workers. Records only
code locations, types and thread names. No object repr, callback arguments,
source text or absolute paths. Never installed by the product.
"""
from __future__ import annotations

import os
import sys
import threading
import types


def _location(frame):
    code = frame.f_code
    return (f"{os.path.basename(code.co_filename)}:{frame.f_lineno}:"
            f"{getattr(code, 'co_qualname', code.co_name)}")


def _record(kind, cls):
    frame = sys._getframe(2)
    stack = []
    while frame is not None:
        stack.append(_location(frame))
        frame = frame.f_back
    name = threading.current_thread().name
    line = f"[QtThreads] {kind} {cls} thread={name!r} stack={' <- '.join(stack)}\n"
    os.write(2, line.encode('utf-8', 'backslashreplace'))


def install():
    if os.environ.get("TTMT_QOBJECT_TRACE") != "1":
        return
    import shiboken6
    from PySide6.QtCore import QObject, SignalInstance

    if getattr(SignalInstance.connect, "_ttmt_trace", False):
        return
    if hasattr(QObject, "__del__"):
        raise RuntimeError("Unexpected QObject finalizer, refusing to replace it")

    gui = threading.main_thread().ident
    original = SignalInstance.connect

    def finalize(obj):
        if threading.get_ident() == gui or sys.is_finalizing():
            return
        cls = type(obj)
        if (cls.__module__ in ("main", "__main__")
                or cls.__module__.startswith(("tabs.", "services.", "utils."))):
            if shiboken6.isValid(obj) and shiboken6.ownedByPython(obj):
                _record("finalize", f"{cls.__module__}.{cls.__qualname__}")

    def connect(signal, *args, **kwargs):
        if threading.get_ident() != gui:
            slot = args[0] if args else kwargs.get("slot")
            # PySide exposes no sender on SignalInstance. Identify the
            # receiver for methods and the callback class otherwise.
            method = isinstance(slot, (types.MethodType, types.BuiltinMethodType))
            cls = type(slot.__self__) if method else type(slot)
            kind = "signal" if isinstance(slot, SignalInstance) else "connect"
            _record(kind, f"{cls.__module__}.{cls.__qualname__}")
        return original(signal, *args, **kwargs)

    connect._ttmt_trace = True
    QObject.__del__ = finalize
    SignalInstance.connect = connect
    os.write(2, b"[QtThreads] watching off-GUI finalizers and connects\n")
