"""
Win32-based input backend for ToonTown MultiTool.

Replaces Xlib calls with pywin32 (win32gui, win32api, win32process, win32con).
Uses PostMessage to send keystrokes to background windows without stealing focus.
"""

from __future__ import annotations

from time import monotonic

try:
    import win32api
    import win32con
    import win32gui
    import win32process

    VK_MAP = {
        'space': win32con.VK_SPACE,
        'Return': win32con.VK_RETURN,
        'BackSpace': win32con.VK_BACK,
        'Tab': win32con.VK_TAB,
        'Escape': win32con.VK_ESCAPE,
        'Delete': win32con.VK_DELETE,
        'Up': win32con.VK_UP,
        'Down': win32con.VK_DOWN,
        'Left': win32con.VK_LEFT,
        'Right': win32con.VK_RIGHT,
        # Navigation cluster (extended keys per Win32 spec)
        'Home':   win32con.VK_HOME,
        'End':    win32con.VK_END,
        'Prior':  win32con.VK_PRIOR,   # Page Up
        'Next':   win32con.VK_NEXT,    # Page Down
        'Insert': win32con.VK_INSERT,
        # Function keys
        'F1':  win32con.VK_F1,  'F2':  win32con.VK_F2,  'F3':  win32con.VK_F3,
        'F4':  win32con.VK_F4,  'F5':  win32con.VK_F5,  'F6':  win32con.VK_F6,
        'F7':  win32con.VK_F7,  'F8':  win32con.VK_F8,  'F9':  win32con.VK_F9,
        'F10': win32con.VK_F10, 'F11': win32con.VK_F11, 'F12': win32con.VK_F12,
        # Numpad
        'KP_0': win32con.VK_NUMPAD0,
        'KP_1': win32con.VK_NUMPAD1,
        'KP_2': win32con.VK_NUMPAD2,
        'KP_3': win32con.VK_NUMPAD3,
        'KP_4': win32con.VK_NUMPAD4,
        'KP_5': win32con.VK_NUMPAD5,
        'KP_6': win32con.VK_NUMPAD6,
        'KP_7': win32con.VK_NUMPAD7,
        'KP_8': win32con.VK_NUMPAD8,
        'KP_9': win32con.VK_NUMPAD9,
        'KP_Decimal': win32con.VK_DECIMAL,
        'KP_Enter': win32con.VK_RETURN,
        'KP_Add': win32con.VK_ADD,
        'KP_Subtract': win32con.VK_SUBTRACT,
        'KP_Multiply': win32con.VK_MULTIPLY,
        'KP_Divide': win32con.VK_DIVIDE,
        'minus': 0xBD,      # VK_OEM_MINUS
        'equal': 0xBB,      # VK_OEM_PLUS
        'bracketleft': 0xDB, # VK_OEM_4
        'bracketright': 0xDD,# VK_OEM_6
        'backslash': 0xDC,  # VK_OEM_5
        'semicolon': 0xBA,  # VK_OEM_1
        'apostrophe': 0xDE, # VK_OEM_7
        'comma': 0xBC,      # VK_OEM_COMMA
        'period': 0xBE,     # VK_OEM_PERIOD
        'slash': 0xBF,      # VK_OEM_2
        'grave': 0xC0,      # VK_OEM_3
        '1': 0x31, '2': 0x32, '3': 0x33, '4': 0x34, '5': 0x35,
        '6': 0x36, '7': 0x37, '8': 0x38, '9': 0x39, '0': 0x30,
    }
    for c in 'abcdefghijklmnopqrstuvwxyz':
        VK_MAP[c] = ord(c.upper())
except ImportError:
    # Not on Windows (or pywin32 absent): the module stays importable so
    # cross-platform unit tests can exercise the pure mouse helpers; the
    # key path needs the real pywin32 and is only reached on Windows.
    win32api = win32con = win32gui = win32process = None
    VK_MAP = {}

