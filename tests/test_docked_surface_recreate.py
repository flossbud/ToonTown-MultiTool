"""A site page put into a docked window that is already shown makes Qt
replace the window's QWindow (QWidget::setParent: destroy() + create() for
an RHI surface, qtbase 6.8.3 qwidget.cpp ~10892). Every new native window
gets prepare before its map and attach after it, as the first one does, and
a key session open in the old one goes on in the new one
(PopoverSurface, "a native window made again").

QRhiWidget stands in for the page: offscreen Chromium draws in software,
so a real QWebEngineView asks for no RHI surface here. On the Mac (Metal),
Windows (D3D11) and X11 with GL, the web view's QQuickWidget does.
"""
from __future__ import annotations

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint
from PySide6.QtGui import QSurface
from PySide6.QtWidgets import QApplication, QRhiWidget, QVBoxLayout, QWidget

from utils.overlay import key_session
from utils.strips.attach import AttachStrategy
from utils.webpanels import focus as F
from utils.webpanels.presenter import DockedSurface
from utils.widgets.native_window_filter import filter_native_window

PROBE = QEvent.Type(QEvent.User + 71)


class Strategy(AttachStrategy):
    def __init__(self):
        self.calls = []

    def prepare(self, surface, backend):
        self.calls.append(("prepare", int(surface.winId()), surface.windowHandle().isVisible()))

    def attach(self, surface, backend, game_wid):
        self.calls.append(("attach", int(surface.winId()), surface.windowHandle().isVisible()))
        return True


class Backend:
    def apply_input_region(self, window, region):
        pass


class Seen(QObject):
    def __init__(self):
        super().__init__()
        self.windows = []

    def eventFilter(self, obj, event):
        if event.type() == PROBE:
            self.windows.append(obj)
        return False


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def _settle(app, n=10):
    for _ in range(n):
        app.processEvents()


class Typing(F.FocusPolicy):
    """A focus policy whose key session is open."""

    def __init__(self, calls, held=True):
        self.calls, self._on = calls, held

    def held(self, window):
        return self._on

    def carry(self, window):
        self.calls.append(("carry", int(window.winId()), window.windowHandle().isVisible()))


def _docked(app, page_first=False, focus=None):
    content = QWidget()
    content.setFixedSize(240, 160)
    QVBoxLayout(content)
    if page_first:
        content.layout().addWidget(QRhiWidget())
    strategy = Strategy()
    surface = DockedSurface(strategy, Backend(), content,
                            focus(strategy.calls) if focus else None)
    seen = Seen()
    filter_native_window(surface, seen)        # as presenter._open_docked does
    surface.present(QPoint(20, 20), 4242)
    _settle(app)
    return surface, content, strategy, seen


def _page_arrives(app, content):
    page = QRhiWidget()
    content.layout().addWidget(page)
    page.show()
    _settle(app)
    return page


def test_a_page_arriving_in_a_shown_docked_window_replaces_its_qwindow(app):
    surface, content, _strategy, _seen = _docked(app)
    before, before_id = surface.windowHandle(), int(surface.winId())
    assert before.surfaceType() == QSurface.RasterSurface
    _page_arrives(app, content)
    after = surface.windowHandle()
    if after is before:
        pytest.skip("this Qt platform gives no RHI surface type")
    assert int(surface.winId()) != before_id
    assert after.surfaceType() != QSurface.RasterSurface
    assert surface.isVisible() and after.isVisible()
    surface.dismiss()


def test_the_native_filter_follows_the_new_qwindow(app):
    surface, content, _strategy, seen = _docked(app)
    before = surface.windowHandle()
    _page_arrives(app, content)
    after = surface.windowHandle()
    if after is before:
        pytest.skip("no re-creation on this platform")
    QCoreApplication.sendEvent(after, QEvent(PROBE))
    assert seen.windows == [after]
    surface.dismiss()


def test_the_new_native_window_is_prepared_before_its_map_then_attached(app):
    """Prepare runs for each native window before it is shown (WinIdChange
    comes from create(), before Qt shows it again), then one attach."""
    surface, content, strategy, _seen = _docked(app)
    first = int(surface.winId())
    _page_arrives(app, content)
    second = int(surface.winId())
    if second == first:
        pytest.skip("no re-creation on this platform")
    assert strategy.calls == [("prepare", first, False), ("attach", first, True),
                              ("prepare", second, False), ("attach", second, True)]
    assert surface._attached and surface.is_presented()
    surface.dismiss()


