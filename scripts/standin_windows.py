"""Case N: game windows come and go, judged after every step
(scripts/standin_x11_check.py --xvfb --only N).

A test fixture: nothing here is part of the app. The app role gains the
arranger (as the launchpad starts it) and the float strips; this module
then starts and closes stand-ins and, after each step, judges:

a. layout: every arranged window where layout.arrange() puts it in
   first-seen order (within layout.moved's 6 px), inside the work area,
   no two overlapping; how often each window's frame changed in the step
   (ConfigureNotify on the window manager's frames, read on a display
   connection of its own) and how often the arranger asked; moved and
   moved back; time to settled;
b. identity: the seated toons are the first four live windows in
   first-seen order, each keeps the keyset and passthru set on it, and
   nothing of a closed window is left (toon, strip, hold, arrange entry,
   chat state);
c. routing: forward held 0.5 s in the focused window: the seated toons
   walk (a passthru toon only when focused), the others stand, each window
   the app pressed for gets one key-up, no send reaches a closed window,
   no hold is left; the sets in use are those of the seated toons;
d. strips: one per seated window, on its window, none for a closed one;
e. names: a stand-in that serves the local API shows its name on its own
   window's toon.

Steps run with a judge row each; rows go to the result file and to
case-n-table.jsonl beside it. A FINDING is a judge part that failed; an
INFO is something to report that no rule decides.
"""
from __future__ import annotations

import json
import os
import signal
import threading
import time

from standin_common import held_now, now, walked

FORWARD = {"Default": "Up", "WASD": "w"}
QUIET_S = 1.6          # no frame change for this long: the step has settled
WALK_MIN = 0.5         # walked this far in a 0.5 s hold: it walked
# The window list is read every 2 s (WindowManager._poll_loop): windows that
# appear within one read are new together, and window_manager puts new ones
# in on-screen (cell) order, so first-seen order holds between them only to
# about this much.
SAME_SCAN_MS = 2300


# ── the app role's side ────────────────────────────────────────────────────

def native_point(widget, point) -> list:
    """A point of Qt's logical screen space in device pixels, where XTEST
    and SendInput click: Qt scales each screen from its top-left."""
    screen = widget.screen()
    g, dpr = screen.geometry(), screen.devicePixelRatio()
    return [round(g.x() + (point.x() - g.x()) * dpr),
            round(g.y() + (point.y() - g.y()) * dpr)]


def arrange_strips_state(arranger, strips) -> dict:
    """The arranger's view of every window and each float strip's state, as
    the checks report them (case N's app role, case Q's real app)."""
    out: dict = {}
    core = arranger.core() if arranger is not None else None
    if core is not None:
        wins = {}
        for wid, info in list(core.wins.items()):
            wins[wid] = {"floating": info.floating, "home": info.home,
                         "target": info.target, "expected": info.expected,
                         "pending": info.pending is not None, "refused": info.refused,
                         "fs": info.fullscreen_skipped, "hidden": info.hidden,
                         "out": getattr(info, "out_for", None)}
        out["arrange"] = {"enabled": core.enabled, "passes": core.passes,
                          "order": list(core.order), "wins": wins, "main": core.main,
                          "screens": [[s.id, list(s.area), s.primary]
                                      for s in list(core.screens)]}
    if strips is not None:
        out["strips"] = {}
        from utils.strips import layout as L
        for wid, s in strips.follower.surfaces().items():
            g = s.frameGeometry()
            # The name plate's centre on the screen in device pixels (a
            # right-click there opens the toon menu), and the chat line dot
            # (case Q8).
            name = s.strip.block_rect(L.NAME)
            at = (native_point(s.strip, s.strip.mapToGlobal(name.center().toPoint()))
                  if name is not None else None)
            out["strips"][str(wid)] = {"shown": s.isVisible(), "presented": s.is_presented(),
                                       "opacity": round(float(s.windowOpacity()), 2),
                                       "geom": [g.x(), g.y(), g.width(), g.height()],
                                       "game": s.game_window(), "xid": int(s.winId()),
                                       "seat": strips.seat_of(str(wid)),
                                       "chat_line": bool(getattr(s.strip.model(), "chat_line",
                                                                 False)),
                                       "name_at": at}
    return out


def role_windows(svc, wm, session, settings, keymaps):
    """(status, command) for the app role: NSETUP starts the arranger as the
    launchpad does (create_arranger) and the float strips (StripController);
    NMOVES <since> lists the arranger's place() calls; NARRANGENOW is the
    Arrange now button."""
    st: dict = {"arranger": None, "strips": None, "moves": [], "lock": threading.Lock()}

    def setup() -> str:
        from utils.arrange.controller import create_arranger
        a = create_arranger(settings, wm)
        backend = a._backend
        if backend is not None:
            real_place = backend.place

            def place(wid, outer):
                ok = real_place(wid, outer)
                with st["lock"]:
                    st["moves"].append((now(), str(wid), list(outer), bool(ok)))
                return ok
            backend.place = place
        a.start()
        st["arranger"] = a
        from utils.strips.controller import StripController
        strips = StripController(session, keymap_manager=keymaps, settings_manager=settings)
        strips.start()
        st["strips"] = strips
        return f"available={a.available()} enabled={a.enabled()} launch_order={wm.launch_order()}"

    def status() -> dict:
        out = arrange_strips_state(st["arranger"], st["strips"])
        try:
            out["holds"] = [[h.key, [list(p) for p in (h.sends or ())], h.focus]
                            for h in list(svc.holds.entries())]
        except RuntimeError:
            out["holds"] = None
        out["seats"] = [{"wid": t.window_id, "slot": t.slot, "keyset": t.keyset_id,
                         "passthru": t.passthru, "name": t.name} for t in session.toons()]
        try:
            out["sets_in_use"] = sorted(svc._sets_in_use("ttr"))   # set 0 included
        except Exception as e:  # noqa: BLE001
            out["sets_in_use"] = repr(e)
        out["line_typed"] = sorted(map(str, svc._line_typed))
        return {"n": out}

    def command(cmd, rest) -> bool:
        if cmd == "NSETUP":
            print("DONE NSETUP " + setup(), flush=True)
        elif cmd == "NMOVES":
            since = float(rest) if rest else 0.0
            with st["lock"]:
                moves = [m for m in st["moves"] if m[0] >= since]
            print("NMOVES " + json.dumps(moves), flush=True)
        elif cmd == "NLINE":
            # A chat line the app records in that window, as for a line it
            # mirrored there (case N, script 5: the id that comes back on a
            # new window must start clean). Its window's process with it.
            from services.chat_ledger import MIRROR
            led = getattr(svc, "_ledger", None)
            entry = None
            if led is not None:
                entry = led.open(str(rest), MIRROR, time.monotonic(),
                                 source=wm.get_active_window(),
                                 owner=svc._window_owner(rest))
            print(f"DONE NLINE {json.dumps(entry.owner if entry else None)}", flush=True)
        elif cmd == "NARRANGENOW":
            st["arranger"].arrange_now()
            print("DONE NARRANGENOW", flush=True)
        elif cmd == "NGRAB":
            # NGRAB x y w h path: a picture of that part of the screen, as
            # drawn (layered windows included), in the app's logical pixels.
            from PySide6.QtGui import QGuiApplication
            x, y, w, h, path = rest.split(" ", 4)
            ok = QGuiApplication.primaryScreen().grabWindow(
                0, int(x), int(y), int(w), int(h)).save(path)
            print(f"DONE NGRAB {bool(ok)}", flush=True)
        else:
            return False
        return True

    return status, command


# ── the display, as the player and the window manager see it ───────────────

class FrameWatch:
    """Every ConfigureNotify, MapNotify, UnmapNotify and DestroyNotify of a
    top-level window (the window manager's frames), on a display connection
    of its own: SubstructureNotify on the root."""

    def __init__(self, display_name: str) -> None:
        from Xlib import X, display
        self.X = X
        self.d = display.Display(display_name)
        self.root = self.d.screen().root
        self.root.change_attributes(event_mask=X.SubstructureNotifyMask)
        self.d.sync()
        self.lock = threading.Lock()
        self.events: list = []          # (t, frame, kind, rect or None)
        self.last: dict = {}            # frame -> its last rect
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self) -> None:
        X = self.X
        while True:
            try:
                ev = self.d.next_event()
            except Exception:  # noqa: BLE001
                return
            t = now()
            if ev.type == X.ConfigureNotify:
                rect = (ev.x, ev.y, ev.width, ev.height)
                with self.lock:
                    if self.last.get(ev.window.id) != rect:
                        self.last[ev.window.id] = rect
                        self.events.append((t, ev.window.id, "geom", rect))
            elif ev.type in (X.MapNotify, X.UnmapNotify, X.DestroyNotify):
                kind = {X.MapNotify: "map", X.UnmapNotify: "unmap",
                        X.DestroyNotify: "destroy"}[ev.type]
                with self.lock:
                    self.events.append((t, ev.window.id, kind, None))

    def since(self, t0, frame=None) -> list:
        with self.lock:
            return [e for e in self.events if e[0] >= t0 and (frame is None or e[1] == frame)]

    def last_change(self) -> float:
        with self.lock:
            geoms = [e[0] for e in self.events if e[2] == "geom"]
        return geoms[-1] if geoms else 0.0


