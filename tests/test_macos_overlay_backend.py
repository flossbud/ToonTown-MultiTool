"""Offscreen unit suite for the macOS overlay backend.

Live NSWindow glue is validated on the real Mac against the probe ledger
(docs/superpowers/specs/2026-07-03-macos-overlay-probe-ledger.md); these tests
pin the platform-independent logic: availability gating (the cocoa-QPA law),
the factory branch + TTMT_OVERLAY_MACOS kill switch, the dpr=1.0 logical
region contract, the WM_WINDOW_TYPE -> NSWindow level mapping, the arbiter
invalidate semantics (native-window recreation), the cocoa panel realization
of OverlaySurface, and the darwin dismiss-capture dispatch.

Everything runs under the offscreen QPA, where is_available() is False by
construction - the same property that keeps every Float UI gate off in CI.
"""
import sys

import pytest
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QPainterPath, QRegion
from PySide6.QtWidgets import QWidget

from utils.overlay.backend import (
    NoOpOverlayBackend,
    get_overlay_backend,
)
from utils.overlay.cluster_controller import ClusterOverlayController
from utils.overlay.cursor_arbiter import CursorRegionArbiter
from utils.overlay.macos_backend import (
    CLUSTER_WINDOW_LEVEL,
    PANEL_WINDOW_LEVEL,
    MacOSOverlayBackend,
)


# ---------------------------------------------------------------------------
# Availability gating
# ---------------------------------------------------------------------------

