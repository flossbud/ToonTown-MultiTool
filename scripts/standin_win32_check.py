"""The app's input on Windows against stand-in game windows on the game's own
engine (scripts/standin_game/game.py), PASS/FAIL per case.

    python scripts/standin_win32_check.py [--out C:\\path\\result.txt] [--only F,B,...]

Three kinds of process:
- one, then two stand-ins (Panda3D windows titled like the game, run as
  TTREngine64.exe so the app takes them for the game by process name, the
  way it takes a game it did not launch); each logs what its engine made
  of every key, with the raw window messages and their input source;
- the app: the real WindowManager, ToonSession / InputService, Click Sync
  and HotkeyWiring with the real hooks, in a fresh config folder. The
  stand-in's stock controls are imported into the Default keyset, as the
  app does when it finds the game's settings.json (so jump is Ctrl), and a
  second keyset "WASD" (jump on space) is added. Every PostMessage it makes
  is timed (instrument only: the call is passed on unchanged);
- this driver: SendInput keys and clicks, marked in dwExtraInfo, sent only
  while a stand-in has the foreground (a click on its title bar gives it).

Cases (--only takes the letters):
  F  one stand-in, focused: arrows held with Windows' auto-repeat, letters,
     Right Ctrl / Right Shift / Right Alt, the numpad
  B  two stand-ins: the same keys reach the background window
  K  keysets: the background window on "WASD"; a key posted as Ctrl while
     no Ctrl is physically held (space -> the game's jump)
  V  sets no toon is on: a key only a hidden set binds reaches the focused
     window natively and moves no toon; so does the key of a visible set no
     toon is on; a key in a free set and in a set a toon is on follows the
     one in use; set 0 hidden stays withheld; a hidden set cannot be chosen
  M  Ctrl physically held while arrows are posted, released before and after
     the arrow: what each engine threw, and whether the box did what was meant
  C  the focus moves in the middle of a held key: to the other stand-in on
     the same keyset, on another keyset, on passthru; from a stand-in on
     passthru to one on a keyset; to a plain window; from a plain window to
     a stand-in with the key still down (the app presses no toon; the
     window that gains the focus gets the key's native repeats, which the
     engine takes as a press). Each window that had the press and
     takes the key in the background under the new focus keeps walking (the
     app presses it again once its engine has had the focus loss); one on
     passthru, or one that never had the press, stays still; each window the
     app pressed gets exactly one key-up from it. Then the order: in 10
     moves, how many of the app's presses the window read before its
     WM_KILLFOCUS (must be none). And a stand-in that loses the focus to a
     plain window and gets it back with the key still down: pressed by
     nobody again (the app released it when the focus left)
  T  typing into chat: focused only (the default), then all toons
  U  chat, with a third stand-in: the four modes, what is typed, bound keys
     as letters, every way a line opens and closes, walking and chat
     together, the focus mid-line, the chat gate's healers, the frame rate
     (scripts/standin_chat.py, its Windows side scripts/standin_win32_chat.py;
     --chat-parts takes its letters). By default only its parts with no
     finding open (the Windows side's SETTLED); --chat-parts abcdefghi runs
     every part, about four minutes
  W  whispers, with a third stand-in (--only W; not in the default list: a
     campaign of findings, about 35 minutes): a reply typed into a line a
     click on a whisper opened, which the app never sees open, judged on
     the whisper sent, what the other windows got, the app's belief
     against the truth and the walk after it; a matrix (pairwise), one
     family in full with the client's own keys WASD, the sequences around
     it and Click Sync (scripts/standin_whisper.py; --whisper-parts and
     --whisper-rows)
  A  Keep-Alive's key (one keep-alive cycle, as the keep-alive thread runs it)
  L  a stand-in launched through the app's launcher (--only L; X11's case L,
     scripts/standin_launch.py lists its parts): the login worker on a
     loopback stub, the engine folder a copy of Python named TTREngine64.exe
     that a TTREngine64._pth and its sitecustomize.py turn into the stand-in
     (the launcher passes no arguments and no PYTHONPATH)
  P  stand-ins that serve the game's local API (--only P; X11's case A,
     scripts/standin_api.py lists its parts): names, laff and beans through
     the port-to-window join (psutil's listening sockets here), the render
     cache through the check's stub, a reopened game, a renamed toon, a
     fifth game window, a game waiting for approval, a jammed port
  S  a Click Sync click on the stand-in's GUI button
  H  a key held while its disposition would change (Windows hook): a keyset
     edit binds a key held natively; the focus goes to a stand-in on
     passthru, then to a plain window of the check, while a withheld key is
     held. The key must keep the disposition of its key-down: no press
     reaches the window that gains the focus and nothing stays down
  R  Arrange (the real Win32 arranger, every move and read-back timed): on
     with two windows, a third opening while it is on, Arrange now after a
     hand move with the window's thread running and then busy (STALL), and
     a hand move after that must float and stay. Last: it moves the windows
  N  game windows come and go (--only N; scripts/standin_windows.py): the
     arranger and the float strips in the app role, stand-ins started and
     closed in the scripts of --n-scripts (S: a game thread busy while its
     move is pending), each step judged for layout, identity, routing and
     strips (names: X11 only for now); a table at the end
  Q  the app starts, quits and restarts while games are open (--only Q;
     scripts/standin_restart.py): the role app is stopped and the real
     app (main.py through scripts/standin_app_main.py: the tripwire first,
     web panels off) is started, quit and started again with stand-ins
     open, in the scripts of --q-scripts; a table in case-q-table.jsonl
A failing case is a finding: the result file has the log lines for it.

Notes:
- The app's Windows hook decides a key's disposition (withheld and routed,
  or native) at its key-down; the key's repeats and its key-up keep it. So a
  key held across chat opening, a focus move to another window or a flip to
  passthru keeps its disposition until it is released (case H).
- X11, a known engine-side effect (not a case here): the app's keyboard
  grab gives the focused game a FocusOut, so its engine drops the keys it
  holds when routing arms and reads "not foreground" while the grab lasts.

Timing: for held keys, key-to-first-movement and release-to-stop in each
window, split into the app's part (SendInput -> the app's PostMessage) and
the engine's (PostMessage -> the engine takes the message off its queue,
which it drains once a frame -> the frame that moves the box), with the
frame rate.

It refuses to start while a window titled like the game is open, or while
another copy of the app runs for this user's config folder (it would post
every key a second time). It removes the stand-in's engine copy at the end.
Run it in the desktop's session, not from a console that keeps the
foreground.
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import shutil
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from standin_common import (  # noqa: E402  shared with the X11 check
    GAME, ORIGINS, SIZE, STOCK, WASD, App, Check, Standin, buttons, count, fps, held_now,
    inputs, jumped, now, router_gaps, short, speeds, walked)
MARK = 0x54544D54
# Case V's sets (the actions not named take the stock keys, which set 0 has).
HIDDEN_SET = {"forward": "i", "reverse": "k", "left": "j", "right": "l", "jump": "u"}
SPARE_SET = {"forward": "k", "reverse": "b", "left": "c", "right": "e", "jump": "f"}
UNUSED_SET = {**SPARE_SET, "forward": "m"}

# keysym -> (virtual key, scan code, extended): what a real keyboard sends.
KEYS = {
    "Up": (0x26, 0x48, True), "Down": (0x28, 0x50, True),
    "Left": (0x25, 0x4B, True), "Right": (0x27, 0x4D, True),
    "Control_L": (0xA2, 0x1D, False), "Control_R": (0xA3, 0x1D, True),
    "Shift_L": (0xA0, 0x2A, False), "Shift_R": (0xA1, 0x36, False),
    "Alt_L": (0xA4, 0x38, False), "Alt_R": (0xA5, 0x38, True),
    "Return": (0x0D, 0x1C, False), "Escape": (0x1B, 0x01, False),
    "space": (0x20, 0x39, False), "Delete": (0x2E, 0x53, True),
    "KP_8": (0x68, 0x48, False),
}
for _c in "abcdefghijklmnopqrstuvwxyz":
    KEYS[_c] = (ord(_c.upper()), None, False)
# F1 to F12 (a hotkey a check binds, case Q8's F8).
for _n, _scan in enumerate((0x3B, 0x3C, 0x3D, 0x3E, 0x3F, 0x40, 0x41, 0x42, 0x43, 0x44,
                            0x57, 0x58), start=1):
    KEYS[f"F{_n}"] = (0x6F + _n, _scan, False)
VK_UP, VK_CONTROL = 0x26, 0x11


# ── the app ────────────────────────────────────────────────────────────────

def role_app() -> int:
    from standin_launch import TRIPWIRE, role_launcher
    TRIPWIRE.install()          # before any app object: nothing leaves the machine
    from scripts.rig_keyring import install_null_keyring
    install_null_keyring()
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    app = QApplication([sys.argv[0]])
    from standin_api import install_render_stub, role_api
    install_render_stub()       # the render cache downloads through the check's stub
    api_status = role_api()
    import win32gui

    posts: list = []
    real_post = win32gui.PostMessage

    def timed_post(hwnd, msg, wp, lp):
        posts.append((now(), int(hwnd), int(msg), int(wp)))
        return real_post(hwnd, msg, wp, lp)

    win32gui.PostMessage = timed_post            # the backend looks it up per call

    from services.toon_session import ToonSession
    from services.window_manager import WindowManager
    from standin_chat import print_hotkey, role_chat
    from utils.hotkey_wiring import HotkeyWiring
    from utils.keymap_manager import KeymapManager
    from utils.profile_manager import ProfileManager
    from utils.settings_keys import (CLICK_SYNC_ENABLED,
                                     KEEP_ALIVE_CONSENT_ACKNOWLEDGED, KEEP_ALIVE_ENABLED)
    from utils.settings_manager import SettingsManager
    from utils.ttr_settings import apply_ttr_controls_to_set
    from utils.widgets.launchpad import hotkeys as launchpad_hotkeys

    settings = SettingsManager()
    keymaps = KeymapManager()
    applied = apply_ttr_controls_to_set(keymaps, 0, STOCK)
    wasd_id = keymaps.add_set("ttr", "WASD", WASD)
    default_id = keymaps.get_sets("ttr")[0]["id"]
    settings.set(KEEP_ALIVE_ENABLED, True)
    settings.set(KEEP_ALIVE_CONSENT_ACKNOWLEDGED, True)
    settings.set(CLICK_SYNC_ENABLED, True)
    profiles = ProfileManager()
    wm = WindowManager(settings)
    wm.start()
    session = ToonSession(wm, settings_manager=settings, keymap_manager=keymaps,
                          profile_manager=profiles, logger=None)
    wiring = HotkeyWiring(
        window_manager=wm, settings_manager=settings,
        input_service=session.input_service, key_event_queue=session.key_event_queue,
        on_action=print_hotkey, exclude_actions=launchpad_hotkeys.HIDDEN)
    svc = session.input_service
    chat_status, chat_command = role_chat(svc, wm, session, settings, keymaps,
                                          {"WASD": wasd_id, "Default": default_id}, STOCK)
    from standin_windows import role_windows
    win_status, win_command = role_windows(svc, wm, session, settings, keymaps)
    launch_status, launch_command = role_launcher(wm, settings, session)
    print(f"APP KEYSETS imported={applied} default={default_id} wasd={wasd_id} "
          f"sets={json.dumps(keymaps.get_sets('ttr'))}", flush=True)

    commands: queue.Queue = queue.Queue()
    arranger: dict = {}

    def arrange_on():
        """The real Win32 arranger, with every move and read-back it makes
        written out with the time (the stand-ins log on the same clock)."""
        if arranger:
            return
        from utils.arrange.controller import WindowArranger
        from utils.arrange.win32 import create_backend
        from utils.settings_keys import ARRANGE_WINDOWS
        backend = create_backend()
        real_place, real_read = backend.place, backend.outer_rect

        def place(wid, rect):
            t = now()
            ok = real_place(wid, rect)
            print(f"ARR {t:.3f} PLACE {wid} {list(rect)} ok={ok}", flush=True)
            return ok

        def read(wid):
            r = real_read(wid)
            print(f"ARR {now():.3f} READ {wid} {list(r) if r else None}", flush=True)
            return r

        backend.place, backend.outer_rect = place, read
        settings.set(ARRANGE_WINDOWS, True)
        arr = WindowArranger(backend, settings, wm,
                             log=lambda text: print(f"ARR {now():.3f} {text}", flush=True))
        arr.start()
        arranger["a"] = arr

    def arrange_state() -> dict:
        arr = arranger.get("a")
        if arr is None:
            return {}
        return {wid: {"target": info.target, "expected": info.expected,
                      "refused": info.refused, "floating": info.floating,
                      "pending": getattr(info, "pending", None) is not None}
                for wid, info in list(arr.core().wins.items())}

    def reader():
        for line in sys.stdin:
            commands.put(line.strip())
        commands.put("QUIT")

    router = router_gaps(svc)

    def status() -> dict:
        g = svc._key_grabber
        routing = getattr(svc, "_routing", None)
        return {
            "windows": wm.get_window_ids(), "active": wm.get_active_window(),
            "strict": bool(svc._strict_ttr_active()),
            "grabbed": sorted(getattr(g, "_grabbed_keysyms", None) or []),
            "reason": getattr(routing, "reason", None),
            "stamp": svc._timing_stamp(),
            "click_stamp": svc.chat_click_stamp,
            "listening": bool(wiring.hotkey_manager.is_listening),
            "arrange": arrange_state(),
            "router": router(),
            **chat_status(),
            **launch_status(),
            **api_status(),
            **win_status(),
        }

    def run_command():
        while True:
            try:
                line = commands.get_nowait()
            except queue.Empty:
                return
            cmd, _, rest = line.partition(" ")
            try:
                if (chat_command(cmd, rest) or launch_command(cmd, rest)
                        or win_command(cmd, rest)):
                    pass
                elif cmd == "STATUS":
                    print("STATUS " + json.dumps(status()), flush=True)
                elif cmd == "ADDSET":
                    name, _, keys = rest.partition(" ")
                    print(f"DONE ADDSET {keymaps.add_set('ttr', name, json.loads(keys))}",
                          flush=True)
                elif cmd == "HIDE":
                    name, on = rest.split()
                    sid = next(e["id"] for e in keymaps.get_sets("ttr") if e["name"] == name)
                    print(f"DONE HIDE {keymaps.set_hidden('ttr', sid, on == '1')}", flush=True)
                elif cmd == "DELSET":
                    sets = keymaps.get_sets("ttr")
                    keymaps.delete_set("ttr", next(i for i, e in enumerate(sets)
                                                   if e["name"] == rest))
                    print("DONE DELSET", flush=True)
                elif cmd == "BIND":
                    name, action, key = rest.split()
                    sets = keymaps.get_sets("ttr")
                    idx = next(i for i, e in enumerate(sets) if e["name"] == name)
                    keymaps.update_set_key("ttr", idx, action, key)
                    print("DONE BIND", flush=True)
                elif cmd == "ARRANGE":
                    if rest == "on":
                        arrange_on()
                    elif rest == "now":
                        arranger["a"].arrange_now()
                    print("DONE ARRANGE", flush=True)
                elif cmd == "POSTS":
                    print("POSTS " + json.dumps(posts), flush=True)
                elif cmd == "CLEAR":
                    posts.clear()
                    print("CLEARED", flush=True)
                elif cmd == "QUIT":
                    sys.stdout.flush()
                    os._exit(0)
            except Exception as e:  # noqa: BLE001
                print(f"ERROR {cmd}: {type(e).__name__}: {e}", flush=True)

    threading.Thread(target=reader, daemon=True).start()
    timer = QTimer()
    timer.timeout.connect(run_command)
    timer.start(20)
    print("APP UP", flush=True)
    app.exec()
    return 0


# ── the driver ─────────────────────────────────────────────────────────────

class Input:
    """SendInput, every event marked with MARK."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes as wt
        ULONG_PTR = ctypes.c_size_t

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD),
                        ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]

        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD),
                        ("dwFlags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]

        class HARDWAREINPUT(ctypes.Structure):
            _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]

        class _U(ctypes.Union):
            _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT)]

        class INPUT(ctypes.Structure):
            _anonymous_ = ("u",)
            _fields_ = [("type", wt.DWORD), ("u", _U)]

        self.ctypes, self.wt, self.INPUT = ctypes, wt, INPUT
        u = ctypes.WinDLL("user32", use_last_error=True)
        u.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
        u.SendInput.restype = wt.UINT
        u.MapVirtualKeyW.restype = wt.UINT
        u.GetForegroundWindow.restype = wt.HWND
        u.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
        u.GetSystemMetrics.restype = ctypes.c_int
        u.GetAsyncKeyState.argtypes = [ctypes.c_int]
        u.GetAsyncKeyState.restype = ctypes.c_short
        self.u = u

    def os_down(self, name: str) -> bool:
        """Whether the system holds the key down (its async key state)."""
        return bool(self.u.GetAsyncKeyState(KEYS[name][0]) & 0x8000)

    def key(self, name: str, up: bool) -> float:
        vk, scan, ext = KEYS[name]
        return self.vk(vk, up, scan, ext, name)

    def vk(self, vk: int, up: bool, scan=None, ext=False, name="") -> float:
        if scan is None:
            scan = self.u.MapVirtualKeyW(vk, 0) & 0xFF
        inp = self.INPUT()
        inp.type = 1
        inp.ki.wVk = vk
        inp.ki.wScan = scan
        inp.ki.dwFlags = (0x0002 if up else 0) | (0x0001 if ext else 0)
        inp.ki.dwExtraInfo = MARK
        t = now()
        sent = self.u.SendInput(1, self.ctypes.byref(inp), self.ctypes.sizeof(self.INPUT))
        if sent != 1:
            raise RuntimeError(f"SendInput refused {name or hex(vk)} "
                               f"({self.ctypes.get_last_error()})")
        return t

    def tap(self, name: str, hold_ms: float = 60) -> tuple:
        t0 = self.key(name, False)
        time.sleep(hold_ms / 1000)
        return t0, self.key(name, True)

    def hold(self, name: str, ms: float, repeat: bool = True) -> tuple:
        """Held as Windows delivers a held key: one key-down, then after the
        repeat delay (500 ms) a key-down every 33 ms, then one key-up."""
        t0 = self.key(name, False)
        end = t0 + ms
        nxt = t0 + 500
        while now() < end:
            if repeat and now() >= nxt:
                self.key(name, False)
                nxt += 33
            time.sleep(0.004)
        return t0, self.key(name, True)

    def click(self, x: int, y: int, button: int = 1) -> float:
        """A click at a screen point; button 3 is the right one."""
        down, up = (0x0008, 0x0010) if button == 3 else (0x0002, 0x0004)
        w = self.u.GetSystemMetrics(0)
        h = self.u.GetSystemMetrics(1)

        def mouse(flags, dx=0, dy=0):
            inp = self.INPUT()
            inp.type = 0
            inp.mi.dx, inp.mi.dy, inp.mi.dwFlags = dx, dy, flags
            inp.mi.dwExtraInfo = MARK
            self.u.SendInput(1, self.ctypes.byref(inp), self.ctypes.sizeof(self.INPUT))

        mouse(0x8001, int(x * 65535 / (w - 1)), int(y * 65535 / (h - 1)))   # move, absolute
        time.sleep(0.08)
        t = now()
        mouse(down)
        time.sleep(0.06)
        mouse(up)
        return t

    def foreground(self) -> int:
        return int(self.u.GetForegroundWindow() or 0)

    def rect(self, hwnd):
        r = self.wt.RECT()
        self.u.GetWindowRect(self.wt.HWND(hwnd), self.ctypes.byref(r))
        return r.left, r.top, r.right, r.bottom


