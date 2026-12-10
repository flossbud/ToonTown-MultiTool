"""x11_transient.drop_take_focus on a private X server.

Qt lists WM_TAKE_FOCUS in WM_PROTOCOLS on every window it creates, the
strips included, although they take no keyboard (WM_HINTS input=False).
KWin 6.8 counts input=False + WM_TAKE_FOCUS as wanting focus, so a click on a
strip made it the active window while the game kept the keys, and strict
routing (it reads _NET_ACTIVE_WINDOW) turned off until a game was clicked.
The strips now drop WM_TAKE_FOCUS before their first map."""
import os
import select
import shutil
import subprocess

import pytest

from utils import x11_transient


@pytest.fixture
def xdisplay(monkeypatch):
    pytest.importorskip('Xlib')
    if not shutil.which('Xvfb'):
        pytest.skip('private Xvfb required')
    from Xlib import display
    read_fd, write_fd = os.pipe()
    server = subprocess.Popen(['Xvfb', '-displayfd', str(write_fd), '-screen', '0',
                               '800x600x24', '-nolisten', 'tcp'],
                              pass_fds=(write_fd,), stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL)
    os.close(write_fd)
    d = None
    try:
        assert select.select([read_fd], [], [], 5)[0], 'Xvfb did not become ready'
        number = os.read(read_fd, 32).decode().strip()
        d = display.Display(':' + number)
        monkeypatch.setattr(x11_transient, '_display', d)
        yield d
    finally:
        if d is not None:
            try:
                d.close()
            except Exception:
                pass
        os.close(read_fd)
        server.terminate()
        server.wait(5)


def window(d, protocols=None):
    from Xlib import X, Xatom
    w = d.screen().root.create_window(0, 0, 100, 100, 0, X.CopyFromParent,
                                      X.InputOutput, X.CopyFromParent)
    if protocols is not None:
        w.change_property(d.intern_atom('WM_PROTOCOLS'), Xatom.ATOM, 32,
                          [d.intern_atom(n) for n in protocols], X.PropModeReplace)
    d.sync()
    return w


def protocols(d, w):
    from Xlib import Xatom
    prop = w.get_full_property(d.intern_atom('WM_PROTOCOLS'), Xatom.ATOM)
    return None if prop is None else [d.get_atom_name(a) for a in prop.value]


# The list Qt 6.8 and 6.11 write in QXcbWindow::create(), in their order.
QT = ['WM_DELETE_WINDOW', 'WM_TAKE_FOCUS', '_NET_WM_PING', '_NET_WM_SYNC_REQUEST']


def test_take_focus_goes_and_the_rest_stay_in_order(xdisplay):
    d = xdisplay
    w = window(d, QT)
    assert x11_transient.drop_take_focus(w.id) is True
    assert protocols(d, w) == ['WM_DELETE_WINDOW', '_NET_WM_PING', '_NET_WM_SYNC_REQUEST']


def test_a_second_call_changes_nothing(xdisplay):
    from Xlib import X
    d = xdisplay
    w = window(d, QT)
    assert x11_transient.drop_take_focus(w.id) is True
    w.change_attributes(event_mask=X.PropertyChangeMask)
    d.sync()
    while d.pending_events():
        d.next_event()
    assert x11_transient.drop_take_focus(w.id) is True
    d.sync()
    changes = []
    while d.pending_events():
        changes.append(d.next_event())
    assert changes == []                 # nothing rewritten, nothing re-read
    assert protocols(d, w) == ['WM_DELETE_WINDOW', '_NET_WM_PING', '_NET_WM_SYNC_REQUEST']


def test_a_window_with_no_protocols_gets_none(xdisplay):
    d = xdisplay
    w = window(d)
    assert x11_transient.drop_take_focus(w.id) is True
    assert protocols(d, w) is None


def test_only_take_focus_leaves_an_empty_list(xdisplay):
    d = xdisplay
    w = window(d, ['WM_TAKE_FOCUS'])
    assert x11_transient.drop_take_focus(w.id) is True
    assert protocols(d, w) == []


def test_a_gone_window_is_false_without_an_unhandled_error(xdisplay):
    d = xdisplay
    w = window(d, QT)
    w.destroy()
    d.sync()
    unhandled = []
    d.set_error_handler(lambda *args: unhandled.append(args))
    assert x11_transient.drop_take_focus(w.id) is False
    assert unhandled == []