def test_a_key_session_goes_on_in_the_new_window_after_its_attach(app):
    surface, content, strategy, _seen = _docked(app, focus=Typing)
    first = int(surface.winId())
    _page_arrives(app, content)
    second = int(surface.winId())
    if second == first:
        pytest.skip("no re-creation on this platform")
    assert [c[0] for c in strategy.calls] == ["prepare", "attach", "prepare", "attach", "carry"]
    assert strategy.calls[-1] == ("carry", second, True)
    surface.dismiss()


def test_no_session_nothing_is_carried(app):
    surface, content, strategy, _seen = _docked(
        app, focus=lambda calls: Typing(calls, held=False))
    _page_arrives(app, content)
    assert "carry" not in [c[0] for c in strategy.calls]
    surface.dismiss()


def test_the_key_session_policy_carries_or_ends_without_handing_back(app, monkeypatch):
    calls = []
    took = [True]
    monkeypatch.setattr(key_session, "begin", lambda w: calls.append("begin") or True)
    monkeypatch.setattr(key_session, "carry", lambda w: calls.append("carry") or took[0])
    monkeypatch.setattr(key_session, "end", lambda w, restore=True: calls.append(("end", restore)))
    policy = F.KeySessionFocus()
    window = QWidget()
    monkeypatch.setattr(policy, "holds", lambda w: True)
    policy.carry(window)                       # no session: nothing
    assert calls == [] and not policy.held(window)
    policy.take(window)
    policy.carry(window)
    assert calls == ["begin", "carry"] and policy.held(window)
    took[0] = False                            # the new window did not get the keyboard
    policy.carry(window)
    assert calls == ["begin", "carry", "carry", ("end", False)] and not policy.held(window)


def test_the_windows_backend_keeps_the_game_to_hand_the_keyboard_back_to(monkeypatch):
    from utils.overlay import win32_backend as W
    backend = W.Win32OverlayBackend.__new__(W.Win32OverlayBackend)
    backend._key_session = {"hwnd": 11, "prev_fg": 777}      # the game had it

    def begin(window):
        backend._key_session = {"hwnd": 22, "prev_fg": 0}    # nothing in front now
        return True

    monkeypatch.setattr(backend, "begin_key_session", begin)
    assert backend.carry_key_session(object()) is True
    assert backend._key_session == {"hwnd": 22, "prev_fg": 777}


def test_a_page_already_in_the_card_at_the_first_show_makes_no_recreation(app):
    surface, content, strategy, _seen = _docked(app, page_first=True)
    born = surface.windowHandle()
    if born.surfaceType() == QSurface.RasterSurface:
        pytest.skip("this Qt platform gives no RHI surface type")
    _page_arrives(app, content)                # a second page: same surface type
    assert surface.windowHandle() is born
    assert [c[0] for c in strategy.calls] == ["prepare", "attach"]
    surface.dismiss()


def test_a_later_page_in_a_window_that_already_had_one_makes_no_recreation(app):
    surface, content, _strategy, _seen = _docked(app)
    first_page = _page_arrives(app, content)
    once = surface.windowHandle()
    content.layout().removeWidget(first_page)
    first_page.setParent(None)                 # parked, as release_page does
    _settle(app)
    _page_arrives(app, content)
    assert surface.windowHandle() is once
    surface.dismiss()

@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
@pytest.mark.parametrize("unreadable", [False, True])
def test_a_stale_key_session_ends_without_taking_focus(app, monkeypatch, platform, unreadable):
    import ctypes
    import sys
    from types import SimpleNamespace

    calls = []

    def active():
        if unreadable:
            raise RuntimeError("no native window")
        return False

    window = SimpleNamespace(isActiveWindow=active, winId=lambda: 77)
    monkeypatch.setattr(sys, "platform", platform)
    user32 = SimpleNamespace(GetForegroundWindow=lambda: 77 if active() else 99)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)
    backend = SimpleNamespace(_nswindow=lambda w: SimpleNamespace(isKeyWindow=active))
    monkeypatch.setattr(key_session, "_get_backend", lambda: backend)
    monkeypatch.setattr(key_session, "begin", lambda w: True)
    monkeypatch.setattr(key_session, "carry", lambda w: calls.append("carry") or True)
    monkeypatch.setattr(key_session, "end", lambda w, restore=True: calls.append(("end", restore)))
    policy = F.KeySessionFocus()
    policy.take(window)
    assert policy.held(window)
    policy.carry(window)
    assert calls == [("end", False)]
    assert not policy.held(window)