def key_msgs(recs, vk=None, src=None) -> list:
    return [r for r in recs if r["k"] == "msg" and r["m"] in ("WM_KEYDOWN", "WM_KEYUP",
                                                               "WM_SYSKEYDOWN", "WM_SYSKEYUP")
            and (vk is None or r["vk"] == vk) and (src is None or r.get("src") == src)]


def sources(recs) -> dict:
    out: dict = {}
    for r in key_msgs(recs):
        out[r.get("src", "?")] = out.get(r.get("src", "?"), 0) + 1
    return out


class PlainWindow:
    """A small window of the check itself, not a game: it records every key
    message it is sent (time, message, vk, lParam)."""

    TITLE = "stand-in check: plain window"
    KEYMSG = {0x0100: "WM_KEYDOWN", 0x0101: "WM_KEYUP", 0x0102: "WM_CHAR",
              0x0104: "WM_SYSKEYDOWN", 0x0105: "WM_SYSKEYUP"}

    def __init__(self, x: int, y: int, w: int = 420, h: int = 180):
        self.msgs: list = []
        self.hwnd = 0
        ready = threading.Event()
        self.thread = threading.Thread(target=self._run, args=(x, y, w, h, ready),
                                       daemon=True)
        self.thread.start()
        ready.wait(5)

    def _run(self, x, y, w, h, ready):
        import ctypes
        from ctypes import wintypes as wt
        u = ctypes.WinDLL("user32", use_last_error=True)
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        LRESULT = ctypes.c_ssize_t
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
        u.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        u.DefWindowProcW.restype = LRESULT
        u.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int,
                                      ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND,
                                      wt.HMENU, wt.HINSTANCE, wt.LPVOID]
        u.CreateWindowExW.restype = wt.HWND
        u.LoadCursorW.argtypes = [wt.HINSTANCE, ctypes.c_void_p]
        u.LoadCursorW.restype = wt.HANDLE
        k.GetModuleHandleW.restype = wt.HMODULE

        def proc(hwnd, msg, wp, lp):
            name = self.KEYMSG.get(msg)
            if name is not None:
                self.msgs.append({"t": now(), "m": name, "vk": int(wp),
                                  "lp": int(lp or 0) & 0xFFFFFFFF})
            if msg == 0x0010:                      # WM_CLOSE
                u.DestroyWindow(hwnd)
                return 0
            if msg == 0x0002:                      # WM_DESTROY
                u.PostQuitMessage(0)
                return 0
            return u.DefWindowProcW(hwnd, msg, wp, lp)

        self._proc = WNDPROC(proc)

        class WNDCLASSW(ctypes.Structure):
            _fields_ = [("style", wt.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                        ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE),
                        ("hIcon", wt.HICON), ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH),
                        ("lpszMenuName", wt.LPCWSTR), ("lpszClassName", wt.LPCWSTR)]

        inst = k.GetModuleHandleW(None)
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._proc
        wc.hInstance = inst
        wc.hCursor = u.LoadCursorW(None, 32512)
        wc.hbrBackground = 6                       # COLOR_WINDOW + 1
        wc.lpszClassName = "TtmtStandinCheckPlain"
        u.RegisterClassW(ctypes.byref(wc))
        hwnd = u.CreateWindowExW(0, wc.lpszClassName, self.TITLE, 0x00CF0000 | 0x10000000,
                                 x, y, w, h, None, None, inst, None)
        self.hwnd = int(hwnd or 0)
        self._u = u
        ready.set()
        msg = wt.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            u.TranslateMessage(ctypes.byref(msg))
            u.DispatchMessageW(ctypes.byref(msg))

    def since(self, t0) -> list:
        return [m for m in list(self.msgs) if m["t"] >= t0]

    def close(self):
        if self.hwnd:
            self._u.PostMessageW(self.hwnd, 0x0010, 0, 0)
            self.thread.join(3)