# What pywin32 raises when a Win32 call fails: pywintypes.error, which is NOT
# an OSError. PostMessage to a window that has just closed raises it (1400,
# invalid window handle); escaping _send, it killed the input thread while
# the keyboard hook went on withholding the keys (case N, W1).
try:
    from pywintypes import error as _PyWinError
except ImportError:
    class _PyWinError(Exception):
        """Never raised: pywin32 is absent, so nothing raises its error."""

# Real Windows keystrokes for L/R modifiers deliver the GENERIC virtual key
# code (VK_CONTROL=0x11, VK_SHIFT=0x10, VK_MENU=0x12) as wparam — NOT the
# L/R-specific VK_LCONTROL/VK_RCONTROL/etc. The L/R distinction lives in the
# lparam scan code + extended-key bit.
#
# Verified against a real WindowProc + SendInput baseline.
#
# Posting VK_LCONTROL through PostMessage only sets Panda3D's
# KeyboardButton::lcontrol() (via lookup_key); TTR's "jump" / "walk" /
# "map" bindings poll the GENERIC control / shift / alt button, which is
# only set when wparam == VK_CONTROL. That's why the v2.2.0 extended-bit
# Right Ctrl "fix" still didn't move toons — it patched lparam but left
# wparam wrong.
#
# Tuple is (wparam_vk, lparam_scan_code, extended_bit).
WIN32_MODIFIER_OVERRIDES = {
    'Control_L': (0x11, 0x1D, False),
    'Control_R': (0x11, 0x1D, True),
    'Shift_L':   (0x10, 0x2A, False),
    'Shift_R':   (0x10, 0x36, False),
    'Alt_L':     (0x12, 0x38, False),
    'Alt_R':     (0x12, 0x38, True),
}

# Map common Windows nokeysym pynput KeyCode char overrides to standardized strings
VK_TO_KEYSYM = {
    96: 'KP_0', 97: 'KP_1', 98: 'KP_2', 99: 'KP_3', 100: 'KP_4',
    101: 'KP_5', 102: 'KP_6', 103: 'KP_7', 104: 'KP_8', 105: 'KP_9',
    106: 'KP_Multiply', 107: 'KP_Add', 109: 'KP_Subtract', 110: 'KP_Decimal', 111: 'KP_Divide'
}

# Win32 "extended keys" require bit 24 of lparam set on WM_KEYDOWN/WM_KEYUP.
# Without it, hosts that read scan-code-derived state (Panda3D / TTR) ignore
# the event. List per Microsoft docs (KEYBDINPUT.dwFlags KEYEVENTF_EXTENDEDKEY
# documentation): arrow keys, Insert, Delete, Home, End, PageUp/PageDown,
# numpad divide and Enter.
#
# Right-side modifiers (Control_R, Alt_R) are NOT listed here even though
# they are extended keys at the OS level. They are handled exclusively
# through WIN32_MODIFIER_OVERRIDES (which encodes the extended bit in its
# own tuple), and _send branches on the override table before consulting
# EXTENDED_KEYSYMS — duplicating them would be dead code.
EXTENDED_KEYSYMS = frozenset({
    'Up', 'Down', 'Left', 'Right',
    'Insert', 'Delete', 'Home', 'End',
    'Prior', 'Next',  # PageUp / PageDown
    'KP_Divide', 'KP_Enter',
})

# ── mouse injection (click sync) ────────────────────────────────────────
# Message/flag literals instead of win32con so the mouse helpers are
# unit-testable off-Windows (win32con only exists under pywin32).
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
MK_LBUTTON = 0x0001
_X_BUTTON1_MASK = 0x100  # the service's X-style state mask for button 1

WM_XBUTTONDOWN = 0x020B
WM_XBUTTONUP = 0x020C
# Inactivity-aware carrier gate: re-arm (always carry) once a window has
# had no motion request for this long; otherwise suppress exact-duplicate
# mapped points. No distance threshold -- it would skip DirectGUI boundary
# crossings. The service's ~60Hz coalescer already caps the real rate.
CARRY_IDLE_S = 0.15


