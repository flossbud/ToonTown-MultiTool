"""The app against stand-in game windows on X11, on a display of its own: keys
in the focused and a background window, keysets, and the focus moving while
a key is held. The X11 counterpart of scripts/standin_win32_check.py; the
case letters mean the same there.

    python scripts/standin_x11_check.py --xvfb [--out FILE] [--only FBKCGUL]
        [--chat-parts abcdefghi] [--order-moves 10] [--fps 60] [--trace]

It starts its own Xvfb (on a free display from :141 up, never :0 or the
display it was started from) with openbox, two stand-ins (three for case U)
(scripts/standin_game/game.py --as-engine: a process named TTREngine whose
window has the game's WM_CLASS, on Panda3D's software renderer) and the
app's own objects (WindowManager, ToonSession with the X11 key grabber and
the Xlib backend, HotkeyWiring with pynput), with a fresh config folder and
no keyring. Keys and clicks are XTEST on that display, what a real keyboard
and mouse send; the server repeats a held key itself, as it does for a real
keyboard. It needs panda3d (a test-only dependency), pynput, python-xlib
and PySide6 importable, Xvfb and openbox.

F  one stand-in, focused: Up held 1 s walks the box about 16 once; the
   letters t (bound: tasks) and x (unbound) reach it once; Control_R,
   Shift_R and Alt_R reach it as the generic control, shift and alt
   (control jumps); numpad 8 (unbound) is reported; nothing is left held.
   No key reaches the window natively: while a game window has the focus
   the app holds the keyboard and sends every key itself.
B  two stand-ins, stand-in 2 in the background: the same, in both windows
   (the unbound x only reported for the background window).
K  keysets: stand-in 2 on WASD. w moves it and not the focused toon on
   Default; Up moves the focused toon and not it; space (WASD's jump)
   reaches it as the game's jump, control, and it jumps.
C  the focus moves while Up is held (title-bar clicks, as a player does):
   - to the other game: both boxes end stopped with nothing held, and the
     one that lost the focus keeps walking until the release (its engine
     drops the key at its FocusOut; the app presses it again after that);
   - to a toon on another keyset, to a passthru toon, from a passthru toon,
     to a plain window (every toon stops), there and back (no toon pressed
     again), from a plain window (the app presses no toon);
   - after a move to a passthru toon or a plain window the app no longer
     holds the keyboard, and the server repeats the key still held into the
     window that has the focus, as it does with no app running (finding
     X1). That is reported as INFO, not checked: holding those repeats back
     would mean keeping the whole keyboard from another application. On
     Windows the hook keeps a key's disposition from its key-down and
     swallows them. What is checked is that nothing is left down there;
   - order: in --order-moves moves between the two games, the window that
     lost the focus was pressed again after its FocusOut every time, never
     before; no move drained a held key and the app never saw no window
     with the focus. That "drained" line is load-sensitive: with this
     machine's load average at 11 to 13 it failed in one of two C-only runs
     (one move drained a held key) and failed once more in a full run at
     load 11; it has not failed at lower loads.
   The expectations are the Windows check's. Where X11 differs, the case
   fails and the failure is a finding to report, not to fix here.
G  the app's own keyboard grab (X11 only; while a game window has the focus
   the app holds the keyboard, and taking it gives the focused window a
   FocusOut with mode Grab, at which stock Panda3D drops the keys it holds):
   - chat closes while Up is held (the app took the keyboard back): the
     focused toon keeps walking to the release;
   - Enter sends the chat and Up goes down 20 ms later: both toons walk
     about 16 without stopping;
   - a click from a plain window into a game, then Up goes down once the app
     holds the keyboard: both toons walk from the press to the release
     without stopping;
   - Up goes down 20 ms after such a click: the window list's poll decides
     whether the app was listening yet, and the row reads which it was from
     the app's own record of the keys it saw. A press the app saw: both
     toons walk without stopping (the app's grab takes the key over from
     the game). A press made before the app listened: KNOWN, not counted
     (the unseen-press gap; adopting such keys waits on the user's ruling);
   - Up goes down with the click (inside the time from the game's FocusIn
     to the app's grab, so before the app had the keyboard): the clicked
     toon walks the same; the key is the focused window's alone (a native
     key), so the background toon stays still;
   - another client holds the keyboard when the focus reaches a game (the
     app's grab is refused): once it lets go, the app takes the keyboard
     within 3 s without a focus change; with the focused toon on WASD, w
     then walks it and not the background toon, Up the background toon
     and not it.
U  chat, with a third stand-in: the Windows check's case U, the same parts
   (scripts/standin_chat.py, its X11 side scripts/standin_x11_chat.py;
   --chat-parts takes its letters). By default the parts with no finding
   open on X11 (that side's SETTLED); --chat-parts abcdefghi runs every
   part.
W  whispers, with a third stand-in (--only W; not in the default list:
   a campaign of findings, about 35 minutes): the Windows check's case
   W (scripts/standin_whisper.py; --whisper-parts and --whisper-rows).
L  stand-ins launched through the app's own launch tab: a stub login
   server on 127.0.0.1, an empty manifest, an engine folder whose
   TTREngine starts the stand-in game (scripts/standin_launch.py says how
   nothing can leave the machine and lists the parts: an account that
   signs in, a wrong password, a queue, a two-factor code typed into the
   app's question with real keys, a party of four started with Play and
   arranged).
A  stand-ins that serve the game's local API (--only A; not in the default
   list yet; scripts/standin_api.py lists the parts): names, laff and
   beans on the right windows through the app's PID join, the remembered
   keyset back after a reopen, a rename in the same window.
N  game windows come and go (--only N; scripts/standin_windows.py): the
   app role gains the arranger and the float strips, stand-ins are started
   and closed in nine scripts (--n-scripts), and each step is judged for
   layout, identity, routing, strips and names; a table, worst first, at
   the end and in case-n-table.jsonl beside the result.
Q  the app starts, quits and restarts while games are open (--only Q;
   scripts/standin_restart.py): after the role app's own checks it is
   stopped and the real app (main.py, through scripts/standin_app_main.py:
   the tripwire first, web panels off) is started, quit by each polite way
   and started again, in the scripts of --q-scripts; a table in
   case-q-table.jsonl. Run it in a network namespace with loopback only.
Every run ends by checking that the app role's tripwire (any connect or
lookup that is not loopback is refused) is in place and never fired; in
every run the app role's render cache downloads through the check's stub.

The stand-ins log what their engine did (see scripts/standin_game/game.py),
and on X11 an "xev" record for each focus change and each key the server
delivers to their window natively; the app's sends (XSendEvent through
XlibBackend) are timed in the app.

It refuses to run without --xvfb, beside a window classed or titled like a
game on its display, or on a display that is not the Xvfb it started. At
the end it removes the stand-ins' engine copy, and its work folder (the
app's fresh config) when --out puts the logs elsewhere.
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

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from standin_common import (  # noqa: E402  shared with the Windows check
    GAME, SIZE, STOCK, WASD, App, Check, Standin, buttons, count, fps, held_now, inputs,
    jumped, now, router_gaps, short, speeds, walked)

SCREEN = (1400, 760)
# The clients' top left: openbox puts each title bar above its client.
ORIGINS = ((10, 40), (650, 40), (330, 318))
PLAIN_AT = (330, 560)
FIRST_DISPLAY = 141
GAME_MARKERS = ("Toontown Rewritten", "Corporate Clash")
REPRESS_GAP_MS = 300       # focus loss to the app's press, at most
XVFB_ENV = "TTMT_STANDIN_XVFB"


# ── the app ────────────────────────────────────────────────────────────────

def role_app() -> int:
    display = os.environ.get("DISPLAY", "")
    if not display or display != os.environ.get(XVFB_ENV) or display in (":0", ":0.0"):
        print(f"ERROR the app role runs only on the check's own Xvfb (DISPLAY {display!r})",
              flush=True)
        return 2
    from standin_launch import TRIPWIRE, role_launcher, say
    TRIPWIRE.install()          # before any app object: nothing leaves the machine
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from utils import gui_gc
    gui_gc.install()
    if os.environ.get("TTMT_QOBJECT_TRACE") == "1":
        import qt_thread_probe
        qt_thread_probe.install()
    app = QApplication([sys.argv[0]])
    from standin_api import install_render_stub, role_api
    install_render_stub()       # the render cache downloads through the check's stub
    api_status = role_api()
    from Xlib import X

    from utils import xlib_backend

    sends: list = []
    real_send = xlib_backend.XlibBackend._send

    def timed_send(self, win_id_str, event_type, keysym_str, state=0):
        t = now()
        ok = real_send(self, win_id_str, event_type, keysym_str, state)
        sends.append((t, int(win_id_str), "down" if event_type == X.KeyPress else "up",
                      keysym_str, bool(ok)))
        return ok

    xlib_backend.XlibBackend._send = timed_send     # looked up per call


    from services import key_events
    from services.toon_session import ToonSession
    from services.window_manager import WindowManager
    from standin_chat import print_hotkey, role_chat
    from standin_windows import role_windows
    from utils.hotkey_wiring import HotkeyWiring
    from utils.keymap_manager import KeymapManager
    from utils.profile_manager import ProfileManager
    from utils.settings_keys import (CHAT_HANDLING_MODE, CLICK_SYNC_ENABLED,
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
    # Every event the app's hooks queue for the router, with its time: whether
    # the app saw a press at all (case G, the press before it listens). Focus
    # markers share the FIFO but are not physical keys.
    seen: list = []
    key_queue = session.key_event_queue
    real_put = key_queue.put

    def timed_put(item, *a, **k):
        real_put(item, *a, **k)
        if not isinstance(item, key_events.ModifierBoundary):
            seen.append((now(), str(item[0]), str(item[1])))

    key_queue.put = timed_put                       # put_nowait calls it too
    wiring = HotkeyWiring(
        window_manager=wm, settings_manager=settings,
        input_service=session.input_service, key_event_queue=session.key_event_queue,
        on_action=print_hotkey, exclude_actions=launchpad_hotkeys.HIDDEN)
    svc = session.input_service
    chat_status, chat_command = role_chat(svc, wm, session, settings, keymaps,
                                          {"WASD": wasd_id, "Default": default_id}, STOCK)
    launch_status, launch_command = role_launcher(wm, settings, session)
    win_status, win_command = role_windows(svc, wm, session, settings, keymaps)
    print(f"APP KEYSETS imported={applied} default={default_id} wasd={wasd_id} "
          f"sets={json.dumps(keymaps.get_sets('ttr'))}", flush=True)

    commands: queue.Queue = queue.Queue()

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
            "grabbed": bool(getattr(g, "_keyboard_grabbed", False)),
            "grab_ok": bool(getattr(g, "_grab_ok", False)),
            "reason": getattr(routing, "reason", None),
            "stamp": svc._timing_stamp(),
            "click_stamp": svc.chat_click_stamp,
            "listening": bool(wiring.hotkey_manager.is_listening),
            "chat_mode": settings.get(CHAT_HANDLING_MODE, None),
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
                    say("STATUS " + json.dumps(status()))
                elif cmd == "SENDS":
                    since = float(rest) if rest else None
                    say("SENDS " + json.dumps([s for s in sends if since is None
                                               or s[0] >= since]))
                elif cmd == "SEEN":
                    since = float(rest) if rest else None
                    say("SEEN " + json.dumps([e for e in seen if since is None
                                              or e[0] >= since]))
                elif cmd == "CLEAR":
                    sends.clear()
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
    gui_gc.install(app, freeze=True)
    app.exec()
    return 0


# ── the driver ─────────────────────────────────────────────────────────────

# Case G, a press 20 ms after a click: the app saw the press when its first
# record of Up's key-down is this soon after it (a press it missed is first
# seen at the key's auto-repeat, 500 ms or more later).
SEEN_AT_PRESS_MS = 150
UNSEEN_PRESS_GAP = ("the unseen-press gap: a key pressed before the app listens is the "
                    "focused window's; the game drops it at the app's grab and takes it up "
                    "again at its auto-repeat (adopting such keys waits on the user's ruling)")

class XApp(App):
    def sends(self) -> list:
        return json.loads(self.ask("SENDS", "SENDS ")[len("SENDS "):])

    def sends_since(self, t0) -> list:
        return json.loads(self.ask(f"SENDS {t0}", "SENDS ")[len("SENDS "):])

    def seen_since(self, t0) -> list:
        """The key events the app's hooks queued from t0: (t, kind, key)."""
        return json.loads(self.ask(f"SEEN {t0}", "SEEN ")[len("SEEN "):])


