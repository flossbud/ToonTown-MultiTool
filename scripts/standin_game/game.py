"""A stand-in game window on the game's own engine, for testing the app's input
without a game sign-in. A test fixture, not a copy of the game: a grid floor
and a plain box with a nose. Only the window title is borrowed, because the
app finds game windows by it (on X11, with --as-engine, the window class
too: the app takes a window there for the game by its WM_CLASS alone).

    python scripts/standin_game/game.py [--id N] [--size 640x480]
        [--origin X,Y] [--seconds S] [--log DIR] [--as-engine] [--stdin]
        [--api NAME | --api-from FILE] [--laff CUR/MAX] [--beans N]
        [--api-mode ok|approve|jam] [--api-v6]

What reads the keys is stock Panda3D, with no input layer of ours in
between: direct.controls.ControlManager watches the keys on inputState
exactly as it does for the game, and direct.controls.GravityWalker moves the
box from inputState with the game's walk numbers. Its chat line is a stock
DirectEntry.

One JSON object per line goes to <log>/standin-<id>.jsonl. Every line has
"t", QueryPerformanceCounter / CLOCK_MONOTONIC in ms (time.perf_counter, one
clock for every process on the machine), and "f", the engine's frame number.
  ready      hwnd (the X window id on X11), pid, exe, engine version,
             renderer, controls, speeds, "class" (the window class; on X11
             WM_CLASS as "instance / class")
  down / up / repeat   an engine button event, as the window's ButtonThrower
             throws it ("b": "arrow_up", "control", "mouse1", ...); "mods"
             the modifiers it held, so its named event was
             "control-arrow_up" and the like
  char       a keystroke event (what typing produces; "c": the character)
  polled     a change in MouseWatcher.is_button_down (what a poll sees)
  input      a change in inputState (forward, reverse, turnLeft,
             turnRight, jump): what the walker reads
  controls   the walk keys changed (CONTROLS on stdin)
  walk       the walk keys that type (letters, space) were taken off the
             walker ("off": the chat line opened) or put back ("on")
  speeds     the walker's speed and turn rate when they change
  pose       x, y, z, h of the box, every frame while it changes, with "ft",
             the frame's time on the engine clock
  air        the box left or reached the ground
  fg         the ENGINE's foreground flag changed; on a loss, "held" lists
             the buttons the engine had down just before (stock Panda3D sets
             the flag at start-up even when Windows refused the window the
             foreground, and it stays so until the next activation)
  osfg       (Windows) GetForegroundWindow() became or stopped being this
             window: who really has the keyboard
  mouse      a mouse button event with the pointer: "px"/"py" window
             pixels from the window, "mx"/"my" MouseWatcher's -1..1
  gui        the GUI button was clicked (it is a stock DirectButton); its
             centre in window pixels is in ready ("gx", "gy") and in gui-at
             (stdin GUI), the chat button's in "cx", "cy"
  chat       the chat line opened, closed or sent ("text"); "how" it opened:
             chat (its key), groupChat, letter (chat by typing), button
             (the chat button, a mouse click) or whisper (a click on a
             whisper box: "to" is who the line answers, and the pointer);
             a send or a close of a whisper line carries "to" as well
  whisper    a whisper box: "state" shown (with "name", its rectangle "x",
             "y", "w", "h" in window pixels, "seconds"), clicked (the
             pointer) or gone (its time ran out)
  chat-text  the chat line's text changed (once a frame at most)
  chat-focus the open line lost or took the keyboard focus (a click
             elsewhere in the window can take it)
  xev        (X11) a focus or key event on this window, seen by a second
             connection to the display that only looks: "e" FocusIn,
             FocusOut, KeyPress or KeyRelease; "mode" (Normal, Grab, Ungrab,
             WhileGrabbed) and "detail" for focus, "ks" the keysym for keys.
             It sees the keys the X server delivers to the window natively;
             a key another client sends with XSendEvent goes to the window's
             creator alone, so it is not seen here
  msg        (Windows) a raw window message to this window, seen by a
             thread hook (WH_GETMESSAGE / WH_CALLWNDPROC) that only looks:
             "m" name, "wp", "lp", and for keys "vk", "scan", "ext", "up";
             "src" for input messages: GetCurrentInputMessageSource's
             origin, "hardware", "injected" (SendInput) or "none" (posted);
             "live" for Shift / Ctrl / Alt: GetAsyncKeyState of each side
             "x", "y", "cx", "cy", "flags" for WM_WINDOWPOSCHANGING /
             WM_WINDOWPOSCHANGED: the window rectangle asked for or taken
             (outer, desktop pixels) and the SWP_ flags
  api        --api: the local API is listening ("port", or null when every
             port of the game's range was taken), with what it serves;
             "v6": also on ::1 (--api-v6), or the error that stopped it
  api-get    a request to it: "path", "code" (200, 503 while no toon is
             in, 404; null when it was never answered), "auth" (a short
             hash of the Authorization header: one app run sends one
             token), "ua" its User-Agent, "held" the ms it was held before
             the answer (approval, jam), "answered" whether the answer
             reached the client
  api-ask    a request arrived (before any hold)
  api-mode   APPROVE, JAM or UNJAM changed how it answers
  api-name   NAME on stdin changed the toon it serves ("name", null: none)
  launch-env started as a launcher starts the game: TTR_GAMESERVER and
             TTR_PLAYCOOKIE as it got them, its working folder ("cwd"),
             and on Windows the integrity level of its own token
             ("integrity": Low, Medium, High, System)
  opening    the engine is about to open its window; "opened" once it is
             open, "built" once the scene is ready (before "ready", and
             before the first frame: until then it reads no messages)
  mark       a label sent on stdin (MARK <text>)
  stall      STALL began ("ms"); stall-end when it ended
  resize-self  the window asked for a size of its own ("w", "h"; "why":
             "asked" for RESIZE on stdin, "after" for --resize-after)
  end        the run ended

--as-engine runs the window in a copy of this Python named like the game's
engine (TTREngine64.exe on Windows, TTREngine elsewhere), so the app takes
it for the game by its process name, as it does a game it did not launch.
--stdin takes commands, one per line: FOCUS (ask the engine for the
foreground), MARK <text>, POSE (log the pose now), GUI (log the GUI
button's centre), STALL <ms> (the engine's thread does nothing for that
long, as a game loading a zone: no frame and no window message read),
FPS <n> (hold the engine to n frames a second from now on), CHATBYTYPING
0|1 (whether a letter opens the chat line), WHISPER <name> [<seconds>]
[<x>,<y>] (a whisper from <name> arrives: a plain labelled box at a random
place, from --whisper-seed, or with its top left corner at x,y; it stays
<seconds>, default 20, and a click on it opens the chat line as a whisper
to <name>), CHATBUTTON [<x>,<y>] (the chat button's centre moves to x,y in
window pixels; no point: back to its place; logs gui-at), CONTROLS
stock|<json> (the walk keys from now on, as --controls gives them: a
"controls"-style object with any of forward, reverse, left, right, jump;
"stock" puts the stock ones back; logs controls), NAME [<name>] (the toon the
local API serves from now on; no name: none, as at the pick-a-toon
screen), APPROVE / JAM / UNJAM (see --api-mode), RESIZE <w>x<h> (the
window asks for that size itself, as a game setting its resolution), QUIT.
--resize-after S:WxH does that RESIZE by itself S seconds after start.

--api NAME serves the game's local API as the app reads it
(utils/ttr_api.py), from inside this process, so the app joins the port
to this window through the process that listens, as it does for the game:
GET /all.json on the first free port of 1547-1552, on 127.0.0.1 only,
answering at once to any token (no approval prompt), with the toon's
name, a made-up DNA string in the API's format (a dog's head), a head
colour, laff (--laff, default 15/15) and beans (--beans, jar and bank).
What it serves is our parser's view, not the game's exact JSON.
--api-from FILE serves the toon of the account it was launched for, as
the game does: FILE maps a play cookie to a toon name (the stand-in
check's login stub writes it as it lets an account in), and the stand-in
looks up the TTR_PLAYCOOKIE the launcher gave it; an unknown cookie
serves no toon.
--api-mode approve holds every request, unanswered, until APPROVE on
stdin (the game's approval prompt, without the prompt), then answers the
held ones and every one after at once. --api-mode jam (or JAM on stdin)
holds every request and never answers it, as the game's port does once
it has locked (UNJAM ends it); the connection stays open until the client
gives up.
--api-v6 listens on ::1 as well, on the same port, as the game does (it
listens on 127.0.0.1 and ::1). Without it the app's first connect, to
::1, is refused, and on Windows a refused loopback connect takes about
2 s, so each answer comes 2 s later than the game's would.

ASSUMED THE SAME AS THE GAME (each line is something to check against the
real game when that becomes possible):
- The engine. Stock Panda3D 1.10 from pip, OpenGL (pandagl), against the
  game's own Panda3D build. The window class is WinGraphicsWindow<n> here;
  on X11 with --as-engine the WM_CLASS class is "Toontown Rewritten", which
  the app reads as the game's (the instance part is Panda's default).
- The key reading. The game reads its walk keys the way stock
  direct.controls does: inputState.watchWithModifiers(<action>, <key>) for
  forward / reverse / turnLeft / turnRight, so a key with Ctrl, Shift or
  Alt held still counts, and jump by inputState.watch("jump", "control",
  "control-up"), the GENERIC control button. GravityWalker polls inputState
  once a frame.
- The keys. The game's stock controls: forward arrow_up, reverse
  arrow_down, left arrow_left, right arrow_right, jump control, chat enter,
  group chat alt-enter (from a clean install's settings.json, as
  utils/ttr_settings.py records it). --controls <settings.json> reads a
  game-style "controls" block instead; its values are Panda3D event names
  in the game's settings too.
- The walk numbers. Forward 16, reverse 8, turn 80 degrees a second, jump
  force 24, gravity 64.348, floor offset 0.025, reach 4.0, the publicly
  known toon numbers. legacyLifter False.
- Focus. What the engine does when its window loses the foreground (it
  releases every button it holds) is stock Panda3D's; this logs it.
- The chat line. Enter (or the group chat chord) opens it with the
  keyboard focus on it; typed characters go into it; Enter sends it and
  closes it; Escape closes it. With --chat-by-typing a letter opens it with
  that letter. The game does either, by its own setting
  controls["automatic-chat-input"] in settings.json (the app reads it,
  utils/ttr_settings.py); on the install that was read it was false, so
  Enter opens the line there. This is what services/chat_fsm.py assumes.
  A "chat" button opens the line with the mouse, as the game's own chat
  button does, so the app sees no key open it. The text is what the
  window's own WM_CHAR made of each key (Panda3D's keystroke events), so
  Shift and Caps Lock count as the window's thread sees them. The walk
  keys still walk while the line is open (stock Panda3D: the line takes
  the characters, the walker still reads the buttons, and the arrows move
  the caret as well); whether the game stops the walk then is not known.
  With walk keys that type (WASD, space for jump, from --controls or
  CONTROLS) the walker stops reading those keys while the line is open,
  and reads them again when it closes: the line takes the letters, as it
  must for anyone to type a w. Assumed: the game must do something of the
  kind, and whether a walk key held as the line closes walks on at once is
  not known (here it does not, until pressed again).
  Where a click elsewhere in the window leaves the line's focus is stock
  DirectEntry's. The line scrolls past its width and has no length limit;
  the game's limit is not known here.
- Whispers (WHISPER on stdin). A whisper arrives as a box at a random
  place in the window and stays a while (20 s here); a click on it opens
  the chat line, with the keyboard focus, as a whisper to its sender, and
  the box goes away. Enter sends the line to the sender and closes it;
  Escape closes it unsent. Not known, and each could change what the app
  must do: how long the game keeps a whisper on screen, and whether it
  goes away when clicked or when answered; whether its box is a button
  that takes the click alone or the click also reaches the scene under
  it; whether a click elsewhere in the window closes the line or only
  takes its focus (here: DirectEntry's, the line stays open); whether the
  walk keys walk while a whisper line is open (here: they do, as for any
  open line); whether clicking a whisper while a line is already open
  turns that line into a whisper keeping its text (here: it does) or
  opens a new one; whether chat by typing changes any of it (here: it
  does not; a letter typed into an open line is a letter); whether
  several whispers stack or replace each other (here: each is its own
  box).
- The frame rate. The engine's clock is held to --fps (60) frames a second.
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time

TITLE = "Toontown Rewritten"
ENGINE_NAME = "TTREngine64.exe" if sys.platform == "win32" else "TTREngine"

# The game's stock controls, by its settings.json names; values are Panda3D
# event names. Only these drive the stand-in; every other key is logged.
STOCK_CONTROLS = {
    "forward": "arrow_up", "reverse": "arrow_down",
    "left": "arrow_left", "right": "arrow_right",
    "jump": "control", "chat": "enter", "groupChat": "alt-enter",
}
# GravityWalker.setWalkSpeed(forward, jump, reverse, rotate)
WALK = {"forward": 16.0, "jump": 24.0, "reverse": 8.0, "rotate": 80.0}
GRAVITY = 64.348
FLOOR_OFFSET = 0.025
REACH = 4.0

INPUT_NAMES = ("forward", "reverse", "turnLeft", "turnRight", "jump")
POLLED = (["control", "lcontrol", "rcontrol", "shift", "lshift", "rshift",
           "alt", "lalt", "ralt", "arrow_up", "arrow_down", "arrow_left",
           "arrow_right", "enter", "escape", "delete", "home", "end",
           "page_up", "page_down", "insert", "space", "backspace", "tab"]
          + [f"f{i}" for i in range(1, 13)]
          + [chr(c) for c in range(ord("a"), ord("z") + 1)]
          + [str(d) for d in range(10)])

WM_NAMES = {
    0x0000: "WM_NULL",
    0x0046: "WM_WINDOWPOSCHANGING", 0x0047: "WM_WINDOWPOSCHANGED",
    0x0006: "WM_ACTIVATE", 0x0007: "WM_SETFOCUS", 0x0008: "WM_KILLFOCUS",
    0x001C: "WM_ACTIVATEAPP",
    0x0100: "WM_KEYDOWN", 0x0101: "WM_KEYUP", 0x0102: "WM_CHAR",
    0x0104: "WM_SYSKEYDOWN", 0x0105: "WM_SYSKEYUP", 0x0106: "WM_SYSCHAR",
    0x0201: "WM_LBUTTONDOWN", 0x0202: "WM_LBUTTONUP", 0x0203: "WM_LBUTTONDBLCLK",
    0x0204: "WM_RBUTTONDOWN", 0x0205: "WM_RBUTTONUP",
    0x0207: "WM_MBUTTONDOWN", 0x0208: "WM_MBUTTONUP", 0x020A: "WM_MOUSEWHEEL",
    0x020B: "WM_XBUTTONDOWN", 0x020C: "WM_XBUTTONUP",
}
KEY_MSGS = {0x0100, 0x0101, 0x0104, 0x0105}
INPUT_MSGS = KEY_MSGS | {0x0102, 0x0106} | set(range(0x0201, 0x020D))
# GetCurrentInputMessageSource's originId: where an input message came from.
# A message posted with PostMessage has no input source ("none").
ORIGINS = {0: "none", 1: "hardware", 2: "injected", 4: "system"}
# Generic modifier virtual key -> its (left, right) virtual keys.
LIVE_SIDES = {0x10: (0xA0, 0xA1), 0x11: (0xA2, 0xA3), 0x12: (0xA4, 0xA5)}


def own_integrity():
    """Windows: this process's integrity level, read from its own token
    (Low, Medium, High, System), or None."""
    import ctypes
    from ctypes import wintypes as w
    k32, a32 = ctypes.WinDLL("kernel32"), ctypes.WinDLL("advapi32")
    k32.GetCurrentProcess.restype = w.HANDLE
    a32.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
    a32.GetTokenInformation.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD,
                                        ctypes.POINTER(w.DWORD)]
    a32.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
    a32.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
    a32.GetSidSubAuthority.argtypes = [ctypes.c_void_p, w.DWORD]
    a32.GetSidSubAuthority.restype = ctypes.POINTER(w.DWORD)
    tok = w.HANDLE()
    if not a32.OpenProcessToken(k32.GetCurrentProcess(), 0x0008, ctypes.byref(tok)):
        return None
    need = w.DWORD()
    a32.GetTokenInformation(tok, 25, None, 0, ctypes.byref(need))
    buf = ctypes.create_string_buffer(max(need.value, 8))
    ok = a32.GetTokenInformation(tok, 25, buf, len(buf), ctypes.byref(need))
    k32.CloseHandle(tok)
    if not ok:
        return None
    sid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
    rid = a32.GetSidSubAuthority(sid, a32.GetSidSubAuthorityCount(sid)[0] - 1)[0]
    return {0x1000: "Low", 0x2000: "Medium", 0x3000: "High", 0x4000: "System"}.get(rid, hex(rid))


def now_ms() -> float:
    return round(time.perf_counter_ns() / 1e6, 3)


# ── run as the engine's process name ──────────────────────────────────────

def engine_dir() -> str:
    """Where --as-engine keeps its copy of Python (the check removes it)."""
    return os.path.join(tempfile.gettempdir(), "ttmt-standin-engine")


def engine_interpreter(name: str = ENGINE_NAME) -> str:
    """A copy of this Python's base interpreter named like the game's engine,
    in a temp folder, with the DLLs it loads beside it. Returns its path."""
    base_exe = getattr(sys, "_base_executable", None) or sys.executable
    src_dir = os.path.dirname(os.path.abspath(base_exe))
    dst_dir = engine_dir()
    os.makedirs(dst_dir, exist_ok=True)
    pairs = [(os.path.abspath(base_exe), os.path.join(dst_dir, name))]
    if sys.platform == "win32":
        for f in os.listdir(src_dir):
            low = f.lower()
            if low.endswith(".dll") and (low.startswith("python") or low.startswith("vcruntime")):
                pairs.append((os.path.join(src_dir, f), os.path.join(dst_dir, f)))
    for src, dst in pairs:
        try:
            same = (os.path.getsize(src) == os.path.getsize(dst)
                    and int(os.path.getmtime(src)) == int(os.path.getmtime(dst)))
        except OSError:
            same = False
        if not same:
            shutil.copy2(src, dst)
    return pairs[0][1]


def engine_env() -> dict:
    """The environment for the copy: the base install's home, and this
    interpreter's site-packages on the path (a venv's included)."""
    env = dict(os.environ)
    env["PYTHONHOME"] = sys.base_prefix
    sites = [p for p in sys.path if p and os.path.basename(p).lower() == "site-packages"]
    if env.get("PYTHONPATH"):
        sites.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(sites)
    return env


def running_as_engine() -> bool:
    """This process is the engine copy (run_as_engine drops the flag)."""
    return os.path.basename(sys.executable).lower() == ENGINE_NAME.lower()


def run_as_engine(argv: list) -> int:
    exe = engine_interpreter()
    args = [a for a in argv if a != "--as-engine"]
    p = subprocess.Popen([exe, os.path.abspath(__file__)] + args, env=engine_env())
    try:
        return p.wait()
    except KeyboardInterrupt:
        return p.wait()


# ── raw window messages (Windows; a hook that only looks) ─────────────────

class RawMessages:
    """Thread hooks on the engine's own thread: WH_GETMESSAGE sees what the
    engine takes off its queue (posted and hardware input), WH_CALLWNDPROC
    what is sent to the window (focus and activation). Both pass every
    message on unchanged."""

    def __init__(self, hwnd: int, log) -> None:
        import ctypes
        from ctypes import wintypes as wt

        self.hwnd = hwnd
        self.log = log
        u = ctypes.WinDLL("user32", use_last_error=True)
        k = ctypes.WinDLL("kernel32")
        LRESULT = ctypes.c_ssize_t
        self.HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)

        class MSG(ctypes.Structure):
            _fields_ = [("hwnd", wt.HWND), ("message", wt.UINT), ("wParam", wt.WPARAM),
                        ("lParam", wt.LPARAM), ("time", wt.DWORD), ("pt", wt.POINT)]

        class CWPSTRUCT(ctypes.Structure):
            _fields_ = [("lParam", wt.LPARAM), ("wParam", wt.WPARAM),
                        ("message", wt.UINT), ("hwnd", wt.HWND)]

        class WINDOWPOS(ctypes.Structure):
            _fields_ = [("hwnd", wt.HWND), ("hwndInsertAfter", wt.HWND), ("x", ctypes.c_int),
                        ("y", ctypes.c_int), ("cx", ctypes.c_int), ("cy", ctypes.c_int),
                        ("flags", wt.UINT)]

        self.WINDOWPOS = WINDOWPOS

        u.SetWindowsHookExW.argtypes = [ctypes.c_int, self.HOOKPROC, wt.HINSTANCE, wt.DWORD]
        u.SetWindowsHookExW.restype = wt.HHOOK
        u.CallNextHookEx.argtypes = [wt.HHOOK, ctypes.c_int, wt.WPARAM, wt.LPARAM]
        u.CallNextHookEx.restype = LRESULT
        u.UnhookWindowsHookEx.argtypes = [wt.HHOOK]
        u.GetAsyncKeyState.restype = ctypes.c_short
        self.u, self.ctypes = u, ctypes
        tid = k.GetCurrentThreadId()

        class INPUT_MESSAGE_SOURCE(ctypes.Structure):
            _fields_ = [("deviceType", ctypes.c_int), ("originId", ctypes.c_int)]

        source = getattr(u, "GetCurrentInputMessageSource", None)     # Windows 8 and later

        def origin():
            if source is None:
                return None
            ims = INPUT_MESSAGE_SOURCE()
            if not source(ctypes.byref(ims)):
                return None
            return ORIGINS.get(ims.originId, ims.originId)

        def getmsg(code, wp, lp):
            if code >= 0 and wp == 1:                       # PM_REMOVE: taken off the queue
                try:
                    m = ctypes.cast(lp, ctypes.POINTER(MSG)).contents
                    src = origin() if m.message in INPUT_MSGS else None
                    self._note("queued", m.hwnd, m.message, m.wParam, m.lParam, src)
                except Exception:
                    pass
            return u.CallNextHookEx(None, code, wp, lp)

        def callwnd(code, wp, lp):
            if code >= 0:
                try:
                    m = ctypes.cast(lp, ctypes.POINTER(CWPSTRUCT)).contents
                    self._note("sent", m.hwnd, m.message, m.wParam, m.lParam)
                except Exception:
                    pass
            return u.CallNextHookEx(None, code, wp, lp)

        self._procs = (self.HOOKPROC(getmsg), self.HOOKPROC(callwnd))   # kept alive
        self.hooks = [u.SetWindowsHookExW(3, self._procs[0], None, tid),   # WH_GETMESSAGE
                      u.SetWindowsHookExW(4, self._procs[1], None, tid)]   # WH_CALLWNDPROC
        self.ok = all(self.hooks)

    def _note(self, via, hwnd, msg, wp, lp, src=None) -> None:
        name = WM_NAMES.get(int(msg))
        if name is None or (hwnd and int(hwnd) != self.hwnd):
            return
        raw_lp = int(lp or 0)
        wp, lp = int(wp or 0), raw_lp & 0xFFFFFFFF
        rec = {"m": name, "via": via, "wp": wp, "lp": lp}
        if msg in (0x0046, 0x0047) and raw_lp:
            pos = self.ctypes.cast(raw_lp, self.ctypes.POINTER(self.WINDOWPOS)).contents
            rec.update(x=pos.x, y=pos.y, cx=pos.cx, cy=pos.cy, flags=hex(pos.flags))
        if src is not None:
            rec["src"] = src
        if msg in KEY_MSGS:
            rec.update(vk=wp, scan=(lp >> 16) & 0xFF, ext=(lp >> 24) & 1,
                       up=(lp >> 31) & 1, rep=lp & 0xFFFF)
            if wp in LIVE_SIDES:
                # What the OS's keyboard state says of each side right now
                # (GetAsyncKeyState): a key the app withholds never gets there.
                left, right = LIVE_SIDES[wp]
                rec["live"] = {"l": bool(self.u.GetAsyncKeyState(left) & 0x8000),
                               "r": bool(self.u.GetAsyncKeyState(right) & 0x8000)}
        elif 0x0201 <= msg <= 0x020C:
            x, y = lp & 0xFFFF, (lp >> 16) & 0xFFFF
            rec.update(x=x - 0x10000 if x & 0x8000 else x, y=y - 0x10000 if y & 0x8000 else y)
        self.log("msg", **rec)

    def close(self) -> None:
        for h in self.hooks:
            if h:
                self.u.UnhookWindowsHookEx(h)


class XEvents:
    """X11: a second connection to the display, on a thread of its own, that
    selects focus and key events on the engine's window and only looks
    (several clients may select them; what the engine gets is unchanged)."""

    MODES = {0: "Normal", 1: "Grab", 2: "Ungrab", 3: "WhileGrabbed"}
    DETAILS = {0: "Ancestor", 1: "Virtual", 2: "Inferior", 3: "Nonlinear",
               4: "NonlinearVirtual", 5: "Pointer", 6: "PointerRoot", 7: "None"}

    def __init__(self, wid: int, log) -> None:
        self.log = log
        self.ok = False
        self.wm_class = None
        self._stop = threading.Event()
        try:
            from Xlib import X, XK, display
            self.X = X
            self.names = {v: k[3:] for k, v in vars(XK).items()
                          if k.startswith("XK_") and isinstance(v, int)}
            self.d = display.Display()
            w = self.d.create_resource_object("window", wid)
            w.change_attributes(event_mask=X.FocusChangeMask | X.KeyPressMask
                                | X.KeyReleaseMask)
            self.wm_class = w.get_wm_class()
            self.d.sync()
        except Exception as e:  # noqa: BLE001
            log("xev-error", error=f"{type(e).__name__}: {e}")
            return
        self.ok = True
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        import select
        X = self.X
        kinds = {X.FocusIn: "FocusIn", X.FocusOut: "FocusOut",
                 X.KeyPress: "KeyPress", X.KeyRelease: "KeyRelease"}
        try:
            while not self._stop.is_set():
                select.select([self.d], [], [], 0.05)
                for _ in range(self.d.pending_events()):
                    ev = self.d.next_event()
                    kind = kinds.get(ev.type)
                    if kind is None:
                        continue
                    if ev.type in (X.FocusIn, X.FocusOut):
                        self.log("xev", e=kind, mode=self.MODES.get(ev.mode, ev.mode),
                                 detail=self.DETAILS.get(ev.detail, ev.detail))
                    else:
                        ks = self.d.keycode_to_keysym(ev.detail, 0)
                        self.log("xev", e=kind, ks=self.names.get(ks, ks), state=ev.state)
        except Exception as e:  # noqa: BLE001
            if not self._stop.is_set():
                self.log("xev-error", error=f"{type(e).__name__}: {e}")

    def close(self) -> None:
        self._stop.set()


# ── the stand-in ───────────────────────────────────────────────────────────

API_PORTS = range(1547, 1553)          # the game's local API ports, as the app scans them
API_DNA = "74" + "00" * 32             # 0x74 a toon, head 0 (a dog), the rest plain
API_COLOR = "#8fa7c4"


class LocalApi:
    """The game's local API as the app reads it, inside this process (see
    the module's docstring). Made-up data only."""

    HOLD_S = 300.0                     # a held request is let go after this

    def __init__(self, name: str, laff: tuple, beans: int, log, mode: str = "ok",
                 v6: bool = False) -> None:
        import hashlib
        import socket
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        self.name, self.laff, self.beans, self.log = name, laff, beans, log
        self.lock = threading.Lock()
        self.changed = threading.Condition(self.lock)
        self.approved = mode != "approve"
        self.jammed = mode == "jam"
        self.server = None
        self.port = None
        api = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                t0 = time.monotonic()
                api.log("api-ask", path=self.path)
                go = api.wait_turn()
                held = round((time.monotonic() - t0) * 1000)
                code, body = api.answer(self.path) if go else (None, None)
                answered = False
                if code is not None:
                    data = json.dumps(body).encode() if body is not None else b""
                    try:
                        self.send_response(code)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                        self.wfile.flush()
                        answered = True
                    except OSError:
                        pass                         # the client gave up meanwhile
                token = self.headers.get("Authorization") or ""
                api.log("api-get", path=self.path, code=code,
                        auth=hashlib.sha256(token.encode()).hexdigest()[:8] if token else None,
                        ua=self.headers.get("User-Agent"), held=held, answered=answered)

            def log_message(self, *_a):
                pass

        class Server(ThreadingHTTPServer):
            # The first FREE port, as the game takes it. On Windows,
            # SO_REUSEADDR (HTTPServer's default) lets a second process
            # listen on a port another one holds: both binds succeed, one of
            # them answers, the port's owner PID names the other. There the
            # bind is exclusive instead. Elsewhere SO_REUSEADDR only lets a
            # port whose old connections linger in TIME_WAIT be bound again
            # (without it, stand-ins started one after another run out of
            # ports), and it stays.
            allow_reuse_address = not hasattr(socket, "SO_EXCLUSIVEADDRUSE")

            def server_bind(self):
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                super().server_bind()

        class Server6(Server):
            address_family = socket.AF_INET6

        for port in API_PORTS:
            try:
                self.server = Server(("127.0.0.1", port), Handler)
            except OSError:
                continue
            self.port = port
            self.server.daemon_threads = True
            threading.Thread(target=self.server.serve_forever, daemon=True).start()
            break
        listens_v6 = False
        if v6 and self.port is not None:
            try:
                self.server6 = Server6(("::1", self.port), Handler)
                self.server6.daemon_threads = True
                threading.Thread(target=self.server6.serve_forever, daemon=True).start()
                listens_v6 = True
            except OSError as e:
                listens_v6 = f"{type(e).__name__}: {e}"
        self.log("api", port=self.port, mode=mode, v6=listens_v6, **self.served())

    def served(self) -> dict:
        return {"name": self.name, "dna": API_DNA, "laff": list(self.laff), "beans": self.beans}

    def wait_turn(self) -> bool:
        """Hold a request while unapproved or jammed. False: let go unanswered."""
        end = time.monotonic() + self.HOLD_S
        with self.changed:
            while self.jammed or not self.approved:
                left = end - time.monotonic()
                if left <= 0:
                    return False
                self.changed.wait(min(left, 1.0))
        return True

    def set_mode(self, cmd: str) -> None:
        with self.changed:
            if cmd == "APPROVE":
                self.approved = True
            elif cmd in ("JAM", "UNJAM"):
                self.jammed = cmd == "JAM"
            self.changed.notify_all()
        self.log("api-mode", cmd=cmd)

    def set_name(self, name) -> None:
        with self.lock:
            self.name = name or None
        self.log("api-name", name=self.name)

    def answer(self, path: str):
        with self.lock:
            name = self.name
        if path.split("?", 1)[0] != "/all.json":
            return 404, None
        if name is None:
            return 503, None
        return 200, {"toon": {"name": name, "style": API_DNA, "headColor": API_COLOR},
                     "laff": {"current": self.laff[0], "max": self.laff[1]},
                     "beans": {"jar": {"current": self.beans}, "bank": {"current": self.beans * 10}}}


