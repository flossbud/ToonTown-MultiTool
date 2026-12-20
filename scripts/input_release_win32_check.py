"""Key releases on a real Windows desktop: what the hook makes of a held key,
and how long a release takes to reach the game, PASS/FAIL per item.

    python scripts/input_release_win32_check.py --out C:\\path\\result.txt

Three processes, as scripts/input_latency_x11.py does it on X11:
- a stand-in game window (titled like TTR, in its own process) that notes
  the arrival time of each WM_KEYDOWN / WM_KEYUP it gets;
- the app: the real WindowManager, ToonSession / InputService and
  HotkeyWiring with the real pynput hook, a fresh config folder, the
  stand-in's process registered as a TTR game, as the launcher does;
- this driver, which sends keys with SendInput while the stand-in has the
  foreground.

What it shows:
- strict routing arms on the stand-in by itself (the app's "[Input] strict
  routing on" line), and the start-up stamp names the timing that runs;
- a held key, played the way Windows delivers one (keydown x N, then one
  keyup: SendInput does not auto-repeat, so the repeats are sent too),
  reaches the app's key queue as one keydown, the N - 1 repeats as
  keyrepeat (the hook's word for a key-down of a key already down) and one
  keyup, and nothing else, and the stand-in gets exactly one release;
- the time from SendInput to the stand-in, press and release, for the
  timing that runs (release_hold=0ms) and the legacy one
  (TTMT_INPUT_LEGACY_TIMING=1, the 15 ms hold).
It cannot show that a real keyboard repeats as key-downs only: that needs a
person holding a key (LIVE-CHECKLIST, Windows).

It must run in the desktop's session. It refuses to start while a window
titled like a game is open, and sends keys only while its own stand-in has
the foreground (a click into the stand-in gives it the foreground if asking
does not).
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

TITLE = "Toontown Rewritten [input check]"
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x0100, 0x0101, 0x0104, 0x0105
WM_CLOSE, WM_DESTROY = 0x0010, 0x0002
# SendInput's dwExtraInfo on every key this driver sends: a message the
# stand-in gets with it came natively (not suppressed); the router's posted
# messages do not carry it.
MARK = 0x54544D54
EXTENDED_VKS = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E}


def now() -> int:
    # QueryPerformanceCounter: one clock for every process on the machine.
    # (time.monotonic ticks in 15.6 ms steps on Windows before Python 3.13.)
    return time.perf_counter_ns()


# ── the stand-in game window ───────────────────────────────────────────────

def role_standin() -> int:
    import ctypes
    from ctypes import wintypes as wt

    u = ctypes.WinDLL("user32", use_last_error=True)
    k = ctypes.WinDLL("kernel32")
    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
    u.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    u.DefWindowProcW.restype = LRESULT
    u.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND,
                                  wt.HMENU, wt.HINSTANCE, wt.LPVOID]
    u.CreateWindowExW.restype = wt.HWND
    u.GetMessageExtraInfo.restype = wt.LPARAM
    u.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    u.SetForegroundWindow.argtypes = [wt.HWND]

    log: list = []

    def proc(hwnd, msg, wp, lp):
        if msg in (WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP):
            t = now()
            extra = int(u.GetMessageExtraInfo() or 0) & 0xFFFFFFFF
            log.append((t, "down" if msg in (WM_KEYDOWN, WM_SYSKEYDOWN) else "up",
                        int(wp), extra == MARK))
            return 0
        if msg == WM_DESTROY:
            u.PostQuitMessage(0)
            return 0
        return u.DefWindowProcW(hwnd, msg, wp, lp)

    wndproc = WNDPROC(proc)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [("style", wt.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                    ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE),
                    ("hIcon", wt.HICON), ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH),
                    ("lpszMenuName", wt.LPCWSTR), ("lpszClassName", wt.LPCWSTR)]

    k.GetModuleHandleW.restype = wt.HMODULE
    hinst = k.GetModuleHandleW(None)
    wc = WNDCLASSW()
    wc.lpfnWndProc = wndproc
    wc.hInstance = hinst
    wc.hbrBackground = 6                           # COLOR_WINDOW + 1
    u.LoadCursorW.restype = wt.HANDLE
    wc.hCursor = u.LoadCursorW(None, ctypes.c_void_p(32512))   # IDC_ARROW
    wc.lpszClassName = "TtmtInputCheckStandin"
    u.RegisterClassW(ctypes.byref(wc))
    hwnd = u.CreateWindowExW(0, wc.lpszClassName, TITLE, 0x00CF0000,   # WS_OVERLAPPEDWINDOW
                             200, 150, 760, 560, None, None, hinst, None)
    u.ShowWindow(wt.HWND(hwnd), 1)                 # SW_SHOWNORMAL
    u.UpdateWindow(wt.HWND(hwnd))
    u.SetForegroundWindow(wt.HWND(hwnd))

    def commands():
        for line in sys.stdin:
            cmd = line.strip()
            if cmd == "DUMP":
                print("EVENTS " + json.dumps(list(log)), flush=True)
            elif cmd == "CLEAR":
                log.clear()
                print("CLEARED", flush=True)
            elif cmd == "FOCUS":
                done = u.SetForegroundWindow(wt.HWND(hwnd))
                print(f"FOCUSED {int(bool(done))}", flush=True)
            elif cmd == "QUIT":
                break
        u.PostMessageW(wt.HWND(hwnd), WM_CLOSE, 0, 0)

    threading.Thread(target=commands, daemon=True).start()
    print(f"STANDIN hwnd={int(hwnd)} pid={os.getpid()}", flush=True)
    msg = wt.MSG()
    while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        u.DispatchMessageW(ctypes.byref(msg))      # no TranslateMessage: no WM_CHAR
    return 0


# ── the app ────────────────────────────────────────────────────────────────

def role_app(game_pid: int) -> int:
    from scripts.rig_keyring import install_null_keyring
    install_null_keyring()
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    app = QApplication([sys.argv[0]])
    from utils.game_registry import GameRegistry
    GameRegistry.instance().register(game_pid, "ttr")    # as the launcher does

    from services import key_events
    from services.toon_session import ToonSession
    from services.window_manager import WindowManager
    from utils.hotkey_wiring import HotkeyWiring
    from utils.keymap_manager import KeymapManager
    from utils.profile_manager import ProfileManager
    from utils.settings_manager import SettingsManager
    from utils.widgets.launchpad import hotkeys as launchpad_hotkeys
    from utils.win32_movement_grabber import _hook_vk_for_keysym

    settings = SettingsManager()
    keymaps = KeymapManager()
    profiles = ProfileManager()
    wm = WindowManager(settings)
    wm.start()
    session = ToonSession(wm, settings_manager=settings, keymap_manager=keymaps,
                          profile_manager=profiles, logger=None)

    # The one instrument: a timestamp on each put into the key queue.
    tap: list = []
    q = session.key_event_queue
    base_put = q.put

    def put(item, block=True, timeout=None):
        if isinstance(item, key_events.ModifierBoundary):
            return base_put(item, block, timeout)
        tap.append((now(), item[0], item[1]))
        return base_put(item, block, timeout)

    q.put = put

    wiring = HotkeyWiring(
        window_manager=wm, settings_manager=settings,
        input_service=session.input_service, key_event_queue=q,
        on_action=lambda _a: None, exclude_actions=launchpad_hotkeys.HIDDEN)
    svc = session.input_service

    def commands():
        for line in sys.stdin:
            cmd = line.strip()
            if cmd == "DUMP":
                print("TAP " + json.dumps(list(tap)), flush=True)
            elif cmd == "CLEAR":
                tap.clear()
                print("CLEARED", flush=True)
            elif cmd == "QUIT":
                break
        sys.stdout.flush()
        os._exit(0)

    threading.Thread(target=commands, daemon=True).start()
    print("APP UP", flush=True)

    started = time.monotonic()
    state = {"ready": False, "gave_up": False}

    def check():
        g = svc._key_grabber
        ids = wm.get_window_ids()
        ready = bool(
            ids and svc._strict_ttr_active()
            and g is not None and getattr(g, "_grabbed_keysyms", None)
            and wiring.hotkey_manager.is_listening)
        if ready and not state["ready"]:
            state["ready"] = True
            idx = svc._get_assignments(svc.get_enabled_toons())[0]
            fwd = keymaps.get_key_for_action("ttr", idx, "forward")
            print("APP READY " + json.dumps({
                "fwd": fwd, "vk": _hook_vk_for_keysym(fwd), "windows": ids,
                "active": wm.get_active_window(), "keyset": idx,
                "stamp": svc._timing_stamp(), "hold_ms": svc._release_hold() * 1000}),
                flush=True)
        elif not ready and not state["ready"] and not state["gave_up"] \
                and time.monotonic() - started > 45:
            print(f"APP NOT-READY windows={ids} active={wm.get_active_window()} "
                  f"strict={svc._strict_ttr_active()} grabber={g!r} "
                  f"grabbed={getattr(g, '_grabbed_keysyms', None)} "
                  f"listening={wiring.hotkey_manager.is_listening}", flush=True)
            state["gave_up"] = True

    timer = QTimer()
    timer.timeout.connect(check)
    timer.start(100)
    app.exec()
    return 0


# ── the driver ─────────────────────────────────────────────────────────────

class Proc:
    def __init__(self, cmd, env, log_path):
        self.lines: queue.Queue = queue.Queue()
        self.all: list[str] = []
        self.log = open(log_path, "w", encoding="utf-8")
        self.p = subprocess.Popen(cmd, env=env, text=True, bufsize=1,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.p.stdout:
            self.log.write(line)
            self.log.flush()
            line = line.rstrip("\n")
            self.all.append(line)
            self.lines.put(line)

    def expect(self, prefix, limit=60.0, also=()):
        end = time.monotonic() + limit
        while True:
            left = end - time.monotonic()
            if left <= 0:
                raise RuntimeError(f"timed out waiting for {prefix!r}")
            try:
                line = self.lines.get(timeout=left)
            except queue.Empty:
                continue
            if line.startswith(prefix):
                return line
            for bad in also:
                if line.startswith(bad):
                    raise RuntimeError(line)

    def send(self, text):
        try:
            self.p.stdin.write(text + "\n")
            self.p.stdin.flush()
        except OSError:
            pass

    def dump(self, prefix):
        self.send("DUMP")
        line = self.expect(prefix + " ", limit=20)
        return json.loads(line[len(prefix) + 1:])

    def clear(self):
        self.send("CLEAR")
        self.expect("CLEARED", limit=20)

    def stop(self, limit=15):
        self.send("QUIT")
        try:
            self.p.wait(timeout=limit)
        except subprocess.TimeoutExpired:
            self.p.kill()                          # this process only, by its own handle


class Check:
    def __init__(self, out_path: str) -> None:
        self.out = open(out_path, "w", encoding="utf-8")
        self.results: list[bool] = []

    def log(self, text: str) -> None:
        print(text, flush=True)
        self.out.write(text + "\n")
        self.out.flush()

    def ok(self, label: str, cond: bool, detail="") -> bool:
        self.results.append(bool(cond))
        self.log(f"{'PASS' if cond else 'FAIL'}  {label}" + (f"   [{detail}]" if detail != "" else ""))
        return bool(cond)


def stats(values):
    v = sorted(values)
    if not v:
        return None

    def rank(p):
        return v[max(0, min(len(v) - 1, int(-(-p * len(v) // 1)) - 1))]
    return {"n": len(v), "min": v[0], "median": rank(0.5), "p90": rank(0.9),
            "p99": rank(0.99), "max": v[-1]}


def fmt(s):
    if not s:
        return "no samples"
    return (f"n={s['n']:4d}  median {s['median']:6.2f}  p90 {s['p90']:6.2f}  "
            f"p99 {s['p99']:6.2f}  max {s['max']:6.2f}  min {s['min']:5.2f} ms")


def match(marks, events, limit_ns=200_000_000):
    """Each mark (t, kind) to the first unused event of its kind at or after
    it and within the limit: (latency ms or None) per mark."""
    out = []
    used = set()
    for t, kind in marks:
        hit = None
        for i, e in enumerate(events):
            if i in used or e[1] != kind or e[0] < t:
                continue
            if e[0] - t > limit_ns:
                break
            hit = i
            break
        if hit is None:
            out.append(None)
        else:
            used.add(hit)
            out.append((events[hit][0] - t) / 1e6)
    return out


class Keys:
    """SendInput, every key marked with MARK."""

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

        self.ctypes = ctypes
        self.INPUT = INPUT
        self.u = ctypes.WinDLL("user32", use_last_error=True)
        self.u.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
        self.u.SendInput.restype = wt.UINT
        self.u.MapVirtualKeyW.restype = wt.UINT
        self.u.GetForegroundWindow.restype = wt.HWND
        self.u.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
        self.wt = wt

    def key(self, vk: int, up: bool) -> bool:
        inp = self.INPUT()
        inp.type = 1                                   # INPUT_KEYBOARD
        inp.ki.wVk = vk
        inp.ki.wScan = self.u.MapVirtualKeyW(vk, 0) & 0xFF
        inp.ki.dwFlags = (0x0002 if up else 0) | (0x0001 if vk in EXTENDED_VKS else 0)
        inp.ki.dwExtraInfo = MARK
        return self.u.SendInput(1, self.ctypes.byref(inp), self.ctypes.sizeof(self.INPUT)) == 1

    def foreground(self) -> int:
        return int(self.u.GetForegroundWindow() or 0)

    def click_into(self, hwnd: int) -> None:
        r = self.wt.RECT()
        self.u.GetWindowRect(self.wt.HWND(hwnd), self.ctypes.byref(r))
        self.u.SetCursorPos((r.left + r.right) // 2, (r.top + r.bottom) // 2)
        time.sleep(0.1)
        self.u.mouse_event(0x0002, 0, 0, 0, 0)        # left down
        time.sleep(0.05)
        self.u.mouse_event(0x0004, 0, 0, 0, 0)        # left up

    def game_titled_windows(self) -> list[str]:
        found: list[str] = []
        import win32gui

        def visit(hwnd, _):
            if win32gui.IsWindowVisible(hwnd):
                title = win32gui.GetWindowText(hwnd)
                if "Toontown Rewritten" in title or "Corporate Clash" in title:
                    found.append(title)
        win32gui.EnumWindows(visit, 0)
        return found


def give_foreground(keys: Keys, standin: Proc, hwnd: int) -> str:
    if keys.foreground() == hwnd:
        return "it had it"
    standin.send("FOCUS")
    standin.expect("FOCUSED", limit=10)
    time.sleep(0.3)
    if keys.foreground() == hwnd:
        return "SetForegroundWindow"
    keys.click_into(hwnd)
    time.sleep(0.4)
    if keys.foreground() == hwnd:
        return "a click into it"
    return ""


def held_key(c: Check, mode: str, keys: Keys, app: Proc, standin: Proc,
             vk: int, keysym: str, repeats: int) -> None:
    app.clear()
    standin.clear()
    time.sleep(0.2)
    sent = [keys.key(vk, False)]
    for _ in range(repeats - 1):
        time.sleep(0.033)                            # about Windows' default repeat rate
        sent.append(keys.key(vk, False))
    time.sleep(0.1)
    sent.append(keys.key(vk, True))
    time.sleep(0.6)
    tap = app.dump("TAP")
    events = standin.dump("EVENTS")
    c.ok(f"[{mode}] SendInput took every key of the hold", all(sent), f"{sum(sent)} of {len(sent)}")
    seq = [a for _t, a, k in tap if k == keysym]
    others = sorted({k for _t, _a, k in tap if k != keysym})
    want = ["keydown"] + ["keyrepeat"] * (repeats - 1) + ["keyup"]
    c.ok(f"[{mode}] a held key ({keysym}: keydown x {repeats}, then one keyup) reaches the "
         f"app's key queue as one keydown, keyrepeat x {repeats - 1}, one keyup",
         seq == want and not others,
         f"queue: {seq.count('keydown')} keydowns, {seq.count('keyrepeat')} keyrepeats, "
         f"{seq.count('keyup')} keyups, in order: {seq == want}, other keys: {others}")
    downs = [e for e in events if e[1] == "down" and e[2] == vk]
    ups = [e for e in events if e[1] == "up" and e[2] == vk]
    native = [e for e in events if e[3]]
    c.ok(f"[{mode}] the stand-in gets the hold's release once, and nothing natively",
         len(ups) == 1 and downs and not native,
         f"stand-in: {len(downs)} WM_KEYDOWN, {len(ups)} WM_KEYUP, "
         f"{len(native)} carrying SendInput's mark")


def taps(c: Check, mode: str, keys: Keys, app: Proc, standin: Proc, vk: int,
         keysym: str, n: int):
    app.clear()
    standin.clear()
    time.sleep(0.2)
    marks = []
    for _ in range(n):
        t = now()
        keys.key(vk, False)
        marks.append((t, "down"))
        time.sleep(0.05)
        t = now()
        keys.key(vk, True)
        marks.append((t, "up"))
        time.sleep(0.07)
    time.sleep(0.5)
    events = standin.dump("EVENTS")
    tap = app.dump("TAP")
    end_to_end = match(marks, [(e[0], e[1]) for e in events if e[2] == vk])
    queued = match([(t, "key" + kind) for t, kind in marks],
                   [(t, a) for t, a, k in tap if k == keysym])
    out = {}
    for kind in ("down", "up"):
        idx = [i for i, m in enumerate(marks) if m[1] == kind]
        lat = [end_to_end[i] for i in idx]
        q = [queued[i] for i in idx]
        word = "press  " if kind == "down" else "release"
        s = stats([x for x in lat if x is not None])
        missed = sum(1 for x in lat if x is None)
        c.log(f"  {word} end to end    {fmt(s)}  missed {missed}")
        c.log(f"  {word} SendInput->queue {fmt(stats([x for x in q if x is not None]))}")
        out[kind] = (s, missed)
    native = [e for e in events if e[3]]
    c.ok(f"[{mode}] {n} taps: every press and release reached the stand-in, none natively",
         out["down"][1] == 0 and out["up"][1] == 0 and not native,
         f"missed {out['down'][1]} presses, {out['up'][1]} releases; "
         f"{len(native)} native")
    return out


def run_mode(c: Check, mode: str, keys: Keys, standin: Proc, hwnd: int, pid: int,
             work: str, args):
    c.log(f"== {mode}")
    how = give_foreground(keys, standin, hwnd)
    if not c.ok(f"[{mode}] the stand-in has the foreground", bool(how), how or
                f"the foreground is {keys.foreground()}"):
        return None
    cfg = os.path.join(work, f"config-{mode}")
    os.makedirs(cfg, exist_ok=True)
    env = dict(os.environ, TTMT_CONFIG_DIR=cfg)
    env.pop("TTMT_INPUT_LEGACY_TIMING", None)
    if mode == "legacy":
        env["TTMT_INPUT_LEGACY_TIMING"] = "1"
    if args.trace:
        env["TTMT_INPUT_TRACE"] = "1"
        env["TTMT_INPUT_TRACE_FILE"] = os.path.join(args.logs, f"{mode}-trace.log")
    app = Proc([sys.executable, os.path.abspath(__file__), "--role", "app",
                "--game-pid", str(pid)], env, os.path.join(args.logs, f"{mode}-app.log"))
    try:
        try:
            line = app.expect("APP READY ", limit=75, also=("APP NOT-READY",))
        except RuntimeError as e:
            c.ok(f"[{mode}] strict routing armed on the stand-in", False, str(e))
            return None
        info = json.loads(line[len("APP READY "):])
        said = next((x for x in app.all if "strict routing on" in x), "no line")
        c.ok(f"[{mode}] strict routing armed on the stand-in, with no focus change",
             str(hwnd) in info["windows"] and str(info["active"]) == str(hwnd), said)
        want = ("timing=legacy" if mode == "legacy" else "timing=wake-on-key")
        hold = "release_hold=15ms" if mode == "legacy" else "release_hold=0ms"
        c.ok(f"[{mode}] the start-up stamp says {want} {hold}",
             want in info["stamp"] and info["stamp"].endswith(hold), info["stamp"])
        vk, keysym = info["vk"], info["fwd"]
        if not c.ok(f"[{mode}] the forward key has a virtual key", isinstance(vk, int),
                    f"{keysym} -> {vk}"):
            return None
        if keys.foreground() != hwnd:
            c.ok(f"[{mode}] the stand-in still has the foreground", False,
                 f"the foreground is {keys.foreground()}")
            return None
        held_key(c, mode, keys, app, standin, vk, keysym, args.repeats)
        return taps(c, mode, keys, app, standin, vk, keysym, args.n)
    finally:
        app.stop()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=None, help="result file (default: beside the logs)")
    ap.add_argument("--n", type=int, default=150, help="taps per timing")
    ap.add_argument("--repeats", type=int, default=25, help="key-downs in the held key")
    ap.add_argument("--trace", action="store_true", help="TTMT_INPUT_TRACE for the app")
    ap.add_argument("--role", default=None, help=argparse.SUPPRESS)
    ap.add_argument("--game-pid", type=int, default=0, help=argparse.SUPPRESS)
    args = ap.parse_args()

    if args.role == "standin":
        return role_standin()
    if args.role == "app":
        return role_app(args.game_pid)
    if sys.platform != "win32":
        print("This check runs on Windows only.")
        return 2

    work = tempfile.mkdtemp(prefix="ttmt-input-check-")
    out = args.out or os.path.join(work, "result.txt")
    args.logs = os.path.dirname(os.path.abspath(out))
    os.makedirs(args.logs, exist_ok=True)
    c = Check(out)
    keys = Keys()
    games = keys.game_titled_windows()
    if not c.ok("no window titled like a game is open (else: stop, never send keys near "
                "a real game)", not games, games or ""):
        return 1
    standin = Proc([sys.executable, os.path.abspath(__file__), "--role", "standin"],
                   dict(os.environ), os.path.join(args.logs, "standin.log"))
    try:
        line = standin.expect("STANDIN", limit=20)
        fields = dict(x.split("=", 1) for x in line.split()[1:])
        hwnd, pid = int(fields["hwnd"]), int(fields["pid"])
        time.sleep(0.5)
        results = {}
        for mode in ("new", "legacy"):
            results[mode] = run_mode(c, mode, keys, standin, hwnd, pid, work, args)
        new, legacy = results.get("new"), results.get("legacy")
        if new and legacy and new["up"][0] and legacy["up"][0]:
            n_up, l_up = new["up"][0]["median"], legacy["up"][0]["median"]
            n_down = new["down"][0]["median"] if new["down"][0] else 0.0
            c.ok("with the legacy timing a release waits the 15 ms hold (the check can see it)",
                 l_up >= 14.0, f"legacy release median {l_up:.2f} ms")
            c.ok("a release no longer waits the hold: about as fast as a press",
                 n_up < 8.0 and l_up - n_up >= 10.0,
                 f"release median {n_up:.2f} ms (press {n_down:.2f}), legacy {l_up:.2f} ms")
    finally:
        standin.stop()
    passed = sum(c.results)
    c.log(f"RESULT {passed} of {len(c.results)} passed")
    return 0 if passed == len(c.results) else 1


if __name__ == "__main__":
    sys.exit(main())