REPRESS_GAP_MS = 300       # focus loss to the app's press, at most


def bit30(lp) -> int:
    """lParam bit 30 of a key message: 1 = the key was already down."""
    return (int(lp) >> 30) & 1


# ── the cases ──────────────────────────────────────────────────────────────

class Run:
    def __init__(self, c: Check, inp: Input, app: App, logs: str, args):
        self.c, self.inp, self.app, self.logs, self.args = c, inp, app, logs, args
        self.sds: list[Standin] = []
        self.timing: list = []

    def settle(self, s=0.5):
        time.sleep(s)

    def focus(self, sd: Standin) -> bool:
        if self.inp.foreground() != sd.hwnd:
            left, top, right, _ = self.inp.rect(sd.hwnd)
            self.inp.click(left + 90, top + 12)          # its title bar: no client click
            time.sleep(0.4)
        if self.inp.foreground() != sd.hwnd:
            return False
        end = time.monotonic() + 8
        while time.monotonic() < end:
            st = self.app.status()
            if str(st["active"]) == str(sd.hwnd) and st["strict"]:
                return True
            time.sleep(0.2)
        return False

    def wait_windows(self, n: int, limit=45) -> dict:
        end = time.monotonic() + limit
        st = {}
        while time.monotonic() < end:
            st = self.app.status()
            want = {str(sd.hwnd) for sd in self.sds}
            if len(st["windows"]) == n and want <= set(map(str, st["windows"])) \
                    and len(st["toons"]) == n and st["listening"]:
                return st
            time.sleep(0.3)
        return st

    def timing_for(self, label, sd: Standin, t_down, t_up, posts, vk=VK_UP):
        recs = sd.records(t_down - 5, t_up + 1500)
        mine = [p for p in posts if p[1] == sd.hwnd and p[3] == vk]
        post_down = next((p[0] for p in mine if p[2] == 0x0100 and p[0] >= t_down - 1), None)
        post_up = next((p[0] for p in mine if p[2] == 0x0101 and p[0] >= t_up - 1), None)
        msg_down = next((r["t"] for r in key_msgs(recs, vk) if r["m"] == "WM_KEYDOWN"), None)
        msg_up = next((r["t"] for r in key_msgs(recs, vk) if r["m"] == "WM_KEYUP" and r["t"] >= t_up - 1), None)
        move = next((r["t"] for r in recs if r["k"] == "pose" and r["t"] >= t_down), None)
        stop = next((r["t"] for r in recs if r["k"] == "speeds" and r["speed"] == 0 and r["t"] >= t_up), None)
        rate = fps(sd.records(t_down, t_up))

        def d(a, b):
            return None if a is None or b is None else round(b - a, 1)
        row = {"case": label, "window": f"stand-in {sd.n}", "fps": rate,
               "press_to_move": d(t_down, move), "press_app": d(t_down, post_down),
               "press_queue": d(post_down, msg_down), "press_frame": d(msg_down, move),
               "release_to_stop": d(t_up, stop), "release_app": d(t_up, post_up),
               "release_queue": d(post_up, msg_up), "release_frame": d(msg_up, stop)}
        self.timing.append(row)
        return row

    # F / B: keys in the focused and the background window
    def keys_case(self, tag: str, focused: Standin, others: list):
        c, inp = self.c, self.inp
        everyone = [focused] + others
        self.app.ask("CLEAR", "CLEARED")
        self.settle(0.3)
        t0, t1 = inp.hold("Up", 1000)
        self.settle(0.8)
        posts = self.app.posts()
        for sd in everyone:
            recs = sd.records(t0 - 1, t1 + 700)
            role = "focused" if sd is focused else "background"
            dist = walked(sd, t0 - 1, t1 + 700)
            injected = key_msgs(recs, VK_UP, "injected") + key_msgs(recs, VK_UP, "hardware")
            c.ok(f"[{tag}] Up held 1 s with auto-repeat: the {role} box walks about 16 once, "
                 f"no stutter",
                 inputs(recs, "forward") == [True, False] and speeds(recs) == [16.0, 0.0]
                 and 14.0 <= dist <= 18.0 and not injected,
                 f"walked {dist}, forward {inputs(recs, 'forward')}, speeds {speeds(recs)}, "
                 f"engine downs {count(recs, 'down', 'arrow_up')} repeats "
                 f"{count(recs, 'repeat', 'arrow_up')} ups {count(recs, 'up', 'arrow_up')}, "
                 f"messages {sources(key_msgs(recs, VK_UP))}", short(recs))
            self.timing_for(f"{tag} Up", sd, t0, t1, posts)
        for name, engine, bound in (("t", "t", "tasks"), ("x", "x", "unbound")):
            t0, t1 = inp.tap(name)
            self.settle(0.5)
            for sd in everyone:
                recs = sd.records(t0 - 1, t1 + 400)
                role = "focused" if sd is focused else "background"
                n_down, n_up = count(recs, "down", engine), count(recs, "up", engine)
                if bound == "unbound" and sd is not focused:
                    c.info(f"[{tag}] letter {name} ({bound}) in the {role} window",
                           f"engine {buttons(recs)}, messages {sources(recs)}")
                    continue
                c.ok(f"[{tag}] letter {name} ({bound}) reaches the {role} window once",
                     n_down == 1 and n_up == 1,
                     f"engine {buttons(recs)}, chars {[r['c'] for r in recs if r['k'] == 'char']}, "
                     f"messages {sources(recs)}", short(recs))
        for name, generic in (("Control_R", "control"), ("Shift_R", "shift"), ("Alt_R", "alt")):
            t0, t1 = inp.tap(name, 120)
            self.settle(0.9)
            for sd in everyone:
                recs = sd.records(t0 - 1, t1 + 800)
                role = "focused" if sd is focused else "background"
                extra = f", jumped {jumped(recs)}" if generic == "control" else ""
                good = count(recs, "down", generic) == 1 and count(recs, "up", generic) == 1
                if generic == "control":
                    good = good and jumped(recs) >= 1
                c.ok(f"[{tag}] {name} reaches the {role} window as the generic {generic}"
                     + (" and jumps" if generic == "control" else ""),
                     good, f"engine {buttons(recs)}{extra}, messages "
                     f"{[(r['m'], r.get('src')) for r in key_msgs(recs)]}", short(recs))
        t0, t1 = inp.tap("KP_8")
        self.settle(0.5)
        for sd in everyone:
            recs = sd.records(t0 - 1, t1 + 400)
            role = "focused" if sd is focused else "background"
            c.info(f"[{tag}] numpad 8 (unbound) in the {role} window",
                   f"engine {buttons(recs)}, chars {[r['c'] for r in recs if r['k'] == 'char']}, "
                   f"messages {[(r['m'], r['vk'], r.get('src')) for r in key_msgs(recs)]}")
        for sd in everyone:
            c.ok(f"[{tag}] nothing is left held in stand-in {sd.n}", not held_now(sd),
                 f"still down: {held_now(sd)}")

    # K: keysets
    def keyset_case(self, a: Standin, b: Standin):
        c, inp = self.c, self.inp
        self.app.ask(f"KEYSET {b.hwnd} WASD", "DONE KEYSET")
        self.settle(0.6)
        st = self.app.status()
        c.info("[K] stand-in 2 on the WASD keyset", f"toons {st['toons']}")
        t0, t1 = inp.hold("w", 600, repeat=False)
        self.settle(0.6)
        da, db = walked(a, t0 - 1, t1 + 500), walked(b, t0 - 1, t1 + 500)
        c.ok("[K] w moves the background toon on WASD and not the focused one on Default",
             db > 7 and da < 0.5, f"focused walked {da}, background walked {db}; background engine "
             f"{buttons(b.records(t0 - 1, t1 + 500))}, focused engine {buttons(a.records(t0 - 1, t1 + 500))}")
        t0, t1 = inp.hold("Up", 600, repeat=False)
        self.settle(0.6)
        da, db = walked(a, t0 - 1, t1 + 500), walked(b, t0 - 1, t1 + 500)
        c.ok("[K] Up moves the focused toon on Default and not the background one on WASD",
             da > 7 and db < 0.5, f"focused walked {da}, background walked {db}")
        t0, t1 = inp.tap("space", 120)
        self.settle(0.9)
        rb, ra = b.records(t0 - 1, t1 + 800), a.records(t0 - 1, t1 + 800)
        c.ok("[K] space (WASD's jump) reaches the background window as the game's jump, a Ctrl "
             "posted while no Ctrl is physically held, and it jumps",
             count(rb, "down", "control") == 1 and count(rb, "up", "control") == 1 and jumped(rb) >= 1,
             f"background engine {buttons(rb)}, messages {[(r['m'], r['vk'], r['ext'], r.get('src')) for r in key_msgs(rb)]}; "
             f"focused engine {buttons(ra)}", short(rb))
        self.app.ask(f"KEYSET {b.hwnd} Default", "DONE KEYSET")
        self.settle(0.6)

    # V: hidden keysets
    def hidden_sets_case(self, a: Standin, b: Standin):
        """Only set 0 and the sets a toon is on are routed: a key only a set
        no toon is on binds (hidden, or visible and unused) is neither
        withheld nor routed. Set 0 (the game client's own bindings) is
        routed even when hidden. Stand-in 1 (focused) stays on Default,
        stand-in 2 goes on Spare; Unused is visible with no toon on it."""
        c, inp, app = self.c, self.inp, self.app
        for name, keys in (("Hidden", HIDDEN_SET), ("Spare", SPARE_SET),
                           ("Unused", UNUSED_SET)):
            app.ask(f"ADDSET {name} {json.dumps(keys)}", "DONE ADDSET")
        app.ask("HIDE Hidden 1", "DONE HIDE")
        app.ask(f"KEYSET {b.hwnd} Spare", "DONE KEYSET")
        self.settle(0.4)
        before = {t["wid"]: t["keyset"] for t in app.status()["toons"]}
        app.ask(f"KEYSET {a.hwnd} Hidden", "DONE KEYSET")
        self.settle(0.6)
        st = app.status()
        now_on = {t["wid"]: t["keyset"] for t in st["toons"]}
        c.ok("[V] a hidden set cannot be chosen: stand-in 1 stays on its set",
             now_on.get(str(a.hwnd)) == before.get(str(a.hwnd)), f"before {before}, now {now_on}")
        grabbed = set(st["grabbed"])
        free, kept = {"i", "j", "l", "u", "m"}, {"k", "b", "c", "e", "f", "Up", "g", "t"}
        c.ok("[V] withheld: not the hidden set's own keys, nor m (only Unused binds it, no "
             "toon on it); the keys of the sets a toon is on; a key in the hidden set and in "
             "set 0 (g, t)",
             not (free & grabbed) and kept <= grabbed,
             f"freed but withheld {sorted(free & grabbed)}; missing {sorted(kept - grabbed)}; "
             f"withheld {sorted(grabbed)}")
        t0, t1 = inp.tap("i")
        self.settle(0.6)
        ra, rb = a.records(t0 - 1, t1 + 500), b.records(t0 - 1, t1 + 500)
        da, db = walked(a, t0 - 1, t1 + 500), walked(b, t0 - 1, t1 + 500)
        c.ok("[V] i (only the hidden set binds it) reaches the focused window natively once "
             "and moves no toon",
             count(ra, "down", "i") == 1 and count(ra, "up", "i") == 1
             and bool(key_msgs(ra, ord("I"), "injected")) and da < 0.5 and db < 0.5,
             f"focused engine {buttons(ra)}, messages {sources(ra)}; walked {da} / {db}",
             short(ra))
        c.info("[V] i in the background window", f"engine {buttons(rb)}, messages {sources(rb)}")
        t0, t1 = inp.hold("k", 600, repeat=False)
        self.settle(0.6)
        ra = a.records(t0 - 1, t1 + 500)
        da, db = walked(a, t0 - 1, t1 + 500), walked(b, t0 - 1, t1 + 500)
        c.ok("[V] k (the hidden set's reverse, Spare's forward) follows the visible set: the "
             "toon on Spare walks, the focused one on Default gets no k and stays",
             db > 7 and da < 0.5 and not key_msgs(ra, ord("K"), "injected"),
             f"focused walked {da}, Spare walked {db}; focused messages {sources(ra)}")
        t0, t1 = inp.hold("m", 600, repeat=False)
        self.settle(0.6)
        ra = a.records(t0 - 1, t1 + 500)
        da, db = walked(a, t0 - 1, t1 + 500), walked(b, t0 - 1, t1 + 500)
        c.ok("[V] m (forward of Unused, visible, no toon on it) is free: it reaches the "
             "focused window natively and no toon walks",
             da < 0.5 and db < 0.5 and count(ra, "down", "m") >= 1
             and bool(key_msgs(ra, ord("M"), "injected")),
             f"walked {da} / {db}; focused engine {buttons(ra)}, messages {sources(ra)}")
        app.ask("HIDE Default 1", "DONE HIDE")
        self.settle(0.6)
        st = app.status()
        on = {t["wid"]: t["keyset"] for t in st["toons"]}
        t0, t1 = inp.hold("Up", 600, repeat=False)
        self.settle(0.6)
        ra = a.records(t0 - 1, t1 + 500)
        da, db = walked(a, t0 - 1, t1 + 500), walked(b, t0 - 1, t1 + 500)
        c.ok("[V] set 0 hidden: its keys stay withheld; Up reaches the focused window only "
             "through the app, and no toon (both on other sets now) walks",
             "Up" in st["grabbed"] and not key_msgs(ra, VK_UP, "injected")
             and da < 0.5 and db < 0.5,
             f"toons on {on}; Up withheld {'Up' in st['grabbed']}; walked {da} / {db}; "
             f"focused messages {sources(ra)}")
        app.ask("HIDE Default 0", "DONE HIDE")
        for sd in (a, b):
            app.ask(f"KEYSET {sd.hwnd} Default", "DONE KEYSET")
        for name in ("Hidden", "Spare", "Unused"):
            app.ask(f"DELSET {name}", "DONE DELSET")
        self.settle(0.6)
        for sd in (a, b):
            c.ok(f"[V] nothing is left held in stand-in {sd.n}", not held_now(sd),
                 f"still down: {held_now(sd)}")

    # M: Ctrl physically held while arrows are posted
    def modifier_case(self, a: Standin, b: Standin):
        self._modifier_orders(a, b, "Ctrl is jump, withheld")
        # As in a config that never imported the game's settings.json: jump
        # on space, so no keyset binds Ctrl and the app does not withhold it.
        self.app.ask("BIND Default jump space", "DONE BIND")
        self.settle(0.8)
        st = self.app.status()
        self.c.ok("[M] a keyset change while a game has the focus updates the keys the app "
                  "withholds (else a key no keyset binds any more is withheld from the focused "
                  "window and sent to no one there)",
                  "Control_R" not in st["grabbed"] and "Control_L" not in st["grabbed"],
                  "Default's jump moved from Control_L to space; withheld now: "
                  + ", ".join(st["grabbed"]))
        # The user's way out: the focus goes to another window and back.
        self.focus(b)
        self.focus(a)
        st = self.app.status()
        self.c.info("[M] after the focus went to stand-in 2 and back, withheld",
                    ", ".join(st["grabbed"]))
        try:
            self._modifier_orders(a, b, "no keyset binds Ctrl")
        finally:
            self.app.ask("BIND Default jump Control_L", "DONE BIND")
            self.settle(0.8)
            self.focus(b)
            self.focus(a)

    def _modifier_orders(self, a: Standin, b: Standin, setup: str):
        c, inp = self.c, self.inp
        for order in ("arrow first", "Ctrl first"):
            t0 = inp.key("Control_R", False)
            time.sleep(0.15)
            inp.key("Up", False)
            time.sleep(0.6)
            if order == "arrow first":
                inp.key("Up", True)
                time.sleep(0.15)
                t1 = inp.key("Control_R", True)
            else:
                inp.key("Control_R", True)
                time.sleep(0.3)
                t1 = inp.key("Up", True)
            self.settle(1.0)
            for sd in (a, b):
                recs = sd.records(t0 - 1, t1 + 900)
                role = "focused" if sd is a else "background"
                named = [r["b"] for r in recs if r["k"] == "down"]
                fw = inputs(recs, "forward")
                ok = fw == [True, False] and speeds(recs)[-1:] == [0.0] and jumped(recs) >= 1
                msgs = [(r["m"], r["vk"], r["ext"], r.get("src"),
                         "L" * r["live"]["l"] + "R" * r["live"]["r"] if "live" in r else "")
                        for r in key_msgs(recs)]
                c.ok(f"[M] {setup}: Ctrl held, Up pressed and released ({order} released): the "
                     f"{role} box jumps, walks, and stops",
                     ok, f"engine threw {named}, forward {fw}, speeds {speeds(recs)}, jumps "
                     f"{jumped(recs)}, walked {walked(sd, t0 - 1, t1 + 900)}, messages (msg, vk, "
                     f"ext, source, sides the OS has down) {msgs}", short(recs))
        for sd in (a, b):
            c.ok(f"[M] nothing is left held in stand-in {sd.n}", not held_now(sd),
                 f"still down: {held_now(sd)}")

    # C: the focus moves mid-hold
    def focus_change_case(self, a: Standin, b: Standin):
        c, inp = self.c, self.inp
        t0 = inp.key("Up", False)
        time.sleep(0.5)
        left, top, _, _ = inp.rect(b.hwnd)
        inp.click(left + 90, top + 12)
        time.sleep(0.5)
        t1 = inp.key("Up", True)
        self.settle(1.0)
        moved_to = inp.foreground()
        for sd in (a, b):
            recs = sd.records(t0 - 1, t1 + 900)
            role = "was focused" if sd is a else "took the focus"
            fw = inputs(recs, "forward")
            sp = speeds(recs)
            c.ok(f"[C] Up held, focus moved to the other window, then released: the box that "
                 f"{role} ends stopped with nothing held",
                 (not fw or fw[-1] is False) and (not sp or sp[-1] == 0.0) and not held_now(sd),
                 f"forward {fw}, speeds {sp}, walked {walked(sd, t0 - 1, t1 + 900)}, "
                 f"foreground {[(r['k'], r['on'], r.get('held')) for r in recs if r['k'] in ('fg', 'osfg')]}, "
                 f"engine {buttons(recs)}, messages {[(r['m'], r['vk'], r.get('src')) for r in key_msgs(recs)]}",
                 short(recs))
        c.info("[C] the foreground after the click", f"{moved_to} (stand-in 2 is {b.hwnd})")
        recs = a.records(t0 - 1, t1 + 900)
        fwd = [(r["t"], r["on"]) for r in recs if r["k"] == "input" and r["name"] == "forward"]
        off = next((t for t, on in fwd if not on), None)
        lost = next((r["t"] for r in recs if r["k"] == "osfg" and not r["on"]), None)
        # Its engine drops the key at WM_KILLFOCUS (focus_lost); the app
        # presses it again only after that, or the press would be dropped
        # with the rest. So: off at the focus loss, on again within
        # REPRESS_GAP_MS, then on until the release.
        back = next((t for t, on in fwd if on and off is not None and t > off), None)
        last_off = next((t for t, on in reversed(fwd) if not on), None)
        c.ok(f"[C] the box that lost the focus keeps walking until the key is released (it is "
             f"still held, and that toon now takes the keys in the background): its engine "
             f"drops the key with the focus and the app presses it again within "
             f"{REPRESS_GAP_MS} ms",
             off is not None and back is not None and back - off <= REPRESS_GAP_MS
             and last_off is not None and last_off >= t1 - 5
             and sum(1 for _, on in fwd if not on) == 2,
             f"forward {[(round(t - t0), on) for t, on in fwd]} (ms after the press), "
             f"forward went off {None if off is None else round(off - t0)} ms after the press, "
             f"the focus left at {None if lost is None else round(lost - t0)} ms, the key was "
             f"released at {round(t1 - t0)} ms; messages to it "
             f"{[(r['m'], round(r['t'] - t0), r.get('src')) for r in key_msgs(recs)]}, engine "
             f"{[(r['k'], r['b'], round(r['t'] - t0)) for r in recs if r['k'] in ('down', 'up')]}")

    # T: chat
    def chat_case(self, a: Standin, b: Standin):
        c, inp = self.c, self.inp
        for mode, word in (("focused_only", "hi"), ("all_toons", "yo")):
            self.app.ask(f"SETTING chat_handling_mode {json.dumps(mode)}", "DONE SETTING")
            self.settle(0.4)
            t0, _ = inp.tap("Return")
            time.sleep(0.25)
            for ch in word:
                inp.tap(ch, 50)
                time.sleep(0.12)
            time.sleep(0.2)
            _, t1 = inp.tap("Return")
            self.settle(0.8)
            for sd in (a, b):
                recs = sd.records(t0 - 1, t1 + 700)
                chat = [(r["state"], r["text"]) for r in recs if r["k"] == "chat"]
                role = "focused" if sd is a else "background"
                want = [("open", ""), ("sent", word)] if (sd is a or mode == "all_toons") else []
                c.ok(f"[T] chat ({mode}): Enter, '{word}', Enter in the focused window; the "
                     f"{role} window's chat line: {want or 'untouched'}",
                     chat == want and walked(sd, t0 - 1, t1 + 700) < 0.5,
                     f"chat {chat}, text {[r['text'] for r in recs if r['k'] == 'chat-text']}, "
                     f"engine {buttons(recs)}, messages {sources(recs)}", short(recs))
        self.app.ask('SETTING chat_handling_mode "focused_only"', "DONE SETTING")

    # A: keep-alive
    def keep_alive_case(self, a: Standin, b: Standin):
        c = self.c
        line = self.app.ask("KEEPALIVE jump", "KEEPALIVE ")
        fields = dict(x.split("=", 1) for x in line.split()[1:])
        t0 = float(fields["t"])
        self.settle(1.0)
        for sd in (a, b):
            recs = sd.records(t0 - 1, t0 + 900)
            c.ok(f"[A] a keep-alive cycle (jump) makes stand-in {sd.n} jump",
                 count(recs, "down", "control") == 1 and count(recs, "up", "control") == 1
                 and jumped(recs) >= 1,
                 f"fired {fields['fired']}, engine {buttons(recs)}, messages "
                 f"{[(r['m'], r['vk'], r['ext'], r.get('src')) for r in key_msgs(recs)]}", short(recs))

    # S: click sync
    # ── H: a key keeps the disposition of its key-down ──────────────────

    def _focus_title(self, hwnd: int) -> bool:
        left, top, _, _ = self.inp.rect(hwnd)
        self.inp.click(left + 90, top + 12)
        time.sleep(0.3)
        return self.inp.foreground() == hwnd

    def _repeats(self, name: str, n: int = 6):
        for _ in range(n):
            self.inp.key(name, False)
            time.sleep(0.033)

    def hook_case(self, a: Standin, b: Standin):
        c, inp, app = self.c, self.inp, self.app
        plain = PlainWindow(330, 520)
        try:
            self._hook_keyset_edit(a, b)
            self._hook_keyset_edit(a, b, plain)
            self._hook_focus_moves(a, b, plain)
        finally:
            # A key the system still holds would follow the next case.
            if plain.hwnd and self._focus_title(plain.hwnd):
                for name in ("Up", "j"):
                    if inp.os_down(name):
                        inp.tap(name, 30)
                        c.info("[H] a key the system still held was released in the plain "
                               "window", name)
            plain.close()
            app.ask(f"PASSTHRU {b.hwnd} 0", "DONE PASSTHRU")
            self.focus(a)

    def _hook_keyset_edit(self, a: Standin, b: Standin, plain=None):
        """j is no keyset's key: it goes down natively to the focused game.
        A keyset edit binds it while it is held; its repeats and its key-up
        must still reach the focused game natively. With ``plain``, the focus
        first goes to the plain window and back while j is held: the app's
        hook stops and starts again, and loses its own record of j."""
        c, inp, app = self.c, self.inp, self.app
        how = " (after the focus went to a plain window and back)" if plain else ""
        if not c.ok(f"[H] stand-in 1 has the foreground{how}", self.focus(a)):
            return
        t0 = inp.key("j", False)
        time.sleep(0.3)
        if plain is not None:
            away = self._focus_title(plain.hwnd)
            time.sleep(0.3)
            back = self._focus_title(a.hwnd)
            time.sleep(0.4)
            if not c.ok("[H] the focus went to the plain window and back with j held",
                        away and back, f"foreground {inp.foreground()}"):
                inp.key("j", True)
                return
        app.ask("BIND Default jump j", "DONE BIND")
        time.sleep(0.5)
        t_edit = now()
        self._repeats("j")
        t1 = inp.key("j", True)
        self.settle(0.7)
        ra, rb = a.records(t0 - 1, t1 + 600), b.records(t0 - 1, t1 + 600)
        msgs = [(r["m"], r.get("src"), bit30(r.get("lp", 0)), round(r["t"] - t0))
                for r in key_msgs(ra, 0x4A)]
        ups = [r for r in key_msgs(ra, 0x4A) if r["m"] == "WM_KEYUP" and r["t"] >= t1 - 1]
        down_left = inp.os_down("j")
        c.ok(f"[H] a key held natively, bound by a keyset edit mid-hold{how}: its key-up still "
             "reaches the focused game and nothing stays down",
             bool(ups) and count(ra, "up", "j") >= 1 and not down_left,
             f"focused window's j messages (message, source, bit 30, ms) {msgs}; engine downs "
             f"{count(ra, 'down', 'j')} ups {count(ra, 'up', 'j')}; system holds j: {down_left}")
        c.info(f"[H] what the router did with that key after the edit{how} (each toon's engine)",
               f"focused {buttons(a.records(t_edit, t1 + 600))}, background "
               f"{buttons(b.records(t_edit, t1 + 600))}; jumps focused "
               f"{jumped(a.records(t_edit, t1 + 600))} background {jumped(rb)}")
        app.ask("BIND Default jump Control_L", "DONE BIND")
        time.sleep(0.5)

    def _hook_focus_moves(self, a: Standin, b: Standin, plain: PlainWindow):
        """Up goes down withheld (stand-in 1 on Default has the focus); the
        focus then goes to a window where Up would be native. That window
        gets no press: no repeat, no key-up, nothing left down."""
        c, inp, app = self.c, self.inp, self.app
        app.ask(f"PASSTHRU {b.hwnd} 1", "DONE PASSTHRU")
        self.settle(0.6)
        for label, target in (("a stand-in on passthru", b), ("a plain window", plain)):
            if not self.focus(a):
                c.ok(f"[H] ({label}) stand-in 1 has the foreground", False)
                continue
            t0 = inp.key("Up", False)
            time.sleep(0.4)
            if not c.ok(f"[H] ({label}) the focus moved there with Up held",
                        self._focus_title(target.hwnd), f"foreground {inp.foreground()}"):
                inp.key("Up", True)
                continue
            t_rep = now()
            self._repeats("Up")
            t1 = inp.key("Up", True)
            self.settle(0.8)
            down_left = inp.os_down("Up")
            if isinstance(target, PlainWindow):
                got = [(m["m"], m["vk"], bit30(m["lp"]), round(m["t"] - t_rep))
                       for m in target.since(t_rep) if m["vk"] in (0x26, 0)]
                pressed = any(m[0] == "WM_KEYDOWN" for m in got)
                ok = not got and not down_left
                detail = f"its key messages for Up (message, vk, bit 30, ms) {got}"
            else:
                rt = target.records(t_rep - 1, t1 + 700)
                got = [(r["m"], r.get("src"), bit30(r.get("lp", 0)), round(r["t"] - t_rep))
                       for r in key_msgs(rt, VK_UP)]
                pressed = count(rt, "down", "arrow_up") > 0
                ok = not pressed and not got and "arrow_up" not in held_now(target) \
                    and walked(target, t_rep, t1 + 700) < 0.5 and not down_left
                detail = (f"its Up messages (message, source, bit 30, ms) {got}; engine "
                          f"{buttons(rt)}; walked {walked(target, t_rep, t1 + 700)}; "
                          f"still held {held_now(target)}")
            first = next((g for g in got if g[0] == "WM_KEYDOWN"), None)
            c.ok(f"[H] Up went down withheld, the focus moved to {label}: no press there and "
                 f"nothing stays down", ok,
                 f"{detail}; it took a press: {pressed}; system holds Up: {down_left}")
            if first is not None:
                c.info(f"[H] ({label}) bit 30 of the first Up key-down that reached it",
                       f"{first[2]} ({'already down' if first[2] else 'a new press'})")
            ra = a.records(t0 - 1, t1 + 700)
            c.ok(f"[H] ({label}) the window that lost the focus ends with nothing held",
                 "arrow_up" not in held_now(a), f"engine {buttons(ra)}, held {held_now(a)}")
        app.ask(f"PASSTHRU {b.hwnd} 0", "DONE PASSTHRU")
        self.settle(0.6)

    # ── R: arrange ─────────────────────────────────────────────────────

    def _arr_wait(self, pred, limit=6.0) -> dict:
        end = time.monotonic() + limit
        st = {}
        while time.monotonic() < end:
            st = self.app.status().get("arrange", {})
            if pred(st):
                return st
            time.sleep(0.1)
        return st

    def _hand_move(self, sd: Standin, x: int, y: int) -> tuple:
        """Move a window as a player would (no pointer held: the driver's own
        SetWindowPos), and return its window rectangle."""
        import ctypes
        u = ctypes.windll.user32
        left, top, right, bottom = self.inp.rect(sd.hwnd)
        u.SetWindowPos(sd.hwnd, None, x, y, right - left, bottom - top, 0x0004 | 0x0010)
        return self.inp.rect(sd.hwnd)

    def arrange_case(self, a: Standin, b: Standin, sds: list):
        c, app = self.c, self.app
        mark = len(app.all)
        app.ask("ARRANGE on", "DONE ARRANGE")
        st = self._arr_wait(lambda st: all((st.get(str(sd.hwnd)) or {}).get("expected")
                                           for sd in (a, b)))
        lines = arr_lines(app.all[mark:])
        stamp = next((t for _, t in lines if t.startswith("[Arrange] on")), "")
        main_id = next((p[len("main="):] for p in stamp.split() if p.startswith("main=")), "")
        c.ok("[R] switched on with two running stand-ins: both placed and watched, no refused "
             "line", all((st.get(str(sd.hwnd)) or {}).get("expected") for sd in (a, b))
             and not any("refused" in t for _, t in lines),
             f"{stamp}; " + "; ".join(t for _, t in lines if not t.startswith("[Arrange] on")))
        self._startup_timeline(sds)
        # Each run ends with a pass on a main-screen change: to the screen's
        # own id, then back to "" (both are changes, both schedule a pass).
        self._late_move(b, False, main_id)
        self._late_move(b, True, "")

    def _startup_timeline(self, sds: list):
        """A stand-in that opens while Arrange is on: when its window opened,
        when it began reading messages, and what the arranger made of it."""
        c, app = self.c, self.app
        mark = len(app.all)
        sd = Standin(3, self.logs, self.args.fps, self.args.display)
        sds.append(sd)
        self.wait_windows(3)
        time.sleep(3.0)
        recs = sd.records()
        t = {k: next((r["t"] for r in recs if r["k"] == k), None)
             for k in ("opening", "opened", "built", "ready")}
        first_msg = next((r["t"] for r in recs if r["k"] == "msg"), None)
        moved = win_msgs(recs, ("WM_WINDOWPOSCHANGED",))
        lines = arr_lines(app.all[mark:], sd.hwnd, reads=True)
        base = t["opened"] or 0
        rel = (lambda v: None if v is None else round(v - base))
        st = app.status().get("arrange", {}).get(str(sd.hwnd), {})
        c.info("[R] stand-in 3 opened while Arrange is on (ms from its window opening)",
               f"built {rel(t['built'])}, ready {rel(t['ready'])}, first message read "
               f"{rel(first_msg)}; arranger: " + "; ".join(f"{rel(x)} {y}" for x, y in lines)
               + "; its WM_WINDOWPOSCHANGED: "
               + ", ".join(f"{rel(r['t'])} ({r['x']},{r['y']},{r['cx']},{r['cy']})" for r in moved)
               + f"; controller now {st}")
        sd.stop()
        sds.remove(sd)
        self.wait_windows(2)
        time.sleep(2.0)

    def _late_move(self, b: Standin, busy: bool, main_id: str):
        """Arrange now moves a hand-moved window back. ``busy``: the window's
        thread is busy (STALL) when the move is asked for, so it takes the
        move only later. Then the window is moved by hand again and another
        pass runs: a window the player moved floats and stays put."""
        c, app = self.c, self.app
        how = "busy for 2.5 s" if busy else "running"
        self._hand_move(b, 300, 200)
        st = self._arr_wait(lambda st: (st.get(str(b.hwnd)) or {}).get("floating"), 5.0)
        if not c.ok(f"[R] ({how}) a window moved by hand floats",
                    (st.get(str(b.hwnd)) or {}).get("floating"), json.dumps(st)):
            return
        if busy:
            sent = now()
            b.send("STALL 2500")
            end = time.monotonic() + 2.0
            while time.monotonic() < end and not any(r["k"] == "stall"
                                                     for r in b.records(sent)):
                time.sleep(0.02)
        mark = len(app.all)
        t0 = now()
        app.ask("ARRANGE now", "DONE ARRANGE")
        if busy:
            # Another pass while the game has not taken the move: it must
            # not ask again (one move at a time per window).
            time.sleep(0.6)
            app.ask("ARRANGE now", "DONE ARRANGE")
            time.sleep(3.4)
        else:
            time.sleep(2.0)
        lines = arr_lines(app.all[mark:], b.hwnd, reads=True)
        target = None
        for _, text in lines:
            if text.startswith("PLACE "):
                target = json.loads(text.split(" ", 2)[2].rsplit(" ok=", 1)[0])
        recs = b.records(t0 - 50, now())
        moved = win_msgs(recs, ("WM_WINDOWPOSCHANGED",))
        stall_end = next((r["t"] for r in recs if r["k"] == "stall-end"), None)
        st = app.status().get("arrange", {}).get(str(b.hwnd), {})
        refused = [y for _, y in lines if "refused" in y]
        detail = ("; ".join(f"{round(x - t0)} {y}" for x, y in lines)
                  + f"; stall ended {None if stall_end is None else round(stall_end - t0)}"
                  + "; its WM_WINDOWPOSCHANGED: "
                  + ", ".join(f"{round(r['t'] - t0)} ({r['x']},{r['y']},{r['cx']},{r['cy']})"
                              for r in moved) + f"; controller now {st}")
        c.ok(f"[R] ({how}) Arrange now moves it back, and a window that did move is not called "
             f"refused (and is watched again)",
             bool(moved) and not refused and st.get("expected") is not None
             and target is not None, detail)
        if busy:
            places = [x for x, y in lines if y.startswith("PLACE ")
                      and (stall_end is None or x < stall_end)]
            pend = [y for _, y in lines if "not answering" in y]
            answered = [y for _, y in lines if "answered after" in y]
            c.ok(f"[R] ({how}) asked once while the game was busy, through two passes; "
                 f"'pending' said once; answered once the game was free",
                 len(places) == 1 and len(pend) == 1 and len(answered) == 1,
                 f"moves asked before the stall ended {len(places)}; pending lines {pend}; "
                 f"answered {answered}")
        # The player moves it again; the next pass (the main screen changed)
        # must leave it where it was put.
        put = self._hand_move(b, 320, 220)
        st = self._arr_wait(lambda st: (st.get(str(b.hwnd)) or {}).get("floating"), 5.0)
        mark = len(app.all)
        app.ask(f"SETTING arrange_main_screen {json.dumps(main_id)}", "DONE SETTING")
        time.sleep(2.0)
        after = self.inp.rect(b.hwnd)
        lines = arr_lines(app.all[mark:])
        c.ok(f"[R] ({how}) moved by hand again, it floats and the next pass leaves it where it "
             f"was put", after == put,
             f"put at {put}, now {after}; controller {st.get(str(b.hwnd))}; "
             + "; ".join(y for _, y in lines))
        app.ask("ARRANGE now", "DONE ARRANGE")
        time.sleep(2.0)

    # ── C: the focus moves while a key is held ─────────────────────────

    def _app_keys(self, sd, t0, t1, vk=VK_UP) -> tuple:
        """The app's own key-downs and key-ups for vk to a stand-in (posted:
        no input source)."""
        msgs = [r for r in key_msgs(sd.records(t0, t1), vk) if r.get("src") == "none"]
        return ([r for r in msgs if r["m"] == "WM_KEYDOWN"],
                [r for r in msgs if r["m"] == "WM_KEYUP"])

    def _hold_across(self, target_hwnd: int, name="Up", before=0.5, after=0.9) -> tuple:
        """name goes down; the focus moves to target_hwnd (a title click)
        `before` s later; Windows' repeats every 33 ms from then; up `after`
        s after the move. (t0, t_move, t1, moved)."""
        inp = self.inp
        t0 = inp.key(name, False)
        time.sleep(before)
        t_move = now()
        moved = self._focus_title(target_hwnd)
        end = t_move + after * 1000
        while now() < end:
            inp.key(name, False)
            time.sleep(0.033)
        t1 = inp.key(name, True)
        self.settle(0.8)
        return t0, t_move, t1, moved

    def _window_verdict(self, case, label, sd, t0, t_move, t1, keeps: bool, pressed: bool):
        """keeps: walks from the move to the release; else still after the
        move. pressed: the app pressed this window (one key-up from it)."""
        c = self.c
        downs, ups = self._app_keys(sd, t0 - 1, t1 + 700)
        recs = sd.records(t0 - 1, t1 + 700)
        after = walked(sd, t_move + 500, t1)
        sp = speeds(recs)
        stopped = (not sp or sp[-1] == 0.0) and "arrow_up" not in held_now(sd)
        moving = after > 2.0 if keeps else after < 0.5
        c.ok(f"[C] ({case}) {label} {'keeps walking until the release' if keeps else 'stays still after the move'}, "
             f"ends stopped, {'one key-up' if pressed else 'no key-up'} from the app",
             moving and stopped and len(ups) == (1 if pressed else 0),
             f"walked {after} from the move to the release; app key-downs at "
             f"{[round(r['t'] - t0) for r in downs]} ms, key-ups at {[round(r['t'] - t0) for r in ups]} ms; "
             f"the move at {round(t_move - t0)} ms, the release at {round(t1 - t0)} ms; "
             f"engine {buttons(recs)}; still held {held_now(sd)}")

    def focus_move_cases(self, a: Standin, b: Standin):
        c, app = self.c, self.app
        plain = PlainWindow(330, 520)
        try:
            # keyset A -> keyset B (b on WASD does not take Up)
            app.ask(f"KEYSET {b.hwnd} WASD", "DONE KEYSET")
            self.settle(0.6)
            if c.ok("[C] (to another keyset) stand-in 1 has the foreground", self.focus(a)):
                t0, tm, t1, moved = self._hold_across(b.hwnd)
                if c.ok("[C] (to another keyset) the focus moved", moved):
                    self._window_verdict("to another keyset", "the window that lost the focus",
                                         a, t0, tm, t1, keeps=True, pressed=True)
                    self._window_verdict("to another keyset", "the window that gained it (WASD)",
                                         b, t0, tm, t1, keeps=False, pressed=False)
            app.ask(f"KEYSET {b.hwnd} Default", "DONE KEYSET")
            # keyset -> passthru: the keyset toon keeps walking, the passthru one stays still
            app.ask(f"PASSTHRU {b.hwnd} 1", "DONE PASSTHRU")
            self.settle(0.6)
            if c.ok("[C] (to passthru) stand-in 1 has the foreground", self.focus(a)):
                t0, tm, t1, moved = self._hold_across(b.hwnd)
                if c.ok("[C] (to passthru) the focus moved", moved):
                    self._window_verdict("to passthru", "the keyset window that lost the focus",
                                         a, t0, tm, t1, keeps=True, pressed=True)
                    self._window_verdict("to passthru", "the passthru window that gained it",
                                         b, t0, tm, t1, keeps=False, pressed=False)
                    got = key_msgs(b.records(tm, t1 + 700), VK_UP)
                    c.ok("[C] (to passthru) the passthru window gets no Up at all (the key "
                         "went down withheld)", not got,
                         str([(r["m"], r.get("src"), bit30(r.get("lp", 0))) for r in got]))
            app.ask(f"PASSTHRU {b.hwnd} 0", "DONE PASSTHRU")
            # passthru -> keyset: the passthru toon stops, the keyset toon keeps walking
            app.ask(f"PASSTHRU {a.hwnd} 1", "DONE PASSTHRU")
            self.settle(0.6)
            if c.ok("[C] (from passthru) stand-in 1 (passthru) has the foreground",
                    self._focus_title(a.hwnd)):
                time.sleep(0.4)
                t0, tm, t1, moved = self._hold_across(b.hwnd)
                if c.ok("[C] (from passthru) the focus moved", moved):
                    self._window_verdict("from passthru", "the passthru window that lost the focus",
                                         a, t0, tm, t1, keeps=False, pressed=False)
                    self._window_verdict("from passthru", "the keyset window that gained it",
                                         b, t0, tm, t1, keeps=True, pressed=True)
            app.ask(f"PASSTHRU {a.hwnd} 0", "DONE PASSTHRU")
            self.settle(0.6)
            # game -> non-game: every toon stops
            if c.ok("[C] (to a plain window) stand-in 1 has the foreground", self.focus(a)):
                t0, tm, t1, moved = self._hold_across(plain.hwnd)
                if c.ok("[C] (to a plain window) the focus moved", moved):
                    for label, sd in (("stand-in 1", a), ("stand-in 2", b)):
                        downs, ups = self._app_keys(sd, t0 - 1, t1 + 700)
                        recs = sd.records(t0 - 1, t1 + 700)
                        fw = inputs(recs, "forward")
                        off = next((r["t"] for r in recs if r["k"] == "input"
                                    and r["name"] == "forward" and r["on"] is False
                                    and r["t"] >= tm), None)
                        c.ok(f"[C] (to a plain window) {label} stops at the move and gets one "
                             f"key-up from the app",
                             off is not None and off - tm < 600 and len(ups) == 1
                             and walked(sd, tm + 600, t1) < 0.5,
                             f"forward {fw}; stopped {None if off is None else round(off - tm)} ms "
                             f"after the move; app key-ups {len(ups)}")
                    got = [m for m in plain.since(tm) if m["vk"] == VK_UP]
                    c.ok("[C] (to a plain window) the plain window gets no Up", not got,
                         str([(m["m"], bit30(m["lp"])) for m in got]))
            # game -> non-game -> the same game, the key still down: the app
            # released both toons at the first move and presses neither again
            # (the hook keeps the key withheld; its repeats are no press)
            if c.ok("[C] (there and back) stand-in 1 has the foreground", self.focus(a)):
                inp = self.inp
                t0 = inp.key("Up", False)
                time.sleep(0.5)
                t_out = now()
                out = self._focus_title(plain.hwnd)
                end = now() + 600
                while now() < end:
                    inp.key("Up", False)
                    time.sleep(0.033)
                t_back = now()
                back = self._focus_title(a.hwnd)
                end = now() + 900
                while now() < end:
                    inp.key("Up", False)
                    time.sleep(0.033)
                t1 = inp.key("Up", True)
                self.settle(0.8)
                if c.ok("[C] (there and back) the focus went to the plain window and back",
                        out and back, f"foreground {self.inp.foreground()}"):
                    for label, sd in (("stand-in 1 (focused again)", a), ("stand-in 2", b)):
                        downs, ups = self._app_keys(sd, t0 - 1, t1 + 700)
                        again = [r for r in downs if r["t"] >= t_out]
                        recs = sd.records(t_back, t1 + 700)
                        late = walked(sd, t_back + 500, t1)
                        c.ok(f"[C] (there and back, Up still down) {label} is not pressed again, "
                             f"does not walk after the return and got one key-up from the app",
                             not again and len(ups) == 1 and late < 0.5
                             and "arrow_up" not in held_now(sd),
                             f"app key-downs after the first move {len(again)}, key-ups "
                             f"{[round(r['t'] - t0) for r in ups]} ms (the move at "
                             f"{round(t_out - t0)} ms); walked {late} after the return; Up "
                             f"messages after the return "
                             f"{[(r['m'], r.get('src'), bit30(r.get('lp', 0))) for r in key_msgs(recs, VK_UP)]}")
                    got = [m for m in plain.since(t_out) if m["vk"] == VK_UP]
                    c.ok("[C] (there and back) the plain window gets no Up", not got,
                         str([(m["m"], bit30(m["lp"])) for m in got]))
                    c.ok("[C] (there and back) the system does not hold Up at the end",
                         not self.inp.os_down("Up"))
            # non-game -> game with the key still down: the app presses no
            # toon (the key went down natively). The window that gains the
            # focus gets the key's native repeats, as it would with no app
            # running; Panda 1.10.16 on Windows takes the first of them as a
            # press whatever lParam bit 30 says (WM_KEYDOWN always reaches
            # handle_keypress there), so that window walks by itself.
            if c.ok("[C] (from a plain window) the plain window has the foreground",
                    self._focus_title(plain.hwnd)):
                time.sleep(0.4)
                t0, tm, t1, moved = self._hold_across(a.hwnd)
                if c.ok("[C] (from a plain window) the focus moved to stand-in 1", moved):
                    for label, sd in (("stand-in 1 (gained the focus)", a),
                                      ("stand-in 2", b)):
                        downs, ups = self._app_keys(sd, t0 - 1, t1 + 700)
                        recs = sd.records(tm, t1 + 700)
                        native = [(r['m'], r.get('src'), bit30(r.get('lp', 0)))
                                  for r in key_msgs(recs, VK_UP)]
                        detail = (f"app key-downs {len(downs)} key-ups {len(ups)}; walked "
                                  f"{walked(sd, tm, t1 + 300)}; engine "
                                  f"{[(r['k'], r['b'], round(r['t'] - tm)) for r in recs if r['k'] in ('down', 'up')]}"
                                  f" (ms after the move); Up messages {native}")
                        if sd is a:
                            c.ok(f"[C] (from a plain window, Up still down) {label}: the app "
                                 f"sends it nothing, and it ends stopped",
                                 not downs and not ups and "arrow_up" not in held_now(sd),
                                 detail)
                            c.info(f"[C] (from a plain window, Up still down) {label}: what its "
                                   f"engine made of the native repeats", detail)
                        else:
                            c.ok(f"[C] (from a plain window, Up still down) {label} is not "
                                 f"pressed and does not walk",
                                 not downs and not ups and walked(sd, tm, t1 + 300) < 0.5
                                 and "arrow_up" not in held_now(sd), detail)
            self.focus(a)
            self._order_case(a, b, self.args.order_moves)
        finally:
            plain.close()
            app.ask(f"PASSTHRU {a.hwnd} 0", "DONE PASSTHRU")
            app.ask(f"PASSTHRU {b.hwnd} 0", "DONE PASSTHRU")
            self.focus(a)

    def _order_case(self, a: Standin, b: Standin, trials: int = 10):
        """The app presses the held key again in the window that lost the
        focus only after its engine had the loss: across `trials` moves, the
        app's key-downs that window read before its WM_KILLFOCUS (lost to
        the engine's drop) must be none."""
        c, app = self.c, self.app
        early, pressed, made, drained, gaps, kills = 0, 0, 0, [], [], []
        mark = len(app.all)
        frm, to = a, b
        for i in range(trials):
            if self.inp.foreground() != frm.hwnd and not self._focus_title(frm.hwnd):
                continue
            time.sleep(0.3)
            t0, tm, t1, moved = self._hold_across(to.hwnd, before=0.4, after=0.5)
            if moved:
                made += 1
            recs = frm.records(tm - 1, t1 + 300)
            kill = next((r["t"] for r in recs if r["k"] == "msg" and r["m"] == "WM_KILLFOCUS"), None)
            downs, _ = self._app_keys(frm, tm - 1, t1)
            # Drained: the app released a stand-in before the key was up (the
            # router took the move for the focus leaving the games).
            if any(self._app_keys(sd, tm - 1, t1 - 5)[1] for sd in (a, b)):
                drained.append(i + 1)
            if downs:
                pressed += 1
                if kill is None or downs[0]["t"] < kill:
                    early += 1
                else:
                    gaps.append(round(downs[0]["t"] - kill, 1))
            frm, to = to, frm
        nobody = [ln for ln in app.all[mark:] if "no window has the focus" in str(ln)]
        c.ok(f"[C] order: in {trials} moves the window that lost the focus was pressed again "
             f"after its WM_KILLFOCUS every time, never before",
             early == 0 and made >= trials - 1 and pressed == made,
             f"moves made {made}, pressed again {pressed}, read before WM_KILLFOCUS {early}; "
             f"WM_KILLFOCUS to the press it read: {sorted(gaps)} ms")
        c.ok(f"[C] order: no move between the two games drained a held key, and the app never "
             f"saw no window with the focus",
             not drained and not nobody,
             f"drained moves {drained}; app lines {nobody[:4]}")

    def click_sync_case(self, a: Standin, b: Standin):
        c, inp = self.c, self.inp
        for sd in (a, b):
            self.app.ask(f"CLICKSYNC {sd.hwnd} 1", "DONE CLICKSYNC")
        self.settle(1.0)
        st = self.app.status()
        c.info("[S] click sync on", f"toons {st['toons']}")
        if not self.focus(a):
            c.ok("[S] stand-in 1 has the foreground", False)
            return
        import win32gui
        ready = a.first("ready")
        sx, sy = win32gui.ClientToScreen(a.hwnd, (ready["gx"], ready["gy"]))
        t0 = inp.click(sx, sy)
        self.settle(1.5)
        for sd in (a, b):
            recs = sd.records(t0 - 1, t0 + 1400)
            gui = [r for r in recs if r["k"] == "gui"]
            role = "clicked" if sd is a else "mirrored"
            mice = [(r["ev"], r["b"], r.get("px"), r.get("py")) for r in recs if r["k"] == "mouse"]
            c.ok(f"[S] the GUI button in the {role} window takes the click once",
                 len(gui) == 1, f"gui {[(r.get('px'), r.get('py')) for r in gui]}, button centre "
                 f"{(sd.first('ready')['gx'], sd.first('ready')['gy'])}, mouse {mice}, raw "
                 f"{[(r['m'], r.get('x'), r.get('y'), r.get('src')) for r in recs if r['k'] == 'msg' and 'BUTTON' in r['m']]}",
                 short(recs))
        for sd in (a, b):
            self.app.ask(f"CLICKSYNC {sd.hwnd} 0", "DONE CLICKSYNC")