class Standin:
    def __init__(self, args) -> None:
        self.args = args
        self.controls = dict(STOCK_CONTROLS)
        if args.controls:
            with open(args.controls, encoding="utf-8") as f:
                data = json.load(f)
            given = data.get("controls", data)
            for key in self.controls:
                if isinstance(given.get(key), str) and given[key]:
                    self.controls[key] = given[key]
        self.custom_keys = any(self.controls[k] != STOCK_CONTROLS[k] for k in self.controls)
        os.makedirs(args.log, exist_ok=True)
        self.log_path = os.path.join(args.log, f"standin-{args.id}.jsonl")
        self.out = open(self.log_path, "w", encoding="utf-8", buffering=1)
        self.lock = threading.Lock()
        self.commands: queue.Queue = queue.Queue()
        self.held: set = set()
        self.chat_open = False
        self.chat_closed_frame = -1
        self.raw = None
        self.base = None
        self.api = None

    def log(self, kind: str, **kw) -> None:
        f = -1
        try:
            from panda3d.core import ClockObject
            f = ClockObject.getGlobalClock().getFrameCount()
        except Exception:
            pass
        rec = {"t": now_ms(), "f": f, "k": kind}
        rec.update(kw)
        with self.lock:
            self.out.write(json.dumps(rec) + "\n")

    # the window and the scene
    def build(self) -> None:
        a = self.args
        from panda3d.core import loadPrcFileData
        w, h = a.size
        prc = [f"window-title {TITLE}", f"win-size {w} {h}",
               "audio-library-name null", "sync-video false",
               "clock-mode limited", f"clock-frame-rate {a.fps}",
               "notify-level warning", "default-directnotify-level warning"]
        if a.origin is not None:
            prc.append(f"win-origin {a.origin[0]} {a.origin[1]}")
        if a.display:
            prc.append(f"load-display {a.display}")
        if sys.platform.startswith("linux") and running_as_engine():
            prc.append(f"x-wm-class {TITLE}")
        loadPrcFileData("standin", "\n".join(prc) + "\n")
        from direct.showbase.ShowBase import ShowBase
        launch = {k: os.environ[k] for k in ("TTR_GAMESERVER", "TTR_PLAYCOOKIE")
                  if k in os.environ}
        if launch:          # started by a launcher, as the game is
            if sys.platform == "win32":
                launch["integrity"] = own_integrity()
            self.log("launch-env", cwd=os.getcwd(), **launch)
        if a.api_from:
            name = None
            try:
                with open(a.api_from, encoding="utf-8") as f:
                    name = json.load(f).get(os.environ.get("TTR_PLAYCOOKIE", ""))
            except (OSError, ValueError) as e:
                self.log("api-from", error=f"{type(e).__name__}: {e}")
            self.api = LocalApi(name, a.laff, a.beans, self.log, a.api_mode, a.api_v6)
        elif a.api:
            self.api = LocalApi(a.api, a.laff, a.beans, self.log, a.api_mode, a.api_v6)
        self.log("opening")
        self.base = base = ShowBase()
        self.log("opened")
        base.disableMouse()
        base.setBackgroundColor(0.12, 0.13, 0.16, 1)
        self._scene()
        self._walker()
        self._chat()
        self._events()
        self._hud()
        self.log("built")

    def _box(self, parent, sx, sy, sz, color, z0=0.0):
        from panda3d.core import CardMaker, NodePath
        node = NodePath("box")
        faces = [((0, -sy / 2, 0), (0, 0, 0), sx, sz), ((0, sy / 2, 0), (180, 0, 0), sx, sz),
                 ((-sx / 2, 0, 0), (-90, 0, 0), sy, sz), ((sx / 2, 0, 0), (90, 0, 0), sy, sz)]
        for pos, hpr, fw, fh in faces:
            cm = CardMaker("side")
            cm.setFrame(-fw / 2, fw / 2, 0, fh)
            c = node.attachNewNode(cm.generate())
            c.setPos(*pos)
            c.setHpr(*hpr)
        for zz, p in ((sz, -90), (0, 90)):
            cm = CardMaker("cap")
            cm.setFrame(-sx / 2, sx / 2, -sy / 2, sy / 2)
            c = node.attachNewNode(cm.generate())
            c.setP(p)
            c.setZ(zz)
        node.setTwoSided(True)
        node.setColor(*color)
        node.reparentTo(parent)
        node.setZ(z0)
        return node

    def _scene(self) -> None:
        base = self.base
        from panda3d.core import (BitMask32, CollisionNode, CollisionPlane, LineSegs,
                                  NodePath, Plane, Point3, Vec3)
        grid = LineSegs("grid")
        grid.setThickness(1.0)
        grid.setColor(0.32, 0.36, 0.44, 1)
        for i in range(-200, 201, 5):
            grid.moveTo(i, -200, 0)
            grid.drawTo(i, 200, 0)
            grid.moveTo(-200, i, 0)
            grid.drawTo(200, i, 0)
        base.render.attachNewNode(grid.create())
        axes = LineSegs("axes")
        axes.setThickness(2.0)
        axes.setColor(0.8, 0.35, 0.35, 1)
        axes.moveTo(-200, 0, 0.01)
        axes.drawTo(200, 0, 0.01)
        axes.setColor(0.35, 0.7, 0.4, 1)
        axes.moveTo(0, -200, 0.01)
        axes.drawTo(0, 200, 0.01)
        base.render.attachNewNode(axes.create())
        self.floor_mask = BitMask32.bit(2)
        self.wall_mask = BitMask32.bit(1)
        floor = CollisionNode("floor")
        floor.addSolid(CollisionPlane(Plane(Vec3(0, 0, 1), Point3(0, 0, 0))))
        floor.setIntoCollideMask(self.floor_mask)
        base.render.attachNewNode(floor)
        self.marker = NodePath("marker")
        self.marker.reparentTo(base.render)
        self._box(self.marker, 1.6, 1.6, 2.4, (0.95, 0.75, 0.2, 1))
        self._box(self.marker, 0.5, 1.2, 0.5, (0.95, 0.35, 0.25, 1), z0=1.4).setY(1.2)
        self.follow = base.render.attachNewNode("follow")
        base.camera.reparentTo(self.follow)
        base.camera.setPos(0, -34, 26)
        base.camera.lookAt(Point3(0, 0, 2))

    def _walker(self) -> None:
        base = self.base
        from panda3d.core import CollisionTraverser
        from direct.controls.ControlManager import ControlManager
        from direct.controls.GravityWalker import GravityWalker
        from direct.showbase.InputStateGlobal import inputState

        self.inputState = inputState
        base.cTrav = CollisionTraverser("standin")
        stock_walk = not any(self.controls[k] != STOCK_CONTROLS[k]
                             for k in ("forward", "reverse", "left", "right", "jump"))
        self.cm = ControlManager(enable=stock_walk)
        if not stock_walk:
            self._walk_watch()
        walker = GravityWalker(gravity=GRAVITY, legacyLifter=False)
        walker.setWallBitMask(self.wall_mask)
        walker.setFloorBitMask(self.floor_mask)
        walker.initializeCollisions(base.cTrav, self.marker, floorOffset=FLOOR_OFFSET, reach=REACH)
        walker.setWalkSpeed(WALK["forward"], WALK["jump"], WALK["reverse"], WALK["rotate"])
        self.cm.add(walker, "walk")
        self.cm.use("walk", self.marker)
        walker.placeOnFloor()
        self.walker = walker

    @staticmethod
    def _types(key: str) -> bool:
        """A walk key the chat line would take as a character."""
        return len(key) == 1 or key == "space"

    def _letter_walk(self) -> bool:
        return any(self._types(self.controls[k])
                   for k in ("forward", "reverse", "left", "right", "jump"))

    def _walk_watch(self) -> None:
        """ControlManager.enable() with the keys from the controls: the same
        calls with other names. While the chat line is open the keys that
        type are left out (see the docstring's notes)."""
        from direct.showbase.InputStateGlobal import inputState
        ist = self.cm.inputStateTokens
        c = self.controls
        line = self.chat_open
        for action, key in (("forward", c["forward"]), ("reverse", c["reverse"]),
                            ("turnLeft", c["left"]), ("turnRight", c["right"])):
            if not (line and self._types(key)):
                ist.append(inputState.watchWithModifiers(action, key, inputSource=inputState.ArrowKeys))
        if c["jump"] in ("control", "shift", "alt"):
            ist.append(inputState.watch("jump", c["jump"], c["jump"] + "-up"))
        elif not (line and self._types(c["jump"])):
            ist.append(inputState.watchWithModifiers("jump", c["jump"]))
        self.cm.isEnabled = 1

    def _walk_rewatch(self) -> None:
        """Drop every walk watch (and what it had set: a release alone keeps
        the state) and watch the walk keys again."""
        from direct.showbase.InputStateGlobal import inputState
        for token in self.cm.inputStateTokens:
            token.release()
        self.cm.inputStateTokens = []
        for name in ("forward", "reverse", "turnLeft", "turnRight"):
            inputState.set(name, False, inputSource=inputState.ArrowKeys)
        inputState.set("jump", False)
        self._walk_watch()

    def set_controls(self, given: dict) -> None:
        for key in ("forward", "reverse", "left", "right", "jump"):
            if key in given:
                self.controls[key] = given[key]
        self.custom_keys = any(self.controls[k] != STOCK_CONTROLS[k] for k in self.controls)
        self._walk_rewatch()
        self.log("controls", **{k: self.controls[k]
                                for k in ("forward", "reverse", "left", "right", "jump")})

    def _chat(self) -> None:
        from direct.gui.DirectGui import DirectButton, DirectEntry
        base = self.base
        self.entry = DirectEntry(parent=base.a2dBottomLeft, pos=(0.06, 0, 0.12), scale=0.055,
                                 width=22, numLines=1, overflow=1, focus=0,
                                 command=self._chat_send,
                                 frameColor=(1, 1, 1, 0.9))
        self.entry.hide()
        self.target = DirectButton(parent=base.a2dTopRight, pos=(-0.28, 0, -0.16),
                                   scale=0.06, text="button", command=self._gui_click)
        self.chat_button = DirectButton(parent=base.a2dTopRight, pos=(-0.28, 0, -0.34),
                                        scale=0.06, text="chat", command=self._chat_button)
        self.chat_button_home = self.chat_button.getPos()
        self.chat_focus = None
        self.chat_to = None          # who the open line answers (a whisper), or None
        self.whispers = []           # the whisper boxes on screen
        import random
        self.whisper_rng = random.Random(self.args.whisper_seed)
        base.accept(self.controls["chat"], self._chat_key, ["chat"])
        if self.controls.get("groupChat"):
            base.accept(self.controls["groupChat"], self._chat_key, ["groupChat"])
        base.accept("escape", self._chat_escape)

    def _gui_click(self) -> None:
        self.log("gui", button="button", **self._pointer())

    def _chat_button(self) -> None:
        self.log("gui", button="chat", **self._pointer())
        if not self.chat_open:
            self._chat_open_now("button", "")

    def _centre(self, item) -> tuple:
        from panda3d.core import Point3
        l, r, b, t = item.getBounds()
        p = self.base.render2d.getRelativePoint(item, Point3((l + r) / 2, 0, (b + t) / 2))
        w, h = self.base.win.getXSize(), self.base.win.getYSize()
        return int(round((p.getX() + 1) / 2 * w)), int(round((1 - p.getZ()) / 2 * h))

    def gui_centre(self) -> dict:
        """The GUI button's centre and the chat button's, in window (client)
        pixels."""
        gx, gy = self._centre(self.target)
        cx, cy = self._centre(self.chat_button)
        return {"gx": gx, "gy": gy, "cx": cx, "cy": cy,
                "w": self.base.win.getXSize(), "h": self.base.win.getYSize()}

    def whisper(self, name: str, seconds: float, at=None) -> None:
        """A whisper from `name` arrives: a plain labelled box, in window
        pixels (pixel2d: origin top left, y down), at `at` or at a seeded
        random place clear of the window's edges."""
        from direct.gui.DirectGui import DirectButton
        base = self.base
        ww, wh = base.win.getXSize(), base.win.getYSize()
        w, h = 200, 44
        if at is None:
            x = self.whisper_rng.randint(8, max(8, ww - w - 8))
            y = self.whisper_rng.randint(8, max(8, wh - h - 60))
        else:
            x, y = at
        box = DirectButton(parent=base.pixel2d, pos=(x, 0, -y), scale=1,
                           frameSize=(0, w, -h, 0), frameColor=(0.95, 0.93, 0.80, 1),
                           relief=1, text=f"whisper from {name}", text_scale=14,
                           text_pos=(w / 2, -h / 2 - 5), text_fg=(0.1, 0.1, 0.1, 1))
        entry = {"box": box, "name": name, "rect": (x, y, w, h)}
        box["command"] = self._whisper_click
        box["extraArgs"] = [entry]
        self.whispers.append(entry)
        self.log("whisper", state="shown", name=name, x=x, y=y, w=w, h=h, seconds=seconds)

        def gone(task, entry=entry):
            if entry in self.whispers:
                self.whispers.remove(entry)
                entry["box"].destroy()
                self.log("whisper", state="gone", name=entry["name"])
            return task.done
        base.taskMgr.doMethodLater(seconds, gone, f"whisper-gone-{id(entry)}")

    def _whisper_click(self, entry) -> None:
        if entry not in self.whispers:
            return
        self.whispers.remove(entry)
        entry["box"].destroy()
        self.log("whisper", state="clicked", name=entry["name"], **self._pointer())
        if self.chat_open:
            # The open line becomes a whisper to the sender, its text kept.
            self.chat_to = entry["name"]
            self.entry["focus"] = 1
            self.log("chat", state="retarget", how="whisper", to=entry["name"],
                     text=self.entry.get(), **self._pointer())
            return
        self.chat_to = entry["name"]
        self._chat_open_now("whisper", "", to=entry["name"], **self._pointer())

    def _chat_key(self, which) -> None:
        f = self._frame()
        if self.chat_open or f == self.chat_closed_frame:
            return                                     # the entry's own Enter sends it
        self._chat_open_now(which, "")

    def _chat_open_now(self, how, text, **extra) -> None:
        self.chat_open = True
        if how != "whisper":
            self.chat_to = None
        self.entry.show()
        self.entry.enterText(text)
        self.entry["focus"] = 1
        self.log("chat", state="open", how=how, text=text, **extra)
        if self._letter_walk():
            self._walk_rewatch()
            self.log("walk", state="off")

    def _chat_close(self, why, text) -> None:
        self.chat_open = False
        self.chat_closed_frame = self._frame()
        self.entry["focus"] = 0
        self.entry.enterText("")
        self.entry.hide()
        if self._letter_walk():
            self._walk_rewatch()
            self.log("walk", state="on")
        to, self.chat_to = self.chat_to, None
        if to is not None:
            self.log("chat", state=why, text=text, to=to)
        else:
            self.log("chat", state=why, text=text)

    def _chat_send(self, text) -> None:
        if self.chat_open:
            self._chat_close("sent", text)

    def _chat_escape(self) -> None:
        if self.chat_open:
            self._chat_close("closed", self.entry.get())

    def _frame(self) -> int:
        from panda3d.core import ClockObject
        return ClockObject.getGlobalClock().getFrameCount()

    def _pointer(self) -> dict:
        base = self.base
        rec = {}
        try:
            p = base.win.getPointer(0)
            rec.update(px=int(p.getX()), py=int(p.getY()), inwin=bool(p.getInWindow()))
        except Exception:
            pass
        mw = base.mouseWatcherNode
        if mw.hasMouse():
            m = mw.getMouse()
            rec.update(mx=round(m.getX(), 4), my=round(m.getY(), 4))
        return rec

    def _events(self) -> None:
        base = self.base
        bt = base.buttonThrowers[0].node()
        from panda3d.core import KeyboardButton
        self.mods = bt.getModifierButtons()
        self._mod_handles = {"shift": KeyboardButton.shift(), "control": KeyboardButton.control(),
                             "alt": KeyboardButton.alt()}
        bt.setButtonDownEvent("standin-down")
        bt.setButtonUpEvent("standin-up")
        bt.setButtonRepeatEvent("standin-repeat")
        bt.setKeystrokeEvent("standin-char")
        base.accept("standin-down", self._button, ["down"])
        base.accept("standin-up", self._button, ["up"])
        base.accept("standin-repeat", self._button, ["repeat"])
        base.accept("window-event", self._window_event)
        self._chat_by_typing(bool(self.args.chat_by_typing))

    def _chat_by_typing(self, on: bool) -> None:
        self.args.chat_by_typing = on
        self.base.accept("standin-char", self._char_opens_chat if on else self._char)

    def _button(self, kind, b) -> None:
        name = str(b)
        bare = name
        while bare.split("-", 1)[0] in ("shift", "control", "alt", "meta") and "-" in bare:
            bare = bare.split("-", 1)[1]
        if kind == "down":
            self.held.add(bare)
        elif kind == "up":
            self.held.discard(bare)
        if name.startswith("mouse") or name.startswith("wheel"):
            self.log("mouse", ev=kind, b=name, **self._pointer())
        # The modifiers the ButtonThrower held: its named event for this
        # button is "<mods>-<button>" (e.g. control-arrow_up).
        mods = [m for m in ("shift", "control", "alt") if self.mods.isDown(self._mod_handles[m])]
        if mods and bare not in mods:
            self.log(kind, b=name, mods=mods)
        else:
            self.log(kind, b=name)
        if bare not in self.polled_names and kind == "down":
            self._add_polled(bare)

    def _char(self, c) -> None:
        self.log("char", c=c)

    def _char_opens_chat(self, c) -> None:
        self.log("char", c=c)
        if not self.chat_open and len(c) == 1 and c.isalpha():
            self._chat_open_now("letter", c)

    def _window_event(self, win) -> None:
        pass                                           # foreground is polled each frame

    def _add_polled(self, name) -> None:
        from panda3d.core import ButtonHandle, ButtonRegistry
        h = ButtonRegistry.ptr().findButton(name)
        if h != ButtonHandle.none():
            self.polled[name] = h
            self.polled_state[name] = False
        self.polled_names.add(name)

    def _hud(self) -> None:
        from direct.gui.OnscreenText import OnscreenText
        from panda3d.core import TextNode
        base = self.base
        self.hud = OnscreenText(parent=base.a2dTopLeft, pos=(0.05, -0.08), scale=0.05,
                                align=TextNode.ALeft, fg=(0.92, 0.94, 0.98, 1),
                                shadow=(0, 0, 0, 0.8), mayChange=True, text="")
        self.hud_text = None
        self.hud_at = 0.0

    def _update_hud(self) -> None:
        t = time.monotonic()
        if t - self.hud_at < 0.1:
            return
        self.hud_at = t
        p = self.marker.getPos()
        held = " ".join(sorted(self.held)) or "-"
        real = self.osfg if self.user32 is not None else self.fg
        engine = "" if bool(real) == bool(self.fg) else f"  (engine flag: {'on' if self.fg else 'off'})"
        text = (f"stand-in {self.args.id}   {'FOREGROUND' if real else 'background'}{engine}\n"
                f"x {p.getX():7.2f}  y {p.getY():7.2f}  z {p.getZ():5.2f}  h {self.marker.getH():7.1f}\n"
                f"held: {held}\n"
                f"chat: {'open: ' + self.entry.get() if self.chat_open else 'closed'}")
        if text != self.hud_text:
            self.hud_text = text
            self.hud.setText(text)

    # the per-frame logs
    def _pre(self, task):
        """After the frame's events are dispatched, before the walker reads
        inputState: what a poll sees, what inputState says, the foreground."""
        self._drain_commands()
        mw = self.base.mouseWatcherNode
        for name, h in self.polled.items():
            down = bool(mw.isButtonDown(h))
            if down != self.polled_state[name]:
                self.polled_state[name] = down
                self.log("polled", b=name, down=down)
        for name in INPUT_NAMES:
            on = bool(self.inputState.isSet(name))
            if on != self.input_state[name]:
                self.input_state[name] = on
                self.log("input", name=name, on=on)
        fg = bool(self.base.win.getProperties().getForeground())
        if fg != self.fg:
            self.fg = fg
            if fg:
                self.log("fg", on=True)
            else:
                self.log("fg", on=False, held=sorted(self.held_before))
        self.held_before = set(self.held)
        if self.user32 is not None:
            osfg = int(self.user32.GetForegroundWindow() or 0) == self.hwnd
            if osfg != self.osfg:
                self.osfg = osfg
                self.log("osfg", on=osfg)
        if self.chat_open:
            text = self.entry.get()
            if text != self.chat_text:
                self.chat_text = text
                self.log("chat-text", text=text)
            focus = bool(self.entry.guiItem.getFocus())
            if focus != self.chat_focus:
                self.chat_focus = focus
                self.log("chat-focus", on=focus)
        else:
            self.chat_text = ""
            self.chat_focus = None
        if self.args.seconds and time.monotonic() - self.started > self.args.seconds:
            self.quit("time")
        return task.cont

    def _post(self, task):
        """After the walker moved the box and the collisions settled."""
        from panda3d.core import ClockObject
        clock = ClockObject.getGlobalClock()
        p = self.marker.getPos()
        pose = (round(p.getX(), 4), round(p.getY(), 4), round(p.getZ(), 4),
                round(self.marker.getH(), 3))
        if pose != self.pose:
            self.pose = pose
            self.log("pose", ft=round(clock.getFrameTime() * 1000, 3),
                     x=pose[0], y=pose[1], z=pose[2], h=pose[3])
        speeds = tuple(round(float(v), 3) for v in self.walker.getSpeeds()[:2])
        if speeds != self.speeds:
            self.speeds = speeds
            self.log("speeds", ft=round(clock.getFrameTime() * 1000, 3),
                     speed=speeds[0], turn=speeds[1])
        air = bool(self.walker.getIsAirborne())
        if air != self.air:
            self.air = air
            self.log("air", on=air)
        # The camera stays put until the box nears the edge of the view, so
        # a picture shows how far it walked.
        f = self.follow.getPos()
        if (p.getX() - f.getX()) ** 2 + (p.getY() - f.getY()) ** 2 > 30 ** 2:
            self.follow.setPos(p.getX(), p.getY(), 0)
        self._update_hud()
        return task.cont

    def _drain_commands(self) -> None:
        from panda3d.core import WindowProperties
        while True:
            try:
                line = self.commands.get_nowait()
            except queue.Empty:
                return
            cmd, _, rest = line.partition(" ")
            if cmd == "FOCUS":
                wp = WindowProperties()
                wp.setForeground(True)
                self.base.win.requestProperties(wp)
                self.log("mark", text="FOCUS asked")
            elif cmd == "MARK":
                self.log("mark", text=rest)
            elif cmd == "GUI":
                self.log("gui-at", **self.gui_centre())
            elif cmd == "POSE":
                p = self.marker.getPos()
                self.log("pose-now", x=round(p.getX(), 4), y=round(p.getY(), 4),
                         z=round(p.getZ(), 4), h=round(self.marker.getH(), 3))
            elif cmd == "STALL":
                # The engine's thread busy for a while, as a game loading a
                # zone: no frame, and no window message read, until it ends.
                ms = max(0, min(int(rest or 0), 10000))
                self.log("stall", ms=ms)
                time.sleep(ms / 1000)
                self.log("stall-end", ms=ms)
            elif cmd == "FPS":
                from panda3d.core import ClockObject
                n = max(1, min(int(rest or 60), 240))
                ClockObject.getGlobalClock().setFrameRate(n)
                self.args.fps = n
                self.log("fps", fps=n)
            elif cmd == "WHISPER":
                parts = rest.split()
                if parts:
                    seconds = float(parts[1]) if len(parts) > 1 else 20.0
                    at = None
                    if len(parts) > 2:
                        ax, ay = parts[2].split(",")
                        at = (int(ax), int(ay))
                    self.whisper(parts[0], seconds, at)
            elif cmd == "CHATBUTTON":
                if rest.strip():
                    px, py = (int(v) for v in rest.strip().split(","))
                    w, h = self.base.win.getXSize(), self.base.win.getYSize()
                    self.chat_button.setPos(self.base.render2d, px / w * 2 - 1, 0, 1 - py / h * 2)
                else:
                    self.chat_button.setPos(self.chat_button_home)
                self.log("gui-at", **self.gui_centre())
            elif cmd == "CONTROLS":
                rest = rest.strip()
                self.set_controls(dict(STOCK_CONTROLS) if rest == "stock" else json.loads(rest))
            elif cmd == "CHATBYTYPING":
                self._chat_by_typing(rest.strip() == "1")
                self.log("chat-by-typing", on=bool(self.args.chat_by_typing))
            elif cmd == "RESIZE":
                self.resize_self(_size(rest.strip()), "asked")
            elif cmd == "NAME":
                if self.api is not None:
                    self.api.set_name(rest.strip() or None)
            elif cmd in ("APPROVE", "JAM", "UNJAM"):
                if self.api is not None:
                    self.api.set_mode(cmd)
            elif cmd == "QUIT":
                self.quit("asked")

    def resize_self(self, size, why) -> None:
        """The window resized by its own program, as a game that sets its
        resolution after it starts (case N: does the arranger fight it)."""
        from panda3d.core import WindowProperties
        wp = WindowProperties()
        wp.setSize(int(size[0]), int(size[1]))
        self.base.win.requestProperties(wp)
        self.log("resize-self", w=int(size[0]), h=int(size[1]), why=why)

    def _read_stdin(self) -> None:
        for line in sys.stdin:
            line = line.strip()
            if line:
                self.commands.put(line)
        self.commands.put("QUIT")

    def quit(self, why) -> None:
        if getattr(self, "_quitting", False):
            return
        self._quitting = True
        p = self.marker.getPos()
        self.log("end", why=why, x=round(p.getX(), 4), y=round(p.getY(), 4),
                 h=round(self.marker.getH(), 3))
        if self.raw is not None:
            self.raw.close()
        self.out.flush()
        self.base.userExit()

    def run(self) -> int:
        self.build()
        base = self.base
        from panda3d.core import PandaSystem
        self.polled, self.polled_state, self.polled_names = {}, {}, set()
        for name in POLLED:
            self._add_polled(name)
        self.input_state = {n: False for n in INPUT_NAMES}
        self.fg = None
        self.held_before: set = set()
        self.chat_text = ""
        self.pose = None
        self.speeds = None
        self.air = None
        self.started = time.monotonic()
        hwnd = int(base.win.getWindowHandle().getIntHandle()) if base.win.getWindowHandle() else 0
        self.hwnd, self.user32, self.osfg = hwnd, None, None
        cls = ""
        if sys.platform == "win32" and hwnd:
            import ctypes
            from ctypes import wintypes as wt
            self.user32 = ctypes.windll.user32
            self.user32.GetForegroundWindow.restype = wt.HWND
            buf = ctypes.create_unicode_buffer(256)
            self.user32.GetClassNameW(hwnd, buf, 256)
            cls = buf.value
            if not self.args.no_raw:
                self.raw = RawMessages(hwnd, self.log)
        elif sys.platform.startswith("linux") and hwnd and not self.args.no_raw:
            self.raw = XEvents(hwnd, self.log)
            cls = " / ".join(self.raw.wm_class or ())
        gsg = base.win.getGsg()
        info = {"id": self.args.id, "title": TITLE, "hwnd": hwnd, "class": cls,
                "pid": os.getpid(), "exe": sys.executable,
                "panda": PandaSystem.getVersionString(), "python": sys.version.split()[0],
                "renderer": gsg.getDriverRenderer() if gsg else "",
                "pipe": base.pipe.getInterfaceName(),
                "size": list(self.args.size), "fps": self.args.fps,
                "controls": self.controls, "walk": WALK, "gravity": GRAVITY,
                "chat_by_typing": bool(self.args.chat_by_typing),
                "raw_hook": bool(self.raw and self.raw.ok),
                "api": self.api.port if self.api is not None else None, **self.gui_centre()}
        self.log("ready", **info)
        print(f"[Standin] id={self.args.id} hwnd={hwnd} pid={os.getpid()} "
              f"exe={os.path.basename(sys.executable)} class={cls} "
              f"panda={info['panda']} renderer={info['renderer']!r} "
              f"keys={'custom' if self.custom_keys else 'stock'} "
              f"walk=16/8/80/24 raw_hook={'on' if info['raw_hook'] else 'off'} "
              f"api={info['api']} log={self.log_path}", flush=True)
        base.taskMgr.add(self._pre, "standin-pre", sort=24)
        base.taskMgr.add(self._post, "standin-post", sort=31)
        if self.args.resize_after is not None:
            after, size = self.args.resize_after
            def resize(_task):
                self.resize_self(size, "after")    # None: the task is done
            base.taskMgr.doMethodLater(after, resize, "standin-resize")
        base.win.setCloseRequestEvent("standin-close")
        base.accept("standin-close", self.quit, ["closed"])
        if self.args.stdin:
            threading.Thread(target=self._read_stdin, daemon=True).start()
        try:
            base.run()
        except SystemExit:
            pass
        return 0