def pack_mouse_lparam(x: int, y: int) -> int:
    """Client coords -> mouse-message lParam (LOWORD x, HIWORD y). Both
    halves masked to 16 bits: map_point never clamps, so out-of-bounds
    release coordinates can be negative and must wrap as signed words."""
    return ((y & 0xFFFF) << 16) | (x & 0xFFFF)


def xbutton_carrier_wparam(state: int) -> int:
    """wParam for the position-carrier: HIWORD = 0 (INVALID X-button
    selector -> Panda sets the pointer from lParam but queues NO button
    event and does not steal focus); LOWORD = MK_LBUTTON during a drag
    (Button1Mask in state) so the carrier preserves the gesture's capture,
    else 0 (hover; the UP then releases capture)."""
    return MK_LBUTTON if state & _X_BUTTON1_MASK else 0


class Win32Backend:
    def __init__(self):
        # Per-wid carrier gate state (click sync hover/drag, Windows only).
        self._carry_last_point: dict[str, tuple[int, int]] = {}
        self._carry_last_request: dict[str, float] = {}

    def connect(self):
        pass

    def disconnect(self):
        pass

    def get_window_x(self, win_id_str: str) -> int | None:
        try:
            hwnd = int(win_id_str)
            rect = win32gui.GetWindowRect(hwnd)
            return rect[0]
        except Exception:
            return None

    def get_window_pid(self, win_id_str: str) -> int | None:
        try:
            hwnd = int(win_id_str)
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            return pid
        except Exception:
            return None

    def window_owner(self, win_id_str: str) -> int | None:
        """The process that owns the window: None when the window no longer
        exists, 0 when it cannot be read (see InputService._window_owner)."""
        try:
            hwnd = int(win_id_str)
            if not win32gui.IsWindow(hwnd):
                return None
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            return int(pid) if pid else 0
        except Exception:
            return 0

    def _get_vk(self, keysym_str: str):
        if keysym_str in WIN32_MODIFIER_OVERRIDES:
            return WIN32_MODIFIER_OVERRIDES[keysym_str][0]
        if keysym_str in VK_MAP:
            return VK_MAP[keysym_str]
        if len(keysym_str) == 1:
            try:
                vk = win32api.VkKeyScan(keysym_str) & 0xFF
                if vk != 0xFF:
                    return vk
            except Exception:
                pass
        return None

    def _send(self, win_id_str: str, msg: int, vk: int, keysym_str: str = "") -> bool:
        try:
            hwnd = int(win_id_str)
            if keysym_str in WIN32_MODIFIER_OVERRIDES:
                vk, scan_code, extended = WIN32_MODIFIER_OVERRIDES[keysym_str]
            else:
                scan_code = win32api.MapVirtualKey(vk, 0)
                extended = keysym_str in EXTENDED_KEYSYMS
            lparam = (scan_code << 16) | 1
            if extended:
                lparam |= (1 << 24)  # extended-key flag
            if msg == win32con.WM_KEYUP:
                lparam |= (1 << 30)
                lparam |= (1 << 31)
            win32gui.PostMessage(hwnd, msg, vk, lparam)
            return True
        except (_PyWinError, ValueError, OSError) as e:
            # Not sent, whatever the reason: the caller treats a False like
            # a window that is gone, as for _post_mouse.
            from utils.hold_delivery import after_delivery
            after_delivery(print, f"[Win32Backend] PostMessage failed: {type(e).__name__}")
            return False

    def send_keydown(self, win_id_str: str, keysym_str: str, state: int = 0,
                     modifiers=None) -> bool:
        # modifiers is not carried: a posted WM_KEYDOWN has no modifier
        # state, and the game makes its WM_CHAR from its own thread's key
        # state. A capital then follows the Shift the game got natively.
        vk = self._get_vk(keysym_str)
        if not vk: return False
        return self._send(win_id_str, win32con.WM_KEYDOWN, vk, keysym_str)

    def send_keyup(self, win_id_str: str, keysym_str: str, state: int = 0,
                   modifiers=None) -> bool:
        vk = self._get_vk(keysym_str)
        if not vk: return False
        return self._send(win_id_str, win32con.WM_KEYUP, vk, keysym_str)

    def send_key(self, win_id_str: str, keysym_str: str, modifiers: list = None) -> bool:
        mod_map = {"shift": "Shift_L", "ctrl": "Control_L", "alt": "Alt_L"}
        mods_to_send = [mod_map[m.lower()] for m in (modifiers or []) if m.lower() in mod_map]

        success = True
        for mod in mods_to_send:
            if not self.send_keydown(win_id_str, mod, 0): success = False

        if not self.send_keydown(win_id_str, keysym_str, 0): success = False

        if not self.send_keyup(win_id_str, keysym_str, 0): success = False

        for mod in reversed(mods_to_send):
            if not self.send_keyup(win_id_str, mod, 0): success = False

        return success

    # ── mouse injection (click sync; PostMessage = background delivery,
    # never moves the real cursor; spike-verified against live TTR) ─────

    def _post_mouse(self, win_id_str: str, msg: int, wparam: int,
                    x: int, y: int) -> bool:
        try:
            hwnd = int(win_id_str)
            if not win32gui.IsWindow(hwnd):
                return False  # the XSendEvent BadWindow analogue
            win32gui.PostMessage(hwnd, msg, wparam, pack_mouse_lparam(x, y))
            return True
        except Exception:
            return False

    def send_button_press(self, win_id_str: str, x: int, y: int,
                          root_x: int, root_y: int, button: int = 1,
                          state: int = 0, time: int = 0) -> bool:
        # root_x/root_y/time accepted for XlibBackend signature parity;
        # PostMessage carries neither screen coords nor a timestamp.
        # WM_LBUTTONDOWN's wParam includes the button going down.
        if button != 1:
            return False  # left-button only: the service never injects others
        ok = self._post_mouse(win_id_str, WM_LBUTTONDOWN, MK_LBUTTON, x, y)
        if ok:
            self._carry_last_point[win_id_str] = (x, y)
            self._carry_last_request[win_id_str] = monotonic()
        return ok

    def send_button_release(self, win_id_str: str, x: int, y: int,
                            root_x: int, root_y: int, button: int = 1,
                            state: int = 0, time: int = 0) -> bool:
        # WM_LBUTTONUP's wParam excludes the button being released, so it
        # is 0 even for drains (which set Button1Mask in `state`).
        if button != 1:
            return False  # left-button only: the service never injects others
        return self._post_mouse(win_id_str, WM_LBUTTONUP, 0, x, y)

    def send_motion(self, win_id_str: str, x: int, y: int,
                    root_x: int, root_y: int,
                    state: int = 0, time: int = 0) -> bool:
        # Posted WM_MOUSEMOVE does not move TTR's GUI pointer on a
        # background window (engine re-polls the real cursor); an inert
        # invalid-selector X-button pair carries the position the way
        # clicks do. See the Windows hover spec.
        now = monotonic()
        last_req = self._carry_last_request.get(win_id_str)
        self._carry_last_request[win_id_str] = now
        point = (x, y)
        armed = last_req is None or (now - last_req) >= CARRY_IDLE_S
        if not armed and self._carry_last_point.get(win_id_str) == point:
            return True  # exact duplicate within the active window: suppress
        wparam = xbutton_carrier_wparam(state)
        down = self._post_mouse(win_id_str, WM_XBUTTONDOWN, wparam, x, y)
        up = self._post_mouse(win_id_str, WM_XBUTTONUP, wparam, x, y)
        if down and up:
            self._carry_last_point[win_id_str] = point
            return True
        # Partial/failed pair: the position may not have stuck -- evict so
        # the next call cannot dedupe against a stale point. Drop both gate
        # entries together so they never drift (a dead-hwnd key in one but
        # not the other).
        self._carry_last_point.pop(win_id_str, None)
        self._carry_last_request.pop(win_id_str, None)
        return False

    def sync(self):
        pass