class XInput:
    """XTEST on the check's own display, and what it can read of the
    server's state (the input focus, the keys down)."""

    def __init__(self, display_name: str):
        from Xlib import X, XK, display
        from Xlib.ext import xtest
        self.X, self.XK, self.xtest = X, XK, xtest
        self.d = display.Display(display_name)
        self.root = self.d.screen().root
        self.lock = threading.Lock()

    def _kc(self, name: str) -> int:
        kc = self.d.keysym_to_keycode(self.XK.string_to_keysym(name))
        if not kc:
            raise ValueError(f"no keycode for {name!r}")
        return kc

    def key(self, name: str, up: bool) -> float:
        kc = self._kc(name)
        with self.lock:
            t = now()
            self.xtest.fake_input(self.d, self.X.KeyRelease if up else self.X.KeyPress, kc)
            self.d.sync()
        return t

    def tap(self, name: str, hold_ms: float = 60) -> tuple:
        t0 = self.key(name, False)
        time.sleep(hold_ms / 1000)
        return t0, self.key(name, True)

    def hold(self, name: str, ms: float) -> tuple:
        """name down for ms; the server repeats it as for a real keyboard."""
        return self.tap(name, ms)

    def os_down(self, name: str) -> bool:
        kc = self._kc(name)
        with self.lock:
            km = self.d.query_keymap()
        return bool(km[kc >> 3] & (1 << (kc & 7)))

    def under(self, x: int, y: int) -> list:
        """The pointer moved to a screen point: the windows under it, from
        the top-level down (the frame, then the client)."""
        X = self.X
        with self.lock:
            self.xtest.fake_input(self.d, X.MotionNotify, x=x, y=y)
            self.d.sync()
        time.sleep(0.05)
        out, w = [], self.root
        with self.lock:
            while len(out) < 8:
                child = w.query_pointer().child
                if not child:
                    break
                out.append(child.id)
                w = child
        return out

    def where(self, xid: int) -> dict:
        """A window as the server has it: its top-level (the frame) and that
        frame's place in the root's stack (0 the bottom), its origin on the
        root, its size, whether it is mapped, its WM_TRANSIENT_FOR."""
        with self.lock:
            w = self.d.create_resource_object("window", int(xid))
            top = w
            while True:
                parent = top.query_tree().parent
                if not parent or parent.id == self.root.id:
                    break
                top = parent
            stack = [c.id for c in self.root.query_tree().children]
            g = w.get_geometry()
            at = w.translate_coords(self.root, 0, 0)
            attrs = w.get_attributes()
            tf = w.get_wm_transient_for()
        return {"top": hex(top.id), "stack": stack.index(top.id) if top.id in stack else None,
                "of": len(stack), "at": [-at.x, -at.y], "size": [g.width, g.height],
                "mapped": attrs.map_state, "transient_for": hex(tf.id) if tf else None}

    def click(self, x: int, y: int, button: int = 1) -> float:
        """A click at a screen point; button 3 is the right one."""
        X = self.X
        with self.lock:
            self.xtest.fake_input(self.d, X.MotionNotify, x=x, y=y)
            self.d.sync()
        time.sleep(0.03)
        with self.lock:
            t = now()
            self.xtest.fake_input(self.d, X.ButtonPress, button)
            self.d.sync()
        time.sleep(0.05)
        with self.lock:
            self.xtest.fake_input(self.d, X.ButtonRelease, button)
            self.d.sync()
        return t

    def click_with_key(self, x: int, y: int, name: str) -> tuple:
        """A click whose key goes down right after the button (and stays
        down). (button press time, key down time)."""
        X = self.X
        kc = self._kc(name)
        with self.lock:
            self.xtest.fake_input(self.d, X.MotionNotify, x=x, y=y)
            self.d.sync()
        time.sleep(0.03)
        with self.lock:
            t = now()
            self.xtest.fake_input(self.d, X.ButtonPress, 1)
            self.d.sync()
            tk = now()
            self.xtest.fake_input(self.d, X.KeyPress, kc)
            self.d.sync()
        time.sleep(0.05)
        with self.lock:
            self.xtest.fake_input(self.d, X.ButtonRelease, 1)
            self.d.sync()
        return t, tk

    def origin(self, wid: int) -> tuple:
        """The client area's left, top, width, height on the screen."""
        with self.lock:
            w = self.d.create_resource_object("window", wid)
            g = w.get_geometry()
            c = w.translate_coords(self.root, 0, 0)
        return -c.x, -c.y, g.width, g.height

    def title_point(self, wid: int) -> tuple:
        x, y, _w, _h = self.origin(wid)
        return x + 90, y - 8

    def focus_window(self) -> int:
        """The X input focus as a window id (0: none, 1: PointerRoot)."""
        with self.lock:
            f = self.d.get_input_focus().focus
        return f if isinstance(f, int) else f.id

    def has_focus(self, wid: int) -> bool:
        """The input focus is wid or a window inside it."""
        f = self.focus_window()
        if f == wid:
            return True
        if f in (0, 1):
            return False
        try:
            with self.lock:
                w = self.d.create_resource_object("window", f)
                for _ in range(12):
                    tree = w.query_tree()
                    if tree.parent.id in (0, self.root.id):
                        return False
                    if tree.parent.id == wid:
                        return True
                    w = tree.parent
        except Exception:  # noqa: BLE001
            return False
        return False

    def windows_like_game(self) -> list:
        """Every window on the display classed or titled like a game."""
        found = []

        def visit(w):
            try:
                cls = w.get_wm_class() or ()
                name = w.get_wm_name() or ""
                kids = w.query_tree().children
            except Exception:  # noqa: BLE001
                return
            if any(m in str(part) for m in GAME_MARKERS for part in cls) \
                    or any(m in str(name) for m in GAME_MARKERS):
                found.append((hex(w.id), cls, str(name)))
            for k in kids:
                visit(k)
        with self.lock:
            visit(self.root)
        return found


