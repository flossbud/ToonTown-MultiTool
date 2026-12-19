import pytest

from utils import x11_frameless_bootstrap as fb


def test_native_when_user_forces_title_bar():
    assert fb.resolve_window_mode(
        platform="linux", session_type="wayland", qpa_platform="xcb",
        wm_name="GNOME Shell", use_system_title_bar=True, cached_mode=None,
    ) == fb.NATIVE_TITLE_BAR


def test_pure_frameless_off_linux():
    assert fb.resolve_window_mode(
        platform="darwin", session_type="", qpa_platform="cocoa",
        wm_name=None, use_system_title_bar=False, cached_mode=None,
    ) == fb.PURE_FRAMELESS


def test_pure_frameless_on_x11_session():
    assert fb.resolve_window_mode(
        platform="linux", session_type="x11", qpa_platform="xcb",
        wm_name="GNOME Shell", use_system_title_bar=False, cached_mode=None,
    ) == fb.PURE_FRAMELESS


def test_pure_frameless_when_not_xwayland():
    assert fb.resolve_window_mode(
        platform="linux", session_type="wayland", qpa_platform="wayland",
        wm_name="GNOME Shell", use_system_title_bar=False, cached_mode=None,
    ) == fb.PURE_FRAMELESS


def test_pure_frameless_on_known_good_wm():
    assert fb.resolve_window_mode(
        platform="linux", session_type="wayland", qpa_platform="xcb",
        wm_name="KWin", use_system_title_bar=False, cached_mode=None,
    ) == fb.PURE_FRAMELESS


def test_frame_then_strip_on_mutter_xwayland():
    assert fb.resolve_window_mode(
        platform="linux", session_type="wayland", qpa_platform="xcb",
        wm_name="GNOME Shell", use_system_title_bar=False, cached_mode=None,
    ) == fb.FRAME_THEN_STRIP


def test_cached_runtime_fallback_is_honored():
    assert fb.resolve_window_mode(
        platform="linux", session_type="wayland", qpa_platform="xcb",
        wm_name="GNOME Shell", use_system_title_bar=False, cached_mode=fb.BORDER_ONLY,
    ) == fb.BORDER_ONLY


def test_cached_pure_frameless_is_ignored_when_gating_says_bootstrap():
    assert fb.resolve_window_mode(
        platform="linux", session_type="wayland", qpa_platform="xcb",
        wm_name="GNOME Shell", use_system_title_bar=False, cached_mode=fb.PURE_FRAMELESS,
    ) == fb.FRAME_THEN_STRIP


def test_motif_values():
    assert fb.motif_hints_value(fb.DECOR_ALL) == [2, 0, 1, 0, 0]
    assert fb.motif_hints_value(fb.DECOR_NONE) == [2, 0, 0, 0, 0]
    assert fb.motif_hints_value(fb.DECOR_BORDER) == [2, 0, 2, 0, 0]


def test_environment_signature_stable_and_distinct():
    a = fb.environment_signature(qpa_platform="xcb", session_type="wayland",
                                 wm_name="GNOME Shell", qt_version="6.10.2")
    b = fb.environment_signature(qpa_platform="xcb", session_type="wayland",
                                 wm_name="GNOME Shell", qt_version="6.10.2")
    c = fb.environment_signature(qpa_platform="xcb", session_type="wayland",
                                 wm_name="KWin", qt_version="6.10.2")
    assert a == b and a != c


class _FakeProp:
    def __init__(self, value): self.value = value

class _FakeWindow:
    def __init__(self, props): self._props = props
    def get_full_property(self, atom, _type):
        return self._props.get(atom)

class _FakeScreen:
    def __init__(self, root): self.root = root

