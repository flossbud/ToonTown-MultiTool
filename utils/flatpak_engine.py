"""Flatpak --self-check-web only. Inspect the renderer that loaded our page."""
from configparser import ConfigParser
import os
from pathlib import Path

_VERSIONS = ("6.12.1", "6.12.1", "6.12.1", "6.140.0", "140.0.7339.264", "157.0.8103.50")
_DISABLED = (b"--no-sandbox", b"--disable-seccomp-filter-sandbox", b"--disable-namespace-sandbox")


def _mapped_qt(process, qt):
    libraries = set()
    for line in (process / "maps").read_text().splitlines():
        fields = line.split(maxsplit=5)
        if len(fields) != 6:
            continue
        path = Path(fields[-1])
        if path.name.startswith("libQt6") and ".so" in path.name:
            if path.parent != qt / "lib" or path.name.endswith(" (deleted)"):
                raise RuntimeError("Qt library outside the installed wheel")
            libraries.add(path.name.split(".so")[0])
    if not {"libQt6Core", "libQt6WebEngineCore"} <= libraries:
        raise RuntimeError("Missing Qt mappings")


def _status(process):
    tokens = (process / "cmdline").read_bytes().split(b"\0")
    if any(arg.partition(b"=")[0] in _DISABLED for arg in tokens):
        raise RuntimeError("Chromium sandbox disabled")
    return dict(line.split(":\t", 1) for line in (process / "status").read_text().splitlines()
                if ":\t" in line)


def check(pid, qt, prefix, proc, info, uid):
    metadata = ConfigParser(interpolation=None)
    metadata.read(info)
    runtime = metadata.get("Application", "runtime", fallback="").removeprefix("runtime/")
    if (runtime != "org.kde.Platform/x86_64/6.12" or
            metadata.get("Application", "name", fallback="") != "io.github.flossbud.ToonTownMultiTool"):
        raise RuntimeError("Unexpected Flatpak runtime or application")
    if not uid or pid <= 0 or os.environ.get("QTWEBENGINE_DISABLE_SANDBOX") or any(
            flag.decode() in os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "") for flag in _DISABLED):
        raise RuntimeError("Expected an unprivileged sandboxed renderer")
    parent, renderer = proc / "self", proc / str(pid)
    helper = qt / "libexec/QtWebEngineProcess"
    if (not qt.is_relative_to(prefix) or not helper.is_file()
            or helper.resolve() != helper or (renderer / "exe").readlink() != helper):
        raise RuntimeError("Renderer is not the packaged helper")
    _mapped_qt(parent, qt)
    _mapped_qt(renderer, qt)
    # The outer Flatpak already filters syscalls. Seccomp=2 on its own
    # proves nothing about the browser's additional isolation.
    outer, inner = _status(parent), _status(renderer)
    if (inner.get("NoNewPrivs") != "1" or inner.get("Seccomp") != "2"
            or "Seccomp_filters" not in outer or "Seccomp_filters" not in inner
            or int(inner["Seccomp_filters"]) <= int(outer["Seccomp_filters"])):
        raise RuntimeError("No evidence of an additional renderer filter")
    # Flatpak forbids new user namespaces to every app (setup_seccomp in its
    # flatpak-run.c), so Chromium cannot give a page its own PID and network
    # namespace here: it logs "No usable sandbox!" and goes on with the filter
    # above alone. Report which it was. Never claim the second wall.
    own = [name for name in ("pid", "net") if
           (parent / "ns" / name).readlink() != (renderer / "ns" / name).readlink()]
    return (f"runtime={runtime} helper={helper} "
            f"filters={outer['Seccomp_filters']}->{inner['Seccomp_filters']} "
            f"own-namespaces={','.join(own) or 'none'}")


def verify(pid):
    import PySide6
    import shiboken6
    from PySide6 import QtCore, QtWebEngineCore as core

    def text(value):
        return value if isinstance(value, str) else bytes(value).decode("ascii")

    observed = (PySide6.__version__, shiboken6.__version__, QtCore.qVersion(),
                text(core.qWebEngineVersion()), text(core.qWebEngineChromiumVersion()),
                text(core.qWebEngineChromiumSecurityPatchVersion()))
    if observed != _VERSIONS:
        raise RuntimeError(f"Unexpected Flatpak engine {observed}")
    qt = (Path(PySide6.__file__).parent / "Qt").resolve()
    for module in (PySide6, shiboken6, QtCore, core):
        if not Path(module.__file__).resolve().is_relative_to(qt.parent.parent):
            raise RuntimeError("Mixed Python bindings")
    evidence = check(pid, qt, Path("/app"), Path("/proc"), Path("/.flatpak-info"), os.geteuid())
    print(f"[Flatpak] renderer verified {evidence} Qt={observed[2]} WebEngine={observed[3]} "
          f"Chromium={observed[4]} patch={observed[5]}", flush=True)