def test_backend_unavailable_off_darwin(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert MacOSOverlayBackend().is_available() is False


def test_backend_unavailable_under_offscreen_qpa(qapp, monkeypatch):
    """The load-bearing cocoa law: sys.platform=='darwin' is NOT enough -
    under the offscreen QPA winId() is not an NSView and every gate must
    stay off."""
    monkeypatch.setattr(sys, "platform", "darwin")
    assert qapp.platformName() != "cocoa"  # offscreen in tests
    assert MacOSOverlayBackend().is_available() is False


def test_seam_methods_never_raise_when_unavailable(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    b = MacOSOverlayBackend()
    assert b.is_available() is False
    w = object()
    b.set_overlay_hints(w)
    b.set_initial_state(w)
    b.set_above(w)
    b.set_non_activating(w)
    b.set_rep_initial_state(w)
    b.set_skip_close_animation(w)
    b.apply_input_shape(w, QPainterPath(), 2.0)
    b.apply_input_region(w, QRegion())
    b.clear_input_region(w)


def test_wants_taskbar_rep_false():
    assert MacOSOverlayBackend().wants_taskbar_rep() is False


# ---------------------------------------------------------------------------
# Factory branch + kill switch
# ---------------------------------------------------------------------------

def test_get_overlay_backend_macos_kill_switch(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setenv("TTMT_OVERLAY_MACOS", "0")
    assert isinstance(get_overlay_backend(), NoOpOverlayBackend)


def test_get_overlay_backend_macos_branch_available(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.delenv("TTMT_OVERLAY_MACOS", raising=False)
    monkeypatch.setattr(MacOSOverlayBackend, "is_available", lambda self: True)
    assert isinstance(get_overlay_backend(), MacOSOverlayBackend)


def test_get_overlay_backend_macos_falls_back_when_unavailable(qapp, monkeypatch):
    # Offscreen QPA -> is_available False -> factory degrades to NoOp.
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.delenv("TTMT_OVERLAY_MACOS", raising=False)
    assert isinstance(get_overlay_backend(), NoOpOverlayBackend)


# ---------------------------------------------------------------------------
# Input-shape contract: logical regions (dpr deliberately ignored)
# ---------------------------------------------------------------------------

def test_apply_input_shape_polygonizes_at_dpr_1(monkeypatch):
    monkeypatch.setattr(MacOSOverlayBackend, "is_available", lambda self: True)
    b = MacOSOverlayBackend()
    recorded = {}

    import utils.overlay.region as region_mod

    def fake_device_input_region(path, dpr):
        recorded["dpr"] = dpr
        return QRegion(QRect(0, 0, 10, 10))

    monkeypatch.setattr(region_mod, "device_input_region", fake_device_input_region)
    monkeypatch.setattr(
        b, "apply_input_region", lambda w, r: recorded.__setitem__("region", r))

    path = QPainterPath()
    path.addRect(0, 0, 50, 50)
    b.apply_input_shape(object(), path, 2.0)  # a Retina dpr must NOT scale
    assert recorded["dpr"] == 1.0
    assert not recorded["region"].isEmpty()


def test_set_window_opacity_clamps_and_delegates():
    class _Win:
        def __init__(self):
            self.values = []

        def setWindowOpacity(self, v):
            self.values.append(v)

    w = _Win()
    b = MacOSOverlayBackend()
    b.set_window_opacity(w, 0.5)
    b.set_window_opacity(w, -3)
    b.set_window_opacity(w, 7)
    assert w.values == [0.5, 0.0, 1.0]


# ---------------------------------------------------------------------------
# Level mapping (CP4: levels beat raise order)
# ---------------------------------------------------------------------------

def test_level_for_maps_window_type():
    class _Dock:
        WM_WINDOW_TYPE = "_NET_WM_WINDOW_TYPE_DOCK"

    class _Osd:
        WM_WINDOW_TYPE = "_NET_WM_KDE_WINDOW_TYPE_ON_SCREEN_DISPLAY"

    class _Bare:
        pass

    assert MacOSOverlayBackend._level_for(_Dock()) == CLUSTER_WINDOW_LEVEL
    assert MacOSOverlayBackend._level_for(_Osd()) == PANEL_WINDOW_LEVEL
    # No attr -> the DOCK default, same as x11_backend's read.
    assert MacOSOverlayBackend._level_for(_Bare()) == CLUSTER_WINDOW_LEVEL
    assert PANEL_WINDOW_LEVEL > CLUSTER_WINDOW_LEVEL  # the invariant itself


# ---------------------------------------------------------------------------
# Arbiter invalidate (native-window recreation semantics)
# ---------------------------------------------------------------------------

class _Ports:
    def __init__(self):
        self.cursor = (0, 0)
        self.origins = {}
        self.applied = []

    def make(self):
        return CursorRegionArbiter(
            cursor_pos=lambda: self.cursor,
            window_origin=lambda k: self.origins.get(k),
            apply_transparent=lambda k, t: self.applied.append((k, t)),
        )


def _region():
    return QRegion(QRect(10, 10, 100, 100))


def test_invalidate_reapplies_after_native_recreation():
    """A recreated NSWindow resets to the OS default while the cache holds
    the old state; invalidate must force one correcting apply."""
    ports = _Ports()
    arb = ports.make()
    ports.origins["w"] = (0, 0)
    ports.cursor = (500, 500)          # outside -> transparent
    arb.set_region("w", _region())
    assert ports.applied == [("w", True)]
    arb.tick()                          # cache-first: no re-fire
    assert ports.applied == [("w", True)]
    arb.invalidate("w")                 # recreation: cache dropped, re-applied
    assert ports.applied == [("w", True), ("w", True)]


def test_invalidate_empty_region_reapplies_static_transparent():
    ports = _Ports()
    arb = ports.make()
    ports.origins["w"] = (0, 0)
    arb.set_region("w", QRegion())
    assert ports.applied == [("w", True)]
    arb.invalidate("w")
    assert ports.applied == [("w", True), ("w", True)]
    assert arb.needs_polling is False   # still static


def test_invalidate_unknown_key_is_a_noop():
    ports = _Ports()
    arb = ports.make()
    arb.invalidate("never-registered")
    assert ports.applied == []


def test_win32_reexport_is_the_shared_arbiter():
    from utils.overlay.win32_backend import CursorRegionArbiter as ReExported
    assert ReExported is CursorRegionArbiter


# ---------------------------------------------------------------------------
# Surface realization on cocoa (Qt.Tool -> NSPanel)
# ---------------------------------------------------------------------------

def test_surface_panel_realization_on_cocoa(qapp, monkeypatch):
    import utils.overlay.surface as surface_mod
    monkeypatch.setattr(surface_mod, "_use_nonactivating_panel", lambda: True)
    s = surface_mod.OverlaySurface(backend=NoOpOverlayBackend())
    assert (s.windowFlags() & Qt.WindowType_Mask) == Qt.Tool
    s.deleteLater()


def test_surface_stays_plain_window_off_cocoa(qapp, monkeypatch):
    import utils.overlay.surface as surface_mod
    monkeypatch.setattr(surface_mod, "_use_nonactivating_panel", lambda: False)
    s = surface_mod.OverlaySurface(backend=NoOpOverlayBackend())
    assert (s.windowFlags() & Qt.WindowType_Mask) == Qt.Window
    s.deleteLater()


def test_use_nonactivating_panel_false_off_darwin(monkeypatch):
    import utils.overlay.surface as surface_mod
    monkeypatch.setattr(sys, "platform", "linux")
    assert surface_mod._use_nonactivating_panel() is False


def test_use_nonactivating_panel_false_under_offscreen(qapp, monkeypatch):
    import utils.overlay.surface as surface_mod
    monkeypatch.setattr(sys, "platform", "darwin")
    assert surface_mod._use_nonactivating_panel() is False  # offscreen QPA


# ---------------------------------------------------------------------------
# Dismiss-capture dispatch (darwin twin)
# ---------------------------------------------------------------------------

class _RecordingCapture:
    """XRecordCapture-contract stand-in for the dismiss factory."""

    instances: list = []

    def __init__(self, on_event):
        self.on_event = on_event
        self.started = False
        self.stopped = False
        _RecordingCapture.instances.append(self)

    def start(self):
        self.started = True
        return True

    def stop(self):
        self.stopped = True


class _AvailableBackend(NoOpOverlayBackend):
    def is_available(self) -> bool:
        return True


def _controller(qapp, backend):
    return ClusterOverlayController(
        QWidget(),
        backend=backend,
        settings=None,
        surface_factory=lambda: None,
        card_provider=object(),
    )


def test_dismiss_capture_dispatch_picks_macos_twin(qapp, monkeypatch):
    _RecordingCapture.instances.clear()
    monkeypatch.setattr(sys, "platform", "darwin")
    import utils.macos_mouse_capture as mmc
    monkeypatch.setattr(mmc, "MacOSMouseCapture", _RecordingCapture)
    ctrl = _controller(qapp, _AvailableBackend())
    ctrl._start_radial_dismiss_capture()
    assert len(_RecordingCapture.instances) == 1
    assert _RecordingCapture.instances[0].started is True
    ctrl._stop_radial_dismiss_capture()
    assert _RecordingCapture.instances[0].stopped is True


def test_ghost_level_sits_above_the_panel_band():
    """Gloves must draw above EVERY overlay surface: a ghost press can
    activate radial spokes (level 4), so the cursor mirror cannot live in the
    cluster band (live finding 2026-07-04: gloves vanished under the ring at
    the default floating level 3). CP4: level beats order."""
    from utils.overlay.macos_backend import (
        CLUSTER_WINDOW_LEVEL, PANEL_WINDOW_LEVEL, GHOST_WINDOW_LEVEL)
    assert CLUSTER_WINDOW_LEVEL < PANEL_WINDOW_LEVEL < GHOST_WINDOW_LEVEL


def test_harden_overlay_window_accepts_level_override_and_fails_closed():
    """The glove harden call passes level=GHOST_WINDOW_LEVEL; the kwarg must
    be accepted on every platform and fail closed (False, reason) off-cocoa
    rather than raise."""
    from utils.macos_overlay import harden_overlay_window
    ok, reason = harden_overlay_window(object(), level=5)
    assert ok is False
    assert reason


# ---------------------------------------------------------------------------
# A constrain-free panel is QNSPanel again before Qt frees it
#
# AppKit files an observer under the class a window has when it is created and
# removes it through the class the window has when it is freed. A panel still
# on the runtime subclass at that point makes AppKit throw (live crash at quit,
# macOS 26.5, 2026-11-21).
# ---------------------------------------------------------------------------

class _FakeLib:
    """libobjc reduced to the three calls _restore_panel_class makes."""

    def __init__(self, class_names):
        self.names = dict(class_names)        # pointer -> class name
        self.set_calls = []

    def object_getClassName(self, ptr):
        return self.names[ptr]

    def objc_getClass(self, name):
        return 0xBA5E if name == b"QNSPanel" else 0

    def object_setClass(self, ptr, cls):
        self.set_calls.append((ptr, cls))
        self.names[ptr] = b"QNSPanel"


class _FakeNSWindow:
    pass


def _restore_rig(monkeypatch, class_name):
    """A QWindow stand-in whose native window reports *class_name*."""
    import types
    from utils.overlay import macos_backend as mb

    win = _FakeNSWindow()
    view = types.SimpleNamespace(window=lambda: win)
    fake_objc = types.SimpleNamespace(objc_object=lambda c_void_p: view)
    monkeypatch.setitem(sys.modules, "objc", fake_objc)
    lib = _FakeLib({id(win): class_name})
    monkeypatch.setattr(mb, "_libobjc", lambda: lib)
    monkeypatch.setattr(mb, "_objc_ptr", id)
    qwindow = types.SimpleNamespace(winId=lambda: 1234)
    return mb, lib, win, qwindow


def test_restore_puts_a_constrain_free_panel_back_on_qnspanel(monkeypatch):
    mb, lib, win, qwindow = _restore_rig(monkeypatch, b"TTMTConstrainFreePanel")
    monkeypatch.setattr(mb, "_KEY_SESSION_WINDOWS", {id(win)})
    assert mb._restore_panel_class(qwindow) is True
    assert lib.set_calls == [(id(win), 0xBA5E)]
    assert id(win) not in mb._KEY_SESSION_WINDOWS


@pytest.mark.parametrize("name", [b"QNSPanel", b"QNSWindow",
                                  b"NSKVONotifying_TTMTConstrainFreePanel"])
def test_restore_leaves_every_other_class_alone(monkeypatch, name):
    mb, lib, _win, qwindow = _restore_rig(monkeypatch, name)
    assert mb._restore_panel_class(qwindow) is False
    assert lib.set_calls == []


def test_restore_never_raises_without_a_native_window(monkeypatch):
    import types
    from utils.overlay import macos_backend as mb

    def boom():
        raise RuntimeError("no handle")

    assert mb._restore_panel_class(types.SimpleNamespace(winId=boom)) is False


def test_teardown_filter_restores_only_when_the_surface_is_destroyed(qapp, monkeypatch):
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtGui import QWindow
    from utils.overlay import macos_backend as mb

    seen = []
    monkeypatch.setattr(mb, "_restore_panel_class",
                        lambda qwindow: seen.append(qwindow is window))
    filt = mb._make_teardown_filter()
    window = QWindow()
    window.installEventFilter(filt)

    window.create()                            # SurfaceCreated
    QCoreApplication.sendEvent(window, QEvent(QEvent.UpdateRequest))
    qapp.processEvents()
    assert seen == []
    window.destroy()                           # SurfaceAboutToBeDestroyed
    assert seen == [True]


def test_watched_surface_is_restored_when_qt_frees_its_native_window(qapp, monkeypatch):
    """The real path: a surface that is hidden and deleted, as a strip is
    when its toon goes away."""
    from PySide6.QtCore import QCoreApplication, QEvent
    from utils.overlay import macos_backend as mb

    seen = []
    monkeypatch.setattr(mb, "_restore_panel_class",
                        lambda qwindow: seen.append("restored"))
    backend = MacOSOverlayBackend()
    surface = QWidget()
    surface.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint)
    surface.winId()
    backend._watch_teardown(surface)
    backend._watch_teardown(surface)          # a repeat adds nothing
    surface.show()
    qapp.processEvents()
    assert seen == []

    surface.hide()
    surface.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    qapp.processEvents()
    assert seen == ["restored"]


def test_initial_state_watches_only_a_panel_it_swapped(qapp, monkeypatch):
    backend = MacOSOverlayBackend()
    monkeypatch.setattr(backend, "is_available", lambda: True)
    native = type("Native", (), {
        "setLevel_": lambda self, level: None,
        "setCollectionBehavior_": lambda self, bits: None,
        "setHasShadow_": lambda self, on: None})()
    monkeypatch.setattr(backend, "_nswindow", lambda w: native)
    monkeypatch.setattr(backend, "_apply_nonactivating", lambda win: True)
    watched = []
    monkeypatch.setattr(backend, "_watch_teardown", watched.append)
    surface = QWidget()

    monkeypatch.setattr(backend, "_exempt_frame_constrain", lambda win: False)
    backend.set_initial_state(surface)
    assert watched == []

    monkeypatch.setattr(backend, "_exempt_frame_constrain", lambda win: True)
    backend.set_initial_state(surface)
    assert watched == [surface]


def test_watch_teardown_ignores_a_window_without_a_native_handle():
    backend = MacOSOverlayBackend()
    backend._watch_teardown(object())         # no windowHandle(): no error
    assert backend._teardown_filter is None


# -- every swap is watched; the filter outlives a backend; the dealloc backstop --------

def _swapping_backend(monkeypatch):
    backend = MacOSOverlayBackend()
    monkeypatch.setattr(backend, "is_available", lambda: True)
    native = type("Native", (), {
        "setLevel_": lambda self, level: None,
        "setCollectionBehavior_": lambda self, bits: None,
        "setHasShadow_": lambda self, on: None})()
    monkeypatch.setattr(backend, "_nswindow", lambda w: native)
    monkeypatch.setattr(backend, "_apply_nonactivating", lambda win: True)
    monkeypatch.setattr(backend, "_exempt_frame_constrain", lambda win: True)
    return backend


def test_set_above_watches_the_panel_it_swaps(qapp, monkeypatch):
    """set_above swaps a re-created native window onto the runtime class; it
    must install the teardown watch too (it did not: the macOS 27 crash)."""
    backend = _swapping_backend(monkeypatch)
    watched = []
    monkeypatch.setattr(backend, "_watch_teardown", watched.append)
    surface = QWidget()
    backend.set_above(surface)
    assert watched == [surface]


def test_a_recreated_native_window_is_restored_when_freed(qapp, monkeypatch):
    """Qt can replace a widget's QWindow after the first map (it does when a
    web page is put into a shown panel). The new one has no filter until the
    next set_above, which is the call that swaps it."""
    from PySide6.QtCore import QCoreApplication, QEvent
    from utils.overlay import macos_backend as mb

    seen = []
    monkeypatch.setattr(mb, "_restore_panel_class", lambda qwindow: seen.append(qwindow))
    backend = _swapping_backend(monkeypatch)
    surface = QWidget()
    surface.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint)
    surface.winId()
    backend.set_initial_state(surface)
    first = surface.windowHandle()
    first.setProperty("first", True)

    surface.destroy()                          # as QWidget::setParent does for a web page
    surface.create()
    second = surface.windowHandle()
    assert second.property("first") is None    # a new QWindow object, no filter yet
    seen.clear()
    backend.set_above(surface)                 # the per-show call: swap + watch

    surface.hide()
    surface.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    qapp.processEvents()
    assert len(seen) == 1


def test_the_teardown_filter_is_one_object_that_outlives_a_backend(qapp, monkeypatch):
    import gc
    from PySide6.QtCore import QCoreApplication, QEvent
    from utils.overlay import macos_backend as mb

    seen = []
    monkeypatch.setattr(mb, "_restore_panel_class", lambda qwindow: seen.append("restored"))
    surface = QWidget()
    surface.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint)
    surface.winId()
    throwaway = MacOSOverlayBackend()
    throwaway._watch_teardown(surface)
    assert throwaway._teardown_filter is mb._teardown_filter()
    assert MacOSOverlayBackend()._teardown_filter is None      # lazy, per backend
    del throwaway
    gc.collect()

    surface.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    qapp.processEvents()
    assert seen == ["restored"]


class _DeallocLib:
    """libobjc reduced to what _add_dealloc_backstop uses. Objects are ints;
    their class name is kept here."""

    def __init__(self):
        import ctypes
        self.names = {}
        self.base_calls = []
        self.added = None
        self._proto = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p)
        self._base_cb = self._proto(lambda obj, sel: self.base_calls.append((obj, self.names.get(obj))))
        self._base_ptr = ctypes.cast(self._base_cb, ctypes.c_void_p).value

        def class_getMethodImplementation(cls, sel):
            return self._base_ptr
        self.class_getMethodImplementation = class_getMethodImplementation

    def objc_getClass(self, name):
        return {b"QNSPanel": 11}.get(name, 0)

    def sel_registerName(self, name):
        return 22

    def object_getClassName(self, obj):
        return self.names.get(obj, b"?")

    def object_setClass(self, obj, cls):
        self.names[obj] = {11: b"QNSPanel"}[cls]

    def class_addMethod(self, cls, sel, imp, types):
        self.added = (cls, sel, imp.value, types)
        return True