class PlainWindow:
    """A window of the check itself, no game: it records every key and focus
    event it gets, the app's sends included (a sent event goes to the
    window's creator, this connection)."""

    TITLE = "stand-in check: plain window"

    def __init__(self, display_name: str, x: int, y: int, w: int = 420, h: int = 150):
        from Xlib import X, XK, display
        self.X = X
        self.names = {v: k[3:] for k, v in vars(XK).items()
                      if k.startswith("XK_") and isinstance(v, int)}
        self.d = display.Display(display_name)
        scr = self.d.screen()
        self.win = scr.root.create_window(
            x, y, w, h, 0, scr.root_depth, background_pixel=scr.white_pixel,
            event_mask=X.KeyPressMask | X.KeyReleaseMask | X.FocusChangeMask)
        self.win.set_wm_name(self.TITLE)
        self.win.set_wm_class("standin-check", "StandinCheck")
        self.win.map()
        self.d.sync()
        self.wid = self.win.id
        self.events: list = []
        self._stop = threading.Event()
        self._th = threading.Thread(target=self._run, daemon=True)
        self._th.start()

    def _run(self):
        import select
        X = self.X
        kinds = {X.KeyPress: "KeyPress", X.KeyRelease: "KeyRelease",
                 X.FocusIn: "FocusIn", X.FocusOut: "FocusOut"}
        while not self._stop.is_set():
            select.select([self.d], [], [], 0.05)
            try:
                n = self.d.pending_events()
                for _ in range(n):
                    ev = self.d.next_event()
                    kind = kinds.get(ev.type)
                    if kind is None:
                        continue
                    rec = {"t": now(), "e": kind, "sent": bool(ev.send_event)}
                    if ev.type in (X.KeyPress, X.KeyRelease):
                        rec["ks"] = self.names.get(self.d.keycode_to_keysym(ev.detail, 0))
                    self.events.append(rec)
            except Exception:  # noqa: BLE001
                if not self._stop.is_set():
                    raise

    def since(self, t0, ks=None) -> list:
        return [e for e in list(self.events) if e["t"] >= t0 and "ks" in e
                and (ks is None or e["ks"] == ks)]

    def close(self):
        self._stop.set()
        self._th.join(timeout=2)
        try:
            self.win.destroy()
            self.d.close()
        except Exception:  # noqa: BLE001
            pass


class OtherClient:
    """Another client on the display that takes the whole keyboard and lets
    it go, as an open menu or a screenshot tool does."""

    STATUS = {0: "GrabSuccess", 1: "AlreadyGrabbed", 2: "GrabInvalidTime",
              3: "GrabNotViewable", 4: "GrabFrozen"}

    def __init__(self, display_name: str):
        from Xlib import X, display
        self.X = X
        self.d = display.Display(display_name)
        self.root = self.d.screen().root

    def grab(self) -> str:
        X = self.X
        st = self.root.grab_keyboard(False, X.GrabModeAsync, X.GrabModeAsync, X.CurrentTime)
        self.d.sync()
        return self.STATUS.get(st, str(st))

    def release(self) -> float:
        t = now()
        self.d.ungrab_keyboard(self.X.CurrentTime)
        self.d.sync()
        return t

    def close(self):
        try:
            self.d.close()
        except Exception:  # noqa: BLE001
            pass


def xkeys(recs, ks=None, e=None) -> list:
    """Keys the server delivered to the window natively (the xev records)."""
    return [r for r in recs if r["k"] == "xev" and r["e"] in ("KeyPress", "KeyRelease")
            and (ks is None or r.get("ks") == ks) and (e is None or r["e"] == e)]


def xfocus(recs) -> list:
    return [(r["e"], r["mode"], r["detail"]) for r in recs
            if r["k"] == "xev" and r["e"] in ("FocusIn", "FocusOut")]


def timeline(sd: Standin, t0, t1) -> str:
    """What a stand-in's engine and window saw from t0 to t1, in ms after t0:
    focus events with their mode, forward on/off, native Up."""
    out = []
    for r in sd.records(t0 - 1, t1):
        if r["k"] == "xev" and r["e"] in ("FocusIn", "FocusOut"):
            out.append(f"{round(r['t'] - t0)} {r['e']}({r['mode']})")
        elif r["k"] == "input" and r["name"] == "forward":
            out.append(f"{round(r['t'] - t0)} forward {'on' if r['on'] else 'off'}")
        elif r["k"] == "fg" and not r["on"] and r.get("held"):
            out.append(f"{round(r['t'] - t0)} engine dropped {r['held']}")
    native = [r for r in xkeys(sd.records(t0 - 1, t1), "Up", "KeyPress")]
    if native:
        out.append(f"native Up presses {len(native)} from {round(native[0]['t'] - t0)}")
    return "; ".join(out)