class _FakeDisplay:
    def __init__(self, wm_name=None, support_id=4242):
        self._atoms = {}
        self._next = 1
        self._support_atom = self.intern_atom("_NET_SUPPORTING_WM_CHECK")
        self._name_atom = self.intern_atom("_NET_WM_NAME")
        root_props = {self._support_atom: _FakeProp([support_id])} if support_id else {}
        self._root = _FakeWindow(root_props)
        check_props = {}
        if wm_name is not None:
            check_props[self._name_atom] = _FakeProp(wm_name.encode("utf-8"))
        self._check = _FakeWindow(check_props)
        self._support_id = support_id
    def intern_atom(self, name):
        if name not in self._atoms:
            self._atoms[name] = self._next; self._next += 1
        return self._atoms[name]
    def screen(self): return _FakeScreen(self._root)
    def create_resource_object(self, _kind, wid):
        return self._check if wid == self._support_id else _FakeWindow({})


def test_detect_wm_name_reads_supporting_check():
    d = _FakeDisplay(wm_name="GNOME Shell")
    assert fb.detect_wm_name(d) == "GNOME Shell"


def test_detect_wm_name_none_when_no_support_window():
    d = _FakeDisplay(wm_name=None, support_id=0)
    assert fb.detect_wm_name(d) is None


class _DictSettings:
    def __init__(self, **kv): self._kv = dict(kv)
    def get(self, k, d=None): return self._kv.get(k, d)
    def set(self, k, v): self._kv[k] = v


def test_cache_roundtrip_same_signature():
    s = _DictSettings()
    fb.cache_resolved_mode(s, "sig-A", fb.BORDER_ONLY)
    assert fb.cached_mode_for(s, "sig-A") == fb.BORDER_ONLY


def test_cache_miss_on_different_signature():
    s = _DictSettings()
    fb.cache_resolved_mode(s, "sig-A", fb.NATIVE_TITLE_BAR)
    assert fb.cached_mode_for(s, "sig-B") is None


def test_frame_then_strip_on_unknown_wm():
    # Unknown WM (None) on XWayland: default to bootstrap rather than skip it.
    assert fb.resolve_window_mode(
        platform="linux", session_type="wayland", qpa_platform="xcb",
        wm_name=None, use_system_title_bar=False, cached_mode=None,
    ) == fb.FRAME_THEN_STRIP


def test_detect_wm_name_none_when_support_window_has_no_name():
    # Support window present but _NET_WM_NAME absent -> None.
    d = _FakeDisplay(wm_name=None, support_id=4242)
    assert fb.detect_wm_name(d) is None


def test_show_with_bootstrap_pure_path_calls_plain_show():
    calls = {"show": 0, "boot": 0}
    class W:
        def show(self): calls["show"] += 1
    fb.show_with_bootstrap(
        W(), settings=_DictSettings(), env={
            "platform": "darwin", "session_type": "", "qpa_platform": "cocoa",
            "wm_name": None, "use_system_title_bar": False, "qt_version": "6.10.2",
        },
        _run_frame_then_strip=lambda *a, **k: calls.__setitem__("boot", calls["boot"] + 1),
    )
    assert calls["show"] == 1 and calls["boot"] == 0


def test_show_with_bootstrap_invokes_runner_on_mutter():
    calls = {"show": 0, "boot": 0}
    class W:
        def show(self): calls["show"] += 1
    fb.show_with_bootstrap(
        W(), settings=_DictSettings(), env={
            "platform": "linux", "session_type": "wayland", "qpa_platform": "xcb",
            "wm_name": "GNOME Shell", "use_system_title_bar": False, "qt_version": "6.10.2",
        },
        _run_frame_then_strip=lambda *a, **k: calls.__setitem__("boot", calls["boot"] + 1),
    )
    assert calls["boot"] == 1 and calls["show"] == 0  # runner owns the show


class _XWin:
    def __init__(self, props):
        self._props = props

    def change_property(self, prop, _type, _fmt, value):
        self._props[prop] = list(value)

    def delete_property(self, prop):
        self._props.pop(prop, None)

    def get_full_property(self, prop, _type):
        if prop == "_NET_FRAME_EXTENTS":
            # The window manager has framed the window.
            return type("P", (), {"value": [1, 1, 37, 1]})()
        return None


class _XDisplay:
    """The few X calls the bootstrap makes, with atoms as their names."""

    def __init__(self):
        self.props = {}

    def intern_atom(self, name):
        return name

    def create_resource_object(self, _kind, _xid):
        return _XWin(self.props)

    def sync(self):
        pass

    def close(self):
        pass


