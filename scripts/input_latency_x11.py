"""How long a key takes from the keyboard to the game under strict TTR routing.

A measurement, not a check: it prints numbers and changes nothing.

On X11, with strict keyset separation, the focused toon's keys never reach the
game natively: the movement grabber holds the whole keyboard, pynput (XRecord)
reads every key, InputService.run re-sends it to the game with XSendEvent. This
script times that path with real XTEST keys against a stand-in game window:

  baseline   no TTMT: XTEST key -> the focused window, natively (the floor)
  legacy     TTMT with TTMT_INPUT_LEGACY_TIMING=1 (sleep a tick, hold releases)
  new        TTMT with today's timing (wake on the queue)
  hold       TTMT, keys held with X auto-repeat on: what reaches InputService
             (a tap on its key queue, with XQueryKeymap read at each key-up),
             what the raw X stream carries (XRecord) and what the game gets
  grabber    the bare movement grabber on the CC legacy path (per-key passive
             grabs): what it hands to InputService while a key is held
  nativehold no TTMT, keys held: what an ordinary X client (the stand-in) gets

The stand-in is a plain X window classed "Toontown Rewritten"; its process is
registered as a TTR game the way the launcher registers a game it started, so
the app's own window manager finds it, assigns it a slot and arms strict
routing for it. The app side is the objects the launchpad window builds
(settings, keysets, profiles, WindowManager, ToonSession with its real
InputService, HotkeyWiring with its pynput listener), each in a fresh config
folder. The only instrument inside the app is a timestamp on each put into the
key queue (and, in the hold run, one XQueryKeymap on a key-up).

Times are CLOCK_MONOTONIC in every process. A press or release is timed from
just before the XTEST request is flushed to the moment the stand-in reads the
event off its connection.

    python scripts/input_latency_x11.py --xvfb --out DIR [--n 220] [--modes ...]

On a real desktop, listening only (no XTEST, no TTMT, nothing sent anywhere),
to see what pynput gets while a person holds keys in a game window:

    python scripts/input_latency_x11.py --listen 20

Needs python-xlib and pynput (put pynput on PYTHONPATH if the venv lacks it).
Under --xvfb it runs on a private Xvfb + openbox: no compositor, no XWayland.
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import random
import signal
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
XCB_LIBS = os.path.expanduser(
    "~/.local/share/ttmt-xcb-libs/root/usr/lib/x86_64-linux-gnu")
MODES = ("baseline", "legacy", "new", "hold", "grabber", "nativehold")


def now() -> int:
    return time.monotonic_ns()


# ── the stand-in game, which is also the keyboard ──────────────────────────

def role_game() -> int:
    from Xlib import X, XK, Xatom, display
    from Xlib.ext import record, xtest
    from Xlib.protocol import rq

    rd = display.Display()                  # owns the window: gets its events
    dd = display.Display()                  # the keyboard and the window manager's side
    scr = rd.screen()
    win = scr.root.create_window(
        200, 150, 640, 480, 0, scr.root_depth, X.InputOutput, X.CopyFromParent,
        background_pixel=scr.white_pixel,
        event_mask=(X.KeyPressMask | X.KeyReleaseMask | X.FocusChangeMask
                    | X.StructureNotifyMask))
    win.set_wm_class("Toontown Rewritten", "Toontown Rewritten")
    win.set_wm_name("Toontown Rewritten")
    win.change_property(rd.intern_atom("_NET_WM_PID"), Xatom.CARDINAL, 32, [os.getpid()])
    other = scr.root.create_window(                 # somewhere else to put the focus
        900, 150, 300, 200, 0, scr.root_depth, X.InputOutput, X.CopyFromParent,
        background_pixel=scr.black_pixel)
    other.set_wm_class("other", "Other")
    other.set_wm_name("Other window")
    rd.flush()

    events: list = []                       # (t, kind, keycode, synthetic)
    focus: list = []
    cond = threading.Condition()

    def receive():
        while True:
            ev = rd.next_event()
            t = now()
            if ev.type in (X.KeyPress, X.KeyRelease):
                with cond:
                    events.append((t, "press" if ev.type == X.KeyPress else "release",
                                   ev.detail, bool(ev.send_event)))
                    cond.notify_all()
            elif ev.type in (X.FocusIn, X.FocusOut):
                focus.append((t, "in" if ev.type == X.FocusIn else "out", ev.mode))

    threading.Thread(target=receive, daemon=True).start()
    print(f"GAME pid={os.getpid()} wid={win.id}", flush=True)

    def keycode(name):
        return dd.keysym_to_keycode(XK.string_to_keysym(name))

    def fake(kind, kc):
        xtest.fake_input(dd, X.KeyPress if kind == "press" else X.KeyRelease, kc)
        t = now()
        dd.flush()
        return t

    def wait_for(start, kind, kc, limit=1.0):
        end = time.monotonic() + limit
        with cond:
            while True:
                for e in events[start:]:
                    if e[1] == kind and e[2] == kc:
                        return e
                left = end - time.monotonic()
                if left <= 0:
                    return None
                cond.wait(left)

    def latency(key, n):
        kc = keycode(key)
        out = []
        for _ in range(n):
            time.sleep(random.uniform(0.06, 0.14))
            for kind in ("press", "release"):
                with cond:
                    mark = len(events)
                t0 = fake(kind, kc)
                e = wait_for(mark, kind, kc)
                out.append({"kind": kind, "sent": t0,
                            "got": e[0] if e else None,
                            "synthetic": e[3] if e else None})
                if kind == "press":
                    time.sleep(random.uniform(0.04, 0.15))
        time.sleep(0.3)
        with cond:
            stray = [e for e in events if e[2] == kc]
        return {"events": out, "key": key, "keycode": kc,
                "received_total": len(stray),
                "native_received": sum(1 for e in stray if not e[3])}

    def hold(fwd, left):
        kfwd, kleft = keycode(fwd), keycode(left)
        dd.change_keyboard_control(auto_repeat_mode=X.AutoRepeatModeOn)
        dd.sync()
        repeat_on = bool(dd.get_keyboard_control().global_auto_repeat)
        rec_events: list = []
        ctrl, data = display.Display(), display.Display()
        ctx = ctrl.record_create_context(0, [record.AllClients], [{
            "core_requests": (0, 0), "core_replies": (0, 0),
            "ext_requests": (0, 0, 0, 0), "ext_replies": (0, 0, 0, 0),
            "delivered_events": (0, 0),
            "device_events": (X.KeyPress, X.KeyRelease),
            "errors": (0, 0), "client_started": False, "client_died": False}])
        ctrl.sync()                     # the context must exist before the other connection enables it
        rec_failed: list = []

        def on_record(reply):
            if reply.category != record.FromServer or reply.client_swapped:
                return
            raw = reply.data
            if not raw or raw[0] < 2:
                return
            t = now()
            while len(raw):
                ev, raw = rq.EventField(None).parse_binary_value(raw, data.display, None, None)
                if ev.type in (X.KeyPress, X.KeyRelease):
                    rec_events.append((t, "press" if ev.type == X.KeyPress else "release",
                                       ev.detail, ev.time))

        def record_loop():
            try:
                data.record_enable_context(ctx, on_record)
            except Exception as e:      # noqa: BLE001 - reported with the result
                rec_failed.append(repr(e))

        threading.Thread(target=record_loop, daemon=True).start()
        time.sleep(0.5)
        marks = []

        def act(kind, kc, name):
            marks.append((fake(kind, kc), kind, name))

        with cond:
            first = len(events)
        for _ in range(12):                          # one key held 1.2 s
            act("press", kfwd, fwd); time.sleep(1.2)
            act("release", kfwd, fwd); time.sleep(0.4)
        for _ in range(3):                           # a second key over the first
            act("press", kfwd, fwd); time.sleep(1.0)
            act("press", kleft, left); time.sleep(1.0)
            act("release", kleft, left); time.sleep(0.6)
            act("release", kfwd, fwd); time.sleep(0.5)
        for _ in range(40):                          # taps: real releases
            act("press", kfwd, fwd); time.sleep(random.uniform(0.05, 0.12))
            act("release", kfwd, fwd); time.sleep(random.uniform(0.15, 0.3))
        time.sleep(0.5)
        try:
            ctrl.record_disable_context(ctx)
            ctrl.flush()
        except Exception:
            pass
        with cond:
            got = events[first:]
        return {"repeat_on": repeat_on, "record_failed": rec_failed,
                "keycodes": {fwd: kfwd, left: kleft},
                "marks": marks, "record": rec_events, "game": got}

    def activate(wid):
        from Xlib.protocol import event as xevent
        w = dd.create_resource_object("window", wid)
        msg = xevent.ClientMessage(window=w, client_type=dd.intern_atom("_NET_ACTIVE_WINDOW"),
                                   data=(32, [1, X.CurrentTime, 0, 0, 0]))
        dd.screen().root.send_event(
            msg, event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask)
        w.set_input_focus(X.RevertToParent, X.CurrentTime)
        dd.sync()

    for line in sys.stdin:
        cmd = line.split()
        if not cmd:
            continue
        if cmd[0] == "MAP":
            other.map()
            win.map()
            rd.flush()
            time.sleep(0.5)
            activate(win.id)
            time.sleep(0.3)
            print(f"GAME mapped focus={focus[-1:] if focus else None}", flush=True)
        elif cmd[0] == "REFOCUS":                  # away and back, as a player clicks
            activate(other.id)
            time.sleep(0.5)
            activate(win.id)
            time.sleep(0.5)
            print(f"GAME refocused focus={focus[-1:] if focus else None}", flush=True)
        elif cmd[0] == "LAT":
            print("RESULT " + json.dumps(latency(cmd[1], int(cmd[2]))), flush=True)
        elif cmd[0] == "HOLD":
            print("RESULT " + json.dumps(hold(cmd[1], cmd[2])), flush=True)
        elif cmd[0] == "QUIT":
            break
    return 0


# ── the app: the objects the launchpad window builds, nothing visible ──────

def role_app(game_pid: int, tap_path: str, phys: bool) -> int:
    sys.path.insert(0, ROOT)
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
    probe = None
    if phys:
        from Xlib import XK, display
        probe = display.Display()
        probe_lock = threading.Lock()

        def physically_down(name):
            with probe_lock:
                kc = probe.keysym_to_keycode(XK.string_to_keysym(name))
                km = probe.query_keymap()
                return bool(km[kc >> 3] & (1 << (kc & 7))) if kc else None

    def put(item, block=True, timeout=None):
        if isinstance(item, key_events.ModifierBoundary):
            return base_put(item, block, timeout)
        t = now()
        down = physically_down(item[1]) if (probe is not None and item[0] == "keyup") else None
        tap.append((t, item[0], item[1], down, threading.current_thread().name))
        return base_put(item, block, timeout)

    q.put = put

    wiring = HotkeyWiring(
        window_manager=wm, settings_manager=settings,
        input_service=session.input_service, key_event_queue=q,
        on_action=lambda _a: None, exclude_actions=launchpad_hotkeys.HIDDEN)
    svc = session.input_service
    print("APP UP", flush=True)

    started = time.monotonic()
    state = {"ready": False, "listed": False, "gave_up": False}

    def check():
        g = svc._key_grabber
        ids = wm.get_window_ids()
        if ids and not state["listed"]:
            state["listed"] = True
            print(f"APP LISTED windows={ids} active={wm.get_active_window()} "
                  f"strict={svc._strict_ttr_active()} "
                  f"listening={wiring.hotkey_manager.is_listening}", flush=True)
        ready = bool(
            ids and svc._strict_ttr_active()
            and g is not None and getattr(g, "_route_all", False)
            and getattr(g, "_keyboard_grabbed", False)
            and wiring.hotkey_manager.is_listening)
        if ready and not state["ready"]:
            state["ready"] = True
            idx = svc._get_assignments(svc.get_enabled_toons())[0]
            fwd = keymaps.get_key_for_action("ttr", idx, "forward")
            left = keymaps.get_key_for_action("ttr", idx, "left")
            print(f"APP READY fwd={fwd} left={left} windows={ids} "
                  f"active={wm.get_active_window()} keyset={idx} "
                  f"stamp={svc._timing_stamp()!r} hold_ms={svc._release_hold() * 1000:g}",
                  flush=True)
        elif not ready and not state["ready"] and not state["gave_up"] \
                and time.monotonic() - started > 45:
            print(f"APP NOT-READY windows={ids} active={wm.get_active_window()} "
                  f"strict={svc._strict_ttr_active()} grabber={g!r} "
                  f"route_all={getattr(g, '_route_all', None)} "
                  f"grabbed={getattr(g, '_keyboard_grabbed', None)} "
                  f"listening={wiring.hotkey_manager.is_listening}", flush=True)
            state["gave_up"] = True

    timer = QTimer()
    timer.timeout.connect(check)
    timer.start(100)
    signal.signal(signal.SIGTERM, lambda *_: app.quit())
    app.exec()
    with open(tap_path, "w") as f:
        json.dump(tap, f)
    print("APP DONE", flush=True)
    os._exit(0)


# ── the bare grabber, CC legacy path ───────────────────────────────────────

def role_grabber(tap_path: str) -> int:
    sys.path.insert(0, ROOT)
    from PySide6.QtCore import QCoreApplication
    from utils.x11_movement_grabber import MovementKeyGrabber

    app = QCoreApplication([sys.argv[0]])
    log: list = []
    g = MovementKeyGrabber()

    def arm(epoch):
        # This probe always targets one stand-in with the arrows keyset.
        if g.authorized_epoch != epoch:
            g.authorized_epoch = epoch
            g.install_grabs(canonical_set="arrows")

    def changed(canonical):
        if canonical:
            print(f"GRABBER READY canonical={canonical} grabs={len(g._grabbed)}", flush=True)

    ok = g.prepare(
        on_key=lambda a, k: log.append((now(), a, k, "on_key")),
        should_consume=lambda _k: True,
        on_passthrough=lambda a, k: log.append((now(), a, k, "passthrough")),
        on_grabs_changed=changed, on_heartbeat=arm)
    if not ok:
        print("GRABBER FAILED", flush=True)
        return 2
    signal.signal(signal.SIGTERM, lambda *_: app.quit())
    app.exec()
    g.stop()
    with open(tap_path, "w") as f:
        json.dump(log, f)
    print("GRABBER DONE", flush=True)
    os._exit(0)


# ── listening on a real desktop ────────────────────────────────────────────

def listen(seconds: float) -> int:
    """pynput's stream while a person holds keys, with XQueryKeymap read at
    each release. Sends nothing."""
    from pynput import keyboard
    from Xlib import display

    probe = display.Display()
    lock = threading.Lock()
    log: list = []
    query_ns: list = []

    def keysym(key):
        vk = getattr(key, "vk", None)
        if vk is None and getattr(key, "value", None) is not None:
            vk = getattr(key.value, "vk", None)
        return vk

    def down(key):
        ks = keysym(key)
        if not ks:
            return None
        with lock:
            t = now()
            kc = probe.keysym_to_keycode(ks)
            km = probe.query_keymap()
            query_ns.append(now() - t)
        return bool(km[kc >> 3] & (1 << (kc & 7))) if kc else None

    def on_press(key):
        log.append((now(), "press", str(key), None))

    def on_release(key):
        log.append((now(), "release", str(key), down(key)))

    print(f"listening {seconds:g} s: hold a key (W or an arrow) for 2 s in the game, "
          f"a few times, then tap it a few times", flush=True)
    with keyboard.Listener(on_press=on_press, on_release=on_release):
        time.sleep(seconds)
    t0 = log[0][0] if log else 0
    for t, kind, key, phys in log:
        print(f"  {(t - t0) / 1e6:9.1f} ms  {kind:7s} {key:14s} "
              f"{'' if phys is None else 'XQueryKeymap: ' + ('down' if phys else 'up')}")
    pairs, pair_phys, other_phys = 0, {}, {}
    for i, (t, kind, key, phys) in enumerate(log):
        if kind != "release":
            continue
        nxt = log[i + 1] if i + 1 < len(log) else None
        if nxt and nxt[1] == "press" and nxt[2] == key and nxt[0] - t < 5e6:
            pairs += 1
            pair_phys[str(phys)] = pair_phys.get(str(phys), 0) + 1
        else:
            other_phys[str(phys)] = other_phys.get(str(phys), 0) + 1
    presses = sum(1 for x in log if x[1] == "press")
    releases = sum(1 for x in log if x[1] == "release")
    print(f"SUMMARY {presses} presses, {releases} releases, {pairs} release+press pairs "
          f"(a held key repeating as pairs); XQueryKeymap at a paired release: {pair_phys}, "
          f"at any other release: {other_phys}", flush=True)
    if query_ns:
        q = stats([x / 1e6 for x in query_ns])
        print(f"XQueryKeymap round trip: median {q['median']:.3f} ms, max {q['max']:.3f} ms",
              flush=True)
    return 0


# ── the run ────────────────────────────────────────────────────────────────

class Proc:
    def __init__(self, cmd, env, log_path, stdin=False):
        self.lines: queue.Queue = queue.Queue()
        self.log = open(log_path, "w")
        self.p = subprocess.Popen(cmd, env=env, text=True, bufsize=1,
                                  stdin=subprocess.PIPE if stdin else None,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.p.stdout:
            self.log.write(line)
            self.log.flush()
            self.lines.put(line.rstrip("\n"))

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
        self.p.stdin.write(text + "\n")
        self.p.stdin.flush()

    def stop(self, term=True, limit=15):
        if self.p.poll() is None and term:
            self.p.send_signal(signal.SIGTERM)       # this process only, by its own PID
        try:
            self.p.wait(timeout=limit)
        except subprocess.TimeoutExpired:
            self.p.kill()
            self.p.wait()


def run_mode(mode, env, out, n, trace=False):
    py = sys.executable
    me = os.path.abspath(__file__)
    game = Proc([py, me, "--role", "game"], env, os.path.join(out, f"{mode}-game.log"), stdin=True)
    head = game.expect("GAME pid=")
    pid = int(head.split("pid=")[1].split()[0])
    tap_path = os.path.join(out, f"{mode}-tap.json")
    helper = None
    fwd, left = "Up", "Left"
    if trace:
        env = dict(env, TTMT_INPUT_TRACE="1",
                   TTMT_INPUT_TRACE_FILE=os.path.join(out, f"{mode}-trace.log"))
    try:
        if mode in ("legacy", "new", "hold"):
            cfg = tempfile.mkdtemp(prefix=f"ttmt-i1-{mode}-")
            aenv = dict(env, TTMT_CONFIG_DIR=cfg, HOME=cfg)
            aenv.pop("TTMT_INPUT_LEGACY_TIMING", None)
            if mode == "legacy":
                aenv["TTMT_INPUT_LEGACY_TIMING"] = "1"
            cmd = [py, me, "--role", "app", "--game-pid", str(pid), "--tap", tap_path]
            if mode == "hold":
                cmd.append("--phys")
            helper = Proc(cmd, aenv, os.path.join(out, f"{mode}-app.log"))
            helper.expect("APP UP")
        elif mode == "grabber":
            helper = Proc([py, me, "--role", "grabber", "--tap", tap_path], env,
                          os.path.join(out, f"{mode}-grabber.log"))
            fwd, left = "w", "a"                   # the set an 'arrows' toon's grabber grabs
        game.send("MAP")
        game.expect("GAME mapped")
        info = ""
        if mode in ("legacy", "new", "hold"):
            # The window manager announces a focus before it lists a new
            # window. Routing must arm when the focused game is listed; before
            # that was fixed it armed only once the focus moved away and back.
            # Say which happened, and move the focus if it did not arm.
            listed = helper.expect("APP LISTED")
            print(f"[{mode}] {listed}", flush=True)
            try:
                info = helper.expect("APP READY", limit=5.0, also=("APP NOT-READY",))
                print(f"[{mode}] armed when listed, no focus change", flush=True)
            except RuntimeError:
                print(f"[{mode}] NOT armed 5 s after listing: moving the focus away and back",
                      flush=True)
                game.send("REFOCUS")
                game.expect("GAME refocused")
                info = helper.expect("APP READY", also=("APP NOT-READY",))
            fwd = info.split("fwd=")[1].split()[0]
            left = info.split("left=")[1].split()[0]
        elif mode == "grabber":
            info = helper.expect("GRABBER READY")
        print(f"[{mode}] {info or 'no TTMT running'}", flush=True)
        if mode in ("baseline", "legacy", "new"):
            game.send(f"LAT {fwd} {n}")
        elif mode == "nativehold":
            game.send(f"HOLD {fwd} {left}")
        else:
            game.send(f"HOLD {fwd} {left}")
        result = json.loads(game.expect("RESULT ", limit=600)[len("RESULT "):])
        result["ready"] = info
    finally:
        if helper is not None:
            helper.stop()
        game.send("QUIT") if game.p.poll() is None else None
        game.stop(term=False, limit=5)
    tap = []
    if os.path.exists(tap_path):
        with open(tap_path) as f:
            tap = json.load(f)
    result["tap"] = tap
    with open(os.path.join(out, f"{mode}.json"), "w") as f:
        json.dump(result, f)
    return result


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


def latency_report(mode, r):
    lines = [f"== {mode}: {r['ready'] or 'no TTMT running'}"]
    key = r["key"]
    tap = [t for t in r["tap"] if t[2] == key]
    for kind, action in (("press", "keydown"), ("release", "keyup")):
        evs = [e for e in r["events"] if e["kind"] == kind]
        e2e = [(e["got"] - e["sent"]) / 1e6 for e in evs if e["got"]]
        lines.append(f"  {kind:7s} end to end   {fmt(stats(e2e))}  "
                     f"missed {sum(1 for e in evs if not e['got'])}")
        if tap:
            to_queue, from_queue = [], []
            for e in evs:
                if not e["got"]:
                    continue
                put = next((t[0] for t in tap if t[1] == action and t[0] >= e["sent"]), None)
                if put is None or put > e["got"]:
                    continue
                to_queue.append((put - e["sent"]) / 1e6)
                from_queue.append((e["got"] - put) / 1e6)
            lines.append(f"  {kind:7s}  XTEST->queue {fmt(stats(to_queue))}")
            lines.append(f"  {kind:7s}  queue->game  {fmt(stats(from_queue))}")
    lines.append(f"  events at the game: {r['received_total']} for {key}, "
                 f"{r['native_received']} of them native (strict routing sends none)")
    return "\n".join(lines)


def hold_report(mode, r):
    """What a held key looks like at each layer."""
    kc_by_name = r["keycodes"]
    name_by_kc = {v: k for k, v in kc_by_name.items()}
    marks = r["marks"]
    real_up = [(t, name) for t, kind, name in marks if kind == "release"]
    lines = [f"== {mode}: {r['ready']}", f"  X auto-repeat on: {r['repeat_on']}"]
    if r.get("record_failed"):
        lines.append(f"  RAW X TAP FAILED: {r['record_failed']}")

    # raw X (XRecord): release+press pairs and their server times
    rec = r["record"]
    pairs, same_time, gaps, unpaired = 0, 0, [], 0
    for i, (t, kind, kc, xt) in enumerate(rec):
        if kind != "release":
            continue
        nxt = rec[i + 1] if i + 1 < len(rec) else None
        if nxt and nxt[1] == "press" and nxt[2] == kc and (nxt[0] - t) < 5e6:
            pairs += 1
            same_time += (nxt[3] == xt)
            gaps.append((nxt[0] - t) / 1e3)
        else:
            unpaired += 1
    presses = [x for x in rec if x[1] == "press"]
    lines.append(f"  raw X stream (XRecord): {len(presses)} presses, {pairs} release+press "
                 f"pairs, {same_time} of them at one X server time, "
                 f"{unpaired} releases with no press after them "
                 f"(the driver released {len(real_up)} times)")
    if gaps:
        lines.append(f"    pair halves arrive {min(gaps):.0f}-{max(gaps):.0f} us apart")
    rep_ivals = []
    for a, b in zip(presses, presses[1:]):
        if a[2] == b[2] and 0 < b[0] - a[0] < 200e6:
            rep_ivals.append((b[0] - a[0]) / 1e6)
    if rep_ivals:
        s = stats(rep_ivals)
        lines.append(f"    repeat interval median {s['median']:.1f} ms")

    tap = r["tap"]
    if mode == "nativehold":
        game = r["game"]
        gp, gsame = 0, 0
        for i, e in enumerate(game):
            nxt = game[i + 1] if i + 1 < len(game) else None
            if e[1] == "release" and nxt and nxt[1] == "press" and nxt[2] == e[2] \
                    and nxt[0] - e[0] < 5e6:
                gp += 1
        lines.append(f"  the stand-in (an ordinary X client) got: "
                     f"{sum(1 for e in game if e[1] == 'press')} presses, "
                     f"{sum(1 for e in game if e[1] == 'release')} releases, "
                     f"{gp} release+press pairs (driver: {len(real_up)} releases)")
        return "\n".join(lines)
    if mode == "grabber":
        downs = [t for t in tap if t[1] == "keydown"]
        ups = [t for t in tap if t[1] == "keyup"]
        lines.append(f"  grabber on_key: {len(downs)} keydowns, {len(ups)} keyups "
                     f"(driver: {len(real_up)} releases)")
        # keyups that are not a real release = repeat artefacts that got through
        stray = 0
        for t, action, key, _ in [(x[0], x[1], x[2], x[3]) for x in ups]:
            if not any(0 <= t - m < 50e6 and n == key for m, n in real_up):
                stray += 1
        lines.append(f"    keyups not within 50 ms of a real release: {stray}")
        # how repeats arrive: consecutive keydowns of one key with no keyup between
        run = 0
        last = None
        for x in tap:
            if x[1] == "keydown" and last and last[1] == "keydown" and last[2] == x[2]:
                run += 1
            last = x
        lines.append(f"    keydown followed by another keydown of the same key: {run}")
    else:
        # the app's key queue
        ups = [x for x in tap if x[1] == "keyup"]
        repeat_up, real, odd = [], [], []
        for i, x in enumerate(tap):
            if x[1] != "keyup":
                continue
            nxt = next((y for y in tap[i + 1:] if y[2] == x[2]), None)
            is_real = any(0 <= x[0] - m < 100e6 and n == x[2] for m, n in real_up)
            if nxt and nxt[1] == "keydown" and nxt[0] - x[0] < 5e6 and not is_real:
                repeat_up.append((x, (nxt[0] - x[0]) / 1e3))
            elif is_real:
                real.append(x)
            else:
                odd.append(x)
        lines.append(f"  InputService key queue: {len(tap)} puts, {len(ups)} keyups: "
                     f"{len(repeat_up)} repeat halves, {len(real)} real releases, "
                     f"{len(odd)} other (unpaired, not a real release)")
        if repeat_up:
            g = [d for _, d in repeat_up]
            lines.append(f"    repeat keyup -> its keydown: {min(g):.0f}-{max(g):.0f} us, "
                         f"median {sorted(g)[len(g) // 2]:.0f} us")
        for label, group in (("repeat keyups", [x for x, _ in repeat_up]),
                             ("real releases", real), ("other keyups", odd)):
            if group:
                counts = {}
                for x in group:
                    counts[str(x[3])] = counts.get(str(x[3]), 0) + 1
                lines.append(f"    XQueryKeymap at the put, {label}: {counts}")
        threads = sorted({x[4] for x in tap})
        lines.append(f"    put from threads: {threads}")
        # what the game got
        game = r["game"]
        lines.append(f"  the game got: {sum(1 for e in game if e[1] == 'press')} presses, "
                     f"{sum(1 for e in game if e[1] == 'release')} releases, "
                     f"{sum(1 for e in game if not e[3])} native "
                     f"(driver: {sum(1 for m in marks if m[1] == 'press')} presses, "
                     f"{len(real_up)} releases)")
        # each real release should reach the game once, within 100 ms; any
        # other release there arrived while the key was held: a stutter
        game_ups = [e for e in game if e[1] == "release"]
        matched, once = set(), 0
        for m, n in real_up:
            kc = kc_by_name.get(n)
            hits = [i for i, e in enumerate(game_ups)
                    if e[2] == kc and 0 <= e[0] - m < 100e6]
            matched.update(hits)
            once += (len(hits) == 1)
        lines.append(f"    {once} of {len(real_up)} real releases reached the game exactly "
                     f"once; {len(game_ups) - len(matched)} releases reached it while the "
                     f"key was held (stutters)")
        # per two-key sequence: what reached the queue and the game for the first key
        lines.append("  two keys held (first key held, second pressed over it, released):")
        seq_starts = [i for i, m in enumerate(marks)
                      if m[1] == "press" and i + 1 < len(marks) and marks[i + 1][1] == "press"]
        for i in seq_starts:
            t0, t1 = marks[i][0], marks[i + 3][0]
            first, second = marks[i][2], marks[i + 1][2]
            in_q = [(round((x[0] - t0) / 1e6), x[1], x[2], x[3]) for x in tap
                    if t0 <= x[0] <= t1 + 50e6 and x[2] == first]
            at_game = [(round((e[0] - t0) / 1e6), e[1]) for e in game
                       if t0 <= e[0] <= t1 + 50e6 and e[2] == kc_by_name[first]]
            q_ups = [x for x in in_q if x[1] == "keyup"]
            lines.append(f"    {first} held, {second} over it: queue keyups for {first}: "
                         f"{[(ms, ph) for ms, _, _, ph in q_ups]} (ms from press, phys); "
                         f"game got for {first}: {at_game}")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--xvfb", action="store_true")
    ap.add_argument("--display", default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--n", type=int, default=220)
    ap.add_argument("--modes", default=",".join(MODES))
    ap.add_argument("--trace", action="store_true",
                    help="TTMT_INPUT_TRACE for the app / grabber, into OUT/<mode>-trace.log")
    ap.add_argument("--listen", type=float, default=0,
                    help="listen only, for this many seconds, on the current DISPLAY")
    ap.add_argument("--role", default=None, help=argparse.SUPPRESS)
    ap.add_argument("--game-pid", type=int, default=0, help=argparse.SUPPRESS)
    ap.add_argument("--tap", default=None, help=argparse.SUPPRESS)
    ap.add_argument("--phys", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.listen:
        return listen(a.listen)
    if a.role == "game":
        return role_game()
    if a.role == "app":
        return role_app(a.game_pid, a.tap, a.phys)
    if a.role == "grabber":
        return role_grabber(a.tap)

    out = os.path.abspath(a.out or tempfile.mkdtemp(prefix="input-latency-"))
    os.makedirs(out, exist_ok=True)
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "xcb"
    env["PYTHONUNBUFFERED"] = "1"
    env.pop("QT_SCALE_FACTOR", None)
    if os.path.isdir(XCB_LIBS):
        env["LD_LIBRARY_PATH"] = XCB_LIBS + (
            ":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
    servers = []
    reports = []
    try:
        if a.xvfb:
            display = a.display
            if not display:
                n = 140
                while os.path.exists(f"/tmp/.X11-unix/X{n}") or os.path.exists(f"/tmp/.X{n}-lock"):
                    n += 1
                display = f":{n}"
            env["DISPLAY"] = display
            env.pop("XAUTHORITY", None)
            env.pop("WAYLAND_DISPLAY", None)
            env["XDG_SESSION_TYPE"] = "x11"
            servers.append(subprocess.Popen(
                ["Xvfb", display, "-screen", "0", "1600x1000x24", "-nolisten", "tcp"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
            time.sleep(1.0)
            servers.append(subprocess.Popen(["openbox"], env=env, stdout=subprocess.DEVNULL,
                                            stderr=subprocess.DEVNULL))
            time.sleep(1.0)
        for mode in a.modes.split(","):
            r = run_mode(mode, env, out, a.n, trace=a.trace)
            text = (latency_report(mode, r) if mode in ("baseline", "legacy", "new")
                    else hold_report(mode, r))
            print(text, flush=True)
            reports.append(text)
    finally:
        for s in reversed(servers):
            s.terminate()
            try:
                s.wait(timeout=3)
            except subprocess.TimeoutExpired:
                s.kill()
    with open(os.path.join(out, "report.txt"), "w") as f:
        f.write("\n\n".join(reports) + "\n")
    print(f"written: {out}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
