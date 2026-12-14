"""Case Q: the app starts, quits and restarts while games are already open.
Shared by the stand-in checks (--only Q in standin_x11_check.py and
standin_win32_check.py). A test fixture.

The app is the product itself, main.py, run by scripts/standin_app_main.py
(the tripwire first, web panels off, a command line on stdin), with a fresh
config folder per script and the update check off in it, as a player can
set it. The games are stand-ins, with a toon name served on the local API
(case A's --api) or without one. The display side is case N's
(scripts/standin_windows.py): frames, focus and keys through XTEST on X11,
SetWinEventHook and SendInput on Windows.

The scripts (--q-scripts):
  1  cold start with 0, 1, 2, 3, 4 games open, a game focused first; then
     three games opened in reverse places (Alpha first at the bottom
     right), started twice: what decides the order
  2  each polite quit with 3 games open: the tray's Quit, the strip home
     menu's Quit MultiTool, the main window's close (it hides while toons
     are up), the instance guard's quit request (the installer's), SIGTERM
     (X11); then the tray's Quit with forward held
  3  restart with seats set by hand (Bravo on a WASD keyset, Charlie on
     passthru, Alpha floated), forward held from the moment the app has the
     keyboard until well after the names; then again with Bravo's API
     jammed until after the name wait's bound, forward held across the
     bound and across Bravo's name; then with a game closed and one
     opened while the app was down; then with games that serve no name
  5  a second copy started while one runs (same config folder), and one with
     another config folder
  6  start with a game focused and nothing touched (forward held without a
     click), with a game minimized, with one fullscreen, with one per screen
  7  (not in the default run) letters typed into a text field of ours while
     the launchpad is in front: the add-account form's password field, with
     made-up letters and never Enter, its username empty so nothing can be
     written. What reaches the games with no line open, and with a line
     open in every toon (all_toons, a mirror mode). S2's sharp edge
  8  (not in the default run) the chat line, the player's word: the
     "Chat line open / closed" hotkey (bound to F8 in this script's config)
     and the strip menu's "Chat line open", clicked on the strip. The dot
     on every strip whose window has a line open, a picture of the strips,
     what each game gets meanwhile (nothing at the word; no routed key to a
     window whose line is open)
Script 4 (games the app launched) is not here: the launch seam lives in
the app role (scripts/standin_launch.py).

After each start the judge reads: a, discovery (all games listed, how long
after the app was up, the order, every strip presented, strip seats =
slots); b, seats (keyset and passthru per toon by name against
toon_session.json, and what each toon was on until its name came); c,
arrange at start (which games the start moved, a floated one); d, routing
(forward held 0.5 s from the focused game: who walks, one key-up each,
nothing left held). After each quit: e (the app exited by its shutdown, no
process of it left, every game up and unmoved with the focus where it was,
strips gone, a key typed into the focused game arrives with nobody else
walking). A table in case-q-table.jsonl beside the result.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time

from standin_common import App, held_now, now, walked

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
NAMES = ["Alpha", "Bravo", "Charlie", "Delta", "Echo", "Foxtrot"]
# Where the games open: away from the arranger's cells, so a start that
# moves them shows in the frames.
SPOTS = [(40, 40), (560, 60), (90, 330), (600, 360), (320, 200), (200, 120)]
SCRIPTS = "12356"
WALK_MIN = 0.5
FORWARD = {"arrow_up", "w"}



def _overlap(a, b) -> bool:
    """Two [x, y, w, h] rectangles share some area."""
    if not a or not b:
        return False
    return (a[0] < b[0] + b[2] and b[0] < a[0] + a[2]
            and a[1] < b[1] + b[3] and b[1] < a[1] + a[3])


# How long case Q3's late name may take after UNJAM: the scan's full-pass
# cooldown (30 s) plus a request's timeout (5 s) and a margin.
LATE_NAME_HOLD_S = 45


class RealApp(App):
    """The product in a process of its own (scripts/standin_app_main.py)."""

    def __init__(self, env: dict, log_path: str) -> None:
        self.env, self.cfg = env, env["TTMT_CONFIG_DIR"]
        self.t_start = now()
        super().__init__([sys.executable, os.path.join(HERE, "standin_app_main.py")], env,
                         log_path)
        self.tripwire_line = self.expect("APPMAIN TRIPWIRE", 60)
        up = self.expect("APPMAIN UP", 120)
        self.t_up = now()
        self.pid = int(up.split("pid=")[1].split()[0])

    def status(self) -> dict:
        return json.loads(self.ask("STATUS", "STATUS ", 30)[len("STATUS "):])

    def moves(self, since: float) -> list:
        return json.loads(self.ask(f"MOVES {since}", "MOVES ")[len("MOVES "):])

    def ended(self, limit: float) -> bool:
        try:
            self.p.wait(timeout=limit)
        except subprocess.TimeoutExpired:
            return False
        try:
            self.p.stdin.close()               # it ended: nothing more to send
        except OSError:
            pass
        return True

    def said(self, prefix: str) -> list:
        return [ln for ln in self.all if ln.startswith(prefix)]


def children_of(pid: int) -> list:
    """Every process started under pid, at any depth (psutil: an app
    dependency)."""
    import psutil
    try:
        return [p.pid for p in psutil.Process(pid).children(recursive=True)]
    except psutil.Error:
        return []


def alive(pid: int) -> bool:
    import psutil
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.Error:
        return False


class RestartCases:
    def __init__(self, c, x, xw, watch, start_game, logs, work, env, platform="x11") -> None:
        self.c, self.x, self.xw, self.watch = c, x, xw, watch
        self.start_game = start_game            # (n, extra, origin) -> Standin
        self.api_v6 = False                     # --q-api-v6
        self.logs, self.work, self.env, self.platform = logs, work, env, platform
        self.games: list = []
        self.n = 0
        self.rows: list = []
        self.app = None
        self.starts = 0
        # The instance guard's socket lives in XDG_RUNTIME_DIR on X11: a short
        # path (a unix socket path has 108 bytes), the check's own folder.
        self.run_dir = None
        if platform == "x11":
            runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
            self.run_dir = os.path.join(runtime, f"ttmt-q-{os.getpid()}")
        if self.run_dir:
            os.makedirs(self.run_dir, mode=0o700, exist_ok=True)

    # ── games ─────────────────────────────────────────────────────────────
    def open_game(self, name=None, spot=None):
        self.n += 1
        extra = ["--api", name] if name else []
        if name and self.api_v6:
            extra.append("--api-v6")     # on ::1 too, as the game's API listens
        sd = self.start_game(self.n, extra, spot or SPOTS[(self.n - 1) % len(SPOTS)])
        sd.api_name = name
        self.games.append(sd)
        return sd

    def open_games(self, k, api=True) -> list:
        return [self.open_game(NAMES[i] if api else None, SPOTS[i]) for i in range(k)]

    def close_game(self, sd) -> None:
        self.xw.close(sd.hwnd)
        try:
            sd.p.wait(timeout=15)
        except subprocess.TimeoutExpired:
            sd.stop(5)
        if sd in self.games:
            self.games.remove(sd)

    def close_all(self) -> None:
        for sd in list(self.games):
            self.close_game(sd)

    def by_wid(self, wid):
        return next((sd for sd in self.games if str(sd.hwnd) == str(wid)), None)

    def label(self, wid) -> str:
        sd = self.by_wid(wid)
        return (sd.api_name or f"game{sd.n}") if sd else str(wid)

    # ── the app ───────────────────────────────────────────────────────────
    def new_config(self, tag: str) -> str:
        cfg = os.path.join(self.work, f"q-config-{tag}")
        shutil.rmtree(cfg, ignore_errors=True)
        os.makedirs(cfg)
        with open(os.path.join(cfg, "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"check_for_updates_at_startup": False}, f)
        return cfg

    def app_env(self, cfg: str) -> dict:
        env = dict(self.env, TTMT_CONFIG_DIR=cfg)
        if self.platform == "x11":
            home = os.path.join(self.work, "q-home")
            for d in ("", ".cache", ".local/share", ".config"):
                os.makedirs(os.path.join(home, d), exist_ok=True)
            env.update(HOME=home, XDG_CACHE_HOME=os.path.join(home, ".cache"),
                       XDG_DATA_HOME=os.path.join(home, ".local/share"),
                       XDG_CONFIG_HOME=os.path.join(home, ".config"),
                       XDG_RUNTIME_DIR=self.run_dir)
        return env

    def start(self, cfg: str, tag: str) -> RealApp:
        self.starts += 1
        app = RealApp(self.app_env(cfg), os.path.join(self.logs, f"q-app-{self.starts}-{tag}.log"))
        self.app = app
        if self.starts == 1:
            stamps = [ln for ln in app.all if ln.startswith(("[Arrange] on", "[Strips] attach",
                                                              "[Input] timing", "[NextUI]"))]
            self.c.info("Q the real app's first start: stamps", " | ".join(stamps)[:900])
            self.c.info("Q the tripwire", app.tripwire_line[len("APPMAIN TRIPWIRE "):][:300])
        return app

    def watch_start(self, app: RealApp, want: list, limit=15.0) -> dict:
        """Poll STATUS from the moment the app is up until it lists exactly
        the games (a), and every game with a name has its name (b)."""
        want = sorted(str(w) for w in want)
        named = {str(sd.hwnd) for sd in self.games if sd.api_name}
        # A minimized game's strip is hidden while it is (utils/strips/attach):
        # every strip presented means every strip of a game on screen.
        shown = [x for x in want if "_NET_WM_STATE_HIDDEN" not in self.xw.states(int(x))]
        timeline, t_found, t_named, t_strips = [], None, None, None
        end = time.monotonic() + limit
        st = {}
        while time.monotonic() < end:
            st = app.status()
            t = st["t"] - app.t_up
            seats = {s["wid"]: (s["keyset"], s["passthru"], s["name"]) for s in st.get("seats", [])}
            timeline.append((round(t), seats, st["t"]))
            if t_found is None and sorted(st.get("windows", [])) == want:
                t_found = round(t)
            have = {w for w, v in seats.items() if v[2]}
            if t_found is not None and t_named is None and named <= have:
                t_named = round(t)
            strips = st.get("strips") or {}
            if t_found is not None and t_strips is None and all(
                    (strips.get(x) or {}).get("presented") for x in shown):
                t_strips = round(t)
            if t_found is not None and t_named is not None and t_strips is not None:
                break
            time.sleep(0.1)
        return {"st": st, "found_ms": t_found, "named_ms": t_named, "strips_ms": t_strips,
                "timeline": timeline, "minimized": [x for x in want if x not in shown],
                "up_ms": round(app.t_up - app.t_start)}

    # ── the player's side ─────────────────────────────────────────────────
    def focus(self, sd) -> bool:
        self.xw.activate(sd.hwnd)
        end = time.monotonic() + 3
        while time.monotonic() < end:
            if self.x.has_focus(sd.hwnd):
                return True
            time.sleep(0.05)
        return False

    def got(self, sd, t0, t1) -> dict:
        downs = [r["b"] for r in sd.records(t0, t1) if r["k"] == "down"]
        ups = [r["b"] for r in sd.records(t0, t1) if r["k"] == "up"]
        return {"downs": downs, "ups": ups}

    def route(self, app, seats: list, focused) -> tuple:
        """Forward held 0.5 s from the focused game (d). Returns flags, info."""
        flags, info = [], []
        time.sleep(0.3)                        # the app's grab follows a focus change
        t0 = self.x.key("Up", False)
        time.sleep(0.5)
        t1 = self.x.key("Up", True)
        time.sleep(0.8)
        # Up is forward on the focused toon's keyset: it drives the toons on
        # that keyset (a toon on WASD walks on W), and the focused game.
        up_set = next((s["keyset"] for s in seats
                       if focused is not None and str(s["wid"]) == str(focused.hwnd)),
                      seats[0]["keyset"] if seats else None)
        should = {str(s["wid"]) for s in seats
                  if not s["passthru"] and s["slot"] < 4 and s["keyset"] == up_set}
        if focused is not None:
            should.add(str(focused.hwnd))
        walkers = {str(sd.hwnd) for sd in self.games if walked(sd, t0, t1 + 300) > WALK_MIN}
        if walkers != should:
            flags.append(f"d: walked {sorted(map(self.label, walkers))}, should "
                         f"{sorted(map(self.label, should))}")
        for sd in self.games:
            g = self.got(sd, t0 - 5, now())
            if str(sd.hwnd) in should and sum(1 for b in g["ups"] if b in FORWARD) > 1:
                flags.append(f"d: {self.label(sd.hwnd)} got {g['ups']} key-ups")
            if held_now(sd):
                flags.append(f"d: {self.label(sd.hwnd)} still holds {held_now(sd)}")
        st = app.status()
        if st.get("holds"):
            flags.append(f"d: the app still holds {st['holds']}")
        keys = {self.label(sd.hwnd): self.got(sd, t0 - 5, t1 + 300)["downs"][:3]
                for sd in self.games}
        info.append(f"d: keys each game got {keys}")
        return flags, info

    # ── judges ────────────────────────────────────────────────────────────
    def judge_start(self, script, label, app, w, t_mark, before=None, focused=None,
                    route=True, pre=None) -> dict:
        st = w["st"]
        flags, info = [], []
        live = [str(sd.hwnd) for sd in self.games]
        # a. discovery
        if w["found_ms"] is None:
            flags.append(f"a: the app never listed exactly the games {st.get('windows')}")
        if w["named_ms"] is None and w["found_ms"] is not None:
            have = {s["wid"] for s in st.get("seats", []) if s.get("name")}
            flags.append(f"b: no name in 15 s for "
                         f"{[sd.api_name for sd in self.games if sd.api_name and str(sd.hwnd) not in have]}")
        order = [self.label(x) for x in st.get("windows", [])]
        info.append(f"a: up {w['up_ms']} ms after start; listed {w['found_ms']} ms after up; "
                    f"named {w['named_ms']} ms; strips {w['strips_ms']} ms; order {order}"
                    + (f"; minimized (no strip shown) {[self.label(x) for x in w['minimized']]}"
                       if w.get("minimized") else ""))
        seats = st.get("seats", [])
        strips = st.get("strips") or {}
        wrong = {self.label(s["wid"]): (strips.get(s["wid"], {}).get("seat"), s["slot"])
                 for s in seats if strips.get(s["wid"], {}).get("seat") != s["slot"]}
        if wrong:
            flags.append(f"a: strip seat != toon slot {wrong}")
        if w["strips_ms"] is None and live:
            win = st.get("window") or {}
            flags.append(f"a: not every strip of a game on screen was presented in 15 s "
                         f"{[(self.label(k), v.get('geom')) for k, v in strips.items() if not v.get('presented') and k not in w.get('minimized', ())]}"
                         f"; the app's window {'shown' if win.get('visible') else 'hidden'} at "
                         f"{win.get('geom')}")
        if before is not None:
            was = [self.label(x) for x in before.get("windows", []) if str(x) in live]
            if was and was != [o for o in order if o in was]:
                info.append(f"a: order before the quit {was}, now {order}")
        # c. arrange at start
        moved = {}
        for sd in self.games:
            f = self.xw.frame(sd.hwnd)
            k = len([e for e in self.watch.since(t_mark, f) if e[2] == "geom"]) if f else 0
            if k:
                moved[self.label(sd.hwnd)] = k
        asks = {}
        for m in app.moves(t_mark):
            asks[self.label(m[1])] = asks.get(self.label(m[1]), 0) + 1
        info.append(f"c: the start moved {moved or 'nothing'} (asks {asks or 'none'}); "
                    f"floating {[self.label(k) for k, v in (st.get('arrange') or {}).get('wins', {}).items() if v.get('floating')]}")
        # f. the app's own window (T3): with games open it comes up below
        # them, so it covers no strip. Read before d, whose click raises a game.
        win = st.get("window") or {}
        if self.games and win.get("visible") and not win.get("minimized"):
            order = self.xw.stack()
            own = int(win.get("xid") or 0)
            if own in order:
                above, covers = [], []
                for sd in self.games:
                    if int(sd.hwnd) not in order or order.index(own) < order.index(int(sd.hwnd)):
                        continue
                    above.append(self.label(sd.hwnd))
                    g = (strips.get(str(sd.hwnd)) or {}).get("geom")
                    if g and _overlap(win.get("geom"), g):
                        covers.append(self.label(sd.hwnd))
                if covers:
                    flags.append(f"f: the app's window {win.get('geom')} is above and over the "
                                 f"strip of {covers}")
                info.append(f"f: the app's window is above {above or 'no game'}")
            else:
                info.append("f: the app's window is not in the stacking list")
        row = {"script": script, "step": label, "found_ms": w["found_ms"],
               "named_ms": w["named_ms"], "strips_ms": w["strips_ms"], "order": order,
               "seats": [[self.label(s["wid"]), s["slot"], s["keyset"], s["passthru"], s["name"]]
                         for s in seats], "moved": moved, "asks": asks}
        # d. routing
        if focused is not None and pre is not None and pre != int(focused.hwnd):
            info.append(f"d: {self.label(focused.hwnd)} could not be given the focus before "
                        f"the start ({self.label(pre)} kept it)")
        if focused is not None and not self.x.has_focus(focused.hwnd):
            # T3: a start with games open leaves the keyboard in the game.
            took = self.x.focus_window() == (st.get("window") or {}).get("xid")
            where = ("the app's own window" if took
                     else self.label(self.x.focus_window()))
            line = f"d: {self.label(focused.hwnd)} lost the focus at the start, to {where}"
            if pre is None or pre == int(focused.hwnd):
                flags.append(line)
            else:
                info.append(line + " (it did not have it before)")
            row_took = True
        else:
            row_took = False
        if route and self.games:
            if row_took and focused is not None:
                self.focus(focused)            # the player clicks back into the game
                time.sleep(0.4)
            f2, i2 = self.route(app, seats, focused)
            flags += f2
            info += i2
        row.update(flags=flags, info=info, took_focus=row_took)
        self.rows.append(row)
        self.c.ok(f"Q{script} {label}", not flags, "; ".join(flags + info)[:900])
        return row

    def quit(self, app, how: str, wid=None, held=False, others_running=False) -> dict:
        """Quit by `how` and judge e. Returns what was seen."""
        flags, info = [], []
        if self.games:
            self.focus(self.games[0])          # where the player is when they quit
            time.sleep(0.3)
        st = app.status()
        kids = children_of(app.pid)
        strip_xids = [v.get("xid") for v in (st.get("strips") or {}).values()]
        g0 = next((sd for sd in self.games if self.x.has_focus(sd.hwnd)), None)
        frames = {sd.hwnd: self.xw.outer(sd.hwnd) for sd in self.games}
        if held:
            t_h = self.x.key("Up", False)
            time.sleep(0.6)
            info.append(f"e: walking when the quit came "
                        f"{[self.label(sd.hwnd) for sd in self.games if walked(sd, t_h, now()) > WALK_MIN]}")
        t_q = now()
        if how in ("tray", "strip"):
            app.send(f"QUIT {how}" + (f" {wid}" if how == "strip" else ""))
        elif how == "close":
            self.xw.close(st["window"]["xid"])
            if not app.ended(3):
                st2 = app.status()
                info.append(f"e: the window close with toons up did not quit: window "
                            f"{st2['window']}; "
                            f"{' | '.join(app.said('[NextUI] window '))[-160:]}")
                app.send("QUIT tray")
        elif how == "guard":
            # What the installer sends: the instance guard's quit request.
            code = ("import sys; sys.path.insert(0, %r); "
                    "from PySide6.QtCore import QCoreApplication; a = QCoreApplication([]); "
                    "from utils.instance_guard import ask_to_quit, server_name, current_user; "
                    "print('GUARD', ask_to_quit(server_name(%r, current_user())))"
                    % (ROOT, app.cfg))
            r = subprocess.run([sys.executable, "-c", code], env=app.env, capture_output=True,
                               text=True, timeout=60)
            info.append(f"e: the guard's quit request answered: {r.stdout.strip()[-60:]}")
        elif how == "term":
            os.kill(app.pid, signal.SIGTERM)
        exited = app.ended(30)
        if not exited:
            flags.append("e: the app did not exit in 30 s")
            app.send("QUIT tray")
            app.ended(15)
        shut = app.said("[shutdown] complete")
        if how == "term":
            info.append(f"e: SIGTERM: exit {app.p.returncode}; shutdown lines "
                        f"{len(app.said('[shutdown]'))}")
        elif not shut:
            flags.append(f"e: no '[shutdown] complete' (exit {app.p.returncode})")
        left = [p for p in [app.pid] + kids if alive(p)]
        if left:
            flags.append(f"e: processes left {left}")
        time.sleep(0.5)
        for sd in self.games:
            if sd.p.poll() is not None:
                flags.append(f"e: {self.label(sd.hwnd)} is gone")
                continue
            evs = [e for e in self.watch.since(t_q, self.xw.frame(sd.hwnd)) if e[2] != "geom"
                   or e[3] != frames.get(sd.hwnd)]
            geo = [e for e in evs if e[2] == "geom"]
            if geo or self.xw.outer(sd.hwnd) != frames.get(sd.hwnd):
                flags.append(f"e: {self.label(sd.hwnd)} moved or resized by the quit")
            if any(e[2] in ("unmap", "destroy") for e in evs):
                flags.append(f"e: {self.label(sd.hwnd)} unmapped by the quit")
        if g0 is not None and not self.x.has_focus(g0.hwnd):
            flags.append(f"e: the quit moved the focus off {self.label(g0.hwnd)} to "
                         f"{self.x.focus_window()}")
        shown = [x for x in strip_xids if x and self.xw.viewable(x)]
        if shown:
            flags.append(f"e: strips still shown {shown}")
        fg = next((sd for sd in self.games if self.x.has_focus(sd.hwnd)), None)
        if held:
            # Forward was held through the quit: everyone the app drove got
            # its key-up, and nobody walks on while the key is still down.
            t_end = now()
            time.sleep(1.2)
            on = [self.label(sd.hwnd) for sd in self.games
                  if walked(sd, t_end + 200, now()) > WALK_MIN and sd is not fg]
            ups = {self.label(sd.hwnd): sum(1 for b in self.got(sd, t_q, now())["ups"]
                                            if b in FORWARD) for sd in self.games}
            self.x.key("Up", True)
            time.sleep(0.6)
            if on:
                flags.append(f"e: still walking after the quit with forward held {on}")
            info.append(f"e: forward key-ups from the quit {ups}")
        # The keyboard is the game's again: a tap reaches the focused game,
        # and no other game moves.
        if fg is not None and not held and not others_running:
            t0 = self.x.key("Up", False)
            time.sleep(0.4)
            t1 = self.x.key("Up", True)
            time.sleep(0.6)
            g = self.got(fg, t0 - 5, t1 + 400)
            if "arrow_up" not in g["downs"]:
                flags.append(f"e: a key typed into {self.label(fg.hwnd)} after the quit did "
                             f"not arrive ({g})")
            others = [self.label(sd.hwnd) for sd in self.games
                      if sd is not fg and walked(sd, t0, t1 + 300) > WALK_MIN]
            if others:
                flags.append(f"e: after the quit, a key in the focused game moved {others}")
        for sd in self.games:
            if held_now(sd):
                flags.append(f"e: {self.label(sd.hwnd)} still holds {held_now(sd)}")
        ex = next((ln for ln in reversed(app.all) if ln.startswith("APPMAIN EXIT")), "")
        fired = json.loads(ex.split("tripwire=", 1)[1])["fired"] if "tripwire=" in ex else []
        hosts = sorted({f["host"] for f in fired})
        if hosts:
            info.append(f"e: refused by the tripwire: {hosts}")
        self.app = None
        return {"flags": flags, "info": info, "exited": exited, "code": app.p.returncode}

    # ── rows ──────────────────────────────────────────────────────────────
    def quit_row(self, script, label, app, how, wid=None, held=False,
                 others_running=False) -> dict:
        r = self.quit(app, how, wid, held, others_running)
        row = {"script": script, "step": label, "flags": r["flags"], "info": r["info"],
               "code": r["code"]}
        self.rows.append(row)
        self.c.ok(f"Q{script} {label}", not r["flags"], "; ".join(r["flags"] + r["info"])[:900])
        return row

    def note(self, script, label, ok, flags, info) -> None:
        self.rows.append({"script": script, "step": label, "flags": flags, "info": info})
        self.c.ok(f"Q{script} {label}", ok and not flags, "; ".join(flags + info)[:900])

    def prefs(self, cfg) -> dict | None:
        try:
            with open(os.path.join(cfg, "toon_session.json"), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def started(self, script, label, cfg, tag, focused=None, before=None, route=True):
        pre = None
        if focused is not None:
            # A game that has just opened can take the focus a moment later
            # by itself: the game is given the focus until it keeps it.
            for _ in range(3):
                self.focus(focused)
                time.sleep(0.8)
                if self.x.has_focus(focused.hwnd):
                    break
            pre = self.x.focus_window()
        t_mark = now()
        app = self.start(cfg, tag)
        w = self.watch_start(app, [sd.hwnd for sd in self.games])
        row = self.judge_start(script, label, app, w, t_mark, before=before, focused=focused,
                               route=route, pre=pre)
        return app, w, row

    # ── the scripts ───────────────────────────────────────────────────────
    def script1(self) -> None:
        """Cold start with 0..4 games open; a game focused before the start."""
        for k in (0, 1, 2, 3, 4):
            self.close_all()
            sds = self.open_games(k)
            app, _w, _row = self.started("1", f"cold start with {k} game(s) open",
                                         self.new_config(f"1-{k}"), f"1-{k}",
                                         focused=sds[0] if sds else None)
            self.quit_row("1", f"the tray's Quit with {k} game(s) open", app, "tray")
        self.close_all()
        # Opened Alpha first at the bottom right, Charlie last at the top left:
        # what decides the order, and is it the same at the next start.
        for i, spot in enumerate((SPOTS[3], SPOTS[1], SPOTS[0])):
            self.open_game(NAMES[i], spot)
        cfg = self.new_config("1-places")
        for run in (1, 2):
            app, _w, _row = self.started("1", f"start {run}: Alpha opened first at the bottom "
                                         f"right, Charlie last at the top left", cfg,
                                         f"1-places-{run}", focused=self.games[0])
            self.quit_row("1", f"the tray's Quit (places, start {run})", app, "tray")
        self.close_all()

    def script2(self) -> None:
        """Each polite quit with 3 games open; then one with forward held."""
        self.close_all()
        sds = self.open_games(3)
        hows = ["tray", "strip", "close", "guard"] + (["term"] if self.platform == "x11" else [])
        for how in hows:
            app, w, _row = self.started("2", f"start before the quit ({how})",
                                        self.new_config(f"2-{how}"), f"2-{how}",
                                        focused=sds[0], route=False)
            wid = (w["st"].get("seats") or [{}])[0].get("wid")
            self.quit_row("2", f"quit: {how}", app, how, wid)
        app, _w, _row = self.started("2", "start before the quit with forward held",
                                     self.new_config("2-held"), "2-held", focused=sds[0],
                                     route=False)
        self.quit_row("2", "quit: the tray's Quit with forward held", app, "tray", held=True)
        self.close_all()

    def script3(self) -> None:
        """Restart with seats set by hand; a game closed / opened while the
        app was down; games with no name."""
        self.close_all()
        a, b, ch = self.open_games(3)
        cfg = self.new_config("3")
        app, _w, _row = self.started("3", "first start (Alpha, Bravo, Charlie)", cfg,
                                     "3-first", focused=a, route=False)
        wasd = app.ask("ADDKEYSET WASD", "DONE ADDKEYSET").split()[-1]
        app.ask(f"KEYSET {b.hwnd} {wasd}", "DONE KEYSET")
        app.ask(f"PASSTHRU {ch.hwnd} 1", "DONE PASSTHRU")
        # Alpha floated by the player's hand (a pager's move: openbox takes no
        # title drag while the app holds the keyboard, case N F3).
        self.xw.move_resize(a.hwnd, 380, 260, 620, 440)
        end = time.monotonic() + 5
        while time.monotonic() < end:
            wins = (app.status().get("arrange") or {}).get("wins", {})
            if wins.get(str(a.hwnd), {}).get("floating"):
                break
            time.sleep(0.2)
        before = app.status()
        self.focus(a)
        flags, info = self.route(app, before["seats"], a)
        self.note("3", "seats set by hand: Bravo on WASD, Charlie on passthru, Alpha floated",
                  True, flags, info + [f"floating before the quit "
                                       f"{[self.label(k) for k, v in before['arrange']['wins'].items() if v['floating']]}"])
        p_before = self.prefs(cfg)
        self.quit_row("3", "the tray's Quit with the seats set by hand", app, "tray")
        p_quit = self.prefs(cfg)
        self.note("3", "toon_session.json: nothing lost by the quit", p_quit == p_before,
                  [] if p_quit == p_before else [f"b: before {p_before}, after {p_quit}"],
                  [f"b: toon_session.json {json.dumps(p_quit)[:400]}"])
        # Restart, forward held from the moment the app is up.
        frames = {sd.hwnd: self.xw.outer(sd.hwnd) for sd in self.games}
        self.focus(a)
        t_mark = now()
        app = self.start(cfg, "3-restart")
        # The app's window takes the focus as it opens; the player clicks
        # straight back into Alpha and, once the app has the keyboard again
        # (strict routing on), holds forward until well after the names.
        n_on = len(app.said("[Input] strict routing on"))
        self.focus(a)
        end = time.monotonic() + 3
        while time.monotonic() < end and len(app.said("[Input] strict routing on")) <= n_on:
            time.sleep(0.02)
        time.sleep(0.1)
        t0 = self.x.key("Up", False)
        t0_up = round(t0 - app.t_up)
        w = self.watch_start(app, [sd.hwnd for sd in self.games])
        time.sleep(1.5)
        t1 = self.x.key("Up", True)
        time.sleep(0.8)
        flags, info = [], []
        named_at = {}
        for _t, seats, t_abs in w["timeline"]:
            for wid, (_ks, _pt, name) in seats.items():
                if name and wid not in named_at:
                    named_at[wid] = t_abs
        for sd, saved in ((b, "WASD"), (ch, "passthru")):
            tn = named_at.get(str(sd.hwnd))
            g = self.got(sd, t0 - 5, t1 + 500)
            before_m = walked(sd, t0, tn) if tn else walked(sd, t0, t1)
            after_m = walked(sd, tn, t1) if tn else 0.0
            ups = [r["t"] for r in sd.records(t0, t1 + 500) if r["k"] == "up"]
            info.append(f"b: {self.label(sd.hwnd)} (saved on {saved}): name "
                        f"{round(tn - t0) if tn else None} ms after forward went down; walked "
                        f"{before_m} before it, {after_m} after it until the release; key-ups at "
                        f"{[round(u - t1) for u in ups]} ms from the release; got {g['downs'][:3]}")
            if before_m > WALK_MIN:
                flags.append(f"b: {self.label(sd.hwnd)} (saved on {saved}) walked {before_m} on "
                             f"forward before its name came")
            if after_m > WALK_MIN:
                flags.append(f"b: {self.label(sd.hwnd)} kept walking {after_m} after its name "
                             f"restored {saved}, until forward was let go")
        tl = {}
        for t, seats, _abs in w["timeline"]:
            for wid, (ks, pt, name) in seats.items():
                tl.setdefault(self.label(wid), []).append((t, ks == wasd, pt, name))
        first_ok = {n: next((t for t, _on_wasd, _pt, nm in v if nm), None) for n, v in tl.items()}
        info.append(f"b: forward held from {t0_up} ms after the app was up; names came at "
                    f"{first_ok} ms after it was up")
        self.note("3", "restart with forward held: what each toon got before its name", True,
                  flags, info)
        row = self.judge_start("3", "restart: seats back by name", app, w, t_mark,
                               before=before, focused=a)
        self.focus(a)
        t0 = self.x.key("w", False)
        time.sleep(0.5)
        t1 = self.x.key("w", True)
        time.sleep(0.6)
        self.note("3", "after the restart, W drives Bravo (its keyset)",
                  walked(b, t0, t1 + 300) > WALK_MIN, [],
                  [f"keys on W: {({self.label(sd.hwnd): self.got(sd, t0 - 5, t1 + 300)['downs'][:3] for sd in self.games})}"])
        after = app.status()
        lost = []
        bs = {s["name"]: s for s in before["seats"]}
        for s in after["seats"]:
            o = bs.get(s["name"])
            if o and (o["keyset"], o["passthru"]) != (s["keyset"], s["passthru"]):
                lost.append(f"{s['name']}: keyset {o['keyset']}->{s['keyset']}, passthru "
                            f"{o['passthru']}->{s['passthru']}")
        floated = [self.label(k) for k, v in after["arrange"]["wins"].items() if v["floating"]]
        moved = {self.label(k): [frames[k], self.xw.outer(k)] for k in frames
                 if self.xw.outer(k) != frames[k]}
        self.note("3", "restart: what is kept", not lost,
                  [f"b: not restored by name: {lost}"] if lost else [],
                  [f"f: floating after the restart {floated} (Alpha before)",
                   f"f: moved by the start {list(moved)}", f"f: order {row['order']}"])
        self.hand_moved_kept(app, a, floated, moved)
        self.quit_row("3", "the tray's Quit after the restart", app, "tray")
        self.late_name(cfg, a, b)
        # A game closed and one opened while the app was down.
        self.close_game(ch)
        d = self.open_game("Delta", SPOTS[3])
        app, _w, _row = self.started("3", "restart after Charlie closed and Delta opened "
                                     "while the app was down", cfg, "3-changed", focused=a,
                                     before=before)
        seats = {s["name"]: s for s in app.status()["seats"]}
        bad = []
        if seats.get("Bravo", {}).get("keyset") != wasd:
            bad.append("b: Bravo not back on WASD")
        if seats.get("Delta", {}).get("passthru"):
            bad.append("b: Delta (new) on passthru")
        self.note("3", "the closed and the new game: Bravo kept, Delta fresh", True, bad,
                  [f"b: seats {[(n, s['slot'], s['keyset'] == wasd, s['passthru']) for n, s in seats.items()]}"])
        p_changed = self.prefs(cfg)
        kept = (p_changed or {}).get("toons", {}).get("ttr::Charlie") == \
            (p_quit or {}).get("toons", {}).get("ttr::Charlie")
        self.note("3", "toon_session.json after a start without Charlie", kept,
                  [] if kept else [f"b: Charlie's entry changed {p_changed}"],
                  [f"b: toon_session.json {json.dumps(p_changed)[:400]}"])
        self.quit_row("3", "the tray's Quit (closed/opened while down)", app, "tray")
        del d
        # Games that serve no name: what decides.
        self.close_all()
        g = self.open_games(3, api=False)
        cfg2 = self.new_config("3-noname")
        app, _w, _row = self.started("3", "first start, games with no name", cfg2,
                                     "3-noname-first", focused=g[0], route=False)
        wasd2 = app.ask("ADDKEYSET WASD", "DONE ADDKEYSET").split()[-1]
        app.ask(f"KEYSET {g[1].hwnd} {wasd2}", "DONE KEYSET")
        app.ask(f"PASSTHRU {g[2].hwnd} 1", "DONE PASSTHRU")
        before2 = app.status()
        self.quit_row("3", "the tray's Quit, games with no name", app, "tray")
        app, _w, _row = self.started("3", "restart, games with no name", cfg2,
                                     "3-noname-restart", focused=g[0], before=before2)
        after2 = app.status()
        self.note("3", "games with no name: what a restart keeps", True, [],
                  [f"b: before {[(self.label(s['wid']), s['slot'], s['keyset'] == wasd2, s['passthru']) for s in before2['seats']]}",
                   f"b: after {[(self.label(s['wid']), s['slot'], s['keyset'] == wasd2, s['passthru']) for s in after2['seats']]}",
                   f"b: toon_session.json {json.dumps(self.prefs(cfg2))[:200]}"])
        self.quit_row("3", "the tray's Quit, games with no name (2)", app, "tray")
        self.close_all()

    def home_kept(self, app, b, right, cfg, cfg_tag):
        """T4 homes: Bravo, dragged by hand onto the right screen, lives
        there (its home); after a quit and a start with the same config it is
        in that screen's layout again, not the main screen's, and the app
        says why. Returns the restarted app."""
        name, (rx, ry, rw, rh), _primary = right
        self.xw.move_resize(b.hwnd, rx + 80, ry + 90, 600, 420)     # a pager's move
        end = time.monotonic() + 6
        home = None
        while time.monotonic() < end:
            home = ((app.status().get("arrange") or {}).get("wins", {})
                    .get(str(b.hwnd), {}).get("home"))
            if home:
                break
            time.sleep(0.2)
        flags = [] if home else [f"g: Bravo dragged onto {name} has no home there"]
        self.quit_row("6", "the tray's Quit (Bravo dragged to the other screen)", app, "tray")
        try:
            with open(os.path.join(cfg, "arrange_state.json"), encoding="utf-8") as f:
                record = json.load(f)
        except (OSError, ValueError) as e:
            record = f"unreadable: {e!r}"
        app, _w, _row = self.started("6", "restart: Bravo's screen kept", cfg,
                                     f"{cfg_tag}-home", focused=b)
        end = time.monotonic() + 8
        frame, after = None, None
        while time.monotonic() < end:
            after = ((app.status().get("arrange") or {}).get("wins", {})
                     .get(str(b.hwnd), {}).get("home"))
            frame = self.xw.outer(b.hwnd)
            if after and frame and rx <= frame[0] < rx + rw:
                break
            time.sleep(0.2)
        if not after:
            flags.append(f"g: Bravo has no home after the restart (record {record})")
        if not (frame and rx <= frame[0] < rx + rw):
            flags.append(f"g: Bravo is not on {name} after the restart: at {frame}")
        said = [ln for ln in app.said("[Arrange]") if "before the restart" in ln
                or "hand-moved record" in ln]
        self.note("6", "restart: Bravo, dragged to the other screen before the quit, is in "
                  "that screen's layout again", not flags, flags,
                  [f"g: home before the quit {home}, after {after}; Bravo at {frame}",
                   f"g: record {json.dumps(record)[:300]}", f"g: the app: {said}"])
        return app

    def hand_moved_kept(self, app, a, floated, moved) -> None:
        """T4: Alpha, moved by hand before the quit, is still out of the
        layout after the restart: the start leaves it where the player left
        it, and the others are laid out without it (as after a float in the
        same run: a float does not re-tile the others at once, the next pass
        does, so they may move here). Arrange now takes Alpha back."""
        flags = []
        if "Alpha" not in floated:
            flags.append(f"g: Alpha (moved by hand before the quit) is not floating after the "
                         f"restart (floating: {floated})")
        if "Alpha" in moved:
            flags.append(f"g: the start moved Alpha: {moved['Alpha']}")
        kept = [ln for ln in app.said("[Arrange]") if "before the restart" in ln
                or "hand-moved record" in ln]
        before = self.xw.outer(a.hwnd)
        app.ask("ARRANGENOW", "DONE ARRANGENOW")
        end = time.monotonic() + 6
        back = False
        while time.monotonic() < end:
            wins = (app.status().get("arrange") or {}).get("wins", {})
            if not wins.get(str(a.hwnd), {}).get("floating") and self.xw.outer(a.hwnd) != before:
                back = True
                break
            time.sleep(0.2)
        time.sleep(0.5)
        if not back:
            flags.append("g: Arrange now did not take Alpha back into the layout")
        self.note("3", "restart: Alpha, moved by hand before the quit, is left where it is; "
                  "Arrange now takes it back", not flags, flags,
                  [f"g: the start moved {sorted(moved)} (the others, laid out without Alpha)",
                   f"g: the app: {kept}", f"g: Alpha {before} -> {self.xw.outer(a.hwnd)} on "
                   f"Arrange now; frames {[self.xw.outer(sd.hwnd) for sd in self.games]}"])

    def late_name(self, cfg, a, b) -> None:
        """Bravo (saved on WASD) answers no name until after the name wait's
        bound (its API jammed): it waits, is routed as before once the
        bound has passed (the arrows: forward held goes down in it), and its
        name, let through while forward is still held, restores WASD: the
        held arrow comes up in it then, not at the release.

        When the name comes is the scan's business: a request still open at
        UNJAM gets it at once, but one that timed out first (5 s) leaves the
        port to the next full scan, up to 30 s later (ttr_api's
        _FULL_SCAN_COOLDOWN). Forward stays held until the name, for as long
        as that can take."""
        b.send("JAM")
        self.focus(a)
        app = self.start(cfg, "3-late-name")
        n_on = len(app.said("[Input] strict routing on"))
        self.focus(a)
        end = time.monotonic() + 3
        while time.monotonic() < end and len(app.said("[Input] strict routing on")) <= n_on:
            time.sleep(0.02)
        time.sleep(0.1)
        wid = str(b.hwnd)
        t0 = self.x.key("Up", False)
        timeline, t_bound, t_named, unjam_at = [], None, None, None
        t_waiting = None                     # the last poll that saw Bravo waiting
        end = time.monotonic() + LATE_NAME_HOLD_S
        while time.monotonic() < end:
            st = app.status()
            seat = next((x for x in st.get("seats", []) if x["wid"] == wid), None)
            timeline.append((st["t"], seat))
            if seat and seat.get("waiting"):
                t_waiting = st["t"]
            if seat and t_bound is None and not seat.get("waiting") and not seat["name"]:
                t_bound = st["t"]
            if t_bound is not None and unjam_at is None and st["t"] - t_bound > 1500:
                b.send("UNJAM")
                unjam_at = st["t"]
            if seat and seat["name"] and t_named is None:
                t_named = st["t"]
            if t_named is not None and st["t"] - t_named > 1200:
                break
            time.sleep(0.05)
        t1 = self.x.key("Up", True)
        if unjam_at is None:
            b.send("UNJAM")                  # the steps after this one need its name
        time.sleep(0.8)
        waits = app.said("[Input] name wait:")
        again = [ln for ln in app.said("[Input] held keys decided again") if wid in ln]
        g = self.got(b, t0 - 5, t1 + 500)
        # The wait ends between two polls and Bravo gets the key at once, so
        # only up to the last poll that saw it waiting is "while waiting".
        if t_bound is None:
            waited_m = walked(b, t0, t1)
        else:
            waited_m = walked(b, t0, t_waiting) if t_waiting is not None else 0.0
        routed_m = walked(b, t_bound, t_named) if t_bound and t_named else 0.0
        after_m = walked(b, t_named + 300, t1) if t_named else 0.0
        ups = [round(r["t"] - t_named) for r in b.records(t0, t1 + 500)
               if r["k"] == "up" and t_named] if t_named else []
        flags = []
        if not waits:
            flags.append("b: no name wait stamp (is the name wait running?)")
        if t_bound is None:
            flags.append("b: Bravo's wait never ended without its name (the bound)")
        if waited_m > WALK_MIN:
            flags.append(f"b: Bravo walked {waited_m} while it waited for its name")
        if t_bound and t_named and routed_m <= WALK_MIN:
            flags.append(f"b: Bravo did not walk on forward after the bound ({routed_m})")
        if t_named is None:
            flags.append("b: Bravo's name never came after UNJAM")
        if after_m > WALK_MIN:
            flags.append(f"b: Bravo kept walking {after_m} after its name restored WASD")
        info = [f"b: forward down at {round(t0 - app.t_up)} ms after up; Bravo's wait ended "
                f"{round(t_bound - t0) if t_bound else None} ms after it, UNJAM at "
                f"{round(unjam_at - t0) if unjam_at else None} ms, name at "
                f"{round(t_named - t0) if t_named else None} ms, release at {round(t1 - t0)} ms",
                f"b: Bravo walked {waited_m} while waiting, {routed_m} after the bound until its "
                f"name, {after_m} from 300 ms after its name to the release; key-ups at {ups} ms "
                f"from its name; got {g['downs'][:3]}",
                f"b: the app: {waits[:4]}; {again[:3]}"]
        self.note("3", "a name after the wait's bound, forward held: routed as before, "
                       "then its seat back mid-hold", True, flags, info)
        self.quit_row("3", "the tray's Quit after the late name", app, "tray")

    def script5(self) -> None:
        """A second copy while one runs: the same config folder, then another."""
        self.close_all()
        a, b = self.open_games(2)
        cfg = self.new_config("5")
        app, _w, _row = self.started("5", "the first copy", cfg, "5-first", focused=a,
                                     route=False)
        self.focus(a)
        time.sleep(0.3)
        focus0 = self.x.focus_window()
        win0 = app.status()["window"]
        r = subprocess.run([sys.executable, os.path.join(HERE, "standin_app_main.py")],
                           env=self.app_env(cfg), capture_output=True, text=True, timeout=120,
                           stdin=subprocess.DEVNULL)
        said = [ln for ln in r.stdout.splitlines() if ln.startswith(("[NextUI]", "APPMAIN EXIT"))]
        time.sleep(1.0)
        st = app.status()
        heard = app.said("[NextUI] another start")
        flags, info = [], [f"the second copy: exit {r.returncode}; said {said[:4]}",
                           f"the first copy heard {heard[:2]}; its window {win0} -> {st['window']}",
                           f"focus {focus0} -> {self.x.focus_window()}"]
        if app.p.poll() is not None:
            flags.append("the first copy is gone")
        if r.returncode != 0 or not any("already running" in ln for ln in said):
            flags.append("the second copy did not say why it left")
        if self.x.focus_window() != focus0:
            info.append("the second start took the focus from the game")
        if not self.x.has_focus(a.hwnd):
            self.focus(a)
        f2, i2 = self.route(app, st["seats"], a)
        self.note("5", "a second copy, the same config folder", True, flags + f2, info + i2)
        # Another config folder: two copies at once (as a stable and a beta).
        self.focus(a)
        app2 = self.start(self.new_config("5-other"), "5-other")
        w2 = self.watch_start(app2, [a.hwnd, b.hwnd])
        self.focus(a)
        time.sleep(0.3)
        t0 = self.x.key("Up", False)
        time.sleep(0.5)
        t1 = self.x.key("Up", True)
        time.sleep(0.8)
        downs = {self.label(sd.hwnd): sum(1 for x in self.got(sd, t0 - 5, t1 + 300)["downs"]
                                          if x == "arrow_up") for sd in self.games}
        self.note("5", "two copies with different config folders", True, [],
                  [f"the second found {w2['st'].get('windows')} in {w2['found_ms']} ms; "
                   f"forward key-downs per game with both running {downs}"])
        self.quit_row("5", "the second copy's tray Quit", app2, "tray", others_running=True)
        self.quit_row("5", "the first copy's tray Quit", app, "tray")
        self.close_all()

    def script6(self) -> None:
        """Start with a game focused and nothing touched; with a game
        minimized, fullscreen, one per screen."""
        self.close_all()
        a, b, ch = self.open_games(3)
        self.focus(a)
        app = self.start(self.new_config("6-j1"), "6-j1")
        w = self.watch_start(app, [sd.hwnd for sd in self.games])
        time.sleep(0.5)
        st = app.status()
        holder = self.x.focus_window()
        t0 = self.x.key("Up", False)
        time.sleep(0.5)
        t1 = self.x.key("Up", True)
        time.sleep(0.8)
        walkers = [self.label(sd.hwnd) for sd in self.games if walked(sd, t0, t1 + 300) > WALK_MIN]
        flags = [] if walkers else ["d: forward held after a start that nobody touched moved "
                                    "no toon"]
        self.note("6", "start with Alpha focused, nothing touched (J1), forward held", True, flags,
                  [f"focus after the start: {'the app' + chr(39) + 's window' if holder == st['window']['xid'] else self.label(holder)}",
                   f"walked {walkers}", f"named {w['named_ms']} ms after up"])
        self.quit_row("6", "the tray's Quit (J1)", app, "tray")
        self.xw.minimize(b.hwnd)
        time.sleep(1.0)
        app, _w, _row = self.started("6", "start with Bravo minimized", self.new_config("6-min"),
                                     "6-min", focused=a)
        self.note("6", "Bravo after the start", True, [],
                  [f"state {self.xw.states(b.hwnd)}, at {self.xw.outer(b.hwnd)}"])
        self.quit_row("6", "the tray's Quit (Bravo minimized)", app, "tray")
        self.xw.activate(b.hwnd)
        if self.xw.can_fullscreen:
            self.xw.set_state(ch.hwnd, True, "_NET_WM_STATE_FULLSCREEN")
            time.sleep(1.0)
            app, _w, _row = self.started("6", "start with Charlie fullscreen",
                                         self.new_config("6-fs"), "6-fs", focused=a)
            self.note("6", "Charlie after the start", True, [],
                      [f"state {self.xw.states(ch.hwnd)}, at {self.xw.outer(ch.hwnd)}"])
            self.quit_row("6", "the tray's Quit (Charlie fullscreen)", app, "tray")
            self.xw.set_state(ch.hwnd, False, "_NET_WM_STATE_FULLSCREEN")
            time.sleep(0.5)
        if self.xw.can_split:
            mons = self.xw.split_screen()
            time.sleep(1.0)
            self.close_game(ch)
            self.xw.move_resize(a.hwnd, 60, 60, 620, 440)
            self.xw.move_resize(b.hwnd, mons[1][1][0] + 60 if mons and len(mons) > 1 else 760,
                                80, 620, 440)
            time.sleep(1.0)
            cfg_split = self.new_config("6-split")
            app, _w, _row = self.started("6", "start with one game per screen",
                                         cfg_split, "6-split", focused=a)
            self.note("6", "two screens at the start", True, [],
                      [f"screens {(app.status().get('arrange') or {}).get('screens')}",
                       f"Alpha at {self.xw.outer(a.hwnd)}, Bravo at {self.xw.outer(b.hwnd)}"])
            if mons and len(mons) > 1:
                app = self.home_kept(app, b, mons[1], cfg_split, "6-split")
            self.quit_row("6", "the tray's Quit (two screens)", app, "tray")
        self.close_all()

    def script7(self) -> None:
        """Letters typed into a text field of ours with the launchpad in
        front (S2's sharp edge): no line open, then a line open in every toon."""
        self.close_all()
        games = self.open_games(3, api=False)
        a = games[0]
        cfg = self.new_config("7")
        path = os.path.join(cfg, "settings.json")
        with open(path, encoding="utf-8") as f:
            prefs = json.load(f)
        prefs["chat_handling_mode"] = "all_toons"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(prefs, f)
        self.focus(a)
        app = self.start(cfg, "7")
        self.watch_start(app, [sd.hwnd for sd in games])
        time.sleep(1.0)
        try:
            self.held_in_ours(app, games)
            self.typed_into_ours(app, games, "no line open", "qxvj")
            # A line open in every toon: Enter in Alpha, which all_toons mirrors.
            self.focus(a)
            time.sleep(0.4)
            t0 = now()
            self.tap("Return")
            time.sleep(1.2)
            opened = {self.label(sd.hwnd): [r.get("state") for r in sd.records(t0 - 5, now())
                                             if r["k"] == "chat"] for sd in games}
            self.typed_into_ours(app, games, "a line open in every toon (all_toons)", "pzkm",
                                 opened)
        finally:
            # The lines closed with Escape in Alpha (mirrored), never Enter;
            # the form emptied and its draft dropped.
            try:
                self.focus(a)
                time.sleep(0.4)
                t0 = now()
                self.tap("Escape")
                time.sleep(1.2)
                closed = {self.label(sd.hwnd): [r.get("state") for r in
                                                sd.records(t0 - 5, now()) if r["k"] == "chat"]
                          for sd in games}
                done = app.ask("EDITCLOSE", "DONE EDITCLOSE ")
                self.c.info("Q7 afterwards", f"lines {closed}; form {done[len('DONE EDITCLOSE '):]}")
                still = []
                for sd in games:
                    states = [r.get("state") for r in sd.records() if r["k"] == "chat"]
                    if states and states[-1] == "open":
                        still.append(self.label(sd.hwnd))
                # The chat ledger: the focus round trip through a text field
                # of ours leaves every line and its record, so this Escape
                # closes the line it mirrored too, not Alpha's alone.
                self.c.ok("Q7: Escape in Alpha after the round trip closes the line in every "
                          "toon", all("closed" in v for v in closed.values()) and not still,
                          f"lines {closed}; still open {still}")
            except Exception as e:  # noqa: BLE001
                self.c.info("Q7 afterwards", f"not cleaned up: {e!r}")
        self.quit_row("7", "the tray's Quit", app, "tray")
        self.close_all()

    def script8(self) -> None:
        """The chat line, the player's word: F8 (the hotkey) in Alpha, the
        strip menu on Bravo's strip, the dots, the keys each game gets."""
        self.close_all()
        games = self.open_games(3)
        a, b, c = games
        cfg = self.new_config("8")
        path = os.path.join(cfg, "settings.json")
        with open(path, encoding="utf-8") as f:
            prefs = json.load(f)
        prefs["hotkey_bindings"] = {"chat.line_toggle": "F8"}
        with open(path, "w", encoding="utf-8") as f:
            json.dump(prefs, f)
        self.focus(a)
        app = self.start(cfg, "8")
        self.watch_start(app, [sd.hwnd for sd in games])
        time.sleep(1.0)
        stamps = app.said("[Strips] home block") + app.said("[Input] chat_ledger")
        self.c.ok("Q8 the stamps: the strip menu's item and the dot, the ledger on",
                  any("chat line open; chat line dot" in s for s in stamps)
                  and any("chat_ledger=on" in s for s in stamps), " | ".join(stamps))
        label = self.label

        def look(t0):
            st = app.status()
            lines = {label(w): how for w, how in (st.get("lines") or {}).items()}
            dots = sorted(label(w) for w, s in (st.get("strips") or {}).items()
                          if s.get("chat_line"))
            got = {label(sd.hwnd): [r["b"] for r in sd.records(t0 - 5, now())
                                    if r["k"] == "down"] for sd in games}
            return st, lines, dots, got

        def walkers(sd) -> list:
            self.focus(sd)
            time.sleep(0.4)
            t0 = self.x.key("Up", False)
            time.sleep(0.5)
            t1 = self.x.key("Up", True)
            time.sleep(0.8)
            return sorted(label(g.hwnd) for g in games if walked(g, t0, t1 + 300) > WALK_MIN)

        def menu_choose(sd, want_checked):
            st = app.status()
            at = ((st.get("strips") or {}).get(str(sd.hwnd)) or {}).get("name_at")
            if not at:
                return f"no name plate for {label(sd.hwnd)}: {st.get('strips')}"
            if hasattr(self.x, "under"):
                strip = ((st.get("strips") or {}).get(str(sd.hwnd)) or {}).get("xid")
                chain = self.x.under(at[0], at[1])
                self.c.info(f"Q8 under {label(sd.hwnd)}'s name plate at {at}",
                            f"{[hex(w) for w in chain]}; its strip {hex(strip or 0)} "
                            f"{self.x.where(strip) if strip else None}; its game "
                            f"{hex(int(sd.hwnd))} {self.x.where(int(sd.hwnd))}")
            self.x.click(at[0], at[1], 3)
            time.sleep(0.6)
            item = json.loads(app.ask(f"MENUITEM {sd.hwnd} line", "MENUITEM ")[len("MENUITEM "):])
            if not item.get("open") or not item.get("at"):
                return f"the menu: {item}"
            if item["checked"] is not want_checked:
                return f"the item's check is {item['checked']}, should be {want_checked}: {item}"
            self.x.click(item["at"][0], item["at"][1])
            time.sleep(0.8)
            return None

        def but_hotkey(got, sd) -> dict:
            """On Windows the hook withholds only keys a keyset binds: a
            hotkey's own key reaches the focused game too, as every hotkey's
            does there (X11's grab takes it). Any other key still counts."""
            if self.platform != "win32":
                return got
            return {k: [b for b in v if not (k == label(sd.hwnd) and b == "f8")]
                    for k, v in got.items()}

        def pics(tag):
            for sd in games:
                pic = os.path.join(self.logs, f"q8-{tag}-{label(sd.hwnd)}.png")
                app.ask(f"STRIPPIC {sd.hwnd} {pic}", "DONE STRIPPIC")

        try:
            seats = {label(s["wid"]): s["keyset"] for s in app.status().get("seats", [])}
            self.c.info("Q8 the seats", f"{seats} (Up is forward on each)")
            # 1. F8 in Alpha: its line open; the dot on Alpha's strip alone.
            self.focus(a)
            time.sleep(0.4)
            t0 = now()
            self.tap("F8")
            time.sleep(1.0)
            st, lines, dots, got = look(t0)
            said = app.said(f"[Input] chat line open (the player's word) in {a.hwnd}")
            self.c.ok("Q8 F8 in Alpha: its line open, the dot on its strip alone, no key to "
                      "any game but F8 itself on Windows", lines == {"Alpha": "soft"}
                      and dots == ["Alpha"] and not any(but_hotkey(got, a).values())
                      and bool(said),
                      f"lines {lines}; dots {dots}; keys {got}; gate {st.get('fsm')}; said "
                      f"{said[-1:] if said else 'nothing'}")
            pics("alpha-open")
            # 2. Alpha's line open: Up held in Bravo never reaches Alpha.
            moved = walkers(b)
            self.c.ok("Q8 Alpha's line open: Up held in Bravo walks Bravo and Charlie, "
                      "never Alpha", moved == ["Bravo", "Charlie"], f"walked {moved}")
            # 3. The strip menu on Bravo's strip (Bravo focused): open.
            t0 = now()
            why = menu_choose(b, False)
            st, lines, dots, got = look(t0)
            self.c.ok("Q8 the menu's Chat line open on Bravo's strip: Bravo's line open "
                      "too, both dots, no key to any game, Bravo still focused",
                      why is None and lines == {"Alpha": "soft", "Bravo": "soft"}
                      and dots == ["Alpha", "Bravo"] and not any(got.values())
                      and self.x.has_focus(b.hwnd),
                      f"{why or 'chosen'}; lines {lines}; dots {dots}; keys {got}; gate "
                      f"{st.get('fsm')}")
            pics("both-open")
            # 4. Letters in Bravo with its line open go to Bravo alone.
            self.focus(b)
            time.sleep(0.4)
            t0 = now()
            for ch in "hi":
                self.tap(ch, 40)
                time.sleep(0.08)
            time.sleep(0.8)
            st, lines, dots, got = look(t0)
            self.c.ok("Q8 letters typed in Bravo with its line open reach Bravo alone",
                      got["Bravo"] and not got["Alpha"] and not got["Charlie"],
                      f"keys {got}; gate {st.get('fsm')}")
            # 5. The menu again: checked; choosing it closes Bravo's line.
            t0 = now()
            why = menu_choose(b, True)
            st, lines, dots, got = look(t0)
            self.c.ok("Q8 the menu again on Bravo's strip: checked, and choosing it closes "
                      "Bravo's line, no key to any game",
                      why is None and lines == {"Alpha": "soft"} and dots == ["Alpha"]
                      and not any(got.values()),
                      f"{why or 'chosen'}; lines {lines}; dots {dots}; keys {got}")
            moved = walkers(b)
            self.c.ok("Q8 Bravo's line closed: Up held in Bravo walks Bravo and Charlie, "
                      "Alpha still kept out", moved == ["Bravo", "Charlie"], f"walked {moved}")
            # 6. F8 in Alpha again: every line closed, every toon walks.
            self.focus(a)
            time.sleep(0.4)
            t0 = now()
            self.tap("F8")
            time.sleep(1.0)
            st, lines, dots, got = look(t0)
            said = app.said(f"[Input] chat line closed (the player's word) in {a.hwnd}")
            self.c.ok("Q8 F8 in Alpha again: its line closed, no dot, no key to any game "
                      "but F8 itself on Windows",
                      lines == {} and dots == [] and not any(but_hotkey(got, a).values())
                      and bool(said),
                      f"lines {lines}; dots {dots}; keys {got}; gate {st.get('fsm')}")
            pics("closed")
            moved = walkers(a)
            self.c.ok("Q8 every line closed: Up held in Alpha walks all three",
                      moved == ["Alpha", "Bravo", "Charlie"], f"walked {moved}")
        finally:
            st = app.status()
            if st.get("holds"):
                self.c.info("Q8 held after", str(st["holds"]))
        self.quit_row("8", "the tray's Quit", app, "tray")
        self.close_all()

    def tap(self, name: str, hold_ms: float = 60) -> tuple:
        t0 = self.x.key(name, False)
        time.sleep(hold_ms / 1000)
        return t0, self.x.key(name, True)

    def script9(self) -> None:
        """A Save dialog of ours in front (the Logs page's Export: the
        system's own dialog on Windows, Qt's on X11) with two games open:
        made-up letters typed into its name box and a walk key held reach no
        game (security audit area 3, check 1: keys are routed only while a
        listed game window has the focus, and a dialog is not one)."""
        self.close_all()
        games = self.open_games(2, api=False)
        cfg = self.new_config("9")
        self.focus(games[0])
        app = self.start(cfg, "9")
        self.watch_start(app, [sd.hwnd for sd in games])
        time.sleep(1.0)
        label = self.label
        flags, info = [], []
        ids = {int(sd.hwnd) for sd in games}
        fg = 0
        try:
            app.ask("SAVEDIALOG", "SAVEDIALOG ")
            end = time.monotonic() + 10
            while time.monotonic() < end:
                fg = self.x.focus_window()
                if fg and fg not in ids and self._is_dialog(fg):
                    break
                time.sleep(0.1)
            desc = self._describe(fg, app)
            info.append(f"in front: {desc}")
            if not (fg and fg not in ids and self._is_dialog(fg)):
                flags.append(f"no Save dialog came to the front: {desc}")
            time.sleep(0.5)
            t0 = now()
            for ch in "qzvk":
                self.tap(ch, 40)
                time.sleep(0.08)
            tu0 = self.x.key("Up", False)
            time.sleep(1.0)
            tu1 = self.x.key("Up", True)
            time.sleep(1.0)
            got = {label(sd.hwnd): [r["b"] for r in sd.records(t0 - 5, tu1 + 800)
                                    if r["k"] == "down"] for sd in games}
            moved = sorted(label(sd.hwnd) for sd in games if walked(sd, tu0, tu1 + 300) > WALK_MIN)
            reached = {k: v for k, v in got.items() if v}
            if reached:
                flags.append(f"keys typed into our Save dialog reached the games: {reached}")
            if moved:
                flags.append(f"walked: {moved}")
            if self.x.focus_window() != fg:
                flags.append(f"the dialog lost the front while typing: {self.x.focus_window()}")
            st = app.status()
            if st.get("holds"):
                flags.append(f"held after: {st['holds']}")
            info.append(f"key-downs per game {got}")
        finally:
            self.tap("Escape")                  # Cancel: nothing is written
            time.sleep(0.8)
            info.append(f"after Escape in front: {self._describe(self.x.focus_window(), app)}")
        self.note("9", "letters and Up typed into our Save dialog with two games open: "
                  "no game gets a key", True, flags, info)
        self.quit_row("9", "the tray's Quit", app, "tray")
        self.close_all()

    def _is_dialog(self, wid) -> bool:
        if self.platform != "win32":
            return True                         # Qt's dialog: any window not a game
        import ctypes
        buf = ctypes.create_unicode_buffer(64)
        ctypes.windll.user32.GetClassNameW(int(wid), buf, 64)
        return buf.value == "#32770"

    def _describe(self, wid, app) -> str:
        if not wid:
            return "nothing"
        if self.platform != "win32":
            return hex(int(wid))
        import ctypes
        from ctypes import wintypes
        cls = ctypes.create_unicode_buffer(64)
        title = ctypes.create_unicode_buffer(128)
        ctypes.windll.user32.GetClassNameW(int(wid), cls, 64)
        ctypes.windll.user32.GetWindowTextW(int(wid), title, 128)
        pid = wintypes.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(int(wid), ctypes.byref(pid))
        ours = "the app's process" if pid.value == app.p.pid else f"pid {pid.value} (app {app.p.pid})"
        return f"{hex(int(wid))} class {cls.value!r} title {title.value!r}, {ours}"

    def held_in_ours(self, app, games) -> None:
        """A walk key held with the launchpad in front and no text field of
        it focused: no game gets a key and no toon walks (the player's
        choice: keys in MultiTool's own window move no toon). Then a game
        focused again: Up held walks all three."""
        label = self.label
        info0 = json.loads(app.ask("NOTEXT", "NOTEXT ")[len("NOTEXT "):])
        lp = info0["window_xid"]
        self.xw.activate(lp)
        end = time.monotonic() + 3
        while time.monotonic() < end and not self.x.has_focus(lp):
            time.sleep(0.05)
        time.sleep(0.4)
        before = json.loads(app.ask("NOTEXT", "NOTEXT ")[len("NOTEXT "):])
        time.sleep(0.4)
        flags, info = [], []
        if not self.x.has_focus(lp) or before["takes_text"]:
            flags.append(f"the launchpad did not have the focus, or a text field did: {before}")
        t0 = self.x.key("Up", False)
        time.sleep(1.0)
        t1 = self.x.key("Up", True)
        time.sleep(1.0)
        got = {label(sd.hwnd): [r["b"] for r in sd.records(t0 - 5, t1 + 800)
                                if r["k"] == "down"] for sd in games}
        moved = sorted(label(sd.hwnd) for sd in games if walked(sd, t0, t1 + 300) > WALK_MIN)
        reached = {k: v for k, v in got.items() if v}
        if reached:
            flags.append(f"keys reached the games: {reached}")
        if moved:
            flags.append(f"walked: {moved}")
        st = app.status()
        if st.get("holds"):
            flags.append(f"held after: {st['holds']}")
        said = app.said("[Input] a window of MultiTool's has the focus")
        stamp = app.said("[Input] keys in a window of MultiTool's")
        info.append(f"focus {before['widget']}, launchpad active {before['window_active']}")
        info.append(f"stamp {stamp[-1:] if stamp else 'none'}; lines {said[-2:] if said else 'none'}")
        info.append(f"key-downs per game {got}")
        self.note("7", "Up held 1 s with the launchpad in front, no text field: no toon moves",
                  True, flags, info)
        self.focus(games[0])
        time.sleep(0.6)
        t0 = self.x.key("Up", False)
        time.sleep(0.5)
        t1 = self.x.key("Up", True)
        time.sleep(0.8)
        moved = sorted(label(g.hwnd) for g in games if walked(g, t0, t1 + 300) > WALK_MIN)
        self.c.ok("Q7 a game focused again: Up held in the first walks all three",
                  moved == sorted(label(g.hwnd) for g in games), f"walked {moved}")

    def typed_into_ours(self, app, games, label, letters, opened=None) -> None:
        """The add-account form's password field takes the focus with the
        launchpad in front; made-up letters are typed; what each game got."""
        info0 = json.loads(app.ask("EDIT ttr", "DONE EDIT ")[len("DONE EDIT "):])
        lp = info0["window_xid"]
        self.xw.activate(lp)
        end = time.monotonic() + 3
        while time.monotonic() < end and not self.x.has_focus(lp):
            time.sleep(0.05)
        time.sleep(0.4)
        end = time.monotonic() + 3
        while True:
            before = json.loads(app.ask("FOCUSPW", "FOCUSPW ")[len("FOCUSPW "):])
            time.sleep(0.3)
            before = json.loads(app.ask("FOCUS", "FOCUS ")[len("FOCUS "):])
            if (before["password_field"] and before["window_active"]) \
                    or time.monotonic() > end:
                break
        flags, info = [], []
        if not (before["password_field"] and before["window_active"]):
            flags.append(f"the password field did not have the focus: {before}")
        t0 = now()
        for ch in letters:
            self.tap(ch, 40)
            time.sleep(0.08)
        t1 = now()
        time.sleep(1.2)
        after = json.loads(app.ask("FOCUS", "FOCUS ")[len("FOCUS "):])
        st = app.status()
        got = {}
        lines = {}
        for sd in games:
            recs = sd.records(t0 - 5, t1 + 1000)
            got[self.label(sd.hwnd)] = [r["b"] for r in recs if r["k"] == "down"]
            texts = [r.get("text") for r in recs if r["k"] == "chat-text"]
            if texts:
                lines[self.label(sd.hwnd)] = texts[-1]
        reached = {k: v for k, v in got.items() if v}
        if reached:
            flags.append(f"letters typed into our field reached the games: {reached}")
        if lines:
            flags.append(f"and landed in their chat lines: {lines}")
        if st.get("holds"):
            flags.append(f"held after: {st['holds']}")
        info.append(f"our field holds {after['password_text']!r} (typed {letters!r}), "
                    f"the username {after['username_text']!r}; "
                    f"focus {after['widget']}, launchpad active {after['window_active']}")
        if opened is not None:
            info.append(f"lines opened by Enter in Alpha: {opened}")
        gate = app.said("[Input] text focus")
        info.append(f"the app's text focus lines: {gate[-3:] if gate else 'none (no gate)'}")
        info.append(f"key-downs per game {got}")
        self.note("7", f"letters typed into our password field, launchpad in front, {label}",
                  True, flags, info)

    # ── the run ───────────────────────────────────────────────────────────
    def run(self, scripts: str = SCRIPTS) -> None:
        for s in scripts:
            t = time.monotonic()
            self.c.log(f"-- Q{s}")
            try:
                getattr(self, f"script{s}")()
            except Exception as e:  # noqa: BLE001
                import traceback
                self.c.ok(f"Q{s} ran to its end", False, repr(e))
                self.c.log(traceback.format_exc())
                if self.app is not None and self.app.p.poll() is None:
                    self.app.send("QUIT tray")
                    self.app.ended(20)
            self.c.info(f"Q{s} took", f"{round(time.monotonic() - t)} s")
        self.summary()

    def stop_all(self) -> None:
        if self.app is not None and self.app.p.poll() is None:
            self.app.send("QUIT tray")
            if not self.app.ended(20):
                self.app.p.kill()                 # this process only, by its own handle
        for sd in list(self.games):
            sd.stop(10)
        self.games.clear()
        if self.run_dir:
            shutil.rmtree(self.run_dir, ignore_errors=True)

    def summary(self) -> None:
        with open(os.path.join(self.logs, "case-q-table.jsonl"), "w", encoding="utf-8") as f:
            for r in self.rows:
                f.write(json.dumps(r) + "\n")
        bad = [r for r in self.rows if r["flags"]]
        self.c.log(f"  case Q: {len(self.rows)} rows, {len(bad)} with findings")
        for r in bad:
            self.c.log(f"  Q{r['script']} FINDING {r['step'][:60]:60} {'; '.join(r['flags'])[:300]}")
