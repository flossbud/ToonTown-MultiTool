# -*- mode: python ; coding: utf-8 -*-

import sys
from pathlib import Path


datas = [
    ('assets', 'assets'),
    ('tools/wine_input_bridge/TTMTWineInputBridge.cs', 'tools/wine_input_bridge'),
]

runtime_hooks = ["packaging/rthook_startup_environment.py"]
if sys.platform == "darwin":
    runtime_hooks.append('packaging/macos/rthook_engine.py')
    # Package the two source strings as constants in executable code.
    # System Python must never load either module from loose bundle data.
    root = Path(SPECPATH)
    sources = tuple((root / name).read_text(encoding="utf-8") for name in (
        "scripts/macos_inject_helper.py", "utils/macos_mouse_delivery.py"))
    hook = Path(workpath) / "rthook_mouse_sources.py"
    hook.write_text("import sys\nsys._ttmt_mouse_sources = " + ascii(sources) + "\n")
    runtime_hooks.append(str(hook))

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=datas,
    # No stock PySide runtime hook on Mac. Shiboken needs xxsubtype on
    # CPython 3.12 even when no Python-level import is visible to Analysis.
    hiddenimports=(['xxsubtype', 'inspect'] if sys.platform == 'darwin' else []) + [
        'pynput.keyboard._xorg',
        'pynput.mouse._xorg',
        'pynput._util.xorg',
        'pynput._util.xorg_keysyms',
        'pynput.keyboard._win32',
        'pynput.mouse._win32',
        'pynput._util.win32',
        'pynput._util.win32_vks',
        'pynput.keyboard._darwin',
        'pynput.mouse._darwin',
        'pynput._util.darwin',
        'pynput._util.darwin_vks',
        'pynput.keyboard._uinput',
        'pynput._util.uinput',
        'keyring.backends.kwallet',
        'keyring.backends.libsecret',
        'keyring.backends.SecretService',
        'keyring.backends.chainer',
        'certifi',
        'secretstorage',
        'jeepney',
        'jeepney.io',
        'jeepney.io.blocking',
        'jeepney.bus_messages',
        'jeepney.wrappers',
        'utils.kwallet_jeepney',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=runtime_hooks,
    # Neither bindings nor the stock PySide runtime hook belong in shared code.
    excludes=['PySide6', 'shiboken6'] if sys.platform == 'darwin' else [],
    noarchive=False,
    optimize=0,
)
# --- Qt WebEngine, the web panels' browser engine -----------------------------
# utils/webpanels/engine_qt.py imports QtWebEngineCore and QtWebEngineWidgets,
# and PyInstaller's hooks then collect far more than a QWebEngineView loads:
# the whole QML tree with every Qt library its plugins link (Quick 3D, Charts,
# Multimedia, Quick Controls, ...), the engine's 53 language packs and its
# developer tools. The app shows widgets only, never opens devtools, and
# Chromium falls back to en-US for its own few strings (context menu, error
# page). What the engine itself links is kept: Core, Gui, Widgets, Network,
# DBus, OpenGL, Qml, QmlModels, QmlMeta, QmlWorkerScript, Quick, QuickWidgets,
# WebChannel, Positioning, PrintSupport, WebEngineCore and WebEngineWidgets.
# Nothing a build without the engine already carries is on the list (Qt's
# virtual keyboard, for one, is linked by an input plugin).
# Measured on Linux with Qt 6.8.3 (2026-12-06, one-file binary): 93 MB
# without the engine, 242 MB with everything the hooks collect, 195 MB with
# this list applied; both sites load in the trimmed build under a German
# locale.
# TTMT_WEB_ENGINE_FULL=1 keeps everything, for telling a trimming mistake
# from an engine problem. main.py --self-check-web is the oracle for the
# result.
import os as _os
import re as _re

_WEB_UNUSED = _re.compile(
    r"""^PySide6[/\\](?:.*[/\\])?(?:
          (?:lib)?Qt6?(?:
              3D\w* | Charts\w* | DataVisualization\w* | Graphs\w* | Labs\w+
            | Location | Multimedia\w* | PdfQuick | PositioningQuick | QmlCore
            | QmlLocalStorage | QmlNetwork | QmlXmlListModel | Quick3D\w*
            | QuickControls2\w* | QuickDialogs2\w* | QuickEffects | QuickLayouts
            | QuickParticles | QuickShapes\w* | QuickTemplates2 | QuickTest
            | QuickTimeline\w* | QuickVectorImage\w* | RemoteObjects\w*
            | Scxml\w* | Sensors\w* | SerialPort | ShaderTools | SpatialAudio
            | StateMachine\w* | Test | TextToSpeech
            | WaylandCompositor\w* | WebChannelQuick | WebEngineQuick\w*
            | WebSockets | WebView\w*
          )(?=[./\\]|$)
        | qml[/\\]
        | plugins[/\\]qmltooling[/\\]
        | plugins[/\\]position[/\\]\w*nmea   # wants SerialPort
        | qtwebengine_locales[/\\](?!en-US\.pak$)[^/\\]+$
        | qtwebengine_devtools_resources(?:\.debug)?\.pak$
        | [^/\\]*\.debug\.(?:pak|bin)$
        )""",
    _re.VERBOSE,
)