class Run:
    def __init__(self, c: Check, x: XInput, app: XApp, display: str, args):
        self.c, self.x, self.app, self.display, self.args = c, x, app, display, args
        self.sds: list[Standin] = []
        self.timing: list = []

    def settle(self, s=0.5):
        time.sleep(s)

    def _focus_title(self, wid: int, limit=1.5) -> bool:
        """A click on wid's title bar; True once the input focus is there."""
        self.x.click(*self.x.title_point(wid))
        end = time.monotonic() + limit
        while time.monotonic() < end:
            if self.x.has_focus(wid):
                return True
            time.sleep(0.01)
        return False

    def focus(self, sd: Standin) -> bool:
        if not self.x.has_focus(sd.hwnd) and not self._focus_title(sd.hwnd):
            return False
        end = time.monotonic() + 8
        while time.monotonic() < end:
            st = self.app.status()
            if str(st["active"]) == str(sd.hwnd) and st["strict"] and st["grabbed"]:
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

    def _app_keys(self, sd: Standin, t0, t1, ks="Up", sends=None) -> tuple:
        """The app's key-downs and key-ups of ks to a stand-in, by time."""
        sends = self.app.sends() if sends is None else sends
        mine = [s for s in sends if s[1] == sd.hwnd and s[3] == ks and t0 <= s[0] <= t1]
        return ([s for s in mine if s[2] == "down"], [s for s in mine if s[2] == "up"])

    def timing_for(self, label, sd: Standin, t_down, t_up, sends, ks="Up"):
        recs = sd.records(t_down - 5, t_up + 1500)
        mine = [s for s in sends if s[1] == sd.hwnd and s[3] == ks]
        send_down = next((s[0] for s in mine if s[2] == "down" and s[0] >= t_down - 1), None)
        send_up = next((s[0] for s in mine if s[2] == "up" and s[0] >= t_up - 1), None)
        move = next((r["t"] for r in recs if r["k"] == "pose" and r["t"] >= t_down), None)
        stop = next((r["t"] for r in recs if r["k"] == "speeds" and r["speed"] == 0
                     and r["t"] >= t_up), None)

        def d(a, b):
            return None if a is None or b is None else round(b - a, 1)
        row = {"case": label, "window": f"stand-in {sd.n}", "fps": fps(sd.records(t_down, t_up)),
               "press_to_move": d(t_down, move), "press_app": d(t_down, send_down),
               "press_engine": d(send_down, move),
               "release_to_stop": d(t_up, stop), "release_app": d(t_up, send_up),
               "release_engine": d(send_up, stop)}
        self.timing.append(row)
        return row

    # F / B: keys in the focused and the background window
    def keys_case(self, tag: str, focused: Standin, others: list):
        c, x = self.c, self.x
        everyone = [focused] + others
        self.app.ask("CLEAR", "CLEARED")
        self.settle(0.3)
        t0, t1 = x.hold("Up", 1000)
        self.settle(0.8)
        sends = self.app.sends()
        for sd in everyone:
            recs = sd.records(t0 - 1, t1 + 700)
            role = "focused" if sd is focused else "background"
            dist = walked(sd, t0 - 1, t1 + 700)
            native = xkeys(recs, "Up")
            c.ok(f"[{tag}] Up held 1 s with the server's auto-repeat: the {role} box walks "
                 f"about 16 once, no stutter, and no Up reaches it natively",
                 inputs(recs, "forward") == [True, False] and speeds(recs) == [16.0, 0.0]
                 and 14.0 <= dist <= 18.0 and not native,
                 f"walked {dist}, forward {inputs(recs, 'forward')}, speeds {speeds(recs)}, "
                 f"engine downs {count(recs, 'down', 'arrow_up')} repeats "
                 f"{count(recs, 'repeat', 'arrow_up')} ups {count(recs, 'up', 'arrow_up')}, "
                 f"native {[r['e'] for r in native]}, app sends "
                 f"{[(s[2], round(s[0] - t0)) for s in sends if s[1] == sd.hwnd]}", short(recs))
            self.timing_for(f"{tag} Up", sd, t0, t1, sends)
        for name, engine, bound in (("t", "t", "tasks"), ("x", "x", "unbound")):
            t0, t1 = x.tap(name)
            self.settle(0.5)
            for sd in everyone:
                recs = sd.records(t0 - 1, t1 + 400)
                role = "focused" if sd is focused else "background"
                n_down, n_up = count(recs, "down", engine), count(recs, "up", engine)
                detail = (f"engine {buttons(recs)}, chars "
                          f"{[r['c'] for r in recs if r['k'] == 'char']}, native "
                          f"{[(r['e'], r['ks']) for r in xkeys(recs)]}")
                if bound == "unbound" and sd is not focused:
                    c.info(f"[{tag}] letter {name} ({bound}) in the {role} window", detail)
                    continue
                c.ok(f"[{tag}] letter {name} ({bound}) reaches the {role} window once",
                     n_down == 1 and n_up == 1, detail, short(recs))
        for name, generic in (("Control_R", "control"), ("Shift_R", "shift"), ("Alt_R", "alt")):
            t0, t1 = x.tap(name, 120)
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
                     good, f"engine {buttons(recs)}{extra}, native "
                     f"{[(r['e'], r['ks']) for r in xkeys(recs)]}", short(recs))
        t0, t1 = x.tap("KP_8")
        self.settle(0.5)
        for sd in everyone:
            recs = sd.records(t0 - 1, t1 + 400)
            role = "focused" if sd is focused else "background"
            c.info(f"[{tag}] numpad 8 (unbound) in the {role} window",
                   f"engine {buttons(recs)}, chars {[r['c'] for r in recs if r['k'] == 'char']}, "
                   f"native {[(r['e'], r['ks']) for r in xkeys(recs)]}")
        for sd in everyone:
            c.ok(f"[{tag}] nothing is left held in stand-in {sd.n}", not held_now(sd),
                 f"still down: {held_now(sd)}")

    # K: keysets
    def keyset_case(self, a: Standin, b: Standin):
        c, x = self.c, self.x
        self.app.ask(f"KEYSET {b.hwnd} WASD", "DONE KEYSET")
        self.settle(0.6)
        st = self.app.status()
        c.info("[K] stand-in 2 on the WASD keyset", f"toons {st['toons']}")
        t0, t1 = x.hold("w", 600)
        self.settle(0.6)
        da, db = walked(a, t0 - 1, t1 + 500), walked(b, t0 - 1, t1 + 500)
        c.ok("[K] w moves the background toon on WASD and not the focused one on Default",
             db > 7 and da < 0.5, f"focused walked {da}, background walked {db}; background "
             f"engine {buttons(b.records(t0 - 1, t1 + 500))}, focused engine "
             f"{buttons(a.records(t0 - 1, t1 + 500))}")
        t0, t1 = x.hold("Up", 600)
        self.settle(0.6)
        da, db = walked(a, t0 - 1, t1 + 500), walked(b, t0 - 1, t1 + 500)
        c.ok("[K] Up moves the focused toon on Default and not the background one on WASD",
             da > 7 and db < 0.5, f"focused walked {da}, background walked {db}")
        t0, t1 = x.tap("space", 120)
        self.settle(0.9)
        rb, ra = b.records(t0 - 1, t1 + 800), a.records(t0 - 1, t1 + 800)
        sends = self.app.sends()
        c.ok("[K] space (WASD's jump) reaches the background window as the game's jump, "
             "control, and it jumps",
             count(rb, "down", "control") == 1 and count(rb, "up", "control") == 1
             and jumped(rb) >= 1,
             f"background engine {buttons(rb)}, app sends to it "
             f"{[(s[2], s[3]) for s in sends if s[1] == b.hwnd and s[0] >= t0 - 1]}; "
             f"focused engine {buttons(ra)}", short(rb))
        self.app.ask(f"KEYSET {b.hwnd} Default", "DONE KEYSET")
        self.settle(0.6)

    # C: the focus moves while a key is held
    def _hold_across(self, target_wid: int, name="Up", before=0.5, after=0.9) -> tuple:
        """name goes down; the focus moves to target_wid (a title-bar click)
        `before` s later; the key comes up `after` s after the move (the
        server repeats it meanwhile). (t0, t_move, t1, moved)."""
        x = self.x
        t0 = x.key(name, False)
        time.sleep(before)
        t_move = now()
        moved = self._focus_title(target_wid)
        left = t_move + after * 1000 - now()
        if left > 0:
            time.sleep(left / 1000)
        t1 = x.key(name, True)
        self.settle(0.8)
        return t0, t_move, t1, moved

    def focus_change_case(self, a: Standin, b: Standin):
        c = self.c
        t0, tm, t1, moved = self._hold_across(b.hwnd, before=0.5, after=0.5)
        self.settle(0.2)
        c.info("[C] the input focus after the click",
               f"{hex(self.x.focus_window())} (stand-in 2 is {hex(b.hwnd)}, moved {moved})")
        sends = self.app.sends()
        for sd in (a, b):
            recs = sd.records(t0 - 1, t1 + 900)
            role = "was focused" if sd is a else "took the focus"
            fw = inputs(recs, "forward")
            sp = speeds(recs)
            c.ok(f"[C] Up held, focus moved to the other window, then released: the box that "
                 f"{role} ends stopped with nothing held",
                 (not fw or fw[-1] is False) and (not sp or sp[-1] == 0.0) and not held_now(sd),
                 f"forward {fw}, speeds {sp}, walked {walked(sd, t0 - 1, t1 + 900)}, "
                 f"focus {xfocus(recs)}, engine {buttons(recs)}, native "
                 f"{[(r['e'], r['ks']) for r in xkeys(recs)]}", short(recs))
        recs = a.records(t0 - 1, t1 + 900)
        fwd = [(r["t"], r["on"]) for r in recs if r["k"] == "input" and r["name"] == "forward"]
        off = next((t for t, on in fwd if not on), None)
        lost = next((r["t"] for r in recs if r["k"] == "xev" and r["e"] == "FocusOut"
                     and r["t"] >= tm), None)
        back = next((t for t, on in fwd if on and off is not None and t > off), None)
        last_off = next((t for t, on in reversed(fwd) if not on), None)
        downs, ups = self._app_keys(a, t0 - 1, t1 + 900, sends=sends)
        c.ok(f"[C] the box that lost the focus keeps walking until the key is released (it is "
             f"still held, and that toon now takes the keys in the background): its engine "
             f"drops the key with the focus and the app presses it again within "
             f"{REPRESS_GAP_MS} ms",
             off is not None and back is not None and back - off <= REPRESS_GAP_MS
             and last_off is not None and last_off >= t1 - 5
             and sum(1 for _, on in fwd if not on) == 2,
             f"forward {[(round(t - t0), on) for t, on in fwd]} (ms after the press), "
             f"FocusOut at {None if lost is None else round(lost - t0)} ms, the click at "
             f"{round(tm - t0)} ms, the release at {round(t1 - t0)} ms; app key-downs "
             f"{[round(s[0] - t0) for s in downs]} key-ups {[round(s[0] - t0) for s in ups]}; "
             f"focus {xfocus(recs)}")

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
        c.ok(f"[C] ({case}) {label} "
             f"{'keeps walking until the release' if keeps else 'stays still after the move'}, "
             f"ends stopped, {'one key-up' if pressed else 'no key-up'} from the app",
             moving and stopped and len(ups) == (1 if pressed else 0),
             f"walked {after} from the move to the release; app key-downs at "
             f"{[round(s[0] - t0) for s in downs]} ms, key-ups at "
             f"{[round(s[0] - t0) for s in ups]} ms; the move at {round(t_move - t0)} ms, the "
             f"release at {round(t1 - t0)} ms; engine {buttons(recs)}; native Up "
             f"{[(r['e'], round(r['t'] - t0)) for r in xkeys(recs, 'Up')][:12]}; focus "
             f"{xfocus(recs)}; still held {held_now(sd)}")

    X1 = ("X11 by design (finding X1): once the app lets the keyboard go, the server "
          "repeats a key still held into the window that has the focus, as with no app "
          "running; holding them back would keep the whole keyboard from another "
          "application. On Windows the hook keeps the key's disposition and swallows them")

    def _passthru_gained(self, sd: Standin, t0, tm, t1):
        """The passthru window that gained the focus while Up was held: the
        app sends it nothing and it ends stopped (checked); the server's
        repeats of the held key reach it natively (X1, INFO)."""
        c = self.c
        downs, ups = self._app_keys(sd, t0 - 1, t1 + 700)
        recs = sd.records(tm, t1 + 700)
        sp = speeds(recs)
        got = xkeys(recs, "Up")
        c.ok("[C] (to passthru) the passthru window that gained it gets nothing from the app "
             "and ends stopped",
             not downs and not ups and (not sp or sp[-1] == 0.0)
             and "arrow_up" not in held_now(sd),
             f"app key-downs {[round(s[0] - t0) for s in downs]}, key-ups "
             f"{[round(s[0] - t0) for s in ups]} ms; last speed {sp[-1] if sp else None}; "
             f"still held {held_now(sd)}")
        c.info("[C] (to passthru) the passthru window that gained it: the held Up's repeats "
               "(" + self.X1 + ")",
               f"walked {walked(sd, tm + 500, t1)} from the move to the release; "
               f"{len(got)} native: {[(r['e'], round(r['t'] - tm)) for r in got][:8]} "
               f"(ms after the move)")

    def _plain_after_ungrab(self, case: str, plain: "PlainWindow", tm, released_there: bool):
        """The plain window that gained the focus while Up was held: the
        server's repeats reach it (X1, INFO), the app sends it nothing, and
        when Up comes up while it has the focus it gets the release, so
        nothing is left down in it. (When the focus leaves it first, it gets
        a FocusOut and no release, as with no app running.)"""
        c = self.c
        got = plain.since(tm, "Up")
        native = [e for e in got if not e["sent"]]
        c.ok(f"[C] ({case}) nothing from the app reaches the plain window"
             + (", and Up is not left down in it" if released_there else ""),
             not [e for e in got if e["sent"]]
             and (not released_there or not native or native[-1]["e"] == "KeyRelease"),
             f"{len(got)}, the last {got[-1]['e'] if got else None}; sent by a client "
             f"{sum(1 for e in got if e['sent'])}")
        c.info(f"[C] ({case}) the plain window gets the held Up's repeats (" + self.X1 + ")",
               f"{len(got)}: {[(e['e'], e['sent'], round(e['t'] - tm)) for e in got][:8]}"
               f" (ms after the move)")

    def focus_move_cases(self, a: Standin, b: Standin):
        c, app, x = self.c, self.app, self.x
        plain = PlainWindow(self.display, *PLAIN_AT)
        try:
            self.settle(0.5)
            # keyset A -> keyset B (b on WASD does not take Up)
            app.ask(f"KEYSET {b.hwnd} WASD", "DONE KEYSET")
            self.settle(0.6)
            if c.ok("[C] (to another keyset) stand-in 1 has the focus", self.focus(a)):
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
            if c.ok("[C] (to passthru) stand-in 1 has the focus", self.focus(a)):
                t0, tm, t1, moved = self._hold_across(b.hwnd)
                if c.ok("[C] (to passthru) the focus moved", moved):
                    self._window_verdict("to passthru", "the keyset window that lost the focus",
                                         a, t0, tm, t1, keeps=True, pressed=True)
                    self._passthru_gained(b, t0, tm, t1)
            app.ask(f"PASSTHRU {b.hwnd} 0", "DONE PASSTHRU")
            # passthru -> keyset: the passthru toon stops, the keyset toon keeps walking
            app.ask(f"PASSTHRU {a.hwnd} 1", "DONE PASSTHRU")
            self.settle(0.6)
            if c.ok("[C] (from passthru) stand-in 1 (passthru) has the focus",
                    x.has_focus(a.hwnd) or self._focus_title(a.hwnd)):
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
            if c.ok("[C] (to a plain window) stand-in 1 has the focus", self.focus(a)):
                t0, tm, t1, moved = self._hold_across(plain.wid)
                if c.ok("[C] (to a plain window) the focus moved", moved):
                    sends = app.sends()
                    for label, sd in (("stand-in 1", a), ("stand-in 2", b)):
                        downs, ups = self._app_keys(sd, t0 - 1, t1 + 700, sends=sends)
                        recs = sd.records(t0 - 1, t1 + 700)
                        off = next((r["t"] for r in recs if r["k"] == "input"
                                    and r["name"] == "forward" and r["on"] is False
                                    and r["t"] >= tm), None)
                        c.ok(f"[C] (to a plain window) {label} stops at the move and gets one "
                             f"key-up from the app",
                             off is not None and off - tm < 600 and len(ups) == 1
                             and walked(sd, tm + 600, t1) < 0.5,
                             f"forward {inputs(recs, 'forward')}; stopped "
                             f"{None if off is None else round(off - tm)} ms after the move; "
                             f"app key-ups {len(ups)}; walked {walked(sd, tm + 600, t1)} after")
                    self._plain_after_ungrab("to a plain window", plain, tm, True)
            # game -> non-game -> the same game, the key still down
            if c.ok("[C] (there and back) stand-in 1 has the focus", self.focus(a)):
                t0 = x.key("Up", False)
                time.sleep(0.5)
                t_out = now()
                out = self._focus_title(plain.wid)
                time.sleep(max(0.0, (t_out + 600 - now()) / 1000))
                t_back = now()
                back = self._focus_title(a.hwnd)
                time.sleep(max(0.0, (t_back + 900 - now()) / 1000))
                t1 = x.key("Up", True)
                self.settle(0.8)
                if c.ok("[C] (there and back) the focus went to the plain window and back",
                        out and back, f"focus {hex(x.focus_window())}"):
                    sends = app.sends()
                    for label, sd in (("stand-in 1 (focused again)", a), ("stand-in 2", b)):
                        downs, ups = self._app_keys(sd, t0 - 1, t1 + 700, sends=sends)
                        again = [s for s in downs if s[0] >= t_out]
                        late = walked(sd, t_back + 500, t1)
                        recs = sd.records(t_back, t1 + 700)
                        c.ok(f"[C] (there and back, Up still down) {label} is not pressed again, "
                             f"does not walk after the return and got one key-up from the app",
                             not again and len(ups) == 1 and late < 0.5
                             and "arrow_up" not in held_now(sd),
                             f"app key-downs after the first move "
                             f"{[round(s[0] - t0) for s in again]}, key-ups "
                             f"{[round(s[0] - t0) for s in ups]} ms (out at {round(t_out - t0)}, "
                             f"back at {round(t_back - t0)}, release at {round(t1 - t0)}); walked "
                             f"{late} after the return; native Up after the return "
                             f"{len(xkeys(recs, 'Up'))}; engine {buttons(recs)}")
                    self._plain_after_ungrab("there and back", plain, t_out, False)
                    c.ok("[C] (there and back) the server does not hold Up at the end",
                         not x.os_down("Up"))
            # non-game -> game with the key still down: the app presses no toon
            if c.ok("[C] (from a plain window) the plain window has the focus",
                    self._focus_title(plain.wid)):
                time.sleep(0.4)
                t0, tm, t1, moved = self._hold_across(a.hwnd)
                if c.ok("[C] (from a plain window) the focus moved to stand-in 1", moved):
                    sends = app.sends()
                    for label, sd in (("stand-in 1 (gained the focus)", a), ("stand-in 2", b)):
                        downs, ups = self._app_keys(sd, t0 - 1, t1 + 700, sends=sends)
                        recs = sd.records(tm, t1 + 700)
                        detail = (f"app key-downs {[round(s[0] - tm) for s in downs]} key-ups "
                                  f"{[round(s[0] - tm) for s in ups]} (ms after the move); walked "
                                  f"{walked(sd, tm, t1 + 300)}; engine "
                                  f"{[(r['k'], r['b'], round(r['t'] - tm)) for r in recs if r['k'] in ('down', 'up')][:12]}"
                                  f"; native Up {len(xkeys(recs, 'Up'))}")
                        if sd is a:
                            c.ok(f"[C] (from a plain window, Up still down) {label}: the app "
                                 f"sends it nothing, and it ends stopped",
                                 not downs and not ups and "arrow_up" not in held_now(sd),
                                 detail)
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
        focus only after that window's FocusOut: across `trials` moves, the
        app's key-downs it got before its FocusOut (lost to the engine's
        drop) must be none."""
        c, app = self.c, self.app
        early, pressed, made, drained, gaps, stopped = 0, 0, 0, [], [], []
        mark = len(app.all)
        frm, to = a, b
        for i in range(trials):
            if not self.x.has_focus(frm.hwnd) and not self._focus_title(frm.hwnd):
                continue
            time.sleep(0.3)
            t0, tm, t1, moved = self._hold_across(to.hwnd, before=0.4, after=0.5)
            if moved:
                made += 1
            recs = frm.records(tm - 1, t1 + 300)
            lost = next((r["t"] for r in recs if r["k"] == "xev" and r["e"] == "FocusOut"), None)
            sends = app.sends()
            downs, _ = self._app_keys(frm, tm - 1, t1, sends=sends)
            # Drained: the app released a stand-in before the key was up.
            if any(self._app_keys(sd, tm - 1, t1 - 5, sends=sends)[1] for sd in (a, b)):
                drained.append(i + 1)
            if downs:
                pressed += 1
                if lost is None or downs[0][0] < lost:
                    early += 1
                else:
                    gaps.append(round(downs[0][0] - lost, 1))
            if walked(frm, tm + 400, t1) < 1.0:
                stopped.append(i + 1)
            frm, to = to, frm
        nobody = [ln for ln in app.all[mark:] if "no window has the focus" in str(ln)]
        c.ok(f"[C] order: in {trials} moves the window that lost the focus was pressed again "
             f"after its FocusOut every time, never before, and kept walking",
             early == 0 and made >= trials - 1 and pressed == made and not stopped,
             f"moves made {made}, pressed again {pressed}, pressed before the FocusOut {early}; "
             f"FocusOut to the press: {sorted(gaps)} ms; moves where it stopped walking "
             f"{stopped}")
        c.ok("[C] order: no move between the two games drained a held key, and the app never "
             "saw no window with the focus",
             not drained and not nobody, f"drained moves {drained}; app lines {nobody[:4]}")

    # G: the app's own keyboard grab (X11 only)
    @staticmethod
    def _sent(sends, sd: Standin, t0, ks="Up") -> list:
        return [(s[2], round(s[0] - t0)) for s in sends
                if s[1] == sd.hwnd and s[3] == ks and s[0] >= t0 - 1]

    @staticmethod
    def _offs(sd: Standin, t0, t1) -> list:
        """Times the walker's forward went off between t0 and t1."""
        return [r["t"] for r in sd.records(t0, t1)
                if r["k"] == "input" and r["name"] == "forward" and r["on"] is False]

    @staticmethod
    def _stops(sd: Standin, t0, t1) -> list:
        """(off, on) for each stop of the walker's forward between t0 and t1;
        on is None when it did not come back on before t1."""
        out = []
        for r in sd.records(t0, t1):
            if r["k"] == "input" and r["name"] == "forward":
                if r["on"] is False:
                    out.append([r["t"], None])
                elif out and out[-1][1] is None:
                    out[-1][1] = r["t"]
        return [tuple(x) for x in out]

    @staticmethod
    def _focus_out_grab(sd: Standin, t0, t1):
        """When the window's FocusOut(Grab) came between t0 and t1, or None."""
        for r in sd.records(t0, t1):
            if r["k"] == "xev" and r["e"] == "FocusOut" and r.get("mode") == "Grab":
                return r["t"]
        return None

    @staticmethod
    def _ends_stopped(sd: Standin, t0, t1) -> bool:
        sp = speeds(sd.records(t0, t1))
        return (not sp or sp[-1] == 0.0) and "arrow_up" not in held_now(sd)

    def _type_chat(self, word: str) -> float:
        """Enter opens the focused game's chat line; word is typed into it."""
        t = self.x.tap("Return")[0]
        time.sleep(0.3)
        for ch in word:
            self.x.tap(ch, 50)
            time.sleep(0.12)
        time.sleep(0.2)
        return t

    def grab_cases(self, a: Standin, b: Standin):
        c, x, app = self.c, self.x, self.app
        # 1. chat closes while Up is held: the app takes the keyboard back
        if c.ok("[G] (chat closes, Up held) stand-in 1 has the focus", self.focus(a)):
            t_open = self._type_chat("hi")
            t0 = x.key("Up", False)
            time.sleep(0.6)
            t_close = x.tap("Return")[0]
            time.sleep(1.0)
            t1 = x.key("Up", True)
            self.settle(0.8)
            sends = app.sends()
            chat = [(r["state"], r["text"]) for r in a.records(t_open - 1, t1 + 700)
                    if r["k"] == "chat"]
            # One stop is allowed: at the app's grab, the game drops the held
            # key at FocusOut(Grab) and the app presses it again after the
            # grant; when the engine reads its queue between the two, the
            # walk stops for a frame. At most 50 ms, starting within 50 ms of
            # the FocusOut(Grab); any other stop fails the row.
            stops = self._stops(a, t_close, t1 - 5)
            fo = self._focus_out_grab(a, t_close - 5, t1)
            grab_stop = (len(stops) == 1 and fo is not None and stops[0][1] is not None
                         and abs(stops[0][0] - fo) <= 50 and stops[0][1] - stops[0][0] <= 50)
            said_stop = ("no stop" if not stops else "; ".join(
                f"a stop of {'?' if on is None else round(on - off)} ms, from "
                f"{'?' if fo is None else round(off - fo)} ms after the FocusOut(Grab)"
                for off, on in stops))
            c.ok("[G] (chat closes, Up held) the focused toon walks with the chat line open "
                 "and keeps walking from the chat's close to the release (one stop of at most "
                 "50 ms at the app's grab allowed)",
                 chat == [("open", ""), ("sent", "hi")] and walked(a, t0, t_close) > 5
                 and (not stops or grab_stop) and walked(a, t_close + 300, t1) > 8
                 and self._ends_stopped(a, t0, t1 + 700),
                 f"{said_stop}; chat {chat}; walked {walked(a, t0, t_close)} with the line open, "
                 f"{walked(a, t_close + 300, t1)} from 300 ms after the close to the release; "
                 f"from the Up press (the close at {round(t_close - t0)}, the release at "
                 f"{round(t1 - t0)}): {timeline(a, t0, t1 + 700)}; app sends to it "
                 f"{self._sent(sends, a, t0)}")
            c.info("[G] (chat closes, Up held) the background toon",
                   f"walked {walked(b, t0, t_close)} with the line open, "
                   f"{walked(b, t_close, t1)} after the close; {timeline(b, t0, t1 + 700)}; "
                   f"app sends {self._sent(sends, b, t0)}")
        # 2. Enter sends the chat and Up goes down 20 ms later
        if c.ok("[G] (walk right after chat) stand-in 1 has the focus", self.focus(a)):
            self._type_chat("yo")
            t_close = x.tap("Return")[1]
            time.sleep(0.02)
            t0 = x.key("Up", False)
            time.sleep(1.0)
            t1 = x.key("Up", True)
            self.settle(0.8)
            sends = app.sends()
            for sd in (a, b):
                role = "focused" if sd is a else "background"
                dist = walked(sd, t0 - 1, t1 + 700)
                offs = self._offs(sd, t0, t1 - 5)
                c.ok(f"[G] (walk right after chat) Enter sends the chat, Up goes down 20 ms "
                     f"later and is held 1 s: the {role} box walks about 16 without stopping",
                     14.0 <= dist <= 18.0 and not offs and self._ends_stopped(sd, t0, t1 + 700),
                     f"walked {dist}; from the Up press (Enter's release at "
                     f"{round(t_close - t0)}, Up's release at {round(t1 - t0)}): "
                     f"{timeline(sd, t0, t1 + 700)}; app sends {self._sent(sends, sd, t0)}")
        # 3. the focus comes from a plain window by a click on the game's title
        # bar. (a) Up goes down once the app holds the keyboard: the app has
        # every press; must pass. (b) Up goes down 20 ms after the click: when
        # the app starts listening is the window list's poll (every 100 ms),
        # so the row reads which side of it the press fell on, from the app's
        # own record of the keys it saw, and judges that side. A press the app
        # saw is its own from then (the grab takes it over): must pass. A press
        # made before the app listened is the focused window's, which the game
        # drops at the app's grab and takes up again at its first auto-repeat
        # (the unseen-press gap, waiting on the user's ruling): KNOWN.
        plain = PlainWindow(self.display, *PLAIN_AT)
        try:
            self.settle(0.5)
            if c.ok("[G] (walk after a click, the app has the keyboard) the plain window "
                    "has the focus", self._focus_title(plain.wid)):
                time.sleep(0.5)
                tc = x.click(*x.title_point(a.hwnd))
                held, end_t = None, time.monotonic() + 2.0
                while time.monotonic() < end_t:
                    st = app.status()
                    if st["grabbed"] and st["strict"] and str(st["active"]) == str(a.hwnd):
                        held = now()
                        break
                    time.sleep(0.02)
                if c.ok("[G] (walk after a click, the app has the keyboard) the app holds the "
                        "keyboard within 2 s of the click", held is not None,
                        f"click at {round(tc)}"):
                    t0 = x.key("Up", False)
                    time.sleep(1.5)
                    t1 = x.key("Up", True)
                    self.settle(0.8)
                    sends = app.sends()
                    for sd in (a, b):
                        role = "clicked" if sd is a else "background"
                        dist = walked(sd, t0 - 1, t1 + 700)
                        offs = self._offs(sd, t0, t1 - 5)
                        c.ok(f"[G] (walk after a click, the app has the keyboard) Up goes "
                             f"down once the app holds the keyboard and is held 1.5 s: the "
                             f"{role} box walks about 24 without stopping",
                             21.0 <= dist <= 26.0 and not offs
                             and self._ends_stopped(sd, t0, t1 + 700),
                             f"walked {dist}; from the Up press (the click at {round(tc - t0)}, "
                             f"the grab seen at {round(held - t0)}, the release at "
                             f"{round(t1 - t0)}): {timeline(sd, t0, t1 + 700)}; "
                             f"app sends {self._sent(sends, sd, t0)}")
            if c.ok("[G] (walk right after a click into the game) the plain window has the "
                    "focus", self._focus_title(plain.wid)):
                time.sleep(0.5)
                tc = x.click(*x.title_point(a.hwnd))
                time.sleep(0.02)
                t0 = x.key("Up", False)
                time.sleep(1.5)
                t1 = x.key("Up", True)
                self.settle(0.8)
                sends = app.sends()
                ups = [e for e in app.seen_since(t0 - 1) if e[2] == "Up" and e[1] == "keydown"]
                saw = bool(ups) and ups[0][0] - t0 < SEEN_AT_PRESS_MS
                side = ("the app saw the press" if saw else
                        "the press came before the app listened")
                for sd in (a, b):
                    role = "clicked" if sd is a else "background"
                    dist = walked(sd, t0 - 1, t1 + 700)
                    offs = self._offs(sd, t0, t1 - 5)
                    c.ok(f"[G] (walk right after a click into the game, {side}) Up goes down "
                         f"20 ms after a click on stand-in 1's title bar and is held 1.5 s: "
                         f"the {role} box walks about 24 without stopping",
                         21.0 <= dist <= 26.0 and not offs
                         and self._ends_stopped(sd, t0, t1 + 700),
                         f"walked {dist}; the app first saw Up's key-down at "
                         f"{round(ups[0][0] - t0) if ups else None} ms; from the Up press (the "
                         f"click at {round(tc - t0)}, the release at {round(t1 - t0)}): "
                         f"{timeline(sd, t0, t1 + 700)}; app sends {self._sent(sends, sd, t0)}",
                         known="" if saw else UNSEEN_PRESS_GAP)
            # the same with Up going down at the click's button press: inside the
            # time from the game's FocusIn to the app's grab
            if c.ok("[G] (walk with the click into the game) the plain window has the focus",
                    self._focus_title(plain.wid)):
                time.sleep(0.5)
                tc, t0 = x.click_with_key(*x.title_point(a.hwnd), "Up")
                time.sleep(1.5)
                t1 = x.key("Up", True)
                self.settle(0.8)
                sends = app.sends()
                dist = walked(a, t0 - 1, t1 + 700)
                offs = self._offs(a, t0, t1 - 5)
                c.ok("[G] (walk with the click into the game) Up goes down with the click "
                     "on stand-in 1's title bar and is held 1.5 s: the clicked box walks "
                     "about 24 without stopping",
                     21.0 <= dist <= 26.0 and not offs and self._ends_stopped(a, t0, t1 + 700),
                     f"walked {dist}; from the Up press (the release at {round(t1 - t0)}): "
                     f"{timeline(a, t0, t1 + 700)}; app sends {self._sent(sends, a, t0)}")
                dist = walked(b, t0 - 1, t1 + 700)
                got = self._sent(sends, b, t0)
                c.ok("[G] (walk with the click into the game) the same: the background box "
                     "stays still (Up went down before the app had the keyboard, so it is the "
                     "focused window's key alone) and the app sends it nothing",
                     dist < 0.5 and not got and self._ends_stopped(b, t0, t1 + 700),
                     f"walked {dist}; from the Up press (the release at {round(t1 - t0)}): "
                     f"{timeline(b, t0, t1 + 700)}; app sends {got}")
        finally:
            plain.close()
        # 4. another client holds the keyboard when the focus reaches a game;
        # stand-in 1 is on WASD, so whether the app routes its keys shows
        other = OtherClient(self.display)
        plain = PlainWindow(self.display, *PLAIN_AT)
        try:
            app.ask(f"KEYSET {a.hwnd} WASD", "DONE KEYSET")
            self.settle(0.5)
            if c.ok("[G] (grab refused) the plain window has the focus",
                    self._focus_title(plain.wid)):
                time.sleep(0.5)
                c.info("[G] (grab refused) another client takes the keyboard", other.grab())
                mark = len(app.all)
                moved = self._focus_title(a.hwnd)
                time.sleep(1.0)
                st = app.status()
                lines = [ln for ln in app.all[mark:] if "grab_keyboard" in ln]
                c.info("[G] (grab refused) one second after the focus reached stand-in 1 (on "
                       "WASD), the other grab still held",
                       f"focus moved {moved}; app: grabbed {st['grabbed']} grab_ok "
                       f"{st['grab_ok']} strict {st['strict']}; app lines {lines[:3]}")
                t_rel = other.release()
                seen, back_at = [], None
                end_t = time.monotonic() + 3.0
                while time.monotonic() < end_t:
                    st = app.status()
                    state = (st["grabbed"], st["strict"])
                    if not seen or seen[-1][1] != state:
                        seen.append((round(now() - t_rel), state))
                    if st["grabbed"] and st["strict"]:
                        back_at = now()
                        break
                    time.sleep(0.1)
                c.ok("[G] (grab refused) once the other client lets the keyboard go, the app "
                     "takes it within 3 s without a focus change, strict routing on",
                     back_at is not None,
                     f"(ms after the release, (grabbed, strict)): {seen}")
                for key, a_walks, b_walks in (("w", True, False), ("Up", False, True)):
                    t0, t1 = x.hold(key, 1000)
                    self.settle(0.8)
                    sends = app.sends()
                    da, db = walked(a, t0 - 1, t1 + 700), walked(b, t0 - 1, t1 + 700)
                    na = len(xkeys(a.records(t0 - 1, t1 + 700), key, "KeyPress"))
                    want = (f"the focused toon (WASD) {'walks' if a_walks else 'stays still'}, "
                            f"the background toon (Default) "
                            f"{'walks' if b_walks else 'stays still'}")
                    c.ok(f"[G] (grab refused) then {key} held 1 s: {want}",
                         (14.0 <= da <= 18.0 if a_walks else da < 0.5)
                         and (14.0 <= db <= 18.0 if b_walks else db < 0.5),
                         f"focused walked {da} ({na} native {key} presses), background walked "
                         f"{db}; app sends to the focused toon "
                         f"{[(s[2], s[3], round(s[0] - t0)) for s in sends if s[1] == a.hwnd and s[0] >= t0 - 1]}"
                         f", to the background toon "
                         f"{[(s[2], s[3], round(s[0] - t0)) for s in sends if s[1] == b.hwnd and s[0] >= t0 - 1]}")
        finally:
            other.release()
            other.close()
            plain.close()
        app.ask(f"KEYSET {a.hwnd} Default", "DONE KEYSET")
        self.settle(0.5)
        st = app.status()
        c.info("[G] (grab refused) after stand-in 1's keyset changed back to Default",
               f"grabbed {st['grabbed']} strict {st['strict']}")
        self.focus(a)


