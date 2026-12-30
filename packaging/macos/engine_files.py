"""Keep only the Mac modules and plugins we use and their native dependencies."""
from __future__ import annotations

from pathlib import Path
import json
import os
import shutil
import sys

from payload_census import (FLOORS, SDK, SYSTEM, VERSIONS, _provider, check_links,
                            images, system_check)

# Include the binding dependencies of WebEngineWidgets, not just direct imports.
MODULES = ("Core Gui Widgets Network Svg PrintSupport WebEngineCore WebEngineWidgets "
           "WebChannel Positioning Qml Quick QuickWidgets OpenGL DBus").split()
PLUGINS = ("platforms", "styles", "imageformats", "iconengines", "platforminputcontexts",
           "networkinformation", "tls")
WEB_CORE = "PySide6/Qt/lib/QtWebEngineCore.framework/Versions/A"
HELPER = WEB_CORE + "/Helpers/QtWebEngineProcess.app/Contents/MacOS/QtWebEngineProcess"


def _omit_data(directory, names):
    # These files are copied after the PyInstaller spec runs. Apply its
    # browser data exclusions here too. Qt's own .qm files stay per engine.
    if Path(directory).name == "qtwebengine_locales":
        return set(names) - {"en-US.pak"}
    return {n for n in names if n in {"_CodeSignature", "qtwebengine_devtools_resources.pak"}
            or n.endswith((".debug.pak", ".debug.bin"))}


def _check_browser_data(code):
    resources = code / WEB_CORE / "Resources"
    # Compare every file. On Linux --self-check-web still passes without
    # en-US.pak or either scaled pack, so nothing later would notice.
    expected = {"Info.plist", "PrivacyInfo.xcprivacy", "icudtl.dat", "qtwebengine_resources.pak",
                "qtwebengine_resources_100p.pak", "qtwebengine_resources_200p.pak",
                "qtwebengine_locales/en-US.pak",
                "v8_context_snapshot.arm64.bin", "v8_context_snapshot.x86_64.bin"}
    kept = {p.relative_to(resources).as_posix() for p in resources.rglob("*") if p.is_file()}
    if kept != expected:
        raise ValueError(f"Unexpected WebEngine resources in {code.name}: {sorted(kept ^ expected)}")


def select(files):
    pending = ["shiboken6/Shiboken.abi3.so", HELPER] + [
        f"PySide6/Qt{module}.abi3.so" for module in MODULES]
    prefixes = tuple(f"PySide6/Qt/plugins/{group}/" for group in PLUGINS)
    pending.extend(path for path in files if path.startswith(prefixes))
    selected = {}
    while pending:
        path = pending.pop()
        if path in selected:
            continue
        selected[path] = files[path]
        for obj in files[path].values():
            for lib in obj.libraries:
                if not lib.startswith(SYSTEM):
                    pending.append(_provider(path, lib, obj, files))
    return selected


def copy_payload(source, contents, name, selected):
    # PyInstaller splits data from code in Contents. Keep that convention
    # for Python modules and Qt translations. Frameworks own their Resources.
    code = contents / "Frameworks" / "Engines" / name
    data = contents / "Resources" / "Engines" / name
    code.mkdir(parents=True)
    data.mkdir(parents=True)
    for package in ("PySide6", "shiboken6"):
        (data / package).mkdir()
        for py in (source / package).glob("*.py"):
            shutil.copy2(py, data / package / py.name)
        if not (data / package / "__init__.py").is_file():
            raise ValueError(f"missing {package} in {name}")
    # In particular support.deprecated implements Qt's enum operators.
    for py in (source / "PySide6/support").rglob("*.py"):
        target = data / py.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(py, target)
    if not (data / "PySide6/support/deprecated.py").is_file():
        raise ValueError("missing PySide enum support")
    shutil.copytree(source / "PySide6/Qt/translations", data / "PySide6/Qt/translations",
                    ignore=_omit_data)
    for path in sorted(data.rglob("*")):
        if path.is_file():
            link = code / path.relative_to(data)
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(os.path.relpath(path, link.parent))
    frameworks = set()
    for path in selected:
        if ".framework/" in path:
            frameworks.add(path.split(".framework/")[0] + ".framework")
            continue
        target = code / path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / path, target)
    for framework in sorted(frameworks):
        # The wheels flatten framework symlinks. Restore Versions/Current
        # and top-level links rather than shipping two browser helpers.
        root = code / framework
        version = root / "Versions/A"
        shutil.copytree(source / framework / "Versions/A", version, ignore=_omit_data)
        (root / "Versions/Current").symlink_to("A")
        for entry in version.iterdir():
            (root / entry.name).symlink_to("Versions/Current/" + entry.name)
    (code / HELPER).chmod(0o755)
    _check_browser_data(code)
    paths = sorted(p.relative_to(code).as_posix() for p in code.rglob("*")
                   if p.is_file() or p.is_symlink() and not p.is_dir())
    (code / "payload.files").symlink_to(os.path.relpath(data / "payload.files", code))

    write_sizes(code, paths)


def write_sizes(code, paths):
    sizes = {path: (code / path).stat().st_size for path in paths}
    (code / "payload.files").write_text(json.dumps(sizes), encoding="utf-8")


def signed_sizes(contents):
    # codesign changes the lengths of Mach-O files. Refresh exactly the
    # original inventory after signing nested code, before sealing Resources.
    for name in VERSIONS:
        code = contents / "Frameworks/Engines" / name
        paths = json.loads((code / "payload.files").read_text(encoding="utf-8"))
        write_sizes(code, paths)


def verify_archive(contents):
    from PyInstaller.archive.readers import CArchiveReader
    archive = CArchiveReader(str(contents / "MacOS/ToonTownMultiTool"))
    if "rthook_engine" not in archive.toc or any("pyi_rth_pyside" in key.lower() for key in archive.toc):
        raise ValueError("unexpected runtime hooks in the launcher")
    modules = archive.open_embedded_archive("PYZ.pyz").toc
    if any(key.split(".")[0] in ("PySide6", "shiboken6") for key in modules):
        raise ValueError("the shared archive contains a Qt binding")


def assemble(contents, intake, sdks):
    verify_archive(contents)
    shared = images(contents)
    if any("PySide6" in path or "shiboken6" in path for path in shared):
        raise ValueError("Qt leaked into the shared tree")
    system_check(shared, "shared", sdks)
    check_links(shared, shared, sdks, "shared")
    for name in VERSIONS:
        source = intake / name
        stock = images(source)
        system_check(stock, name, sdks, stock=True)
        selected = select(stock)
        check_links(selected, shared, sdks, name)
        copy_payload(source, contents, name, selected)
        final = images(contents / "Frameworks/Engines" / name)
        if final.keys() != selected.keys():
            raise ValueError(f"unexpected files in {name}: {final.keys() ^ selected.keys()}")
        system_check(final, name, sdks)
        check_links(final, shared, sdks, name)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--signed-sizes"]:
        signed_sizes(Path(sys.argv[2]))
        sys.exit(0)
    app, wheels, sdk_dir = map(Path, sys.argv[1:])
    assemble(app / "Contents", wheels, {v: SDK(sdk_dir / f"MacOSX{v}.sdk") for v in FLOORS.values()})