class XWin:
    """The window manager's requests a pager or the player makes, on the
    check's XTEST display (scripts/standin_x11_check.py's XInput)."""

    def __init__(self, x) -> None:
        self.x, self.d, self.root, self.lock = x, x.d, x.root, x.lock

    def atom(self, name: str) -> int:
        return self.d.intern_atom(name)

    def stack(self) -> list:
        """The managed windows, bottom to top (_NET_CLIENT_LIST_STACKING)."""
        try:
            prop = self.atom("_NET_CLIENT_LIST_STACKING")
            with self.lock:
                p = self.root.get_full_property(prop, 0)
            return [int(v) for v in p.value] if p else []
        except Exception:  # noqa: BLE001
            return []

    def frame(self, wid: int):
        try:
            with self.lock:
                w = self.d.create_resource_object("window", int(wid))
                for _ in range(12):
                    tree = w.query_tree()
                    if tree.parent.id in (0, self.root.id):
                        return w.id
                    w = tree.parent
        except Exception:  # noqa: BLE001
            return None
        return None

    def outer(self, wid: int):
        f = self.frame(wid)
        if f is None:
            return None
        try:
            with self.lock:
                g = self.d.create_resource_object("window", f).get_geometry()
            return (g.x, g.y, g.width + 2 * g.border_width, g.height + 2 * g.border_width)
        except Exception:  # noqa: BLE001
            return None

    def client(self, wid: int):
        try:
            return tuple(self.x.origin(int(wid)))
        except Exception:  # noqa: BLE001
            return None

    def _message(self, wid: int, name: str, data) -> None:
        from Xlib import X
        from Xlib.protocol import event
        data = list(data) + [0] * (5 - len(data))
        with self.lock:
            ev = event.ClientMessage(window=self.d.create_resource_object("window", int(wid)),
                                     client_type=self.atom(name), data=(32, data[:5]))
            self.root.send_event(ev, event_mask=X.SubstructureRedirectMask
                                 | X.SubstructureNotifyMask)
            self.d.sync()

    def close(self, wid: int) -> None:
        """The close button: _NET_CLOSE_WINDOW, the window manager asks the
        window (WM_DELETE_WINDOW) and the game quits by itself."""
        self._message(wid, "_NET_CLOSE_WINDOW", [0, 2])

    def set_state(self, wid: int, add: bool, *names) -> None:
        atoms = [self.atom(n) for n in names] + [0, 0]
        self._message(wid, "_NET_WM_STATE", [1 if add else 0, atoms[0], atoms[1], 2])

    def minimize(self, wid: int) -> None:
        self._message(wid, "WM_CHANGE_STATE", [3])            # IconicState

    def activate(self, wid: int) -> None:
        self._message(wid, "_NET_ACTIVE_WINDOW", [2, 0, 0])

    def move_resize(self, wid: int, x: int, y: int, w: int, h: int) -> None:
        """As a pager asks (source 2): x, y of the frame, w, h of the client."""
        flags = (1 << 8) | (1 << 9) | (1 << 10) | (1 << 11) | (2 << 12)
        self._message(wid, "_NET_MOVERESIZE_WINDOW", [flags, x, y, w, h])

    def states(self, wid: int) -> list:
        from Xlib import Xatom
        try:
            with self.lock:
                w = self.d.create_resource_object("window", int(wid))
                prop = w.get_full_property(self.atom("_NET_WM_STATE"), Xatom.ATOM)
                return [self.d.get_atom_name(a) for a in (prop.value if prop else ())]
        except Exception:  # noqa: BLE001
            return []

    def workarea(self):
        from Xlib import Xatom
        with self.lock:
            prop = self.root.get_full_property(self.atom("_NET_WORKAREA"), Xatom.CARDINAL)
            g = self.root.get_geometry()
        if prop is not None and len(prop.value) >= 4:
            return tuple(int(v) for v in prop.value[:4])
        return (0, 0, g.width, g.height)

    can_fullscreen = True
    can_split = True

    def screens(self) -> list:
        """layout.Screen per monitor: its rectangle less what _NET_WORKAREA
        leaves out."""
        from utils.arrange import layout
        wa = self.workarea()
        out = []
        for name, rect, primary in self.monitors():
            x0, y0 = max(rect[0], wa[0]), max(rect[1], wa[1])
            x1 = min(rect[0] + rect[2], wa[0] + wa[2])
            y1 = min(rect[1] + rect[3], wa[1] + wa[3])
            out.append(layout.Screen(name, (x0, y0, x1 - x0, y1 - y0), primary))
        return out

    def monitors(self) -> list:
        """(name, rect, primary) of the active RandR monitors."""
        with self.lock:
            reply = self.root.xrandr_get_monitors(is_active=True)
            return [(self.d.get_atom_name(m.name), (m.x, m.y, m.width_in_pixels,
                                                    m.height_in_pixels), bool(m.primary))
                    for m in reply.monitors]

    def split_screen(self) -> list:
        """Two RandR monitors side by side on the one Xvfb screen (the left
        one keeps the screen's output and is primary). RRSetMonitor flat:
        python-xlib's own set_monitor cannot pack its MonitorInfo."""
        from Xlib.protocol import rq

        class SetMonitorFlat(rq.Request):
            _request = rq.Struct(
                rq.Card8("opcode"), rq.Opcode(43), rq.RequestLength(), rq.Window("window"),
                rq.Card32("name"), rq.Bool("primary"), rq.Bool("automatic"),
                rq.LengthOf("outputs", 2), rq.Int16("x"), rq.Int16("y"),
                rq.Card16("width"), rq.Card16("height"), rq.Card32("mm_width"),
                rq.Card32("mm_height"), rq.List("outputs", rq.Card32Obj))
        with self.lock:
            g = self.root.get_geometry()
            res = self.root.xrandr_get_screen_resources()
            op = self.d.display.get_extension_major("RANDR")
            half = g.width // 2
            for name, x, outs, primary in (("N-LEFT", 0, [res.outputs[0]], True),
                                           ("N-RIGHT", half, [], False)):
                SetMonitorFlat(display=self.d.display, opcode=op, window=self.root,
                               name=self.d.intern_atom(name), primary=primary,
                               automatic=False, outputs=outs, x=x, y=0, width=half,
                               height=g.height, mm_width=300, mm_height=300)
            self.d.sync()
        return self.monitors()

    def viewable(self, xid: int) -> bool:
        from Xlib import X
        try:
            with self.lock:
                a = self.d.create_resource_object("window", int(xid)).get_attributes()
            return a.map_state == X.IsViewable
        except Exception:  # noqa: BLE001
            return False

    def drag(self, x0: int, y0: int, x1: int, y1: int, steps: int = 12) -> None:
        """A pointer drag: press at x0,y0, move in steps, release at x1,y1."""
        X, xt = self.x.X, self.x.xtest
        with self.lock:
            xt.fake_input(self.d, X.MotionNotify, x=x0, y=y0)
            self.d.sync()
        time.sleep(0.05)
        with self.lock:
            xt.fake_input(self.d, X.ButtonPress, 1)
            self.d.sync()
        for i in range(1, steps + 1):
            time.sleep(0.03)
            with self.lock:
                xt.fake_input(self.d, X.MotionNotify, x=x0 + (x1 - x0) * i // steps,
                              y=y0 + (y1 - y0) * i // steps)
                self.d.sync()
        time.sleep(0.05)
        with self.lock:
            xt.fake_input(self.d, X.ButtonRelease, 1)
            self.d.sync()


class WinDisplay:
    """The same calls as XWin, FrameWatch and the X11 check's XInput, on
    Windows: frames are the windows' own rectangles as the arranger reads
    them (DWMWA_EXTENDED_FRAME_BOUNDS), the frame watch an out-of-context
    EVENT_OBJECT_LOCATIONCHANGE hook on a thread of its own, the hand
    SendInput (scripts/standin_win32_check.py's Input). The process is
    made per-monitor DPI aware first, as the app is, so every rectangle is
    in the same pixels as the arranger's."""

    can_fullscreen = False   # a real fullscreen would change the display mode
    can_split = False        # one display: Windows cannot split it

    def __init__(self, inp) -> None:
        import ctypes
        from ctypes import wintypes as wt
        self.ctypes, self.wt = ctypes, wt
        u = ctypes.WinDLL("user32", use_last_error=True)
        try:
            u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))   # PER_MONITOR_AWARE_V2
        except Exception:  # noqa: BLE001
            pass
        self.u = u
        u.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        u.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
        u.IsWindowVisible.argtypes = [wt.HWND]
        u.IsIconic.argtypes = [wt.HWND]
        u.GetAncestor.argtypes = [wt.HWND, wt.UINT]
        u.GetAncestor.restype = wt.HWND
        u.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, wt.UINT]
        u.GetForegroundWindow.restype = wt.HWND
        from utils.arrange.win32 import Win32Api
        self.api = Win32Api()
        self.inp = inp
        self.lock = threading.Lock()
        self.events: list = []
        self.last: dict = {}
        threading.Thread(target=self._hook_loop, daemon=True).start()

    # -- the frame watch -------------------------------------------------
    def _hook_loop(self) -> None:
        c, wt = self.ctypes, self.wt
        proc_t = c.WINFUNCTYPE(None, wt.HANDLE, wt.DWORD, wt.HWND, wt.LONG, wt.LONG,
                               wt.DWORD, wt.DWORD)

        def on_event(_hook, _event, hwnd, id_object, id_child, _thread, _time):
            if id_object != 0 or id_child != 0 or not hwnd:
                return
            try:
                if self.u.GetAncestor(hwnd, 2) != hwnd:          # GA_ROOT: top level only
                    return
            except Exception:  # noqa: BLE001
                return
            rect = self.outer(int(hwnd))
            if rect is None:
                return
            t = now()
            with self.lock:
                if self.last.get(int(hwnd)) != rect:
                    self.last[int(hwnd)] = rect
                    self.events.append((t, int(hwnd), "geom", rect))
        self._proc = proc_t(on_event)                       # kept: the hook calls it
        self.u.SetWinEventHook.restype = wt.HANDLE
        self.u.SetWinEventHook(0x800B, 0x800B, None, self._proc, 0, 0, 0)  # LOCATIONCHANGE
        msg = wt.MSG()
        while self.u.GetMessageW(c.byref(msg), None, 0, 0) > 0:
            self.u.TranslateMessage(c.byref(msg))
            self.u.DispatchMessageW(c.byref(msg))

    def since(self, t0, frame=None) -> list:
        with self.lock:
            return [e for e in self.events if e[0] >= t0 and (frame is None or e[1] == frame)]

    def last_change(self) -> float:
        with self.lock:
            return self.events[-1][0] if self.events else 0.0

    # -- the display -----------------------------------------------------
    def stack(self) -> list:
        """The visible top-level windows, bottom to top (the GetTopWindow /
        GW_HWNDNEXT walk, which is top first)."""
        c, wt = self.ctypes, self.wt
        top, nxt = self.u.GetTopWindow, self.u.GetWindow
        top.argtypes, top.restype = [wt.HWND], wt.HWND
        nxt.argtypes, nxt.restype = [wt.HWND, wt.UINT], wt.HWND
        out = []
        h = top(None)
        while h:
            if self.u.IsWindowVisible(h) and not self.u.IsIconic(h):
                out.append(int(c.cast(h, c.c_void_p).value or 0))
            h = nxt(h, 2)                                     # GW_HWNDNEXT
        return out[::-1]

    def frame(self, wid):
        return int(wid) if self.api.is_window(int(wid)) else None

    def outer(self, wid):
        r = self.api.frame_bounds(int(wid)) or self.api.window_rect(int(wid))
        return None if r is None else (r[0], r[1], r[2] - r[0], r[3] - r[1])

    def client(self, wid):
        return self.api.client_rect(int(wid))

    def close(self, wid) -> None:
        self.u.PostMessageW(int(wid), 0x0010, 0, 0)          # WM_CLOSE

    def set_state(self, wid, add: bool, *names) -> None:
        if any("MAXIMIZED" in n for n in names):
            self.u.ShowWindow(int(wid), 3 if add else 9)      # SW_MAXIMIZE / SW_RESTORE
        else:
            raise NotImplementedError(f"{names} on Windows")

    def minimize(self, wid) -> None:
        self.u.ShowWindow(int(wid), 6)                        # SW_MINIMIZE

    def activate(self, wid) -> None:
        self.u.ShowWindow(int(wid), 9)                        # SW_RESTORE
        self.u.SetForegroundWindow(int(wid))

    def move_resize(self, wid, x, y, w, h) -> None:
        self.u.SetWindowPos(int(wid), None, int(x), int(y), int(w), int(h), 0x0004 | 0x0010)

    def states(self, wid) -> list:
        from utils.arrange.win32 import is_fullscreen
        out = []
        h = int(wid)
        if self.api.is_iconic(h):
            out.append("_NET_WM_STATE_HIDDEN")
        if self.api.is_zoomed(h):
            out += ["_NET_WM_STATE_MAXIMIZED_VERT", "_NET_WM_STATE_MAXIMIZED_HORZ"]
        try:
            if is_fullscreen(self.api.style(h), self.api.window_rect(h), self.api.monitor_of(h)):
                out.append("_NET_WM_STATE_FULLSCREEN")
        except Exception:  # noqa: BLE001
            pass
        return out

    def screens(self) -> list:
        from utils.arrange import layout
        out = []
        for m in self.api.monitors():
            w = m.work
            out.append(layout.Screen(m.device, (w[0], w[1], w[2] - w[0], w[3] - w[1]),
                                     m.primary))
        return out

    def monitors(self) -> list:
        return [(m.device, (m.monitor[0], m.monitor[1], m.monitor[2] - m.monitor[0],
                            m.monitor[3] - m.monitor[1]), m.primary)
                for m in self.api.monitors()]

    def split_screen(self) -> list:
        raise NotImplementedError("one display here")

    def viewable(self, xid) -> bool:
        return bool(self.u.IsWindowVisible(int(xid))) and not self.u.IsIconic(int(xid))

    # -- the hand (as XInput) --------------------------------------------
    def has_focus(self, wid) -> bool:
        return int(self.u.GetForegroundWindow() or 0) == int(wid)

    def focus_window(self) -> int:
        return int(self.u.GetForegroundWindow() or 0)

    def title_point(self, wid) -> tuple:
        o = self.outer(wid)
        cl = self.client(wid)
        top = o[1] + max(6, (cl[1] - o[1]) // 2) if cl else o[1] + 12
        return o[0] + 90, top

    def click(self, x, y, button: int = 1) -> float:
        return self.inp.click(x, y, button)

    def key(self, name, up) -> float:
        return self.inp.key(name, up)

    def drag(self, x0, y0, x1, y1, steps: int = 12) -> None:
        inp = self.inp
        w, h = inp.u.GetSystemMetrics(0), inp.u.GetSystemMetrics(1)

        def mouse(flags, x=None, y=None):
            i = inp.INPUT()
            i.type = 0
            if x is not None:
                i.mi.dx, i.mi.dy = int(x * 65535 / (w - 1)), int(y * 65535 / (h - 1))
            i.mi.dwFlags = flags
            inp.u.SendInput(1, inp.ctypes.byref(i), inp.ctypes.sizeof(inp.INPUT))
        mouse(0x8001, x0, y0)
        time.sleep(0.08)
        mouse(0x0002)
        for k in range(1, steps + 1):
            time.sleep(0.03)
            mouse(0x8001, x0 + (x1 - x0) * k // steps, y0 + (y1 - y0) * k // steps)
        time.sleep(0.08)
        mouse(0x0004)


def overlap(a, b) -> int:
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return max(0, w) * max(0, h)


def inside(r, area) -> bool:
    return (r[0] >= area[0] and r[1] >= area[1] and r[0] + r[2] <= area[0] + area[2]
            and r[1] + r[3] <= area[1] + area[3])


# ── the case ───────────────────────────────────────────────────────────────

class WindowCases:
    """`start(n, extra_args, origin)` starts stand-in n (standin_common.Standin)."""

    SCRIPTS = "123456789"

    def __init__(self, c, run, x, app, start, logs: str, display: str = "",
                 xw=None, watch=None, names: bool = True) -> None:
        """x: the check's input (key, click, has_focus, title_point); xw and
        watch: the display layer and the frame watcher (XWin and FrameWatch
        on X11 by default; WinDisplay for both on Windows)."""
        self.c, self.xrun, self.x, self.app, self.start = c, run, x, app, start
        self.logs = logs
        # names: stand-ins serve the local API (judge e). Off where the app
        # role has no tripwire and render stub yet (Windows): a served DNA
        # would send the render cache to the real rendition server.
        self.names = names
        self.xw = xw if xw is not None else XWin(x)
        self.watch = watch if watch is not None else FrameWatch(display)
        self.live: list = []           # Standin, in first-seen order
        self.all: list = []
        self.closed: dict = {}         # hwnd -> time closed (ms)
        self.want: dict = {}           # hwnd -> {"keyset", "passthru", "name"}
        self.floating: set = set()     # hwnds the player took out of the layout
        self.homes: dict = {}          # hwnd -> screen id
        self.n = 10
        self.arranging = True
        self.main = ""
        self.rows: list = []
        self.books = threading.RLock()
        self.just: set = set()         # the window(s) the step itself moved
        self.drags_refused: list = []  # title drags the window manager did not take
        self.reused: list = []         # (X id, ms after the old window closed)
        self.table = open(os.path.join(logs, "case-n-table.jsonl"), "w", encoding="utf-8")
        self.focus_on = None
        self.keysets: dict = {}

    # ── windows ──────────────────────────────────────────────────────────
    def origin_for(self, k: int) -> tuple:
        return (40 + 37 * (k % 9), 60 + 23 * (k % 7))

    def add(self, name=None, extra=(), wait=True):
        """A stand-in, started as a game the app did not launch."""
        self.n += 1
        args = list(extra)
        name = name if self.names else None
        if name is not None:
            args += ["--api", name]
        sd = self.start(self.n, args, self.origin_for(self.n))
        self.register(sd, name)
        return sd

    def register(self, sd, name=None) -> None:
        """A new window in the books. Its X id may be a closed window's
        (the server hands a freed client's ids out again): from now on the
        id is this window's, and nothing of the old one may show."""
        sd.t_up = now()
        sd.api_name = name
        with self.books:
            if sd.hwnd in self.closed:
                self.reused.append((hex(sd.hwnd), round(sd.t_up - self.closed[sd.hwnd])))
                del self.closed[sd.hwnd]
            self.live.append(sd)
            self.all = [o for o in self.all if o.hwnd != sd.hwnd] + [sd]
            self.want[sd.hwnd] = {"keyset": "Default", "passthru": False, "name": name}

    def add_many(self, k: int, names=()) -> list:
        """k stand-ins started at once, each on its own thread."""
        out: list = [None] * k
        ns = []
        for i in range(k):
            self.n += 1
            ns.append(self.n)

        def one(i):
            name = names[i] if i < len(names) and self.names else None
            args = ["--api", name] if name else []
            out[i] = self.start(ns[i], args, self.origin_for(ns[i]))
            self.register(out[i], name)
        threads = [threading.Thread(target=one, args=(i,)) for i in range(k)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.live.sort(key=lambda s: s.t_up)
        return out

    def close(self, sd, how="polite") -> None:
        """polite: the close button (the game quits by itself); killed: the
        process killed by its own handle."""
        if how == "polite":
            self.xw.close(sd.hwnd)
            try:
                sd.p.wait(timeout=10)
            except Exception:  # noqa: BLE001
                os.kill(sd.pid, getattr(signal, "SIGKILL", signal.SIGTERM))
                self.c.info("N a polite close was not answered in 10 s; killed",
                            hex(sd.hwnd))
        elif how == "quit":
            sd.stop()
        else:
            # The window is the engine copy's (sd.pid), a child of the
            # launcher process sd.p: kill the engine, our own stand-in.
            try:
                # SIGKILL on X11; on Windows os.kill with SIGTERM is
                # TerminateProcess (there is no SIGKILL there).
                os.kill(sd.pid, getattr(signal, "SIGKILL", signal.SIGTERM))
            except (ProcessLookupError, OSError):
                pass
            sd.p.wait(timeout=10)
        with self.books:
            self.closed[sd.hwnd] = now()
            if sd in self.live:
                self.live.remove(sd)
        self.floating.discard(sd.hwnd)
        self.homes.pop(sd.hwnd, None)

    def stop_all(self) -> None:
        for sd in self.all:
            if sd.p.poll() is None:
                sd.stop()

    # ── the app ──────────────────────────────────────────────────────────
    def st(self) -> dict:
        return self.app.status()

    def moves_since(self, t0) -> list:
        return json.loads(self.app.ask(f"NMOVES {t0}", "NMOVES ")[len("NMOVES "):])

    # Virtual keys of the walk keys, for the Windows app role's PostMessage
    # records (t, hwnd, msg, wParam).
    VK_NAMES = {0x26: "Up", 0x28: "Down", 0x25: "Left", 0x27: "Right", 0x57: "w", 0x53: "s",
                0x41: "a", 0x44: "d"}

    def sends_since(self, t0) -> list:
        """The app's key sends as (t, window, "down"|"up", key, ok): the X11
        role's XSendEvent records, or the Windows role's PostMessage ones."""
        if hasattr(self.app, "sends_since"):
            return self.app.sends_since(t0)
        out = []
        for t, hwnd, msg, wp in self.app.posts():
            if t < t0 or msg not in (0x100, 0x101, 0x104, 0x105):
                continue
            out.append((t, hwnd, "up" if msg in (0x101, 0x105) else "down",
                        self.VK_NAMES.get(wp, hex(wp)), True))
        return out

    def seated(self, st=None) -> list:
        st = st or self.st()
        return [str(t["wid"]) for t in st["n"]["seats"]]

    def wait_listed(self, limit=10.0) -> tuple:
        """Until the app lists exactly the live windows; (status, seconds)."""
        want = {str(sd.hwnd) for sd in self.live}
        t0 = time.monotonic()
        st = {}
        while time.monotonic() - t0 < limit:
            st = self.st()
            if set(map(str, st["windows"])) == want and \
                    {str(t["wid"]) for t in st["n"]["seats"]} <= want:
                return st, round(time.monotonic() - t0, 2)
            time.sleep(0.15)
        return st, None

    def wait_quiet(self, t_from_ms, limit=12.0) -> None:
        """Until no frame changed for QUIET_S, counted from t_from_ms at the
        earliest."""
        end = time.monotonic() + limit
        while time.monotonic() < end:
            last = max(self.watch.last_change(), t_from_ms)
            if now() - last >= QUIET_S * 1000:
                return
            time.sleep(0.1)

    # ── focus and keys ───────────────────────────────────────────────────
    def focus(self, sd, limit=4.0) -> bool:
        if not self.x.has_focus(sd.hwnd):
            try:
                self.x.click(*self.x.title_point(sd.hwnd))
            except Exception:  # noqa: BLE001
                return False
        end = time.monotonic() + limit
        while time.monotonic() < end:
            if self.x.has_focus(sd.hwnd) and str(self.st()["active"]) == str(sd.hwnd):
                self.focus_on = sd
                return True
            time.sleep(0.1)
        return False

    def focused(self):
        return next((sd for sd in self.live if self.x.has_focus(sd.hwnd)), None)

    # ── the judge ────────────────────────────────────────────────────────
    def screens(self) -> list:
        return self.xw.screens()

    def expected(self, st) -> dict:
        from utils.arrange import layout
        windows = []
        for sd in self.live:
            if sd.hwnd in self.floating:
                continue
            if "_NET_WM_STATE_FULLSCREEN" in self.xw.states(sd.hwnd):
                continue
            windows.append(layout.Window(str(sd.hwnd), self.homes.get(sd.hwnd)))
        plan = layout.arrange(windows, self.screens(), main=self.main or None)
        return {w: p.rect for w, p in plan.items()}

    def judge(self, script: str, label: str, t0: float, t_listed, route=True,
              arranged=None, notes=None, listed=True, place=True) -> dict:
        from utils.arrange import layout
        arranged = self.arranging if arranged is None else arranged
        st = self.st()
        n = st["n"]
        flags: list = []
        info: list = list(notes or [])
        app_order = [str(w) for w in st["windows"]]
        if arranged and sorted(app_order) == sorted(str(sd.hwnd) for sd in self.live):
            mine = {str(sd.hwnd): sd for sd in self.live}
            inverted = [(a, b) for i, a in enumerate(app_order) for b in app_order[i + 1:]
                        if mine[a].t_up > mine[b].t_up + SAME_SCAN_MS]
            if inverted:
                flags.append(f"b: the app's order is not first-seen order {inverted[:3]}")
            elif app_order != [str(sd.hwnd) for sd in self.live]:
                info.append("windows up within one 2 s scan: the app put them in cell order")
                self.live = [mine[w] for w in app_order]
        if arranged:
            names = self.wait_names()
            if names:
                st = self.st()
                n = st["n"]
        live = [str(sd.hwnd) for sd in self.live]
        row = {"script": script, "step": label, "live": len(live)}
        # a. layout
        outer = {w: self.xw.outer(int(w)) for w in live}
        hidden = {w for w in live if "_NET_WM_STATE_HIDDEN" in self.xw.states(int(w))}
        if arranged and not place:
            info.append("a: a window left the layout; no pass runs for that, so the others "
                        "keep their places (controller.py): judged as not moved")
            others = {w: k for w, k in self.frame_changes_since(t0).items()
                      if int(w) not in self.floating and int(w) not in self.just}
            if others:
                flags.append(f"a: other windows moved when one left the layout {others}")
        if arranged and place:
            exp = self.expected(st)
            wins = n["arrange"].get("wins", {})
            busy = sorted(w for w in exp if wins.get(w, {}).get("pending"))
            if busy:
                info.append(f"a: {busy} not judged: its move is pending (the window is busy)")
            off = {}
            for w, rect in exp.items():
                if w in hidden or w in busy:
                    continue
                if outer.get(w) is None or layout.moved(rect, outer[w]):
                    off[w] = {"want": rect, "is": outer.get(w)}
            if off:
                flags.append(f"a: {len(off)} window(s) not where arrange() puts them")
                row["off"] = off
            areas = [sc.area for sc in self.screens()]
            out_of = [w for w in exp if outer.get(w) and w not in hidden
                      and not any(inside(outer[w], a) for a in areas)]
            if out_of:
                flags.append(f"a: {len(out_of)} outside the work area")
            managed = [w for w in exp if outer.get(w) and w not in hidden and w not in busy]
            lap = [(a, b) for i, a in enumerate(managed) for b in managed[i + 1:]
                   if overlap(outer[a], outer[b]) > 0]
            if lap:
                flags.append(f"a: {len(lap)} overlapping pair(s)")
            row["past_cap"] = max(0, len([w for w in live if w not in self.floating])
                                  - layout.MAX_WINDOWS)
        changes = {}
        backs = []
        moves = self.moves_since(t0)
        first_ask: dict = {}
        for m in moves:
            first_ask.setdefault(m[1], m[0])
        for sd in self.all:
            f = self.xw.frame(sd.hwnd) if str(sd.hwnd) in live else getattr(sd, "frame", None)
            if f is None:
                continue
            sd.frame = f
            evs = [e for e in self.watch.since(t0, f) if e[2] == "geom"]
            first = first_ask.get(str(sd.hwnd))
            if first is not None:
                # A window the arranger asked for: count from its first ask
                # on. Before it, the changes are the window's own (a new
                # window settling, a game resizing itself), not a fight.
                evs = [e for e in evs if e[0] >= first]
            elif getattr(sd, "t_up", 0) >= t0:
                evs = []        # a new window the arranger did not ask for
            if evs:
                changes[str(sd.hwnd)] = len(evs)
                rects = [e[3] for e in evs]
                seen_r = []
                for r in rects:
                    if r in seen_r[:-1]:
                        backs.append(str(sd.hwnd))
                        break
                    seen_r.append(r)
        asks: dict = {}
        for m in moves:
            asks[m[1]] = asks.get(m[1], 0) + 1
        row["frame_changes"] = changes
        row["asks"] = asks
        # The arranger's moves: windows it asked for. A frame that changed
        # with no ask is the window manager's own (openbox animates an
        # iconify) or the step's hand: reported, not judged.
        many = {w: k for w, k in changes.items() if k > 2 and w in asks}
        if many:
            flags.append(f"a: frame changed more than twice in the step {many}")
        backs = [w for w in backs if w in asks]
        if backs:
            flags.append(f"a: moved and moved back {sorted(set(backs))}")
        unasked = {w: k for w, k in changes.items() if w not in asks
                   and int(w) not in self.just}
        if unasked:
            info.append(f"frames changed with no ask (the window manager's own) {unasked}")
        if not arranged and asks:
            flags.append(f"a: the arranger asked with Arrange off {asks}")
        geoms = [e[0] for e in self.watch.since(t0) if e[2] == "geom"]
        row["settled_ms"] = round(max(geoms) - t0) if geoms else 0
        row["listed_s"] = t_listed
        if t_listed is None and listed:
            flags.append("b: the app never listed exactly the live windows")
        # b. identity
        seats = [str(s["wid"]) for s in n["seats"]]
        if arranged and seats != live[:4]:
            flags.append(f"b: seats {seats} are not the first four live windows {live[:4]}")
        if not arranged and set(seats) != set(app_order[:4]):
            flags.append(f"b: seats {seats} are not the app's first four {app_order[:4]}")
        for s in n["seats"]:
            want = self.want.get(int(s["wid"]), {})
            ks = self.keysets.get(want.get("keyset", "Default"))
            if ks is not None and s["keyset"] != ks:
                flags.append(f"b: {s['wid']} on keyset {s['keyset']}, set {want.get('keyset')}")
            if bool(s["passthru"]) != bool(want.get("passthru")):
                flags.append(f"b: {s['wid']} passthru {s['passthru']}, set {want.get('passthru')}")
        dead = {str(w) for w in self.closed}
        left = {
            "seat": sorted(dead & set(seats)),
            "strip": sorted(dead & set(n.get("strips", {}))),
            "arrange": sorted(dead & set(n.get("arrange", {}).get("wins", {}))),
            "hold": sorted(dead & {p[0] for h in (n["holds"] or []) for p in h[1]}),
            "chat": sorted(dead & (set(map(str, st.get("lines", {})))
                                   | set(n.get("line_typed", [])))),
        }
        left = {k: v for k, v in left.items() if v and not (set(v) & set(live))}
        if left:
            flags.append(f"b: a closed window left behind {left}")
        if n.get("arrange"):
            fl = {w for w, i in n["arrange"]["wins"].items()
                  if i["floating"] or i.get("out")}
            ours = {str(w) for w in self.floating}
            if arranged and fl != ours:
                info.append(f"arranger floats {sorted(fl)}, the player took out {sorted(ours)}")
        # d. strips
        strips = n.get("strips", {})
        bad = {}
        for w in seats:
            s = strips.get(w)
            client = self.xw.client(int(w))
            if s is None:
                bad[w] = "no strip"
                continue
            shown = self.xw.viewable(s["xid"])
            if w in hidden:
                # On Windows a strip that shows nothing stays mapped at
                # opacity 0 with no input region (StripSurface.conceal); on
                # X11 the window manager unmaps it with its game.
                if shown and s.get("presented", True) and s.get("opacity", 1.0) > 0:
                    bad[w] = "shown on a minimized window"
                continue
            if not shown:
                bad[w] = "not shown"
                continue
            g = s["geom"]
            cx = g[0] + g[2] / 2
            if client is None or not (client[0] <= cx <= client[0] + client[2]
                                      and client[1] - 80 <= g[1] <= client[1] + 80):
                bad[w] = f"at {g}, window {client}"
        extra = sorted(set(strips) - set(seats))
        if extra:
            bad["extra"] = extra
        if bad:
            flags.append(f"d: strips {bad}")
        # e. names
        names = {}
        for s in n["seats"]:
            want = self.want.get(int(s["wid"]), {}).get("name")
            if s["name"] != want:
                names[s["wid"]] = {"shows": s["name"], "serves": want}
        if names:
            row["names"] = names
            flags.append(f"e: names {names}")
        # c. routing
        if route and live:
            self.route_judge(row, flags, info, n, seats)
        row["flags"] = flags
        row["info"] = info
        self.rows.append(row)
        self.table.write(json.dumps(row) + "\n")
        self.table.flush()
        self.c.ok(f"N{script} {label}", not flags,
                  "; ".join(flags + info)[:600] if (flags or info) else
                  f"{len(live)} live, settled {row['settled_ms']} ms, asks {sum(asks.values())}")
        return row

    def route_judge(self, row, flags, info, n, seats) -> None:
        sd = self.focused()
        if sd is None or str(sd.hwnd) not in seats:
            target = next((s for s in self.live if str(s.hwnd) in seats
                           and "_NET_WM_STATE_HIDDEN" not in self.xw.states(s.hwnd)), None)
            if target is None or not self.focus(target):
                info.append("c: no seated window could take the focus; routing not judged")
                return
            sd = target
        time.sleep(0.3)
        t0 = self.x.key("Up", False)
        time.sleep(0.5)
        t1 = self.x.key("Up", True)
        time.sleep(0.9)
        sends = self.sends_since(t0 - 5)
        st2 = self.st()
        walkers, standers = [], []
        for s in self.live:
            (walkers if walked(s, t0, t1 + 200) >= WALK_MIN else standers).append(str(s.hwnd))
        want = []
        for w in seats:
            pt = self.want.get(int(w), {}).get("passthru")
            if not pt or w == str(sd.hwnd):
                want.append(w)
        if str(sd.hwnd) not in want:
            want.append(str(sd.hwnd))
        if sorted(walkers) != sorted(want):
            flags.append(f"c: walked {sorted(walkers)}, should {sorted(want)} "
                         f"(focused {sd.hwnd})")
        ups: dict = {}
        downs: dict = {}
        for s in sends:
            if s[3] not in FORWARD.values():
                continue
            (ups if s[2] == "up" else downs).setdefault(str(s[1]), []).append(s[0])
        twice = {w: len(v) for w, v in ups.items() if len(v) != 1}
        no_up = [w for w in downs if w not in ups]
        if twice or no_up:
            flags.append(f"c: key-ups not once {twice} / pressed, never released {no_up}")
        dead = [s for s in sends if s[1] in self.closed and s[0] >= self.closed[s[1]]]
        if dead:
            flags.append(f"c: {len(dead)} send(s) to a closed window")
        if st2["n"]["holds"]:
            flags.append(f"c: holds left {st2['n']['holds']}")
        for s in self.live:
            h = held_now(s)
            if h:
                flags.append(f"c: {s.hwnd} still holds {h}")
        row["walked"] = sorted(walkers)
        sets = st2["n"].get("sets_in_use")
        pos = {"Default": 0, "WASD": 1}
        want_sets = sorted({0} | {pos[self.want.get(int(w), {}).get("keyset", "Default")]
                                  for w in seats
                                  if not self.want.get(int(w), {}).get("passthru")})
        if sets != want_sets:
            flags.append(f"c: sets in use {sets}, the seated toons are on {want_sets}")
        row["sets_in_use"] = sets

    def wait_names(self, limit=10.0) -> bool:
        """Until every seated toon whose window serves the API shows a name
        (the session fetches on its own timer); True when it waited."""
        end = time.monotonic() + limit
        waited = False
        while time.monotonic() < end:
            seats = self.st()["n"]["seats"]
            if all(s["name"] is not None or not self.want.get(int(s["wid"]), {}).get("name")
                   for s in seats):
                return waited
            waited = True
            time.sleep(0.4)
        return waited

    # ── steps ────────────────────────────────────────────────────────────
    def drag_out(self, sd, dx=160, dy=120, limit=5.0) -> bool:
        """The player drags the window by its title; True once the arranger
        floats it (it looks every TICK_S, and not within GRACE_S of its own
        last move)."""
        cx, cy = self.x.title_point(sd.hwnd)
        before = self.xw.outer(sd.hwnd)
        self.xw.drag(cx, cy, cx + dx, cy + dy)
        if self.wait_float(sd, limit):
            return True
        if self.xw.outer(sd.hwnd) == before:
            # The title drag did not move it: as the player's hand on a
            # window manager that moves it, a pager's move.
            self.drags_refused.append(hex(sd.hwnd))
            r = before
            cl = self.xw.client(sd.hwnd)
            self.xw.move_resize(sd.hwnd, r[0] + dx, r[1] + dy, cl[2], cl[3])
            return self.wait_float(sd, limit)
        return False

    def wait_left(self, sd, limit=5.0):
        """Until the arranger takes the window out of the layout, floating
        (the player's hand) or out for its state (fullscreen, maximized):
        'floating', 'out: maximized', ... or None. Out of the layout in the
        judge's eyes too."""
        end = time.monotonic() + limit
        while time.monotonic() < end:
            w = self.st()["n"].get("arrange", {}).get("wins", {}).get(str(sd.hwnd), {})
            if w.get("floating") or w.get("out"):
                self.floating.add(sd.hwnd)
                return "floating" if w.get("floating") else f"out: {w['out']}"
            time.sleep(0.2)
        return None

    def wait_back(self, sd, limit=4.0) -> bool:
        """Until the arranger has the window in the layout again by itself
        (no Arrange now): neither floating nor out, and a pass placed it."""
        end = time.monotonic() + limit
        while time.monotonic() < end:
            w = self.st()["n"].get("arrange", {}).get("wins", {}).get(str(sd.hwnd), {})
            if not w.get("floating") and not w.get("out") and w.get("target"):
                self.floating.discard(sd.hwnd)
                return True
            time.sleep(0.2)
        return False

    def wait_float(self, sd, limit=5.0) -> bool:
        """Until the arranger floats the window; then it is out of the
        layout in the judge's eyes too."""
        end = time.monotonic() + limit
        while time.monotonic() < end:
            w = self.st()["n"].get("arrange", {}).get("wins", {}).get(str(sd.hwnd), {})
            if w.get("floating"):
                self.floating.add(sd.hwnd)
                return True
            time.sleep(0.2)
        return False

    def drag_probe(self) -> None:
        """The title drag was not taken. Was it the app's keyboard grab
        (openbox starts a move only with the keyboard grabbed too)? Drag a
        window whose toon is on passthru, which the app does not grab for,
        then one with the grab on."""
        probe = self.live[-1]
        out = {}
        for passthru in (True, False):
            self.set_toon(probe, "Default", passthru)
            self.focus(probe)
            time.sleep(0.6)
            st = self.st()
            before = self.xw.outer(probe.hwnd)
            cx, cy = self.x.title_point(probe.hwnd)
            self.xw.drag(cx, cy, cx - 60, cy + 40)
            time.sleep(0.6)
            after = self.xw.outer(probe.hwnd)
            out["passthru" if passthru else "grabbed"] = {
                "app grabbed the keyboard": st["grabbed"], "moved": after != before}
        self.set_toon(probe, "Default", False)
        self.c.info("N6 the title-drag probe (openbox)", json.dumps(out))
        self.floating.add(probe.hwnd) if self.wait_float(probe, 3.0) else None
        self.arrange_now()
        self.wait_quiet(now())

    def strip_picture(self, script, sd, tag) -> None:
        """A picture of the screen where sd's strip is, saved beside the
        result (case N, W2: a minimized game's strip must show nothing),
        with the strip's state as the app reports it."""
        s = (self.st()["n"].get("strips") or {}).get(str(sd.hwnd))
        if not s:
            self.c.info(f"N{script} strip picture {tag}", "no strip")
            return
        x, y, w, h = s["geom"]
        path = os.path.join(self.logs, f"N{script}-strip-{tag}.png")
        try:
            got = self.app.ask(f"NGRAB {x - 24} {y - 24} {w + 48} {h + 48} {path}",
                               "DONE NGRAB")
        except Exception as e:  # noqa: BLE001
            got = f"not taken: {e!r}"
        self.c.info(f"N{script} strip picture {tag}",
                    f"{path} {got.split()[-1]}; strip {s['geom']} shown {s['shown']}, "
                    f"presented {s.get('presented')}, opacity {s.get('opacity')}")

    def arrange_now(self) -> None:
        self.app.ask("NARRANGENOW", "DONE NARRANGENOW")
        self.floating.clear()

    def passes(self) -> int:
        return int(self.st()["n"].get("arrange", {}).get("passes", 0))

    def frame_changes_since(self, t0) -> dict:
        out = {}
        for sd in self.live:
            f = self.xw.frame(sd.hwnd)
            k = len([e for e in self.watch.since(t0, f) if e[2] == "geom"]) if f else 0
            if k:
                out[str(sd.hwnd)] = k
        return out

    def step(self, script, label, act=None, route=True, listed=True, notes=None,
             a_pass=None, place=True, just=()) -> dict:
        """act, then wait: the app lists the live windows (listed), the
        arranger runs a pass (a_pass; by default when the list changed and
        Arrange is on: DEBOUNCE_S after the list arrives), and no frame
        changes for QUIET_S; then the judge."""
        a_pass = (listed and self.arranging) if a_pass is None else a_pass
        passes0 = self.passes()
        reused0 = len(self.reused)
        t0 = now()
        if act is not None:
            act()
        t_listed = None
        if listed:
            _st, t_listed = self.wait_listed()
        if a_pass:
            end = time.monotonic() + 5.0
            while self.passes() <= passes0 and time.monotonic() < end:
                time.sleep(0.1)
        self.wait_quiet(now())
        if callable(place):
            place = place()
        notes = list(notes or [])
        for wid, gap in self.reused[reused0:]:
            notes.append(f"X id {wid} reused by a new window {gap} ms after the old one closed")
        self.just = {sd.hwnd for sd in just}
        return self.judge(script, label, t0, t_listed, route=route, notes=notes,
                          listed=listed, place=place)

    def arrange_log(self, start: int) -> list:
        return [ln for ln in self.app.all[start:] if ln.startswith("[Arrange]")]

    def set_arrange(self, on: bool) -> None:
        self.app.ask(f"SETTING arrange_windows {json.dumps(bool(on))}", "DONE SETTING")
        self.arranging = on

    def arrange_on_rebased(self) -> None:
        """Arrange switched on. The list keeps the order it has now (cell
        order while off; window_manager.set_launch_order): that is the
        first-seen order from here."""
        self.set_arrange(True)
        time.sleep(2.5)
        order = [str(w) for w in self.st()["windows"]]
        mine = {str(sd.hwnd): sd for sd in self.live}
        if sorted(order) == sorted(mine):
            self.live = [mine[w] for w in order]
            for sd in self.live:
                sd.t_up = 0.0

    def reset(self, k: int, names=()) -> None:
        """Back to k fresh windows, each added and settled in turn."""
        for sd in list(self.live):
            self.close(sd)
        self.wait_listed()
        for i in range(k):
            self.add(names[i] if i < len(names) else None)
            self.wait_listed()
        self.wait_quiet(now())
        if self.live:
            self.focus(self.live[0])

    # ── the scripts ──────────────────────────────────────────────────────
    def run(self, scripts: str = SCRIPTS) -> None:
        self.c.info("N setup", self.app.ask("NSETUP", "DONE NSETUP")[len("DONE NSETUP "):])
        line = next((ln for ln in self.app.all if ln.startswith("APP KEYSETS")), "")
        ids = dict(x.split("=", 1) for x in line.split() if "=" in x)
        self.keysets = {"Default": ids.get("default"), "WASD": ids.get("wasd")}
        for s in scripts:
            t = time.monotonic()
            mark = len(self.app.all)
            try:
                getattr(self, f"script{s}")()
            except Exception as e:  # noqa: BLE001
                import traceback
                self.c.ok(f"N{s} ran to its end", False, f"{type(e).__name__}: {e}")
                self.c.log(traceback.format_exc())
            self.c.info(f"N{s} took", f"{time.monotonic() - t:.0f} s")
            for ln in self.arrange_log(mark)[-40:]:
                self.c.log("        " + ln)
        self.summary()

    def script1(self) -> None:
        """Grow 1..8, then 9 and 10 (past layout.MAX_WINDOWS)."""
        self.reset(0)
        rows = {}
        for k in range(1, 11):
            rows[k] = self.step("1", f"add window {k}", lambda: self.add(),
                                route=(k in (1, 2, 4, 5, 8, 10)))
            if k == 1:
                self.focus(self.live[0])
        first8 = {str(sd.hwnd) for sd in self.live[:8]}
        past = {str(sd.hwnd) for sd in self.live[8:]}
        touched = {k: {w: v for w, v in rows[k]["frame_changes"].items() if w in first8}
                   for k in (9, 10)}
        asked = {k: {w: v for w, v in rows[k]["asks"].items() if w in past} for k in (9, 10)}
        self.c.ok("N1 windows 9 and 10 are left alone and the first eight not disturbed",
                  not any(touched.values()) and not any(asked.values()),
                  f"first eight changed {touched}; asks for 9/10 {asked}")
        before = {str(sd.hwnd): self.xw.outer(sd.hwnd) for sd in self.live[:8]}
        last2 = [self.xw.outer(sd.hwnd) for sd in self.live[8:]]
        self.c.info("N1 windows 9 and 10 (left where they appeared)", str(last2))
        self.c.info("N1 the first eight", json.dumps(before)[:400])

    def script2(self) -> None:
        """Shrink from 4: close first, then the middle of 3, then the last of
        2; again closing last, middle, first."""
        for order in (("first", "middle", "last"), ("last", "middle", "first")):
            self.reset(4)
            for which in order:
                idx = {"first": 0, "middle": len(self.live) // 2, "last": -1}[which]
                sd = self.live[idx]
                self.step("2", f"{len(self.live)} up, close the {which}", lambda: self.close(sd))

    def script3(self) -> None:
        """The user's own: 3 up, close one, add one; the new one goes last
        (launch order = first seen), whichever closed."""
        self.reset(3, names=("Alpha", "Bravo", "Charlie"))
        spare = ["Delta", "Echo", "Foxtrot"]
        for which in ("first", "middle", "last"):
            idx = {"first": 0, "middle": 1, "last": -1}[which]
            sd = self.live[idx]
            gone = sd.api_name
            self.step("3", f"3 up, close the {which} ({gone})", lambda: self.close(sd))
            new = spare.pop(0)
            added = []
            row = self.step("3", f"add {new} after closing the {which}",
                            lambda: added.append(self.add(new)))
            app_order = [str(w) for w in self.st()["windows"]]
            last = bool(added) and app_order[-1:] == [str(added[0].hwnd)]
            self.c.info(f"N3 after closing the {which}",
                        f"order now {[s.api_name or hex(s.hwnd) for s in self.live]}; the new "
                        f"one is {'last' if last else 'NOT last'} in the app's order; "
                        f"seats {self.seated()}")
            _ = row

    def script4(self) -> None:
        """Churn."""
        self.reset(4)
        a, b = self.live[1], self.live[2]
        self.step("4", "close 2, add 1", lambda: (self.close(a), self.close(b), self.add()))
        self.step("4", "close all", lambda: [self.close(s) for s in list(self.live)],
                  route=False)
        self.step("4", "add one to none", lambda: self.add())
        self.step("4", "two adds at once (one DEBOUNCE_S)", lambda: self.add_many(2))
        t_mark = len(self.app.all)

        def blink():
            sd = self.add()
            self.close(sd, "killed")
        self.step("4", "one appears and goes at once (killed when up)", blink)
        seen = [ln for ln in self.app.all[t_mark:] if "window" in ln and "[Arrange]" in ln]
        self.c.info("N4 the blink, as the arranger logged it", " | ".join(seen)[:400])

        def mid_settle():
            t0 = now()
            sd = self.add()
            end = time.monotonic() + 8
            while time.monotonic() < end:
                if any(m[1] == str(sd.hwnd) for m in self.moves_since(t0)):
                    break
                time.sleep(0.02)
            time.sleep(0.15)                       # inside SETTLE_MAX_S
            self.close(sd, "polite")
        self.step("4", "closed while its move settles", mid_settle)
        self.step("4", "a killed window (no close request)",
                  lambda: self.close(self.live[-1], "killed"))
        self.step("4", "a game that quits by itself (its own quit)",
                  lambda: self.close(self.live[-1], "quit"))
        self.reset(3)
        t0 = now()
        plan = ["add", "add", "close", "add", "close", "close", "add", "add", "close", "add"]

        times: list = []
        closing: set = set()

        def add_bg(n):
            self.register(self.start(n, [], self.origin_for(n)))

        def burst():
            threads = []
            for op in plan:
                times.append((round(now() - t0), op))
                if op == "add":
                    self.n += 1
                    th = threading.Thread(target=add_bg, args=(self.n,))
                    th.start()
                    threads.append(th)
                else:
                    with self.books:
                        victim = next((s for s in self.live[1:] if s not in closing), None)
                        if victim is not None:
                            closing.add(victim)
                    if victim is not None:
                        th = threading.Thread(target=self.close, args=(victim,))
                        th.start()
                        threads.append(th)
                time.sleep(0.5)
            for th in threads:
                th.join()
            self.live.sort(key=lambda s: s.t_up)
        passes0 = self.st()["n"]["arrange"]["passes"]
        row = self.step("4", "ten adds and closes 0.5 s apart", burst)
        self.c.info("N4 the burst", f"ops at ms {times}; arranger asks "
                    f"{sum(row['asks'].values())}, frame changes "
                    f"{sum(row['frame_changes'].values())}, passes "
                    f"{self.st()['n']['arrange']['passes'] - passes0}")

    def script5(self) -> None:
        """X id reuse: a closed toon's window id comes back on a new window.
        The old toon is on WASD and on passthru (the first one also named
        and floating); the new window serves no name. Once quickly (the new
        one up right after the kill, so inside one 2 s window scan the list
        may never change) and once after the app dropped the old one."""
        for quick in (True, False):
            how = "quick" if quick else "slow"
            self.reset(2, names=("Alpha", "Bravo"))
            old = self.live[1]
            floated = self.drag_out(old, 120, 90)
            self.step("5", f"{how}: toon 2 named, on WASD, passthru, "
                      f"{'floating' if floated else 'NOT floating (the drag was not taken)'}",
                      act=lambda: self.set_toon(old, "WASD", True), listed=False,
                      a_pass=False, place=not floated, just=[old])
            tried = []
            found = None
            mark = len(self.app.all)
            for _attempt in range(4):
                old_id = old.hwnd
                # A chat line recorded on the old toon's window.
                owner = self.app.ask(f"NLINE {old.hwnd}", "DONE NLINE")[len("DONE NLINE "):]
                self.close(old, "killed")
                if not quick:
                    self.wait_listed()
                sd = self.add()
                tried.append(hex(sd.hwnd))
                if sd.hwnd == old_id:
                    found = sd
                    break
                self.wait_listed()
                self.wait_quiet(now())
                old = sd
                self.set_toon(old, "WASD", True)
            seen_gone = any("window gone" in ln for ln in self.app.all[mark:])
            label = (f"{how}: a new window on the closed toon's id {hex(found.hwnd)}"
                     if found is not None else f"{how}: no id came back ({tried})")
            row = self.step("5", label)
            full = self.st()
            st = full["n"]
            wid = str(found.hwnd) if found is not None else None
            lines = full.get("lines", {})
            self.c.ok(f"N5 {how}: the old toon's chat line did not come back with its id "
                      "(the new window gets its keys: the step's walk)",
                      not any(str(w) in (wid, str(old_id)) for w in lines),
                      f"the app's lines {lines}; recorded on the old window with its process "
                      f"{owner}")
            self.c.info(f"N5 {how}",
                        f"ids tried {tried}; the arranger logged a window gone: {seen_gone}; "
                        f"the new window's seat {[x for x in st['seats'] if str(x['wid']) == wid]}; "
                        f"arrange entry {st.get('arrange', {}).get('wins', {}).get(wid)}; "
                        f"flags {row['flags']}")

    def set_toon(self, sd, keyset: str, passthru: bool) -> None:
        self.app.ask(f"KEYSET {sd.hwnd} {keyset}", "DONE KEYSET")
        self.app.ask(f"PASSTHRU {sd.hwnd} {1 if passthru else 0}", "DONE PASSTHRU")
        self.want[sd.hwnd].update(keyset=keyset, passthru=passthru)

    def script6(self) -> None:
        """The player's hand."""
        self.reset(3)
        a = self.live[1]
        before = self.xw.outer(a.hwnd)
        got = []
        self.step("6", "drag toon 2 out by its title", lambda: got.append(self.drag_out(a)),
                  listed=False, a_pass=False, place=False, just=[a])
        self.c.ok("N6 the arranger floats a window the player dragged", bool(got and got[0]),
                  str(self.st()["n"]["arrange"]["wins"].get(str(a.hwnd))))
        if self.drags_refused:
            self.drag_probe()
        after = self.xw.outer(a.hwnd)
        self.c.info("N6 dragged", f"{before} -> {after}")
        self.step("6", "add one while toon 2 floats", lambda: self.add())
        moved = self.xw.outer(a.hwnd) != after
        self.c.ok("N6 the floating window was never moved", not moved,
                  f"{after} -> {self.xw.outer(a.hwnd)}")

        self.step("6", "Arrange now brings it back", self.arrange_now, listed=False,
                  a_pass=True)
        b = self.live[0]
        r = self.xw.outer(b.hwnd)
        got = []
        self.step("6", "toon 1 resized (a pager's request, as the player's hand)",
                  lambda: (self.xw.move_resize(b.hwnd, r[0], r[1], r[2] - 120, r[3] - 90),
                           got.append(self.wait_float(b))),
                  listed=False, a_pass=False, place=False, just=[b])
        self.c.ok("N6 the arranger floats a window resized by hand", bool(got and got[0]))
        self.step("6", "Arrange now after the resize", self.arrange_now, listed=False,
                  a_pass=True)
        c3 = self.live[2]
        self.state_out_and_back(c3, "toon 3", "maximized",
                                ("_NET_WM_STATE_MAXIMIZED_VERT", "_NET_WM_STATE_MAXIMIZED_HORZ"),
                                minimize_between=True)
        d = self.live[3]
        self.strip_picture("6", d, "before")
        self.step("6", "toon 4 minimized", lambda: self.xw.minimize(d.hwnd), listed=False,
                  a_pass=False, route=False)
        self.strip_picture("6", d, "minimized")
        self.step("6", "add one while toon 4 is minimized", lambda: self.add(), route=False)
        self.c.info("N6 the minimized one after the pass", f"{self.xw.states(d.hwnd)} at "
                    f"{self.xw.outer(d.hwnd)}; arranger "
                    f"{self.st()['n']['arrange']['wins'].get(str(d.hwnd))}")
        self.step("6", "toon 4 restored (a pass: window back)",
                  lambda: self.xw.activate(d.hwnd), listed=False, a_pass=True)
        if not self.xw.can_fullscreen:
            self.c.info("N6 fullscreen", "not made here (a real fullscreen changes the "
                        "display mode)")
            self.step("6", "Arrange now at the end", self.arrange_now, listed=False,
                      a_pass=True)
            return
        e = self.live[0]
        self.state_out_and_back(e, "toon 1", "fullscreen", ("_NET_WM_STATE_FULLSCREEN",))
        # The other case: fullscreen when a pass ran (here the pass of
        # Arrange switched on), never placed before it left fullscreen.
        f = self.live[1]
        self.set_arrange(False)
        self.xw.set_state(f.hwnd, True, "_NET_WM_STATE_FULLSCREEN")
        time.sleep(0.8)
        got = []
        self.step("6", "toon 2 fullscreen while Arrange is off, then Arrange on",
                  lambda: (self.arrange_on_rebased(), got.append(self.wait_left(f))),
                  listed=False, a_pass=True, place=True, just=[f])
        self.c.info("N6 toon 2 fullscreen at the pass",
                    f"taken out: {got[0] if got else None}; states {self.xw.states(f.hwnd)}; "
                    f"arranger {self.st()['n']['arrange']['wins'].get(str(f.hwnd))}")
        back = []
        self.step("6", "toon 2 leaves fullscreen: back by itself (no Arrange now)",
                  lambda: (self.xw.set_state(f.hwnd, False, "_NET_WM_STATE_FULLSCREEN"),
                           back.append(self.wait_back(f))),
                  listed=False, a_pass=True, place=True)
        self.c.ok("N6 a window fullscreen when a pass ran rejoins by itself when it leaves "
                  "fullscreen", bool(back and back[0]),
                  str(self.st()["n"]["arrange"]["wins"].get(str(f.hwnd))))
        self.step("6", "Arrange now at the end", self.arrange_now, listed=False, a_pass=True)

    def state_out_and_back(self, sd, who: str, state: str, atoms: tuple,
                           minimize_between: bool = False) -> None:
        """Case N, Q3: a window the player made fullscreen or maximized after
        it was placed is out of the layout, left in that state, and comes
        back by itself when it leaves it (before: it floated until Arrange
        now). With minimize_between, minimized and restored while out
        (Windows does not say a minimized window is maximized)."""
        got = []
        self.step("6", f"{who} {state}",
                  lambda: (self.xw.set_state(sd.hwnd, True, *atoms),
                           got.append(self.wait_left(sd))),
                  listed=False, a_pass=False, place=False, just=[sd])
        kept = state == "fullscreen" or any("MAXIMIZED" in a for a in self.xw.states(sd.hwnd))
        self.c.ok(f"N6 the arranger takes a {state} window out of the layout and leaves it "
                  f"{state}", bool(got and got[0]) and kept,
                  f"taken out: {got[0] if got else None}; states {self.xw.states(sd.hwnd)}, "
                  f"at {self.xw.outer(sd.hwnd)}")
        if minimize_between:
            self.step("6", f"{who} minimized while {state}", lambda: self.xw.minimize(sd.hwnd),
                      listed=False, a_pass=False, place=False, route=False, just=[sd])
            self.step("6", f"{who} restored ({state} again)",
                      lambda: (self.xw.activate(sd.hwnd), time.sleep(1.0)),
                      listed=False, a_pass=False, place=False, just=[sd])
            w = self.st()["n"]["arrange"]["wins"].get(str(sd.hwnd), {})
            still = any("MAXIMIZED" in a for a in self.xw.states(sd.hwnd))
            self.c.ok(f"N6 minimized and restored while {state}: still out, still {state}",
                      bool(w.get("floating") or w.get("out")) and still,
                      f"states {self.xw.states(sd.hwnd)}; arranger {w}")
        back = []
        self.step("6", f"{who} leaves {state}: back by itself (no Arrange now)",
                  lambda: (self.xw.set_state(sd.hwnd, False, *atoms),
                           back.append(self.wait_back(sd))),
                  listed=False, a_pass=True, place=True)
        self.c.ok(f"N6 a window that left the layout {state} rejoins by itself when it "
                  f"leaves {state}", bool(back and back[0]),
                  str(self.st()["n"]["arrange"]["wins"].get(str(sd.hwnd))))
        if not (back and back[0]):
            self.step("6", f"Arrange now ({who} did not come back by itself)",
                      self.arrange_now, listed=False, a_pass=True)

    def script7(self) -> None:
        """The game's own hand: a stand-in resizes itself after it is up."""
        self.reset(2)
        sd = self.add(extra=["--resize-after", "6:800x600"])
        self.step("7", "add one that will resize itself 6 s after start", route=False)
        floated = []

        def wait_resize():
            time.sleep(max(0.0, 6.3 - (now() - sd.t_up) / 1000))
            floated.append(self.wait_float(sd, 4.0))
        row = self.step("7", "after the game resized itself", wait_resize, listed=False,
                        a_pass=False, place=lambda: not floated[0], just=[sd])
        rec = sd.first("resize-self")
        t_r = rec["t"] if rec else now()
        asks = [m for m in self.moves_since(t_r) if m[1] == str(sd.hwnd)]
        evs = [e[3] for e in self.watch.since(t_r, self.xw.frame(sd.hwnd)) if e[2] == "geom"]
        self.c.ok("N7 the arranger does not fight the game's own resize", not asks,
                  f"floated {floated}; asks after it {asks}; its frame since {evs}; "
                  f"flags {row['flags']}")
        sd2 = self.add(extra=["--resize-after", "0.3:800x600"])
        self.step("7", "add one that resizes itself 0.3 s after start (before the pass)")
        self.c.info("N7 the early one", f"at {self.xw.outer(sd2.hwnd)}")
        self.step("7", "Arrange now", self.arrange_now, listed=False, a_pass=True)

    def script8(self) -> None:
        """Switches: Arrange off, on mid-way, the main screen, two screens."""
        self.reset(2)
        self.set_arrange(False)
        self.step("8", "Arrange off: add one", lambda: self.add())
        self.step("8", "Arrange off: close the first", lambda: self.close(self.live[0]))
        self.step("8", "Arrange off: add one", lambda: self.add())
        rects = {sd.hwnd: self.xw.outer(sd.hwnd) for sd in self.live}

        row = self.step("8", "Arrange on mid-way (one pass)", self.arrange_on_rebased,
                        listed=False, a_pass=True)
        self.c.info("N8 switched on", f"asks {row['asks']} frame changes "
                    f"{row['frame_changes']}; before {rects}")
        try:
            mons = self.xw.split_screen()
        except Exception as e:  # noqa: BLE001
            self.c.info("N8 two screens could not be made here", repr(e))
            return
        self.c.info("N8 two RandR monitors on the Xvfb screen", str(mons))
        if len(mons) < 2:
            return
        self.step("8", "two screens appear (read every 2 s)", lambda: time.sleep(2.2),
                  listed=False, a_pass=True)
        self.step("8", "add two on two screens", lambda: self.add_many(2))
        right = next((m[0] for m in mons if not m[2]), mons[-1][0])

        def main_right():
            self.app.ask(f"SETTING arrange_main_screen {json.dumps(right)}", "DONE SETTING")
            self.main = right
        self.step("8", f"main screen set to {right}", main_right, listed=False, a_pass=True)
        self.step("8", "add one past four on two screens", lambda: self.add())

    def script9(self) -> None:
        """Forward held while windows come and go."""
        self.reset(3)
        a, b, c3 = self.live
        self.focus(a)
        flags = []
        t0 = self.x.key("Up", False)
        time.sleep(0.6)
        tc = now()
        self.close(b)
        time.sleep(0.8)
        t1 = self.x.key("Up", True)
        time.sleep(1.0)
        sends = self.sends_since(t0 - 5)
        dead = [s for s in sends if s[1] == b.hwnd and s[0] > tc]
        ups = {w: sum(1 for s in sends if s[1] == w and s[2] == "up" and s[3] == "Up")
               for w in (a.hwnd, c3.hwnd)}
        kept = {sd.hwnd: walked(sd, tc + 300, t1) for sd in (a, c3)}
        if dead:
            flags.append(f"sends to the closed window {dead[:3]}")
        if any(v != 1 for v in ups.values()):
            flags.append(f"key-ups {ups}")
        if any(v < WALK_MIN for v in kept.values()):
            flags.append(f"stopped walking after the close {kept}")
        self.c.ok("N9 forward held while a background window closes", not flags,
                  "; ".join(flags) or f"walked after {kept}, ups {ups}")
        self.step("9", "after the background close", listed=True)
        self.add()
        self.wait_listed()
        self.wait_quiet(now())
        a, c3, d = self.live
        self.focus(a)
        flags = []
        t0 = self.x.key("Up", False)
        time.sleep(0.6)
        tc = now()
        self.close(a)
        time.sleep(1.0)
        mid = {sd.hwnd: walked(sd, tc + 400, now()) for sd in (c3, d)}
        t1 = self.x.key("Up", True)
        time.sleep(1.0)
        sends = self.sends_since(t0 - 5)
        ups = {w: sum(1 for s in sends if s[1] == w and s[2] == "up" and s[3] == "Up")
               for w in (c3.hwnd, d.hwnd)}
        downs = {w: sum(1 for s in sends if s[1] == w and s[2] == "down" and s[3] == "Up")
                 for w in (c3.hwnd, d.hwnd)}
        stuck = {sd.hwnd: walked(sd, t1 + 300, t1 + 900) for sd in (c3, d)}
        if any(v >= WALK_MIN for v in stuck.values()):
            flags.append(f"still walking after the release {stuck}")
        if any(downs[w] and ups[w] != 1 for w in ups):
            flags.append(f"key-ups {ups} for downs {downs}")
        self.c.ok("N9 forward held while the FOCUSED window closes: nothing stuck", not flags,
                  "; ".join(flags) or f"the others while still held {mid}; ups {ups}")
        self.c.info("N9 the others while forward stays held after the focused one closed",
                    f"{mid} (focus now {self.focused() and self.focused().hwnd})")
        self.step("9", "after the focused window closed", listed=True)
        self.focus(self.live[0])
        flags = []
        t0 = self.x.key("Up", False)
        time.sleep(0.4)
        new = self.add()
        _st, listed = self.wait_listed()
        time.sleep(1.0)
        tn = now()
        new_walk = walked(new, tn - 800, tn)
        t1 = self.x.key("Up", True)
        time.sleep(1.0)
        sends = self.sends_since(t0 - 5)
        nd = sum(1 for s in sends if s[1] == new.hwnd and s[2] == "down")
        nu = sum(1 for s in sends if s[1] == new.hwnd and s[2] == "up")
        if held_now(new) or walked(new, t1 + 300, t1 + 900) >= WALK_MIN:
            flags.append(f"the new window is left holding {held_now(new)}")
        if nd != nu and nd:
            flags.append(f"the new window got {nd} down(s), {nu} up(s)")
        self.c.ok("N9 a window added while forward is held: nothing stuck in it", not flags,
                  "; ".join(flags) or f"listed after {listed} s; it walked {new_walk} while "
                  f"held (downs {nd}, ups {nu})")
        self.step("9", "after the add under a held key", listed=True)
        self.reuse_under_a_held_key()

    def reuse_under_a_held_key(self) -> None:
        """Forward held, a background game is killed and a new game's window
        takes its id (X11 hands a freed id out again; Windows has not in
        these runs): at the release the new window gets no key-up, as it
        never had the key-down. Up to four tries for the id to come back."""
        tried = []
        for _attempt in range(4):
            self.focus(self.live[0])
            victim = self.live[1]
            old_id = victim.hwnd
            t0 = self.x.key("Up", False)
            time.sleep(0.5)
            tc = now()
            self.close(victim, "killed")
            new = self.add()
            tried.append(hex(new.hwnd))
            time.sleep(0.3)
            t1 = self.x.key("Up", True)
            time.sleep(1.0)
            if new.hwnd != old_id:
                self.wait_listed()
                self.wait_quiet(now())
                continue
            sends = self.sends_since(t0 - 5)
            to_new = [s for s in sends if s[1] == new.hwnd and s[0] > tc]
            flags = []
            if to_new:
                flags.append(f"sends to the id's new window {to_new[:3]}")
            if held_now(new) or walked(new, t1 + 300, t1 + 900) >= WALK_MIN:
                flags.append(f"the new window is left holding {held_now(new)}")
            self.c.ok("N9 forward held while a new window takes a closed one's id: "
                      "no key-up to the new window", not flags,
                      "; ".join(flags) or f"id {hex(new.hwnd)} came back "
                      f"{round(new.t_up - tc)} ms after the kill; nothing sent to it")
            self.step("9", "after the id came back under a held key", listed=True)
            return
        self.c.info("N9 a closed window's id under a held key",
                    f"no id came back in {len(tried)} tries ({tried}): not judged")

    def scriptS(self) -> None:
        """Windows: a game thread that is busy (STALL: no message read) while
        the arranger moves its window. The move's call does not return
        (PENDING) until the game answers. (i) busy 4 s while a window is
        added; (ii) closed while its move is pending: politely (WM_CLOSE,
        read once the stall ends) and killed."""
        self.reset(2)
        b = self.live[1]
        mark = len(self.app.all)

        def busy_add():
            b.send("STALL 4000")
            time.sleep(0.2)
            self.add()
        self.step("S", "toon 2 busy 4 s while one is added", busy_add)
        end = time.monotonic() + 8
        while time.monotonic() < end:
            w = self.st()["n"]["arrange"]["wins"].get(str(b.hwnd), {})
            if not w.get("pending"):
                break
            time.sleep(0.2)
        self.step("S", "after toon 2 answered", listed=False, a_pass=False)
        lines = [ln for ln in self.app.all[mark:] if "pending" in ln or "answered" in ln]
        self.c.info("NS the pending lines", " | ".join(lines)[:500])
        for how in ("polite", "killed"):
            victim = self.live[1]
            mark = len(self.app.all)

            def busy_close():
                victim.send("STALL 4000")
                time.sleep(0.2)
                self.add()
                end = time.monotonic() + 6
                while time.monotonic() < end:
                    w = self.st()["n"]["arrange"]["wins"].get(str(victim.hwnd), {})
                    if w.get("pending"):
                        break
                    time.sleep(0.05)
                self.close(victim, how)
            self.step("S", f"closed ({how}) while its move is pending", busy_close)
            lines = self.app.all[mark:]
            bad = [ln for ln in lines if "Traceback" in ln
                   or ("[Arrange]" in ln and ("failed" in ln or "rror" in ln))]
            self.c.ok(f"NS closed ({how}) while pending: no arranger error", not bad,
                      " | ".join(bad or [ln for ln in lines if "[Arrange]" in ln])[:600])

    # ── the report ───────────────────────────────────────────────────────
    def summary(self) -> None:
        quick = [r for r in self.reused if r[1] < SAME_SCAN_MS]
        self.c.info("N X ids reused by a new window", f"{len(self.reused)} times, {len(quick)} "
                    f"within one 2 s window scan: {self.reused}")
        self.c.info("N title drags the window manager did not take", str(self.drags_refused))
        self.c.log("== N: the table, worst first (per step: findings, then info)")
        rows = sorted(self.rows, key=lambda r: (-len(r["flags"]), r["script"]))
        for r in rows:
            mark = "FINDING" if r["flags"] else "ok"
            self.c.log(f"  N{r['script']} {mark:7} {r['step'][:60]:60} live={r['live']} "
                       f"settled={r['settled_ms']}ms asks={sum(r['asks'].values())} "
                       f"frames={sum(r['frame_changes'].values())}")
            for f in r["flags"]:
                self.c.log(f"        - {f[:300]}")
            for i in r["info"]:
                self.c.log(f"        . {i[:300]}")