class _Timers:
    """QTimer.singleShot with a clock the test turns: shortest delay first,
    as a real event loop would run them."""

    def __init__(self):
        self.now, self.seq, self.pending = 0, 0, []

    def single_shot(self, ms, fn):
        self.seq += 1
        self.pending.append((self.now + ms, self.seq, fn))

    def run(self):
        while self.pending:
            self.pending.sort(key=lambda timer: timer[:2])
            self.now, _seq, fn = self.pending.pop(0)
            fn()


class _SelfPlacingWindow:
    """A window that corrects its own position while it is shown, the way
    the launchpad window does in showEvent. Like Qt, it drops a
    setGeometry() equal to the geometry it has."""

    def __init__(self):
        self.geom = [100, 100, 880, 860]
        self.sent = []               # the setGeometry calls that reached X

    def geometry(self):
        from PySide6.QtCore import QRect
        return QRect(*self.geom)

    def width(self): return self.geom[2]
    def height(self): return self.geom[3]
    def winId(self): return 7

    def show(self):
        self.geom[0], self.geom[1] = 100, 1080

    def setGeometry(self, x, y, w, h):
        if [x, y, w, h] == self.geom:
            return
        self.sent.append((x, y, w, h))
        self.geom = [x, y, w, h]


@pytest.fixture
def bootstrap(monkeypatch):
    """The live runner on a stand-in X display and a stand-in clock."""
    import Xlib.display
    from PySide6 import QtCore

    xdisplay, timers = _XDisplay(), _Timers()
    monkeypatch.setattr("utils.x11_display.open_display", lambda: xdisplay)
    monkeypatch.setattr(QtCore.QTimer, "singleShot",
                        staticmethod(timers.single_shot))
    return xdisplay, timers


def test_frame_then_strip_keeps_the_position_the_window_chose_in_show(bootstrap):
    """Seen on GNOME with a monitor layout where (100, 100) is on no screen:
    the window moved itself onto its screen during show(), and the bootstrap
    then put back the geometry it had read before show(), off every screen."""
    xdisplay, timers = bootstrap
    win = _SelfPlacingWindow()

    fb.run_frame_then_strip(win, settings=_DictSettings())
    timers.run()

    assert win.geom == [100, 1080, 880, 860]
    assert (100, 100, 880, 860) not in win.sent
    assert "_NET_WM_WINDOW_OPACITY" not in xdisplay.props      # revealed


def test_frame_then_strip_undoes_what_the_window_manager_does_after_the_strip(bootstrap):
    """Mutter answers the strip a moment later by giving the client the
    frame's whole rectangle. The geometry is put back after that, not only
    before it (where Qt drops the call: nothing has changed yet)."""
    xdisplay, timers = bootstrap
    win = _SelfPlacingWindow()

    def mutter_hands_over_the_frame_rect():
        win.geom = [100, 1043, 880, 897]
    timers.single_shot(25, mutter_hands_over_the_frame_rect)

    fb.run_frame_then_strip(win, settings=_DictSettings())
    timers.run()

    assert win.geom == [100, 1080, 880, 860]
    assert win.sent == [(100, 1080, 880, 860)]
    assert "_NET_WM_WINDOW_OPACITY" not in xdisplay.props


def test_frame_then_strip_does_not_fight_a_window_manager_that_refuses(bootstrap):
    xdisplay, timers = bootstrap
    win = _SelfPlacingWindow()
    put = win.setGeometry

    def refused(x, y, w, h):
        put(x, y, w, h)
        win.geom = [300, 300, 880, 860]
    win.setGeometry = refused
    timers.single_shot(25, lambda: win.geom.__setitem__(slice(0, 2), [300, 300]))

    fb.run_frame_then_strip(win, settings=_DictSettings())
    timers.run()

    assert len(win.sent) == fb.SETTLE_MAX_ASSERTS
    assert "_NET_WM_WINDOW_OPACITY" not in xdisplay.props      # still revealed