def arr_lines(lines, wid=None, reads=False) -> list:
    """The arranger's lines, as (time, text); a window's own only, if wid
    (by its number, as PLACE and READ write it, or in hex, as the
    controller's own lines name it: "toon 2 (0x200524)")."""
    out = []
    names = () if wid is None else (str(wid), f"({hex(int(wid))})")
    for line in lines:
        if not line.startswith("ARR "):
            continue
        _, t, text = line.split(" ", 2)
        if not reads and text.startswith("READ "):
            continue
        if names and not any(n in text for n in names):
            continue
        out.append((float(t), text))
    return out


def win_msgs(recs, names=("WM_WINDOWPOSCHANGING", "WM_WINDOWPOSCHANGED")) -> list:
    return [r for r in recs if r["k"] == "msg" and r["m"] in names]


def game_windows() -> list:
    """Windows titled like the game, with the path of their process."""
    import win32api
    import win32con
    import win32gui
    import win32process
    found = []

    def visit(h, _):
        if not win32gui.IsWindowVisible(h):
            return
        title = win32gui.GetWindowText(h)
        if "Toontown Rewritten" not in title and "Corporate Clash" not in title:
            return
        _, pid = win32process.GetWindowThreadProcessId(h)
        try:
            ph = win32api.OpenProcess(win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            exe = win32process.GetModuleFileNameEx(ph, 0)
        except Exception as e:  # noqa: BLE001
            exe = f"? {e}"
        found.append((title, pid, exe))
    win32gui.EnumWindows(visit, None)
    return found


def other_copy_running() -> str:
    """Another copy of the app for this user's config folder holds its lock."""
    from PySide6.QtCore import QCoreApplication
    from utils.build_flavor import config_dir
    from utils.instance_guard import LOCK_FILE, QtLock
    _ = QCoreApplication.instance() or QCoreApplication([sys.argv[0]])
    path = os.path.join(config_dir(), LOCK_FILE)
    if not os.path.exists(path):
        return ""
    lock = QtLock(path)
    if lock.try_lock():
        lock._lock.unlock()
        return ""
    if lock.held_by_another():
        return f"{path} is held by pid {lock.holder_pid()}"
    return ""


CODE_STAMP_FILES = ("services/input_service.py", "services/chat_fsm.py",
                    "services/chat_click_source.py", "utils/win32_mouse_capture.py",
                    "services/chat_handling.py", "services/toon_session.py",
                    "services/hotkey_manager.py", "utils/keymap_manager.py",
                    "utils/win32_backend.py")


def code_stamp() -> str:
    """Which app code ran: the hashes of the input files, to compare with a
    commit's (git show <commit>:<file> | sha256sum)."""
    import hashlib
    out = []
    for rel in CODE_STAMP_FILES:
        try:
            with open(os.path.join(ROOT, rel), "rb") as f:
                out.append(f"{rel.rsplit('/', 1)[-1]}={hashlib.sha256(f.read()).hexdigest()[:12]}")
        except OSError as e:
            out.append(f"{rel}: {e.strerror}")
    return " ".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=None, help="result file (default: beside the logs)")
    ap.add_argument("--only", default="FBKVMCTUASHR", help="the cases to run, by letter")
    ap.add_argument("--q-scripts", default="12356", help="case Q's scripts")
    ap.add_argument("--q-api-v6", action="store_true",
                    help="case Q's stand-ins serve their API on ::1 too, as the game does")
    ap.add_argument("--n-scripts", default="123456789S", help="case N's scripts (S: a busy "
                    "game thread, Windows only)")
    ap.add_argument("--fps", type=int, default=60, help="the stand-ins' frame rate")
    ap.add_argument("--chat-parts", default=None,
                    help="case U's parts, by letter (default: the settled ones)")
    ap.add_argument("--whisper-parts", default="mfsk", help="case W's parts, by letter")
    ap.add_argument("--chat-click", default="0",
                    help="the app's TTMT_CHAT_CLICK (the click as chat evidence): 0 (off, the "
                         "default), 1 (every feature) or a comma list")
    ap.add_argument("--whisper-rows", default=None, help="case W's matrix rows (e.g. 0-9)")
    ap.add_argument("--order-moves", type=int, default=10,
                    help="focus moves in C's order case")
    ap.add_argument("--display", default=None, help="the stand-ins' Panda3D load-display")
    ap.add_argument("--role", default=None, help=argparse.SUPPRESS)
    args = ap.parse_args()
    if args.role == "app":
        return role_app()
    if sys.platform != "win32":
        print("This check runs on Windows only.")
        return 2

    work = tempfile.mkdtemp(prefix="ttmt-standin-check-")
    out = args.out or os.path.join(work, "result.txt")
    logs = os.path.dirname(os.path.abspath(out))
    os.makedirs(logs, exist_ok=True)
    c = Check(out)
    games = game_windows()
    if not c.ok("no window titled like a game is open (never send keys near a real game)",
                not games, games or ""):
        return 1
    other = other_copy_running()
    if not c.ok("no other copy of the app runs (it would post every key a second time)",
                not other, other):
        return 1
    inp = Input()
    import importlib.util
    spec = importlib.util.spec_from_file_location("standin_game_game", GAME)
    game = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(game)
    engine_dir = game.engine_dir
    sds: list[Standin] = []
    app = None
    try:
        sds.append(Standin(1, logs, args.fps, args.display))
        ready = sds[0].first("ready")
        c.info("stand-in 1", f"hwnd {sds[0].hwnd} pid {sds[0].pid} {ready and ready['exe']} "
               f"panda {ready and ready['panda']} renderer {ready and ready['renderer']!r} "
               f"raw hook {ready and ready['raw_hook']}")
        cfg = os.path.join(work, "config")
        os.makedirs(cfg, exist_ok=True)
        env = dict(os.environ, TTMT_CONFIG_DIR=cfg, TTMT_CHAT_CLICK=args.chat_click)
        if "L" in args.only:
            from standin_launch import LOGIN_URL_ENV, launch_fixture
            stub, accounts = launch_fixture(os.path.join(work, "toons.json"))
            env.update({LOGIN_URL_ENV: stub.url, "NO_PROXY": "127.0.0.1,localhost",
                        "no_proxy": "127.0.0.1,localhost"})
        app = App([sys.executable, os.path.abspath(__file__), "--role", "app"], env,
                  os.path.join(logs, "app.log"))
        app.expect("APP UP", limit=90)
        keysets = next((x for x in app.all if x.startswith("APP KEYSETS")), "")
        c.info("the app's keysets", keysets[len("APP KEYSETS "):][:400])
        run = Run(c, inp, app, logs, args)
        run.sds = sds
        st = run.wait_windows(1)
        c.ok("the app takes stand-in 1 for the game (by its process name)",
             str(sds[0].hwnd) in map(str, st.get("windows", [])), json.dumps(st)[:300])
        c.info("the app's start-up stamp", st.get("stamp", ""))
        c.info("the app's click stamp (TTMT_CHAT_CLICK)", st.get("click_stamp", ""))
        c.info("the app code this run uses (sha256, first 12 hex of each file)", code_stamp())
        if not c.ok("stand-in 1 has the foreground and strict routing is on", run.focus(sds[0]),
                    json.dumps(app.status())[:300]):
            return 1
        st = app.status()
        c.info("keys the app withholds from the focused window", ", ".join(st["grabbed"]))
        if "F" in args.only:
            c.log("== F: one stand-in, focused")
            run.keys_case("F", sds[0], [])
        sds.append(Standin(2, logs, args.fps, args.display))
        st = run.wait_windows(2)
        c.ok("the app takes stand-in 2 for the game too", len(st.get("windows", [])) == 2,
             json.dumps(st)[:300])
        if not c.ok("stand-in 1 has the foreground again", run.focus(sds[0])):
            return 1
        a, b = sds
        if "B" in args.only:
            c.log("== B: two stand-ins, stand-in 2 in the background")
            run.keys_case("B", a, [b])
        if "K" in args.only:
            c.log("== K: keysets")
            run.keyset_case(a, b)
        if "V" in args.only:
            c.log("== V: hidden keysets")
            run.hidden_sets_case(a, b)
        if "M" in args.only:
            c.log("== M: Ctrl physically held while arrows are posted")
            run.modifier_case(a, b)
        if "C" in args.only:
            c.log("== C: the focus moves mid-hold")
            run.focus_change_case(a, b)
            run.focus_move_cases(a, b)
            run.focus(a)
        if "T" in args.only:
            c.log("== T: chat")
            run.chat_case(a, b)
        if "U" in args.only:
            c.log("== U: chat, the campaign (scripts/standin_chat.py)")
            from standin_win32_chat import SETTLED, chat_cases
            sds.append(Standin(3, logs, args.fps, args.display))
            third = sds[2]
            st = run.wait_windows(3)
            if c.ok("the app takes stand-in 3 for the game too", len(st.get("windows", [])) == 3,
                    json.dumps(st)[:300]) and run.focus(a):
                chat_cases(run, (a, b, third), PlainWindow, run._focus_title).run_parts(
                    args.chat_parts if args.chat_parts is not None else SETTLED)
            third.stop()
            sds.remove(third)
            run.sds = sds
            run.wait_windows(2)
            run.focus(a)
        if "W" in args.only:
            c.log("== W: whispers (scripts/standin_whisper.py)")
            from standin_whisper import WhisperCases
            from standin_win32_chat import WinChat
            sds.append(Standin(3, logs, args.fps, args.display))
            third = sds[2]
            st = run.wait_windows(3)
            if c.ok("the app takes stand-in 3 for the game too", len(st.get("windows", [])) == 3,
                    json.dumps(st)[:300]) and run.focus(a):
                WhisperCases(run, (a, b, third), WinChat(run, PlainWindow, run._focus_title)
                             ).run_whisper(args.whisper_parts, args.whisper_rows)
            third.stop()
            sds.remove(third)
            run.sds = sds
            run.wait_windows(2)
            run.focus(a)
        if "A" in args.only:
            c.log("== A: keep-alive")
            run.keep_alive_case(a, b)
        if "S" in args.only:
            c.log("== S: click sync")
            run.click_sync_case(a, b)
        if "H" in args.only:
            c.log("== H: a key keeps the disposition of its key-down")
            run.hook_case(a, b)
        if "R" in args.only:
            c.log("== R: arrange (last: it moves the windows)")
            run.arrange_case(a, b, sds)
        if "L" in args.only:
            c.log("== L: a stand-in launched through the app's launcher "
                  "(scripts/standin_launch.py)")
            from standin_launch import LaunchCases, write_engine
            from standin_win32_chat import Typist
            from standin_windows import WinDisplay
            engine = os.path.join(work, "engine")
            extra = ["--display", args.display] if args.display else []
            exe = write_engine(engine, "", GAME, {},
                               ["--size", f"{SIZE[0]}x{SIZE[1]}",
                                "--origin", f"{ORIGINS[2][0]},{ORIGINS[2][1]}", "--log", logs,
                                "--seconds", "600", "--fps", str(args.fps), *extra,
                                "--api-from", os.path.join(work, "toons.json")])
            c.info("[L] the engine folder the launcher starts", f"{exe}: "
                   + ", ".join(sorted(os.listdir(engine))))
            disp = WinDisplay(inp)

            def click_app_window(wid) -> bool:
                """Its title bar clicked, as a player clicks the app before
                Play: raised first without activating it, and clicked only
                where the point is that window's."""
                u, wt = inp.u, inp.wt
                u.WindowFromPoint.argtypes = [wt.POINT]
                u.WindowFromPoint.restype = wt.HWND
                u.GetAncestor.argtypes = [wt.HWND, wt.UINT]
                u.GetAncestor.restype = wt.HWND
                w = int(wid)
                u.SetWindowPos(w, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)  # top, no focus
                time.sleep(0.3)
                x, y = disp.title_point(w)
                hit = u.WindowFromPoint(wt.POINT(int(x), int(y)))
                if int(u.GetAncestor(hit, 2) or 0) != w:                 # GA_ROOT
                    return False
                disp.click(x, y)
                end = time.monotonic() + 3
                while time.monotonic() < end and not disp.has_focus(w):
                    time.sleep(0.1)
                return disp.has_focus(w)

            launched = LaunchCases(c, app, stub, engine, accounts, logs, kb=Typist(inp),
                                   has_focus=disp.has_focus, geometry=disp.client,
                                   activate=click_app_window)
            try:
                launched.run()
            finally:
                launched.stop_standins()
                time.sleep(1.0)
                shutil.rmtree(engine, ignore_errors=True)
                c.info("[L] the engine folder removed", f"exists: {os.path.exists(engine)}")
        if "P" in args.only:
            c.log("== P: stand-ins that serve the game's local API (scripts/standin_api.py, "
                  "X11's case A)")
            from standin_api import ApiCases
            ids = dict(x.split("=", 1) for x in keysets.split() if "=" in x)
            api_cases = ApiCases(
                c, app, lambda n, extra, origin: Standin(
                    n, logs, args.fps, args.display, origin=origin, args=extra),
                {"Default": ids.get("default"), "WASD": ids.get("wasd")},
                engine="TTREngine64.exe")
            try:
                api_cases.run()
            finally:
                api_cases.stop_all()
            run.wait_windows(len(sds))
        st = app.status()
        c.ok("nothing left the machine: the app role's tripwire is in place and never fired",
             bool(st.get("tripwire", {}).get("in_place")) and not st["tripwire"]["fired"],
             json.dumps(st.get("tripwire"))[:400])
        if "N" in args.only:
            c.log("== N: game windows come and go (scripts/standin_windows.py)")
            from standin_windows import WinDisplay, WindowCases
            for sd in sds:
                sd.stop()                      # N starts from no window
            sds.clear()
            run.sds = sds
            disp = WinDisplay(inp)
            n_cases = WindowCases(
                c, run, disp, app, lambda n, extra, origin: Standin(
                    n, logs, args.fps, args.display, origin=origin, args=extra),
                logs, xw=disp, watch=disp, names=False)
            try:
                n_cases.run(args.n_scripts)
            finally:
                n_cases.stop_all()
        if "Q" in args.only:
            c.log("== Q: the app starts, quits and restarts while games are open "
                  "(scripts/standin_restart.py)")
            from standin_restart import RestartCases
            from standin_windows import WinDisplay
            app.stop()                         # the real app takes over: one app at a time
            app = None
            for sd in sds:
                sd.stop()
            sds.clear()
            run.sds = sds
            disp = WinDisplay(inp)
            q_cases = RestartCases(
                c, disp, disp, disp, lambda n, extra, origin: Standin(
                    n, logs, args.fps, args.display, origin=origin, args=extra),
                logs, logs, dict(os.environ), "win32")
            q_cases.api_v6 = args.q_api_v6
            try:
                q_cases.run(args.q_scripts)
            finally:
                q_cases.stop_all()
        if run.timing:
            c.log("== timing (ms; app = SendInput to the app's PostMessage, queue = PostMessage "
                  "to the engine taking it off its queue, frame = that to the frame that moves "
                  "or stops the box)")
            for row in run.timing:
                c.log("  " + json.dumps(row))
    finally:
        if app is not None:
            try:
                c.info("the key router's longest gap between two passes (ms)",
                       json.dumps(app.status().get("router")))
            except Exception as e:  # noqa: BLE001
                c.info("the key router's longest gap between two passes", f"not read: {e}")
            app.stop()
        for sd in sds:
            sd.stop()
        time.sleep(1.0)
        shutil.rmtree(engine_dir(), ignore_errors=True)
        c.info("the stand-in's engine copy removed", f"{engine_dir()} exists: "
               f"{os.path.exists(engine_dir())}")
        c.log(f"logs: {logs}")
    passed = sum(c.results)
    c.log(f"RESULT {passed} of {len(c.results)} passed")
    return 0 if passed == len(c.results) else 1


if __name__ == "__main__":
    sys.exit(main())