def test_the_runtime_class_puts_itself_back_in_dealloc(monkeypatch, capsys):
    """A panel freed while still on the runtime class reaches the class's own
    dealloc first: it steps down to QNSPanel, then QNSPanel's dealloc runs.
    AppKit's dealloc never sees an object of the runtime class."""
    from utils.overlay import macos_backend as mb

    monkeypatch.setattr(mb, "_FREE_PANEL_DEALLOC_OK", False)
    monkeypatch.setattr(mb, "_FREE_PANEL_DEALLOC_CB", None)
    lib = _DeallocLib()
    mb._add_dealloc_backstop(lib, 33)
    assert mb._FREE_PANEL_DEALLOC_OK is True
    cls, sel, imp, types = lib.added
    assert (cls, sel, types) == (33, 22, b"v@:")
    dealloc = lib._proto(imp)

    lib.names[501] = mb._FREE_PANEL_CLASS_NAME.encode()
    mb._KEY_SESSION_WINDOWS.add(501)
    dealloc(501, 22)
    assert lib.base_calls == [(501, b"QNSPanel")]      # QNSPanel's dealloc, on a QNSPanel
    assert 501 not in mb._KEY_SESSION_WINDOWS
    assert "freed without its teardown filter" in capsys.readouterr().out

    # A class someone else put on top is left alone; the base dealloc still runs once.
    lib.names[502] = b"NSKVONotifying_" + mb._FREE_PANEL_CLASS_NAME.encode()
    dealloc(502, 22)
    assert lib.base_calls[-1] == (502, b"NSKVONotifying_" + mb._FREE_PANEL_CLASS_NAME.encode())
    assert len(lib.base_calls) == 2


def test_every_swap_in_the_backend_goes_through_the_one_door():
    """No method but _free_panel may call the swap: a swap without the watch
    is the crash."""
    import ast
    import inspect
    from utils.overlay import macos_backend as mb

    tree = ast.parse(inspect.getsource(mb.MacOSOverlayBackend).lstrip())
    callers = set()
    for fn in ast.walk(tree):
        if isinstance(fn, ast.FunctionDef):
            for node in ast.walk(fn):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and node.func.attr == "_exempt_frame_constrain"):
                    callers.add(fn.name)
    assert callers == {"_free_panel"}