# libgbm belongs to the host's graphics stack, like libGL, libEGL and libdrm,
# which PyInstaller already leaves to the host: Mesa's drivers only work with
# their own libgbm, and the build container's copy (Debian 11) also wants
# libwayland-server, which a system without it then cannot satisfy - the
# engine failed to import on a bare Fedora 45 for exactly that. Every Mesa
# EGL package brings the host's own.
_HOST_GRAPHICS = _re.compile(r"^libgbm\.so(?:\.\d+)*$")


def _without_unused_web_engine_files(toc, label):
    if _os.environ.get("TTMT_WEB_ENGINE_FULL") == "1":
        return toc
    kept, dropped, size = [], 0, 0
    for entry in toc:
        # On macOS every collected framework also gets a top-level link
        # (QtCharts -> PySide6/Qt/lib/QtCharts.framework/...): a link to a
        # file left out goes with it, or codesign refuses the bundle.
        link_to_unused = (len(entry) > 2 and entry[2] == "SYMLINK"
                          and _WEB_UNUSED.search(str(entry[1])))
        if (_WEB_UNUSED.search(entry[0]) or link_to_unused
                or _HOST_GRAPHICS.match(entry[0])):
            dropped += 1
            try:
                size += _os.path.getsize(entry[1])
            except OSError:
                pass
        else:
            kept.append(entry)
    print(f"[spec] web engine trim: {label}: left out {dropped} files, "
          f"{size / 1048576:.1f} MB")
    return kept


a.binaries = _without_unused_web_engine_files(a.binaries, "binaries")
a.datas = _without_unused_web_engine_files(a.datas, "datas")

if sys.platform == "linux":
    # AlmaLinux 9 libraries can require a newer CPU than the bootloader.
    # Use the host stack, including its NSS plugins and graphics drivers.
    # Qt, ICU and libpython come from the venv and standalone Python.
    # The xcb helpers stay bundled, as in every AppImage so far: without
    # libxcb-cursor Qt opens no window at all, and stock Ubuntu 22.04 and
    # 24.04 desktops do not have it.
    XCB_HELPERS = [f"libxcb-{name}.so*" for name in ("cursor", "icccm", "image", "keysyms", "render-util", "util")]
    a.exclude_system_libraries(XCB_HELPERS)
    # PyInstaller's exclusion also has exceptions, and misses /opt/rh.
    python_roots = (Path(sys.prefix).resolve(), Path(sys.base_prefix).resolve())
    for dest, src, kind in a.binaries:
        if (kind != "SYMLINK" and not any(Path(dest).match(name) for name in XCB_HELPERS)
                and not any(Path(src).resolve().is_relative_to(root) for root in python_roots)):
            raise ValueError(f"Unexpected native library outside Python installations: {dest}")


pyz = PYZ(a.pure)

if sys.platform == "win32":
    # Windows: onedir + no UPX. Onefile extracts ~100MB of Qt DLLs to %TEMP%
    # on every launch, and Defender rescans every UPX-packed .pyd. Onedir
    # keeps the binaries on disk next to the .exe so the per-launch extraction
    # cost disappears and Defender only scans new files once.
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name='ToonTownMultiTool',
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
        icon='assets/ToonTownMultiTool.ico',
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        upx_exclude=[],
        name='ToonTownMultiTool',
    )
elif sys.platform == "darwin":
    # macOS: a .app BUNDLE (onedir inside). The universal2 fat merge + ad-hoc
    # signing happen in CI AFTER this build (packaging/macos/*). Bundle metadata
    # comes from the build env (TTMT_VERSION / TTMT_BUILD_NUMBER / TTMT_LSMINVER)
    # plus the flavor (TTMT_BETA) so stable/beta get distinct id + name.
    import os
    sys.path.insert(0, SPECPATH)
    from utils.build_flavor import is_beta, bundle_id

    _beta = is_beta()
    _app_name = "ToonTown MultiTool Beta" if _beta else "ToonTown MultiTool"
    _ver = os.environ.get("TTMT_VERSION", "0.0.0")
    _build = os.environ.get("TTMT_BUILD_NUMBER", "0")
    _minver = os.environ.get("TTMT_LSMINVER", "12.1")
    _icns = os.path.join("assets", "ToonTownMultiTool.icns")
    if not os.path.exists(_icns):
        _icns = None   # fall back to the generic icon if the .icns is missing
                       # (regenerate via scripts/build_icons.py on macOS)

    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name='ToonTownMultiTool',
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
        icon=_icns,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        upx_exclude=[],
        name='ToonTownMultiTool',
    )
    app = BUNDLE(
        coll,
        name=f"{_app_name}.app",
        icon=_icns,
        bundle_identifier=bundle_id(),
        version=_ver,
        info_plist={
            'CFBundleName': _app_name,
            'CFBundleDisplayName': _app_name,
            'CFBundleShortVersionString': _ver,
            'CFBundleVersion': _build,
            'LSMinimumSystemVersion': _minver,
            'NSHighResolutionCapable': True,
            'LSUIElement': False,
            'NSInputMonitoringUsageDescription':
                'ToonTown MultiTool forwards your keystrokes and clicks to your '
                'background toons.',
        },
    )
else:
    # Linux: onefile. AppImage packaging expects a single binary at
    # dist/ToonTownMultiTool, and the per-launch extraction cost is a
    # non-issue without Defender-style real-time scanning.
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name='ToonTownMultiTool',
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=True,
        upx_exclude=[],
        runtime_tmpdir=None,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
        icon='assets/ToonTownMultiTool.ico',
    )
