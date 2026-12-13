"""Window arranging on a real Windows desktop: stand-in game windows (each
in its own process), the real Win32 backend and the real controller rules
(ArrangeCore on a worker thread, as in the app), PASS/FAIL per item.

    python scripts/arrange_win32_check.py --out C:\\path\\result.txt [--drag] [--no-low]

It must run in the desktop's session (on an SSH box: through an
interactive scheduled task; from SSH itself nothing is visible). It
refuses to start while a window titled like a game is open, moves only the
windows it made, and closes them at the end (each also closes itself after
--life seconds).

--drag   also drags a stand-in by its title bar with the REAL mouse
         (SendInput): only where nobody is using the machine.
--no-low skips the elevation item (a copy of the check at low integrity
         tries to move a stand-in: what a MultiTool that is not elevated
         meets with a game that is).
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import subprocess
import sys
import threading
import time
from ctypes import wintypes as wt

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

TITLE = "Toontown Rewritten [arrange check {}]"
TOL = 2

# ── a stand-in game window ─────────────────────────────────────────────────

WM_DESTROY, WM_CLOSE, WM_TIMER, WM_WINDOWPOSCHANGING = 0x0002, 0x0010, 0x0113, 0x0046
WS_OVERLAPPEDWINDOW, WS_POPUP = 0x00CF0000, 0x80000000
SWP_NOSIZE, SWP_NOMOVE = 0x0001, 0x0002
SW_SHOWNORMAL, SW_SHOWMAXIMIZED, SW_SHOWMINNOACTIVE, SW_SHOWNOACTIVATE = 1, 3, 7, 4


class WINDOWPOS(ctypes.Structure):
    _fields_ = [("hwnd", wt.HWND), ("hwndInsertAfter", wt.HWND), ("x", ctypes.c_int),
                ("y", ctypes.c_int), ("cx", ctypes.c_int), ("cy", ctypes.c_int),
                ("flags", wt.UINT)]


def standin(args) -> int:
    u = ctypes.WinDLL("user32", use_last_error=True)
    k = ctypes.WinDLL("kernel32")
    if args.aware:
        u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
    u.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    u.DefWindowProcW.restype = LRESULT
    u.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND,
                                  wt.HMENU, wt.HINSTANCE, wt.LPVOID]
    u.CreateWindowExW.restype = wt.HWND
    refusing = [False]

    def proc(hwnd, msg, wp, lp):
        if msg == WM_WINDOWPOSCHANGING and refusing[0]:
            pos = ctypes.cast(lp, ctypes.POINTER(WINDOWPOS)).contents
            pos.flags |= SWP_NOMOVE | SWP_NOSIZE
            return 0
        if msg == WM_TIMER:
            u.DestroyWindow(wt.HWND(hwnd))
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
    wc.lpszClassName = "TtmtArrangeStandin"
    u.RegisterClassW(ctypes.byref(wc))
    x, y, w, h = args.rect
    style = WS_POPUP if args.popup else WS_OVERLAPPEDWINDOW
    if args.popup:
        u.GetSystemMetrics.restype = ctypes.c_int
        x, y, w, h = 0, 0, u.GetSystemMetrics(0), u.GetSystemMetrics(1)
    hwnd = u.CreateWindowExW(0, wc.lpszClassName, args.title, style, x, y, w, h,
                             None, None, hinst, None)
    show = {"normal": SW_SHOWNORMAL, "max": SW_SHOWMAXIMIZED,
            "min": SW_SHOWMINNOACTIVE, "noactivate": SW_SHOWNOACTIVATE}[args.show]
    u.ShowWindow(wt.HWND(hwnd), show)
    u.UpdateWindow(wt.HWND(hwnd))
    refusing[0] = args.refuse
    u.SetTimer(wt.HWND(hwnd), 1, int(args.life * 1000), None)
    with open(args.hwnd_file, "w") as f:
        f.write(str(int(hwnd)))
    msg = wt.MSG()
    while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        u.TranslateMessage(ctypes.byref(msg))
        u.DispatchMessageW(ctypes.byref(msg))
    return 0


# ── the check ──────────────────────────────────────────────────────────────

class Check:
    def __init__(self, out_path: str, life: float) -> None:
        self.out = open(out_path, "w", encoding="utf-8")
        self.life = life
        self.results: list[bool] = []
        self.procs: list[subprocess.Popen] = []
        self.made: list[int] = []
        self.lines: list[str] = []
        self.n = 0
        self.tmp = os.path.join(os.path.dirname(os.path.abspath(out_path)), "hwnd")
        os.makedirs(self.tmp, exist_ok=True)

    def log(self, text: str) -> None:
        self.out.write(text + "\n")
        self.out.flush()

    def ok(self, label: str, cond: bool, detail="") -> bool:
        self.results.append(bool(cond))
        self.log(f"{'PASS' if cond else 'FAIL'}  {label}" + (f"   [{detail}]" if detail != "" else ""))
        return bool(cond)

    def arrange_log(self, line: str) -> None:
        self.lines.append(line)
        self.log("      " + line)

    def spawn(self, show="normal", refuse=False, popup=False, aware=False,
              rect=(200, 150, 800, 600)) -> int:
        self.n += 1
        path = os.path.join(self.tmp, f"standin-{os.getpid()}-{self.n}.txt")
        if os.path.exists(path):
            os.remove(path)
        cmd = [sys.executable, os.path.abspath(__file__), "--standin", "--title",
               TITLE.format(self.n), "--rect", *map(str, rect), "--show", show,
               "--life", str(self.life), "--hwnd-file", path]
        cmd += ["--refuse"] * refuse + ["--popup"] * popup + ["--aware"] * aware
        self.procs.append(subprocess.Popen(cmd))
        end = time.monotonic() + 15
        while time.monotonic() < end:
            if os.path.exists(path):
                try:
                    hwnd = int(open(path).read().strip())
                    self.made.append(hwnd)
                    time.sleep(0.6)            # let it be shown and settle
                    return hwnd
                except ValueError:
                    pass
            time.sleep(0.05)
        raise RuntimeError("a stand-in did not start")

    def close(self, hwnd: int) -> None:
        ctypes.windll.user32.PostMessageW(wt.HWND(hwnd), WM_CLOSE, 0, 0)

    def cleanup(self) -> None:
        for hwnd in self.made:
            self.close(hwnd)
        time.sleep(0.5)
        for p in self.procs:
            if p.poll() is None:
                p.kill()
        left = sum(1 for p in self.procs if p.poll() is None)
        self.log(f"cleanup: {len(self.procs)} stand-in processes, {left} still running")


def run_for(core, seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        core.step()
        wait = core.wake_in()
        time.sleep(min(0.05 if wait is None else max(wait, 0.005), 0.05,
                       max(0.0, end - time.monotonic())))


def near(a, b, tol=TOL) -> bool:
    return a is not None and b is not None and all(abs(x - y) <= tol for x, y in zip(a, b))


def body(c: Check, opts) -> None:
    from utils.arrange import layout
    from utils.arrange import win32 as W
    from utils.arrange.controller import ArrangeCore

    b = W.Win32Backend()
    api = b._api
    u = ctypes.windll.user32

    # The thread's DPI mode before the backend touches it, then after.
    try:
        ctx = u.GetThreadDpiAwarenessContext
        ctx.restype = ctypes.c_void_p
        aw = u.GetAwarenessFromDpiAwarenessContext
        aw.argtypes = [ctypes.c_void_p]
        before = aw(ctx())
    except Exception as e:  # noqa: BLE001
        before = repr(e)
    c.log(f"thread DPI awareness before the backend: {before} (0 unaware, 1 system, 2 per-monitor)")

    games = b.game_windows()
    if not c.ok("no window titled like a game is open (else: stop, never touch a real game)",
                not games, games):
        return

    lines = c.arrange_log
    core = ArrangeCore(b, log=lines)
    core.set_windows([])
    core.set_main("")
    core.set_enabled(True)
    run_for(core, 0.5)
    stamp = next((ln for ln in c.lines if ln.startswith("[Arrange] on ")), "")
    c.ok("stamp: backend=win32, Windows build, dpi=per-monitor-v2",
         "backend=win32" in stamp and "wm=Windows" in stamp and "dpi=per-monitor-v2" in stamp,
         stamp)
    screens = list(core.screens)
    c.log("screens: " + "; ".join(f"{s.id} '{b.screen_label(s.id)}' area={s.area}"
                                  f"{' primary' if s.primary else ''}" for s in screens))
    for m in api.monitors():
        c.log(f"monitor {m.device} monitor={W.rect_of(m.monitor)} work={W.rect_of(m.work)}")
    c.ok("one primary screen, every area inside its monitor",
         sum(s.primary for s in screens) == 1 and all(
             W.covers(m.monitor, m.work) for m in api.monitors()))

    def plan(wids):
        return layout.arrange([layout.Window(str(w)) for w in wids], screens)

    def where(wids):
        return {w: b.outer_rect(w) for w in wids}

    def zorder(wids):
        top = api.top_level_windows()
        return [h for h in top if h in set(wids)]

    def arranged(wids, label):
        p = plan(wids)
        got = where(wids)
        bad = {w: (got[w], p[str(w)].rect) for w in wids if not near(got[w], p[str(w)].rect)}
        return c.ok(label, not bad, bad or "")

    order: list[int] = []

    def add(hwnd, label, settle=3.0):
        fg = api.foreground()
        z = zorder(order)
        order.append(hwnd)
        core.set_windows([str(h) for h in order])
        run_for(core, settle)
        ok = arranged(order, label)
        c.ok(f"  ...the foreground window did not change ({label.split(':')[0]})",
             api.foreground() == fg, f"{fg} -> {api.foreground()}")
        c.ok(f"  ...nothing was raised or lowered ({label.split(':')[0]})",
             zorder(z) == z, f"{z} -> {zorder(z)}")
        return ok

    # 1-4: fill, halves, 2 + 1, quarters -----------------------------------
    h1 = c.spawn(rect=(120, 80, 700, 500))
    c.log(f"stand-in 1 hwnd={h1} window={api.window_rect(h1)} visible={api.frame_bounds(h1)}"
          f" border={b.border(h1)} dpi={api.dpi_of(h1)}")
    add(h1, "one window fills the main screen's work area")
    h2 = c.spawn(rect=(300, 200, 640, 480))
    add(h2, "two: left and right halves")
    h3 = c.spawn(rect=(400, 260, 640, 480))
    add(h3, "three: two above, one centred below")
    sizes = [where([h])[h][2:] for h in order]
    # A window that is not DPI aware cannot land on every physical pixel at
    # 125 % or 150 % (Windows rounds each edge through its 96-DPI units):
    # one size within the same 2 px.
    c.ok("  ...all three one size (within 2 px)",
         all(near(sz, sizes[0]) for sz in sizes), sizes)
    try:
        from services.click_sync_logic import aspect_compatible
        cr = [b.client_rect(h) for h in order]
        c.ok("  ...click sync sees the client areas as the same shape",
             aspect_compatible(cr), cr)
    except Exception as e:  # noqa: BLE001
        c.ok("  ...click sync sees the client areas as the same shape", False, repr(e))
    h4 = c.spawn(rect=(500, 300, 640, 480))
    add(h4, "four: quarters")

    # closing one re-tiles ----------------------------------------------------
    c.close(h3)
    time.sleep(0.6)
    order.remove(h3)
    core.set_windows([str(h) for h in order])
    run_for(core, 3)
    arranged(order, "closing one: the other three re-tile")

    # maximized ---------------------------------------------------------------
    h5 = c.spawn(show="max")
    c.log(f"stand-in 5 maximized={api.is_zoomed(h5)} window={api.window_rect(h5)}")
    add(h5, "a maximized window is restored and placed")
    c.ok("  ...and is no longer maximized", not api.is_zoomed(h5))

    # minimized ----------------------------------------------------------------
    u.ShowWindow(wt.HWND(h1), SW_SHOWMINNOACTIVE)
    time.sleep(0.8)
    normal_before = api.window_rect(h1)
    h6 = c.spawn(rect=(150, 150, 640, 480))
    order.append(h6)
    core.set_windows([str(h) for h in order])
    run_for(core, 3)
    c.ok("a minimized window is left alone while minimized",
         api.is_iconic(h1) and api.window_rect(h1) == normal_before, api.window_rect(h1))
    u.ShowWindow(wt.HWND(h1), SW_SHOWNOACTIVATE)
    run_for(core, 3)
    arranged(order, "...and placed once it is back")

    # fullscreen ---------------------------------------------------------------
    h7 = c.spawn(popup=True, aware=True)
    fs_before = api.window_rect(h7)
    c.log(f"stand-in 7 (borderless fullscreen) window={fs_before} state={b.state(h7)}")
    order.append(h7)
    core.set_windows([str(h) for h in order])
    run_for(core, 3)
    c.ok("a borderless fullscreen window is never touched",
         b.state(h7).fullscreen and api.window_rect(h7) == fs_before, api.window_rect(h7))
    arranged([h for h in order if h != h7], "  ...the others stay arranged without it")
    c.close(h7)
    order.remove(h7)
    time.sleep(0.5)

    # refusing window ------------------------------------------------------------
    h8 = c.spawn(refuse=True, rect=(260, 260, 640, 480))
    n_refused = sum("refused" in ln for ln in c.lines)
    order.append(h8)
    core.set_windows([str(h) for h in order])
    run_for(core, 6)
    refused = [ln for ln in c.lines if "refused" in ln][n_refused:]
    c.ok("a window that refuses: one 'refused' line, then left alone", len(refused) == 1, refused)
    c.ok("  ...the pass finished: the others are arranged",
         all(near(b.outer_rect(h), plan(order)[str(h)].rect) for h in order if h != h8))
    c.close(h8)
    order.remove(h8)
    time.sleep(0.5)
    core.set_windows([str(h) for h in order])
    run_for(core, 3)

    # moved by hand (SetWindowPos from here, as the player's drag would end) ----
    hand = order[1]
    others = {h: b.outer_rect(h) for h in order if h != hand}
    n_lines = len(c.lines)
    u.SetWindowPos(wt.HWND(hand), None, 333, 222, 0, 0, SWP_NOSIZE | 0x0004 | 0x0010)
    run_for(core, 3)
    moved = [ln for ln in c.lines[n_lines:] if "was moved" in ln]
    c.ok("a window moved by hand floats", len(moved) == 1 and "left where it is" in moved[0], moved)
    c.ok("  ...the others did not move", all(b.outer_rect(h) == r for h, r in others.items()))
    core.arrange_now()
    run_for(core, 3)
    arranged(order, "Arrange now brings it back")

    # a DPI-aware window lands on the exact pixel (the 1-2 px above are the
    # rounding of windows that are not) -------------------------------------
    ha = c.spawn(aware=True, rect=(300, 300, 640, 480))
    order.append(ha)
    core.set_windows([str(h) for h in order])
    run_for(core, 3)
    c.ok("a per-monitor DPI aware window lands exactly",
         b.outer_rect(ha) == plan(order)[str(ha)].rect,
         (b.outer_rect(ha), plan(order)[str(ha)].rect, api.dpi_of(ha)))

    if opts.drag:
        drag_check(c, core, b, api, order)

    if not opts.no_low:
        low_check(c, b, order[0])

    core.set_enabled(False)


def drag_check(c, core, b, api, order) -> None:
    """The real mouse: drag a stand-in by its title bar, hold still, and
    open a new window while the button is held."""
    u = ctypes.windll.user32
    hwnd = order[0]
    x, y, w, h = b.outer_rect(hwnd)
    start = (x + w // 2, y + max(8, int(15 * api.dpi_of(hwnd) / 96)))
    c.log(f"drag: from {start}")
    u.SetCursorPos(*start)
    time.sleep(0.2)
    n_lines = len(c.lines)
    u.mouse_event(0x0002, 0, 0, 0, 0)                 # left down
    for i in range(1, 21):
        u.SetCursorPos(start[0] + 8 * i, start[1] + 6 * i)
        run_for(core, 0.03)
    run_for(core, 1.5)                                # held still mid-drag
    c.ok("drag held still: not taken as a drop", not any(
        "was moved" in ln for ln in c.lines[n_lines:]), c.lines[n_lines:])
    c.ok("pointer_down sees the held button", b.pointer_down())
    mid = b.outer_rect(hwnd)
    # Shown without activation: a window taking the foreground could end
    # the drag; the point is a pass becoming due while the button is held.
    hn = c.spawn(show="noactivate", rect=(600, 400, 640, 480))
    order.append(hn)
    core.set_windows([str(x) for x in order])
    run_for(core, 1.5)
    c.ok("a pass waits while the button is down: the dragged window is not moved",
         b.outer_rect(hwnd) == mid, (mid, b.outer_rect(hwnd)))
    u.mouse_event(0x0004, 0, 0, 0, 0)                 # left up
    run_for(core, 4)
    moved = [ln for ln in c.lines[n_lines:] if "was moved" in ln]
    c.ok("after the drop it floats", len(moved) == 1, moved)
    others = [h for h in order if h != hwnd]
    p = layout_plan(others, core.screens)
    c.ok("  ...and the others re-tile without it", all(
        near(b.outer_rect(h), p[str(h)].rect) for h in others))


def layout_plan(wids, screens):
    from utils.arrange import layout
    return layout.arrange([layout.Window(str(w)) for w in wids], list(screens))


def low_check(c, b, hwnd) -> None:
    """A copy of this check at LOW integrity moves a stand-in: what a
    MultiTool that is not elevated meets with a game that is. The copy
    writes its answer through a file handle opened here and inherited, so
    nothing it writes needs a low-integrity folder."""
    try:
        import pywintypes
        import win32api
        import win32con
        import win32event
        import win32file
        import win32process
        import win32security
    except Exception as e:  # noqa: BLE001
        c.log(f"low integrity: skipped (pywin32: {e!r})")
        return
    result = os.path.join(os.path.dirname(c.tmp), "low.json")
    before = b.outer_rect(hwnd)
    target = (before[0] + 40, before[1] + 30, before[2], before[3])
    sa = pywintypes.SECURITY_ATTRIBUTES()
    sa.bInheritHandle = True
    fh = win32file.CreateFile(result, win32file.GENERIC_WRITE, win32file.FILE_SHARE_READ,
                              sa, win32file.CREATE_ALWAYS, 0, None)
    tok = win32security.OpenProcessToken(
        win32api.GetCurrentProcess(),
        win32con.TOKEN_DUPLICATE | win32con.TOKEN_ADJUST_DEFAULT
        | win32con.TOKEN_QUERY | win32con.TOKEN_ASSIGN_PRIMARY)
    dup = win32security.DuplicateTokenEx(tok, win32security.SecurityImpersonation,
                                         win32con.MAXIMUM_ALLOWED, win32security.TokenPrimary)
    low = win32security.ConvertStringSidToSid("S-1-16-4096")
    win32security.SetTokenInformation(dup, win32security.TokenIntegrityLevel, (low, 0x20))
    exe = sys.executable.replace("pythonw.exe", "python.exe")
    cmd = (f'"{exe}" "{os.path.abspath(__file__)}" --low-place {hwnd} '
           f'{",".join(map(str, target))}')
    si = win32process.STARTUPINFO()
    si.dwFlags = win32process.STARTF_USESTDHANDLES
    si.hStdOutput = si.hStdError = fh
    try:
        proc, thread, _pid, _tid = win32process.CreateProcessAsUser(
            dup, None, cmd, None, None, True, win32con.CREATE_NO_WINDOW, None, ROOT, si)
        win32event.WaitForSingleObject(proc, 60000)
        code = win32process.GetExitCodeProcess(proc)
        win32api.CloseHandle(proc)
        win32api.CloseHandle(thread)
    finally:
        fh.Close()
    text = open(result, encoding="utf-8", errors="replace").read()
    try:
        got = json.loads(text.strip().splitlines()[-1])
    except Exception:  # noqa: BLE001
        c.ok("low integrity: the copy ran", False, f"exit {code}: {text[-600:]}")
        return
    c.log(f"low integrity copy (exit {code}): {got}")
    after = b.outer_rect(hwnd)
    c.ok("low integrity: the copy runs below the stand-in (UIPI applies)",
         got.get("capability") == "blocked" and (got.get("own_il") or 0) < 0x2000,
         (got.get("own_il"), got.get("capability")))
    c.ok("low integrity: the stand-in did not move", after == before, (before, after))
    c.ok("low integrity: the refusal names the administrator case",
         "administrator" in (got.get("refusal") or ""), got.get("refusal"))
    ctl = got.get("controller") or []
    # The window's own line, once; the pass summary ("0 windows (1
    # administrator) moved=0") counts it and is not a second report.
    told = [ln for ln in ctl if "runs as administrator" in ln]
    c.ok("low integrity, through the controller: out of the layout, said once, never "
         "asked to move (no 'refused' line)",
         len(told) == 1 and "out of the layout" in told[0]
         and not any("refused" in ln or "settled" in ln for ln in ctl)
         and got.get("controller_moves") == 0, (ctl, got.get("controller_moves")))
    if after != before:                     # put it back if Windows let it through
        b.place(hwnd, before)
        b.wait_placed(hwnd, 5.0)


def low_place(hwnd: int, rect: str) -> int:
    out = {}
    try:
        from utils.arrange import win32 as W
        from utils.win32_integrity import own_integrity_level
        b = W.Win32Backend()
        x, y, w, h = (int(v) for v in rect.split(","))
        out = {"own_il": own_integrity_level(), "capability": b._capability(hwnd)}
        out["place"] = b.place(hwnd, (x, y, w, h))
        out["returned"] = b.wait_placed(hwnd, 5.0)
        out["error"] = b._errors.get(str(hwnd))
        time.sleep(0.8)
        out["after"] = b.outer_rect(hwnd)
        out["refusal"] = b.refusal(hwnd)
        # The same through the controller: the window reads as running
        # above us before any move, so it is out of the layout, said once,
        # and never asked to move.
        from utils.arrange.controller import ArrangeCore
        lines = []
        moves = []
        place = b.place
        b.place = lambda wid, rect: moves.append(wid) or place(wid, rect)
        core = ArrangeCore(b, log=lines.append)
        core.set_windows([str(hwnd)])
        core.set_enabled(True)
        run_for(core, 6)
        out["controller"] = [ln for ln in lines
                             if "refused" in ln or "settled" in ln or "administrator" in ln]
        out["controller_moves"] = len(moves)
    except Exception as e:  # noqa: BLE001
        out["exception"] = repr(e)
    print(json.dumps(out), flush=True)
    return 0


def main(argv) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--standin", action="store_true")
    p.add_argument("--title", default="Toontown Rewritten [arrange check]")
    p.add_argument("--rect", nargs=4, type=int, default=[200, 150, 800, 600])
    p.add_argument("--show", default="normal", choices=["normal", "max", "min", "noactivate"])
    p.add_argument("--refuse", action="store_true")
    p.add_argument("--popup", action="store_true")
    p.add_argument("--aware", action="store_true")
    p.add_argument("--life", type=float, default=240)
    p.add_argument("--hwnd-file")
    p.add_argument("--low-place", nargs=2)
    p.add_argument("--out", default=os.path.join(os.getcwd(), "arrange_check.txt"))
    p.add_argument("--drag", action="store_true")
    p.add_argument("--no-low", action="store_true")
    p.add_argument("--no-qt", action="store_true")
    opts = p.parse_args(argv)
    if opts.standin:
        return standin(opts)
    if opts.low_place:
        hwnd, rect = opts.low_place
        return low_place(int(hwnd), rect)

    c = Check(opts.out, opts.life)
    c.log(f"arrange win32 check  python={sys.version.split()[0]}  pid={os.getpid()}")
    app = None
    if not opts.no_qt:
        # As in the app: Qt owns the process (it makes it per-monitor DPI
        # aware) and the arranging runs on a worker thread.
        from PySide6.QtGui import QGuiApplication
        app = QGuiApplication([sys.argv[0]])
        c.log(f"Qt {app.platformName()}")
        from utils.arrange.controller import create_arranger

        class _S:
            def get(self, k, d=None):
                return d

            def on_change(self, cb):
                pass
        arr = create_arranger(_S())
        c.ok("create_arranger picks the Win32 backend under Qt 'windows'",
             arr.available() and getattr(arr._backend, "name", "") == "win32",
             getattr(arr._backend, "name", None))
    error = []

    def worker():
        try:
            body(c, opts)
        except Exception:  # noqa: BLE001
            import traceback
            error.append(traceback.format_exc())

    t = threading.Thread(target=worker, name="ttmt-arrange")
    t.start()
    t.join()
    if error:
        c.ok("the check ran to the end", False, error[0])
    c.cleanup()
    passed = sum(c.results)
    c.log(f"{passed}/{len(c.results)} passed")
    return 0 if passed == len(c.results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