def _size(text: str):
    w, h = text.lower().split("x")
    return int(w), int(h)


def _origin(text: str):
    x, y = text.split(",")
    return int(x), int(y)


def _resize_after(text: str):
    after, _, size = text.partition(":")
    return float(after), _size(size)


def _laff(text: str):
    cur, mx = text.split("/")
    return int(cur), int(mx)


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--id", default="1", help="this stand-in's name in its log file")
    ap.add_argument("--size", type=_size, default=(640, 480), help="WxH (default 640x480)")
    ap.add_argument("--origin", type=_origin, default=None, help="X,Y of the window")
    ap.add_argument("--seconds", type=float, default=0.0, help="quit after S seconds (0: run)")
    ap.add_argument("--log", default=os.getcwd(), help="folder for standin-<id>.jsonl")
    ap.add_argument("--fps", type=int, default=60)
    ap.add_argument("--controls", default=None, help="a game-style settings.json")
    ap.add_argument("--chat-by-typing", action="store_true", help="a letter opens the chat line")
    ap.add_argument("--whisper-seed", type=int, default=1,
                    help="the seed of the places whispers arrive at")
    ap.add_argument("--display", default=None, help="Panda3D load-display (e.g. p3tinydisplay)")
    ap.add_argument("--as-engine", action="store_true",
                    help=f"run in a copy of Python named {ENGINE_NAME}")
    ap.add_argument("--stdin", action="store_true", help="take commands on stdin")
    ap.add_argument("--api", default=None, metavar="NAME",
                    help="serve the local API with a toon of this name")
    ap.add_argument("--api-from", default=None, metavar="FILE",
                    help="serve the local API with the toon FILE names for TTR_PLAYCOOKIE")
    ap.add_argument("--resize-after", type=_resize_after, default=None, metavar="S:WxH",
                    help="the window resizes itself to WxH S seconds after it is up")
    ap.add_argument("--laff", type=_laff, default=(15, 15), help="CUR/MAX for --api")
    ap.add_argument("--beans", type=int, default=40, help="jar beans for --api")
    ap.add_argument("--api-mode", choices=("ok", "approve", "jam"), default="ok",
                    help="answer at once, after APPROVE, or never (see above)")
    ap.add_argument("--api-v6", action="store_true",
                    help="the local API listens on ::1 too, as the game's does")
    ap.add_argument("--no-raw", action="store_true",
                    help="no raw message hook (Windows) or X event watcher (X11)")
    args = ap.parse_args(argv)
    if args.as_engine and not running_as_engine():
        return run_as_engine(argv)
    return Standin(args).run()


if __name__ == "__main__":
    sys.exit(main())
