"""A key the X11 backend sends carries the keyboard's lock bits.

A press from the keyboard carries the server's lock state, and the window
reads the key with it: with Caps Lock on a letter types a capital, with Num
Lock on a numpad key is a digit (Panda3D reads KP_End as "1"). The backend
sent every key with only the modifiers the router chose, so a background
window typed "abc" where the focused one typed "ABC", and read a numpad key
as "end" where the focused one read "1". The lock bits are now read from
the server at each send (Caps Lock is Lock; Num Lock is the modifier the
server maps it to) and added; held modifiers stay the router's.
"""

from Xlib import X, XK
from Xlib.protocol import event as xevent

from utils.xlib_backend import XlibBackend

NUM_LOCK = 77


class _FakeWin:
    def __init__(self):
        self.sent = []

    def __resource__(self):
        return 123

    __window__ = __resource__

    def send_event(self, ev, propagate=False, event_mask=0):
        self.sent.append(ev)


class _Pointer:
    def __init__(self, mask):
        self.mask = mask


class _Root:
    def __init__(self, display):
        self._d = display

    def __resource__(self):
        return 1

    __window__ = __resource__

    def query_pointer(self):
        if self._d.pointer_fails:
            raise OSError("connection lost")
        return _Pointer(self._d.mask)


class _Screen:
    def __init__(self, display):
        self.root = _Root(display)




class _FakeDisplay:
    """The server: a pointer mask (held and locked modifiers, buttons), a
    modifier mapping (eight rows of keycodes) and an event queue."""

    def __init__(self):
        self.win = _FakeWin()
        self.mask = 0
        self.pointer_fails = False
        self.rows = [[50, 62], [66], [37, 105], [64, 108], [NUM_LOCK], [], [133, 134], [92]]
        self.events = []
        self.mapping_reads = 0
        self.keyboard_refreshed = []
        self.keycodes = {"a": 38, "KP_1": 87, "w": 25}

    def keysym_to_keycode(self, ks):
        for name, code in self.keycodes.items():
            if XK.string_to_keysym(name) == ks:
                return code
        return 0

    def keysym_to_keycodes(self, ks):
        if ks == XK.XK_Num_Lock:
            return iter([(NUM_LOCK, 0)])
        return iter([])

    def get_modifier_mapping(self):
        self.mapping_reads += 1
        return [list(r) for r in self.rows]

    def pending_events(self):
        return len(self.events)

    def next_event(self):
        return self.events.pop(0)

    def refresh_keyboard_mapping(self, ev):
        self.keyboard_refreshed.append(ev.request)

    def create_resource_object(self, kind, wid):
        return self.win

    def screen(self):
        return _Screen(self)

    def flush(self):
        pass


def _backend():
    b = XlibBackend()
    b._display = _FakeDisplay()
    return b, b._display


def _mapping_notify(request):
    return xevent.MappingNotify(request=request, first_keycode=8, count=248)


def test_caps_lock_on_the_sent_press_and_release_carry_lock():
    b, d = _backend()
    d.mask = X.LockMask
    assert b.send_keydown("123", "a") and b.send_keyup("123", "a")
    assert [ev.state for ev in d.win.sent] == [X.LockMask, X.LockMask]


def test_num_lock_on_carries_the_modifier_it_is_mapped_to():
    b, d = _backend()
    d.mask = X.Mod2Mask
    assert b.send_keydown("123", "KP_1")
    assert d.win.sent[-1].state == X.Mod2Mask


def test_num_lock_mapped_elsewhere_is_read_not_assumed():
    b, d = _backend()
    d.rows[4], d.rows[7] = [], [NUM_LOCK]      # Num Lock on Mod5; Mod2 now nothing's
    d.mask = X.Mod5Mask | X.Mod2Mask
    assert b.send_keydown("123", "KP_1")
    assert d.win.sent[-1].state == X.Mod5Mask


def test_locks_off_sends_as_before():
    b, d = _backend()
    assert b.send_key("123", "a", ["shift"])
    assert [ev.state for ev in d.win.sent] == [X.ShiftMask, X.ShiftMask]


def test_held_modifiers_and_buttons_on_the_server_are_not_copied():
    """Only the lock bits: a Shift or Control the player holds is the
    router's to send (it may be a bound key), and a pointer button is
    not a key's state."""
    b, d = _backend()
    d.mask = X.ShiftMask | X.ControlMask | X.Mod1Mask | X.Button1Mask | X.LockMask
    assert b.send_keydown("123", "w")
    assert d.win.sent[-1].state == X.LockMask


def test_the_routers_modifiers_and_the_locks_together():
    b, d = _backend()
    d.mask = X.LockMask | X.Mod2Mask
    assert b.send_key("123", "a", ["shift"])
    want = X.ShiftMask | X.LockMask | X.Mod2Mask
    assert [ev.state for ev in d.win.sent] == [want, want]


def test_the_state_is_read_at_each_send():
    b, d = _backend()
    d.mask = X.LockMask
    b.send_keydown("123", "a")
    d.mask = 0
    b.send_keyup("123", "a")
    assert [ev.state for ev in d.win.sent] == [X.LockMask, 0]


def test_a_failed_read_sends_as_before():
    b, d = _backend()
    d.pointer_fails = True
    assert b.send_keydown("123", "a")
    assert d.win.sent[-1].state == 0


def test_the_modifier_mapping_is_read_once_then_again_when_it_changes():
    b, d = _backend()
    d.mask = X.Mod2Mask
    b.send_keydown("123", "KP_1")
    b.send_keyup("123", "KP_1")
    assert d.mapping_reads == 1
    d.rows[4], d.rows[7] = [], [NUM_LOCK]
    d.mask = X.Mod5Mask
    d.events.append(_mapping_notify(X.MappingModifier))
    b.send_keydown("123", "KP_1")
    assert d.mapping_reads == 2
    assert d.win.sent[-1].state == X.Mod5Mask


def test_a_keyboard_mapping_change_refreshes_the_keycode_table():
    b, d = _backend()
    d.events.append(_mapping_notify(X.MappingKeyboard))
    b.send_keydown("123", "a")
    assert d.keyboard_refreshed == [X.MappingKeyboard]
    assert d.events == []


def test_other_events_are_taken_and_ignored():
    b, d = _backend()
    d.events.append(xevent.Expose(window=5, x=0, y=0, width=1, height=1, count=0))
    d.mask = X.LockMask
    assert b.send_keydown("123", "a")
    assert d.events == [] and d.win.sent[-1].state == X.LockMask


def test_the_startup_line_names_num_locks_modifier():
    b, d = _backend()
    assert b.lock_stamp() == "[Input] sent keys carry Caps Lock and Num Lock (Num Lock is Mod2)"
    d.rows[4] = []
    b._num_lock_mask = None
    assert b.lock_stamp().endswith("(Num Lock is none)")