# ── the display ────────────────────────────────────────────────────────────

def free_display() -> int:
    n = FIRST_DISPLAY
    while os.path.exists(f"/tmp/.X11-unix/X{n}") or os.path.exists(f"/tmp/.X{n}-lock"):
        n += 1
    return n


def missing_modules(env: dict) -> str:
    probe = ("import importlib.util as u, sys; "
             "print(' '.join(m for m in ('panda3d', 'pynput', 'Xlib', 'PySide6') "
             "if u.find_spec(m) is None))")
    r = subprocess.run([sys.executable, "-c", probe], env=env, capture_output=True,
                       text=True, timeout=60)
    return (r.stdout.strip() or r.stderr.strip()[-300:])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--xvfb", action="store_true",
                    help="run on an Xvfb display of its own (the only mode)")
    ap.add_argument("--out", default=None, help="result file (default: beside the logs)")
    ap.add_argument("--only", default="FBKCGUL", help="the cases to run, by letter")
    ap.add_argument("--chat-parts", default=None, help="case U's parts, by letter")
    ap.add_argument("--whisper-parts", default="mfsk", help="case W's parts, by letter")
    ap.add_argument("--chat-click", default="0",
                    help="the app's TTMT_CHAT_CLICK (the click as chat evidence): 0 (off, the "
                         "default), 1 (every feature) or a comma list")
    ap.add_argument("--q-scripts", default="12356", help="case Q's scripts")
    ap.add_argument("--q-api-v6", action="store_true",
                    help="case Q's stand-ins serve their API on ::1 too, as the game does")
    ap.add_argument("--n-scripts", default="123456789", help="case N's scripts, by number")
    ap.add_argument("--whisper-rows", default=None, help="case W's matrix rows (e.g. 0-9)")
    ap.add_argument("--fps", type=int, default=60, help="the stand-ins' frame rate")
    ap.add_argument("--order-moves", type=int, default=10,
                    help="focus moves in C's order case")
    ap.add_argument("--trace", action="store_true",
                    help="the app's input trace to input-trace.log beside the logs")
    ap.add_argument("--role", default=None, help=argparse.SUPPRESS)
    args = ap.parse_args()
    if args.role == "app":
        return role_app()
    if not sys.platform.startswith("linux"):
        print("This check runs on Linux only.")
        return 2
    if not args.xvfb:
        print("This check runs only on a display of its own: pass --xvfb.")
        return 2
    for tool in ("Xvfb", "openbox"):
        if shutil.which(tool) is None:
            print(f"{tool} is not installed.")
            return 2

    work = tempfile.mkdtemp(prefix="ttmt-standin-x11-")
    out = args.out or os.path.join(work, "result.txt")
    logs = os.path.dirname(os.path.abspath(out))
    os.makedirs(logs, exist_ok=True)
    c = Check(out)
    n = free_display()
    display = f":{n}"
    started_from = os.environ.get("DISPLAY", "")
    if not c.ok("the check's display is a new one, never :0 or the one it was started from",
                n != 0 and display != started_from.split(".")[0],
                f"{display} (started from {started_from or 'no display'})"):
        return 1
    tmp = os.path.join(work, "tmp")
    os.makedirs(tmp, exist_ok=True)
    env = {k: v for k, v in os.environ.items()
           if k not in ("XAUTHORITY", "WAYLAND_DISPLAY", "XDG_CURRENT_DESKTOP",
                        "DESKTOP_SESSION", "XDG_SESSION_DESKTOP")}
    env.update(DISPLAY=display, QT_QPA_PLATFORM="xcb", XDG_SESSION_TYPE="x11",
               PYTHONUNBUFFERED="1", TMPDIR=tmp, DBUS_SESSION_BUS_ADDRESS="disabled:",
               PYTHON_KEYRING_BACKEND="keyring.backends.null.Keyring")
    env[XVFB_ENV] = display
    missing = missing_modules(env)
    if not c.ok("panda3d, pynput, python-xlib and PySide6 can be imported", not missing,
                missing):
        return 1
    engine_copy = os.path.join(tmp, "ttmt-standin-engine")
    servers: list = []
    sds: list[Standin] = []
    app = None
    stub = launched = api_cases = None
    try:
        servers.append(subprocess.Popen(
            ["Xvfb", display, "-screen", "0", f"{SCREEN[0]}x{SCREEN[1]}x24", "-nolisten", "tcp"],
            stdout=subprocess.DEVNULL, stderr=open(os.path.join(logs, "xvfb.log"), "w")))
        end = time.monotonic() + 10
        while time.monotonic() < end and not os.path.exists(f"/tmp/.X11-unix/X{n}"):
            time.sleep(0.05)
        time.sleep(0.3)
        x = XInput(display)
        size = (x.d.screen().width_in_pixels, x.d.screen().height_in_pixels)
        if not c.ok("the display is the Xvfb the check started",
                    servers[0].poll() is None and size == SCREEN,
                    f"{display}: Xvfb running {servers[0].poll() is None}, screen {size}"):
            return 1
        games = x.windows_like_game()
        if not c.ok("no window classed or titled like a game is on the display", not games,
                    games or ""):
            return 1
        servers.append(subprocess.Popen(["openbox", "--sm-disable"], env=env,
                                        stdout=subprocess.DEVNULL,
                                        stderr=open(os.path.join(logs, "openbox.log"), "w")))
        time.sleep(1.0)
        sds.append(Standin(1, logs, args.fps, "p3tinydisplay", env=env, origin=ORIGINS[0]))
        ready = sds[0].first("ready")
        c.info("stand-in 1", f"window {hex(sds[0].hwnd)} pid {sds[0].pid} "
               f"{ready and ready['exe']} class {ready and ready['class']!r} panda "
               f"{ready and ready['panda']} pipe {ready and ready['pipe']} x events "
               f"{ready and ready['raw_hook']}")
        cfg = os.path.join(work, "config")
        os.makedirs(cfg, exist_ok=True)
        app_env = dict(env, TTMT_CONFIG_DIR=cfg, TTMT_CHAT_CLICK=args.chat_click)
        if "L" in args.only:
            from standin_launch import LOGIN_URL_ENV, launch_fixture
            stub, accounts = launch_fixture(os.path.join(work, "toons.json"))
            app_env.update({LOGIN_URL_ENV: stub.url, "NO_PROXY": "127.0.0.1,localhost",
                            "no_proxy": "127.0.0.1,localhost"})
        if args.trace:
            app_env.update(TTMT_INPUT_TRACE="1",
                           TTMT_INPUT_TRACE_FILE=os.path.join(logs, "input-trace.log"))
        app = XApp([sys.executable, os.path.abspath(__file__), "--role", "app"], app_env,
                   os.path.join(logs, "app.log"))
        app.expect("APP UP", limit=90)
        c.info("collector", app.expect("[GC] collector on the GUI thread", limit=30))
        keysets = next((ln for ln in app.all if ln.startswith("APP KEYSETS")), "")
        c.info("the app's keysets", keysets[len("APP KEYSETS "):][:400])
        run = Run(c, x, app, display, args)
        run.sds = sds
        st = run.wait_windows(1)
        c.ok("the app takes stand-in 1 for the game (by its process name and window class)",
             str(sds[0].hwnd) in map(str, st.get("windows", [])), json.dumps(st)[:300])
        c.info("the app's start-up stamp", st.get("stamp", ""))
        c.info("the app's click stamp (TTMT_CHAT_CLICK)", st.get("click_stamp", ""))
        if not c.ok("stand-in 1 has the focus, strict routing is on and the app holds the "
                    "keyboard", run.focus(sds[0]), json.dumps(app.status())[:300]):
            return 1
        rec = sds[0].records()
        c.info("stand-in 1's focus events so far", str(xfocus(rec)))
        if "F" in args.only:
            c.log("== F: one stand-in, focused")
            run.keys_case("F", sds[0], [])
        sds.append(Standin(2, logs, args.fps, "p3tinydisplay", env=env, origin=ORIGINS[1]))
        st = run.wait_windows(2)
        c.ok("the app takes stand-in 2 for the game too", len(st.get("windows", [])) == 2,
             json.dumps(st)[:300])
        if not c.ok("stand-in 1 has the focus again", run.focus(sds[0])):
            return 1
        a, b = sds
        if "B" in args.only:
            c.log("== B: two stand-ins, stand-in 2 in the background")
            run.keys_case("B", a, [b])
        if "K" in args.only:
            c.log("== K: keysets")
            run.keyset_case(a, b)
        if "C" in args.only:
            c.log("== C: the focus moves mid-hold")
            run.focus_change_case(a, b)
            run.focus(a)
            run.focus_move_cases(a, b)
        if "G" in args.only:
            c.log("== G: the app's own keyboard grab (X11 only)")
            run.grab_cases(a, b)
        if "U" in args.only:
            c.log("== U: chat, the campaign (scripts/standin_chat.py)")
            from standin_x11_chat import SETTLED, chat_cases
            sds.append(Standin(3, logs, args.fps, "p3tinydisplay", env=env, origin=ORIGINS[2]))
            third = sds[2]
            st = run.wait_windows(3)
            if c.ok("the app takes stand-in 3 for the game too", len(st.get("windows", [])) == 3,
                    json.dumps(st)[:300]) and run.focus(a):
                chat_cases(run, (a, b, third), PlainWindow).run_parts(
                    args.chat_parts if args.chat_parts is not None else SETTLED)
            third.stop()
            sds.remove(third)
            run.sds = sds
            run.wait_windows(2)
            run.focus(a)
        if "W" in args.only:
            c.log("== W: whispers (scripts/standin_whisper.py)")
            from standin_whisper import WhisperCases
            from standin_x11_chat import XChat
            sds.append(Standin(3, logs, args.fps, "p3tinydisplay", env=env, origin=ORIGINS[2]))
            third = sds[2]
            st = run.wait_windows(3)
            if c.ok("the app takes stand-in 3 for the game too", len(st.get("windows", [])) == 3,
                    json.dumps(st)[:300]) and run.focus(a):
                WhisperCases(run, (a, b, third), XChat(run, PlainWindow)).run_whisper(
                    args.whisper_parts, args.whisper_rows)
            third.stop()
            sds.remove(third)
            run.sds = sds
            run.wait_windows(2)
            run.focus(a)
        if "L" in args.only:
            c.log("== L: a stand-in launched through the app's launcher "
                  "(scripts/standin_launch.py)")
            from standin_launch import LaunchCases, engine_vars, write_engine
            from standin_x11_chat import XTypist
            engine = os.path.join(work, "engine")
            write_engine(engine, os.path.join(engine_copy, "TTREngine"), GAME, engine_vars(),
                         ["--size", f"{SIZE[0]}x{SIZE[1]}",
                          "--origin", f"{ORIGINS[2][0]},{ORIGINS[2][1]}", "--log", logs,
                          "--seconds", "600", "--fps", str(args.fps),
                          "--display", "p3tinydisplay",
                          "--api-from", os.path.join(work, "toons.json")])
            launched = LaunchCases(c, app, stub, engine, accounts, logs,
                                   kb=XTypist(x), has_focus=x.has_focus, geometry=x.origin)
            launched.run()
            launched.stop_standins()
        if "A" in args.only:
            c.log("== A: stand-ins that serve the game's local API (scripts/standin_api.py)")
            from standin_api import ApiCases
            line = next((ln for ln in app.all if ln.startswith("APP KEYSETS")), "")
            ids = dict(x.split("=", 1) for x in line.split() if "=" in x)
            api_cases = ApiCases(
                c, app, lambda n, extra, origin: Standin(
                    n, logs, args.fps, "p3tinydisplay", env=env, origin=origin, args=extra),
                {"Default": ids.get("default"), "WASD": ids.get("wasd")})
            api_cases.run()
            api_cases.stop_all()
        if "N" in args.only:
            c.log("== N: game windows come and go (scripts/standin_windows.py)")
            from standin_windows import WindowCases
            for sd in sds:
                sd.stop()                      # N starts from no window
            sds.clear()
            run.sds = sds
            n_cases = WindowCases(
                c, run, x, app, lambda n, extra, origin: Standin(
                    n, logs, args.fps, "p3tinydisplay", env=env, origin=origin, args=extra),
                logs, display)
            try:
                n_cases.run(args.n_scripts)
            finally:
                n_cases.stop_all()
        st = app.status()
        c.ok("nothing left the machine: the app role's tripwire is in place and never fired",
             bool(st["tripwire"]["in_place"]) and not st["tripwire"]["fired"],
             json.dumps(st["tripwire"])[:400])
        if "Q" in args.only:
            c.log("== Q: the app starts, quits and restarts while games are open "
                  "(scripts/standin_restart.py)")
            from standin_restart import RestartCases
            from standin_windows import FrameWatch, XWin
            app.stop()                         # the real app takes over: one app at a time
            app = None
            for sd in sds:
                sd.stop()
            sds.clear()
            run.sds = sds
            try:                               # /proc/self/net: this process's namespace
                with open("/proc/self/net/dev") as f:
                    nets = [ln.split(":")[0].strip() for ln in f.read().splitlines()[2:]]
            except OSError:
                nets = []
            c.info("Q the check's network interfaces", f"{nets} (loopback only when its "
                   "runner started it in a network namespace)")
            q_cases = RestartCases(
                c, x, XWin(x), FrameWatch(display), lambda n, extra, origin: Standin(
                    n, logs, args.fps, "p3tinydisplay", env=env, origin=origin, args=extra),
                logs, work, env, "x11")
            q_cases.api_v6 = args.q_api_v6
            try:
                q_cases.run(args.q_scripts)
            finally:
                q_cases.stop_all()
        if run.timing:
            c.log("== timing (ms; app = the XTEST key to the app's XSendEvent, engine = that "
                  "to the frame that moves or stops the box)")
            for row in run.timing:
                c.log("  " + json.dumps(row))
    finally:
        if api_cases is not None:
            api_cases.stop_all()
        if launched is not None:
            launched.stop_standins()
        if stub is not None:
            stub.stop()
        if app is not None:
            try:
                c.info("the key router's longest gap between two passes (ms)",
                       json.dumps(app.status().get("router")))
            except Exception as e:  # noqa: BLE001
                c.info("the key router's longest gap between two passes", f"not read: {e}")
            app.stop()
        for sd in sds:
            sd.stop()
        time.sleep(0.5)
        for s in reversed(servers):
            s.terminate()                          # these processes only, by their handles
            try:
                s.wait(timeout=5)
            except subprocess.TimeoutExpired:
                s.kill()
        shutil.rmtree(engine_copy, ignore_errors=True)
        c.info("the stand-ins' engine copy removed", f"{engine_copy} exists: "
               f"{os.path.exists(engine_copy)}")
        if os.path.abspath(logs) != os.path.abspath(work):
            shutil.rmtree(work, ignore_errors=True)    # its config and temp folders
        c.log(f"logs: {logs}")
    passed = sum(c.results)
    c.log(f"RESULT {passed} of {len(c.results)} passed"
          + (f"; {len(c.known)} KNOWN not counted" if c.known else ""))
    return 0 if passed == len(c.results) else 1


if __name__ == "__main__":
    sys.exit(main())
