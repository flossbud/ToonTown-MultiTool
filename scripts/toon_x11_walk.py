"""Walk the toon look's live checklist on a real X display, with XTEST.

docs/design/design_handoff_toon_redesign/LIVE-CHECKLIST.txt walks every
surface once for a person. This does every line of it a script can do, on
the real LaunchpadWindow under X11: a real pointer and real keys through the
XTEST extension, a fresh config folder, an in-memory keyring, and the
handoff's four TTR accounts seeded as scripts/toon_render.py seeds them.
Each step prints PASS or FAIL with one line of what it saw and saves a
picture of the X display (not a widget grab) under the output folder.

    python scripts/toon_x11_walk.py OUT --xvfb                 # scale 1 and 0.8, both themes
    python scripts/toon_x11_walk.py OUT --xvfb --scale 0.8 --theme dark
    python scripts/toon_x11_walk.py OUT                        # the current DISPLAY

Under --xvfb each run gets its own Xvfb and openbox (no compositor): a
construction check, not the live check. It never starts a game: a launch
stops at a stand-in. Needs python-xlib and ImageMagick's import (for the
pictures). Qt's xcb plugin needs the libraries in ~/.local/share/
ttmt-xcb-libs on the build server.

The walk runs in a worker thread and the window on the Qt thread: a popup
waits in its own event loop like a dialog, and the walk must keep pressing
keys while it does. Everything the walk reads from Qt goes through on_qt().
"""
from __future__ import annotations

import argparse
import io
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
XCB_LIBS = os.path.expanduser(
    "~/.local/share/ttmt-xcb-libs/root/usr/lib/x86_64-linux-gnu")
SURFACES = ("shell", "launcher", "accounts", "appearance", "keysets", "logs", "popups",
            "settings", "update")


# ── Parent: one run per scale and theme ─────────────────────────────────────

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", help="the pictures and the log go here")
    ap.add_argument("--xvfb", action="store_true",
                    help="give each run its own Xvfb and openbox")
    ap.add_argument("--scale", default="1,0.8", help="UI scales, comma separated")
    ap.add_argument("--theme", default="both", choices=("light", "dark", "both"))
    ap.add_argument("--inside", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.inside:
        return inside(a.outdir, a.scale, a.theme)

    scales = [s.strip() for s in a.scale.split(",") if s.strip()]
    themes = ("light", "dark") if a.theme == "both" else (a.theme,)
    tallies, fails = [], []
    for scale in scales:
        for theme in themes:
            out = os.path.abspath(os.path.join(a.outdir, f"scale-{scale}-{theme}"))
            os.makedirs(out, exist_ok=True)
            print(f"== scale {scale} {theme} -> {out}", flush=True)
            log = os.path.join(out, "walk.log")
            rc = _run_one(out, scale, theme, a.xvfb, log)
            passed = failed = 0
            with open(log, encoding="utf-8", errors="replace") as f:
                for line in f:
                    if line.startswith("PASS "):
                        passed += 1
                    elif line.startswith("FAIL "):
                        failed += 1
                        fails.append(f"[{scale} {theme}] {line.rstrip()}")
            tallies.append((scale, theme, passed, failed, rc))
    print("\n== tallies", flush=True)
    for scale, theme, passed, failed, rc in tallies:
        print(f"   scale {scale:>4} {theme:5}  {passed} pass  {failed} fail"
              + (f"  (exit {rc})" if rc not in (0, 1) else ""), flush=True)
    for line in fails:
        print("   " + line, flush=True)
    return 0 if all(f == 0 and rc == 0 for *_x, f, rc in tallies) else 1


def _run_one(out, scale, theme, xvfb, log) -> int:
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "xcb"
    for var in ("QT_SCALE_FACTOR", "QT_SCREEN_SCALE_FACTORS", "TTMT_UI_SCALE_ACTIVE"):
        env.pop(var, None)
    if os.path.isdir(XCB_LIBS):
        env["LD_LIBRARY_PATH"] = XCB_LIBS + (
            ":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
    servers = []
    try:
        if xvfb:
            n = 97                                # two walks on one display collide
            while os.path.exists(f"/tmp/.X11-unix/X{n}") or os.path.exists(f"/tmp/.X{n}-lock"):
                n += 1
            env["DISPLAY"] = f":{n}"
            env.pop("XAUTHORITY", None)
            env.pop("WAYLAND_DISPLAY", None)
            servers.append(subprocess.Popen(
                ["Xvfb", env["DISPLAY"], "-screen", "0", "1600x1000x24", "-nolisten", "tcp"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
            time.sleep(1.0)
            servers.append(subprocess.Popen(["openbox"], env=env, stdout=subprocess.DEVNULL,
                                            stderr=subprocess.DEVNULL))
            time.sleep(1.0)
        cmd = [sys.executable, os.path.abspath(__file__), out, "--inside",
               "--scale", scale, "--theme", theme]
        with open(log, "w", encoding="utf-8") as f:
            proc = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True, errors="replace")
            for line in proc.stdout:
                f.write(line)
                f.flush()
                if line.startswith(("PASS ", "FAIL ", "[Walk]", "Traceback")):
                    print("   " + line.rstrip(), flush=True)
            try:
                return proc.wait(timeout=600)
            except subprocess.TimeoutExpired:
                proc.kill()
                return 124
    finally:
        for s in reversed(servers):
            s.terminate()
            try:
                s.wait(timeout=3)
            except subprocess.TimeoutExpired:
                s.kill()


# ── Inside the display ─────────────────────────────────────────────────────

class _Tee(io.TextIOBase):
    """stdout as it was, and a copy the walk can read (the [Look] line)."""

    def __init__(self, real):
        self.real, self.lines = real, []

    def write(self, s):
        self.real.write(s)
        self.lines.append(s)
        return len(s)

    def flush(self):
        self.real.flush()


class XInput:
    """XTEST pointer and keys, from the walk's thread (its own connection)."""

    def __init__(self):
        from Xlib import X as XC, XK, display
        from Xlib.ext import xtest
        self.XC, self.XK, self.xtest = XC, XK, xtest
        self.d = display.Display()

    def move(self, x, y):
        self.xtest.fake_input(self.d, self.XC.MotionNotify, x=int(round(x)), y=int(round(y)))
        self.d.sync()

    def button(self, down: bool):
        self.xtest.fake_input(self.d, self.XC.ButtonPress if down else self.XC.ButtonRelease, 1)
        self.d.sync()

    def _code(self, name):
        return self.d.keysym_to_keycode(self.XK.string_to_keysym(name))

    def key(self, combo: str):
        """'Escape', 'Tab', 'alt+Left', 'ctrl+shift+F9', 'i'."""
        names = {"alt": "Alt_L", "ctrl": "Control_L", "shift": "Shift_L"}
        parts = combo.split("+")
        mods = [names[p.lower()] for p in parts[:-1]]
        for m in mods:
            self.xtest.fake_input(self.d, self.XC.KeyPress, self._code(m))
        code = self._code(parts[-1])
        self.xtest.fake_input(self.d, self.XC.KeyPress, code)
        self.xtest.fake_input(self.d, self.XC.KeyRelease, code)
        for m in reversed(mods):
            self.xtest.fake_input(self.d, self.XC.KeyRelease, self._code(m))
        self.d.sync()


def inside(outdir, scale, theme) -> int:
    sys.path.insert(0, ROOT)
    sys.path.insert(0, HERE)
    tmp = tempfile.mkdtemp(prefix="toon-walk-")
    os.environ["HOME"] = tmp
    os.environ["TTMT_CONFIG_DIR"] = os.path.join(tmp, "config")
    for k, v in (("TTMT_NO_VENV_REEXEC", "1"), ("TTMT_SELF_CHECK", "1"),
                 ("TTMT_EXTRAS_CHOOSER", "0"), ("TTMT_WEB_PANELS_FAKE", "1"),
                 ("TTMT_GRANDSTAND", "1"), ("TTMT_UI_SCALE", scale)):
        os.environ[k] = v
    try:
        return _inside(outdir, float(scale), theme)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _inside(outdir, scale, theme) -> int:
    # The UI scale as main.py sets it: before the QApplication.
    from utils.ui_scale import apply_startup_ui_scale, release_qt_env
    decision = apply_startup_ui_scale()
    import toon_render as tr
    keyring = tr.MemoryKeyring.install()
    tr.seed(theme, False, keyring.store)
    from utils.settings_manager import SettingsManager
    SettingsManager().set("strict_ttr_separation", False)
    tr.install_offline_renders()
    app = tr.app_setup()
    release_qt_env()
    import utils.launchpad_window as lw
    lw._quit_app = lambda: None
    import utils.update_checker as uc
    uc.UpdateChecker.check_async = lambda self, *, manual: True

    from PySide6.QtCore import QObject, Signal

    tee = _Tee(sys.stdout)
    sys.stdout = tee
    win = lw.LaunchpadWindow()
    sys.stdout = tee.real
    win.resize(lw.WINDOW_W, lw.WINDOW_H)
    win.move(80, 40)
    win.show()
    win.raise_()
    win.activateWindow()
    tab = win.launch_tab
    creds = tab.cred_manager
    creds._probe_complete = True
    creds._use_keyring = True
    creds._recover_password_from_compatible_backends = lambda account_id: ""
    tab._on_keyring_probe_complete(True)
    _quiet_launches(tab)

    class Bridge(QObject):
        call = Signal(object)

    bridge = Bridge()
    bridge.call.connect(lambda job: job())
    walk = Walk(app, win, bridge, tee, outdir, scale, theme, decision)
    worker = threading.Thread(target=walk.run, daemon=True)
    worker.start()
    app.exec()
    worker.join(timeout=5)
    try:
        win.shutdown()
    except Exception:  # noqa: BLE001
        pass
    print(f"[Walk] {walk.passed} pass, {walk.failed} fail "
          f"(scale {scale:g} {theme})", flush=True)
    return 0 if walk.failed == 0 and walk.finished else 1


def _quiet_launches(tab) -> None:
    """A launch stops at a stand-in: no game, no network."""
    class _Sig:
        def connect(self, *_a):
            pass

    class _Worker:
        launcher_token_obtained = _Sig()

        def login(self, *_a):
            pass

        login_with_token = register_and_login = login

        def cancel(self):
            pass

    class _Launcher:
        def is_running(self):
            return False

        def kill(self):
            pass

    def make(game, account_id):
        slot = tab._slots[game][account_id]
        slot.worker, slot.launcher = _Worker(), _Launcher()
        return slot.worker, slot.launcher

    tab._make_launchers = make


class Walk:
    def __init__(self, app, win, bridge, tee, outdir, scale, theme, decision):
        self.app, self.win, self.bridge, self.tee = app, win, bridge, tee
        self.out, self.scale, self.theme, self.decision = outdir, scale, theme, decision
        self.passed = self.failed = 0
        self.n = 0
        self.finished = False
        self.x = None

    # ── plumbing ────────────────────────────────────────────────────────
    def on_qt(self, fn, timeout=20):
        """Run fn on the Qt thread and return what it returns."""
        box = queue.Queue()

        def job():
            try:
                box.put((True, fn()))
            except Exception as exc:  # noqa: BLE001
                box.put((False, exc))

        self.bridge.call.emit(job)
        ok, value = box.get(timeout=timeout)
        if not ok:
            raise value
        return value

    def wait(self, cond, seconds=3.0) -> bool:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.on_qt(cond):
                return True
            time.sleep(0.05)
        return bool(self.on_qt(cond))

    def shot(self, name) -> str:
        self.n += 1
        path = os.path.join(self.out, f"{self.n:02d}-{name}.png")
        if shutil.which("import"):
            subprocess.run(["import", "-window", "root", path], check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
        return path

    def check(self, name, ok, saw="") -> bool:
        time.sleep(0.15)
        path = self.shot(name.split(":")[0].replace(" ", "-").lower()[:40])
        if ok:
            self.passed += 1
        else:
            self.failed += 1
        print(f"{'PASS' if ok else 'FAIL'} {name}   [{saw}]   {os.path.basename(path)}",
              flush=True)
        return bool(ok)

    def point(self, get, fx=0.5, fy=0.5):
        """Where on the X screen a widget's (fx, fy) is, in device pixels."""
        from PySide6.QtCore import QPoint

        def where():
            w = get()
            g = w.mapToGlobal(QPoint(round(w.width() * fx), round(w.height() * fy)))
            ratio = w.window().devicePixelRatioF()
            return g.x() * ratio, g.y() * ratio
        return self.on_qt(where)

    def click(self, get, fx=0.5, fy=0.5, settle=0.5):
        x, y = self.point(get, fx, fy)
        self.x.move(x, y)
        time.sleep(0.12)
        self.x.button(True)
        time.sleep(0.06)
        self.x.button(False)
        time.sleep(settle)

    def hover(self, get, fx=0.5, fy=0.5, settle=0.4):
        x, y = self.point(get, fx, fy)
        self.x.move(x, y)
        time.sleep(settle)

    def drag(self, start, dx, dy, steps=12, mid=None):
        """Press at start (device px), move by dx, dy in steps, call mid()
        before letting go, release."""
        sx, sy = start
        self.x.move(sx, sy)
        time.sleep(0.15)
        self.x.button(True)
        time.sleep(0.1)
        for i in range(1, steps + 1):
            self.x.move(sx + dx * i / steps, sy + dy * i / steps)
            time.sleep(0.03)
        time.sleep(0.4)
        seen = mid() if mid else None
        self.x.button(False)
        time.sleep(0.7)
        return seen

    def key(self, combo, settle=0.4):
        self.x.key(combo)
        time.sleep(settle)

    def focus(self):
        from PySide6.QtWidgets import QApplication
        return QApplication.focusWidget()

    def ratio(self) -> float:
        return self.on_qt(lambda: self.win.devicePixelRatioF())

    def sheet_name(self):
        return self.on_qt(self.win.open_sheet_name)

    def close_sheets(self):
        self.on_qt(lambda: self.win.open_sheet(None))
        self.wait(lambda: not self.win.toon_sheet_host.is_open(), 2)
        time.sleep(0.3)

    # ── the walk ────────────────────────────────────────────────────────
    def run(self):
        try:
            self.x = XInput()
            time.sleep(1.5)
            steps = (self.look_line, self.title_band, self.launcher, self.card_hints,
                     self.sheets_and_focus,
                     self.tab_stays_in_a_sheet, self.accounts, self.pencils, self.keysets,
                     self.settings, self.theme_with_a_sheet_open, self.reduced_motion,
                     self.keyboard_reach, self.web_page_focus)
            for step in steps:
                try:
                    step()
                except Exception as exc:  # noqa: BLE001
                    self.check(f"{step.__name__}: ran to the end", False,
                               f"{type(exc).__name__}: {exc}")
                    traceback.print_exc()
                    try:
                        self.close_sheets()
                    except Exception:  # noqa: BLE001
                        pass
            self.finished = True
        finally:
            self.on_qt(self.app.quit)

    # 0 ─ the start-up line
    def look_line(self):
        line = next((ln.strip() for ln in "".join(self.tee.lines).splitlines()
                     if ln.startswith("[Look]")), "")
        want = (f"[Look] toon fonts=ok theme={self.theme} motion=")
        surfaces = line.split("surfaces=")[-1].split(",") if "surfaces=" in line else []
        self.check("the [Look] line names the fonts, theme and all nine surfaces",
                   line.startswith(want) and sorted(surfaces) == sorted(SURFACES), line)
        self.check("the UI scale is the one asked for",
                   abs(self.ratio() - self.scale) < 0.01,
                   f"{self.decision.stamp() if hasattr(self.decision, 'stamp') else ''}"
                   f" ratio {self.ratio():g}")

    # 1 ─ the window's band: keys click, the bare band drags
    def title_band(self):
        win = self.win
        header = lambda: win.header                                     # noqa: E731

        def where():
            from PySide6.QtCore import QPoint
            g = win.mapToGlobal(QPoint(0, 0))
            return g.x(), g.y()

        start = self.on_qt(where)
        self.click(lambda: header().buttons.buttons["settings"])
        self.check("a click on the Settings key opens Settings, not a window drag",
                   self.sheet_name() == "settings" and self.on_qt(where) == start,
                   f"sheet {self.sheet_name()} window {start} -> {self.on_qt(where)}")
        # The scrim covers the whole window, band and keys included (the
        # reference's .ov is inset:0): a click on it, here where the
        # Accounts key shows through, closes the sheet and opens nothing.
        self.click(lambda: header().buttons.buttons["accounts"], 0.2, 0.5, settle=0.8)
        self.check("a click on the dimmed window outside the card closes the sheet",
                   self.sheet_name() is None, f"sheet {self.sheet_name()}")
        before = self.on_qt(lambda: header().hint_btn.is_on())
        self.click(lambda: header().hint_btn, settle=0.3)

        def toasts():
            from utils.toonkit.toast import Toast
            return [t.text() for t in win.findChildren(Toast) if t.isVisible()]
        shown = self.on_qt(toasts)
        self.check("the hint key toggles hints and says so in a toast",
                   self.on_qt(lambda: header().hint_btn.is_on()) != before
                   and len(shown) == 1 and shown[0].startswith("Hover hints are"), str(shown))
        self.click(lambda: header().hint_btn, settle=0.3)               # back as it was
        shown = self.on_qt(toasts)
        self.check("a second quick click replaces the words, no second pill",
                   self.on_qt(lambda: header().hint_btn.is_on()) == before
                   and len(shown) == 1 and shown[0].endswith("on." if before else "off."),
                   str(shown))
        self.check("... and the window stayed put", self.on_qt(where) == start,
                   f"{start} -> {self.on_qt(where)}")
        time.sleep(3.0)                                                 # the toast goes

        def blank():
            from PySide6.QtCore import QPoint
            h = header()
            p = QPoint(int(h.width() * 0.72), 44)
            while h.childAt(p) is not None and p.x() > 40:
                p -= QPoint(13, 0)
            g = h.mapToGlobal(p)
            r = h.window().devicePixelRatioF()
            return g.x() * r, g.y() * r
        r = self.ratio()
        self.drag(self.on_qt(blank), 40 * r, 30 * r, steps=10)
        moved = self.on_qt(where)
        self.check("a drag on the band's bare stretch moves the window",
                   abs(moved[0] - start[0] - 40) <= 3 and abs(moved[1] - start[1] - 30) <= 3,
                   f"{start} -> {moved}")
        self.on_qt(lambda: win.move(80, 40))
        time.sleep(0.5)

    # 2 ─ the launcher: pick, unpick, drag, Alt + arrows
    # 3b ─ a card's hover hints, and the hint key turning them off
    def card_hints(self):
        from PySide6.QtWidgets import QToolTip
        shelf = lambda: self.win.launch_tab.grandstand.shelf            # noqa: E731
        first = self.on_qt(lambda: shelf().order()[0])
        card = lambda: shelf().card_for(first)                          # noqa: E731
        name = self.on_qt(lambda: card().name_text())

        def tip():
            return QToolTip.text() if QToolTip.isVisible() else ""
        self.hover(lambda: self.win.header, settle=0.4)                 # away, so a tip can start
        self.hover(card, fy=0.85, settle=1.6)
        shown = self.on_qt(tip)
        self.check("hovering a card shows its hint in the reference's words",
                   shown == f"Add {name} to this launch", repr(shown))
        self.hover(lambda: card().star, settle=1.6)
        star = self.on_qt(tip)
        self.check("and its star's", star in ("Make main toon", "Current main toon"), repr(star))
        hint = lambda: self.win.header.hint_btn                         # noqa: E731
        self.click(hint, settle=0.4)                                    # hints off
        self.hover(card, fy=0.85, settle=1.6)
        off = self.on_qt(tip)
        self.click(hint, settle=0.4)                                    # back on
        self.check("with the hint key off the card shows none", off == "", repr(off))
        self.hover(lambda: self.win.header, settle=0.3)

    def launcher(self):
        view = lambda: self.win.launch_tab.grandstand                   # noqa: E731
        shelf = lambda: view().shelf                                    # noqa: E731
        selected = lambda: list(view().party().selected("ttr"))         # noqa: E731
        order = self.on_qt(lambda: shelf().order())
        first, second, third = order[0], order[1], order[2]

        def card(aid):
            return lambda: shelf().card_for(aid)
        self.click(card(first), fy=0.55)
        self.check("a click picks a card", self.on_qt(selected) == [first], str(self.on_qt(selected)))
        self.click(card(first), fy=0.55)
        self.check("a second click puts it back", self.on_qt(selected) == [], str(self.on_qt(selected)))

        pitch = self.on_qt(lambda: shelf().card_for(second).x() - shelf().card_for(first).x())
        r = self.ratio()
        start = self.point(card(third), 0.5, 0.55)
        dragging = self.drag(start, -2 * pitch * r, 0, mid=lambda: self.on_qt(
            lambda: shelf().is_dragging()))
        now = self.on_qt(lambda: shelf().order())
        self.check("a card dragged sideways lands where it is let go",
                   bool(dragging) and now[0] == third and self.on_qt(selected) == [],
                   f"dragging {dragging}, order {order} -> {now}")
        self.click(card(first), fy=0.55)                                # picks and focuses it
        before = self.on_qt(lambda: shelf().order())
        self.key("alt+Right", settle=0.6)
        after = self.on_qt(lambda: shelf().order())
        i = before.index(first)
        self.check("Alt + Right moves the focused card one place",
                   after.index(first) == min(i + 1, len(after) - 1), f"{before} -> {after}")
        self.key("alt+Left", settle=0.6)
        self.check("Alt + Left moves it back", self.on_qt(lambda: shelf().order()) == before,
                   str(self.on_qt(lambda: shelf().order())))
        self.click(card(first), fy=0.55)                                # unpick
        self.on_qt(lambda: view().party().clear("ttr"))

    # 3 ─ each sheet opens from its key; Esc closes it; the focus comes back
    def sheets_and_focus(self):
        for name in ("accounts", "keysets", "settings"):
            key = (lambda n=name: self.win.header.buttons.buttons[n])
            self.click(key, settle=0.9)
            self.check(f"the {name} key opens its sheet", self.sheet_name() == name,
                       f"sheet {self.sheet_name()}")
            self.key("Escape", settle=0.9)
            self.check(f"Esc closes {name}", self.sheet_name() is None,
                       f"sheet {self.sheet_name()}")
            # The keyboard way: the key has the focus, Enter, Esc.
            self.on_qt(lambda k=key: k().setFocus())
            self.key("Return", settle=0.9)
            opened = self.sheet_name()
            self.key("Escape", settle=0.9)
            back = self.on_qt(lambda k=key: self.focus() is k())
            self.check(f"Enter on the {name} key opens it, Esc gives the key its focus back",
                       opened == name and self.sheet_name() is None and back,
                       f"opened {opened}, focus on the key: {back}")

    # 4 ─ Tab goes round the sheet and never reaches the launcher
    def tab_stays_in_a_sheet(self):
        self.click(lambda: self.win.header.buttons.buttons["settings"], settle=0.9)
        sheet = lambda: self.win.toon_sheet_host.current()              # noqa: E731
        outside = []
        for _ in range(30):
            self.key("Tab", settle=0.08)
            ok = self.on_qt(lambda: self.focus() is not None and sheet().isAncestorOf(self.focus()))
            if not ok:
                outside.append(self.on_qt(lambda: type(self.focus()).__name__))
        self.check("30 Tabs in Settings never leave the sheet", not outside,
                   f"left it for {outside[:3]}" if outside else "all 30 inside")
        self.close_sheets()

    # 5 ─ Accounts: gear, add, trash then Cancel, row drag
    def accounts(self):
        win = self.win
        sheet = lambda: win.accounts_sheet                              # noqa: E731
        self.click(lambda: win.header.buttons.buttons["accounts"], settle=0.9)
        ids = self.on_qt(lambda: [a.id for a in win.accounts_backend.accounts("ttr")])
        self.click(lambda: sheet().row(ids[1]).gear, settle=0.8)
        self.check("the gear opens the sign-in panel under its row",
                   self.on_qt(lambda: sheet().open_mode() == sheet().EDIT
                              and sheet().panel() is not None and sheet().panel().isVisible()),
                   f"mode {self.on_qt(lambda: sheet().open_mode())}")
        self.key("Escape", settle=0.6)
        self.check("Esc closes the panel, the sheet stays",
                   self.on_qt(lambda: sheet().open_mode()) is None
                   and self.sheet_name() == "accounts", f"mode {self.on_qt(lambda: sheet().open_mode())}")

        self.click(lambda: sheet().lists["ttr"].add_key, settle=0.9)
        self.check("+ Add account drops a new row in with its panel open",
                   self.on_qt(lambda: sheet().open_mode() == sheet().ADD
                              and any(r.is_draft() for r in sheet().lists["ttr"].rows)),
                   f"mode {self.on_qt(lambda: sheet().open_mode())}")
        self.close_sheets()

        def toast():
            from utils.toonkit.toast import Toast
            return [t.text() for t in win.findChildren(Toast) if t.isVisible()]
        self.check("closed with no username, the draft goes with a toast",
                   self.on_qt(lambda: not any(r.is_draft() for r in sheet().lists["ttr"].rows))
                   and any("not added" in t for t in self.on_qt(toast)), str(self.on_qt(toast)))
        time.sleep(2.5)

        self.click(lambda: win.header.buttons.buttons["accounts"], settle=0.9)
        self.click(lambda: sheet().row(ids[2]).trash, settle=0.9)
        asked = self.on_qt(lambda: win.toon_popup_host.is_open())
        inside_card = []
        for _ in range(8):
            self.key("Tab", settle=0.08)
            inside_card.append(self.on_qt(
                lambda: self.focus() is not None and win.toon_popup_host.isAncestorOf(self.focus())))

        def cancel_key():
            from utils.toonkit.soft_key import SoftKey
            return next(k for k in win.toon_popup_host.findChildren(SoftKey)
                        if k.text() == "Cancel" and k.isVisible())
        self.check("the trash asks first, and Tab stays inside the question",
                   asked and all(inside_card), f"asked {asked}, inside {inside_card}")
        self.click(cancel_key, settle=0.9)
        kept = self.on_qt(lambda: [a.id for a in win.accounts_backend.accounts("ttr")])
        self.check("Cancel keeps the account", kept == ids
                   and not self.on_qt(lambda: win.toon_popup_host.is_open()), str(kept))

        r = self.ratio()
        row_h = self.on_qt(lambda: sheet().row(ids[1]).y() - sheet().row(ids[0]).y())
        start = self.point(lambda: sheet().row(ids[0]), 0.45, 0.5)
        dragging = self.drag(start, 0, (row_h + 8) * r,
                             mid=lambda: self.on_qt(lambda: sheet().lists["ttr"].is_dragging()))
        now = self.on_qt(lambda: [a.id for a in win.accounts_backend.accounts("ttr")])
        shelf = self.on_qt(lambda: win.launch_tab.grandstand.shelf.order())
        self.check("a row dragged down one place is saved, and the launcher follows",
                   bool(dragging) and now[:2] == [ids[1], ids[0]] and shelf[:2] == now[:2],
                   f"dragging {dragging}, {ids} -> {now}, shelf {shelf}")
        self.close_sheets()

    # 6 ─ the pencil: from a card and from Accounts, and the way back
    def pencils(self):
        win = self.win
        shelf = lambda: win.launch_tab.grandstand.shelf                 # noqa: E731
        first = self.on_qt(lambda: shelf().order()[0])
        card = lambda: shelf().card_for(first)                          # noqa: E731
        self.hover(card, 0.5, 0.5, settle=0.6)
        self.click(lambda: card().pencil, settle=1.0)
        self.check("a card's pencil opens Appearance",
                   self.on_qt(lambda: win.toon_sheet_host.current() is win.appearance_sheet
                              and win.toon_sheet_host.is_open()),
                   f"current {self.on_qt(lambda: type(win.toon_sheet_host.current()).__name__)}")
        self.key("Escape", settle=1.0)
        self.check("Esc closes it to the launcher", self.on_qt(
            lambda: not win.toon_sheet_host.is_open()), f"sheet {self.sheet_name()}")

        self.click(lambda: win.header.buttons.buttons["accounts"], settle=0.9)
        aid = self.on_qt(lambda: win.accounts_backend.accounts("ttr")[1].id)
        self.click(lambda: win.accounts_sheet.row(aid).pencil, settle=1.0)
        opened = self.on_qt(lambda: win.toon_sheet_host.current() is win.appearance_sheet)
        self.key("Escape", settle=1.2)
        back = self.sheet_name()
        row_focused = self.on_qt(lambda: self.focus() is not None and (
            self.focus() is win.accounts_sheet.row(aid)
            or win.accounts_sheet.row(aid).isAncestorOf(self.focus())))
        self.check("from the Accounts pencil, closing comes back to Accounts on that row",
                   opened and back == "accounts" and row_focused,
                   f"opened {opened}, back to {back}, row focused {row_focused}")
        self.close_sheets()

    # 7 ─ Keysets: bind a key, Esc cancels a listen, row drag, keyset 1 pinned
    def keysets(self):
        win = self.win
        self.click(lambda: win.header.buttons.buttons["keysets"], settle=0.9)
        sheet = lambda: win._sheets["keysets"]                          # noqa: E731
        page = lambda: sheet().game_page()                              # noqa: E731
        while self.on_qt(lambda: len(sheet().rows())) < 3:
            self.click(lambda: page().add_key, settle=1.0)
        rows = lambda: sheet().rows()                                   # noqa: E731
        set2 = self.on_qt(lambda: rows()[1].set_id)
        set3 = self.on_qt(lambda: rows()[2].set_id)
        self.click(lambda: page().row(set2).edit_key, settle=1.0)
        board = lambda: sheet().board()                                 # noqa: E731
        self.click(lambda: board().keys["forward"], settle=0.5)
        listening = self.on_qt(lambda: board().listening())
        self.key("i", settle=0.8)
        bound = self.on_qt(lambda: page().row(set2).caps[0].text())
        self.check("a key clicked waits, and the next key pressed is bound",
                   listening == "forward" and bound == "I",
                   f"listening {listening}, forward cap now {bound!r}")
        self.click(lambda: board().keys["left"], settle=0.5)
        listening = self.on_qt(lambda: board().listening())
        self.key("Escape", settle=0.6)
        self.check("Esc cancels the wait; the sheet stays open",
                   listening == "left" and self.on_qt(lambda: board().listening()) is None
                   and self.sheet_name() == "keysets",
                   f"listening {listening} -> {self.on_qt(lambda: board().listening())}, "
                   f"sheet {self.sheet_name()}")

        r = self.ratio()
        pitch = self.on_qt(lambda: page().row(set3).y() - page().row(set2).y())
        start = self.point(lambda: page().row(set3).caps[1], 0.5, 0.5)
        dragging = self.drag(start, 0, -(pitch + 6) * r,
                             mid=lambda: self.on_qt(lambda: page().rows.is_dragging()))
        ids = self.on_qt(lambda: [row.set_id for row in rows()])
        self.check("a row dragged up one place renumbers (an open editor closes first)",
                   bool(dragging) and ids[1:3] == [set3, set2], f"dragging {dragging}, {ids}")
        base = self.on_qt(lambda: rows()[0].set_id)
        start = self.point(lambda: rows()[0].caps[1], 0.5, 0.5)
        dragging = self.drag(start, 0, 2 * pitch * r,
                             mid=lambda: self.on_qt(lambda: page().rows.is_dragging()))
        self.check("keyset 1 does not move", not dragging
                   and self.on_qt(lambda: rows()[0].set_id) == base, f"dragging {dragging}")
        self.close_sheets()

    # 8 ─ Settings: every tab, the Keep-Alive question, a chord key
    def settings(self):
        win = self.win
        self.click(lambda: win.header.buttons.buttons["settings"], settle=0.9)
        sheet = lambda: win.settings_sheet                              # noqa: E731
        tabs = self.on_qt(lambda: sheet().tabs.keys())
        shown = []
        for key in tabs:
            self.click(lambda k=key: sheet().tabs.key_widget(k), settle=0.6)
            ok = self.on_qt(lambda k=key: sheet().current() == k and sheet().page(k).isVisible())
            shown.append(ok)
            self.check(f"the {key} tab shows its page", ok, f"current {self.on_qt(sheet().current)}")

        self.click(lambda: sheet().tabs.key_widget("features"), settle=0.6)

        def keep_alive_switch():
            import utils.toonkit as tk
            row = sheet().keep_alive_row()
            return next(w for w in row.findChildren(tk.Switch))
        self.on_qt(lambda: sheet().features_page.ensure_visible(sheet().keep_alive_row()))
        time.sleep(0.4)
        was = self.on_qt(lambda: keep_alive_switch().isChecked())
        self.click(keep_alive_switch, settle=0.9)
        asked = self.on_qt(lambda: win.toon_popup_host.is_open())
        inside = []
        for _ in range(8):
            self.key("Tab", settle=0.08)
            inside.append(self.on_qt(
                lambda: self.focus() is not None and win.toon_popup_host.isAncestorOf(self.focus())))
        self.key("Escape", settle=0.9)
        self.check("Keep-Alive asks first; Tab stays in the question; Esc leaves it off",
                   not was and asked and all(inside)
                   and not self.on_qt(lambda: keep_alive_switch().isChecked())
                   and not self.on_qt(lambda: win.toon_popup_host.is_open()),
                   f"asked {asked}, inside {all(inside)}, "
                   f"switch {self.on_qt(lambda: keep_alive_switch().isChecked())}")

        def chord_key():
            from utils.widgets.launchpad.settings_toon import ChordKey
            keys = [k for k in sheet().features_page.findChildren(ChordKey) if k.isVisible()]
            return keys[0]
        self.on_qt(lambda: sheet().features_page.ensure_visible(chord_key()))
        time.sleep(0.4)
        before = self.on_qt(lambda: chord_key().text())
        self.click(chord_key, settle=0.4)
        capturing = self.on_qt(lambda: chord_key().is_capturing())
        self.key("ctrl+shift+F9", settle=0.9)
        if self.on_qt(lambda: win.toon_popup_host.is_open()):
            self.key("Escape", settle=0.6)                              # a clash: keep it there
        after = self.on_qt(lambda: chord_key().text())
        self.check("a chord key waits for a chord and shows the one pressed",
                   capturing and after != before and "F9" in after,
                   f"{before!r} -> capturing {capturing} -> {after!r}")
        self.close_sheets()

    # 9 ─ the theme switched with a sheet open
    def theme_with_a_sheet_open(self):
        win = self.win
        self.click(lambda: win.header.buttons.buttons["settings"], settle=0.9)
        sheet = lambda: win.settings_sheet                              # noqa: E731
        self.click(lambda: sheet().tabs.key_widget("app"), settle=0.6)

        def option(row_title, text):
            import utils.toonkit as tk
            row = next(r for r in sheet().page("app").findChildren(tk.Row)
                       if r.title() == row_title)
            return next(k for k in row.findChildren(tk.SoftKey) if k.text() == text)
        other = "Light" if self.theme == "dark" else "Dark"

        def fade():
            import utils.toonkit as tk
            return tk.fx.fade_layer(win.container) is not None
        self.click(lambda: option("Appearance", other), settle=0.05)
        fading = self.on_qt(fade)
        self.check(f"{other}: the window cross-fades into it, the sheet in the picture",
                   fading, f"a fading picture over the window: {fading}")
        self.wait(lambda: not fade(), 2)
        dark = self.on_qt(lambda: win._is_dark())
        parts = self.on_qt(lambda: (sheet()._dark, win.header._dark,
                                    win.toon_sheet_host.current() is sheet()))
        self.check(f"{other} with Settings open: the window and the sheet follow",
                   dark == (other == "Dark") and parts[0] == dark and parts[1] == dark and parts[2],
                   f"dark {dark}, sheet {parts[0]}, header {parts[1]}, still open {parts[2]}")
        mine = "Dark" if self.theme == "dark" else "Light"
        self.click(lambda: option("Appearance", mine), settle=1.0)
        self.check(f"and back to {mine}", self.on_qt(lambda: win._is_dark()) == (mine == "Dark"),
                   f"dark {self.on_qt(lambda: win._is_dark())}")
        self.close_sheets()

    # 10 ─ reduced motion
    def reduced_motion(self):
        win = self.win

        def opens_moving():
            """Open Keysets and say whether the sheet starts a move."""
            from utils.toonkit import motion
            win.open_sheet("keysets")
            return motion.running(win.toon_sheet_host, "sheet")
        moving_before = self.on_qt(opens_moving)
        time.sleep(0.6)
        self.close_sheets()
        self.click(lambda: win.header.buttons.buttons["settings"], settle=0.9)
        sheet = lambda: win.settings_sheet                              # noqa: E731
        self.click(lambda: sheet().tabs.key_widget("app"), settle=0.6)

        def on_key():
            import utils.toonkit as tk
            row = next(r for r in sheet().page("app").findChildren(tk.Row)
                       if r.title() == "Reduce motion")
            return next(k for k in row.findChildren(tk.SoftKey) if k.text() == "On")
        self.on_qt(lambda: sheet().page("app").ensure_visible(on_key()))
        time.sleep(0.3)
        self.click(on_key, settle=0.6)

        def reduced():
            from utils.toonkit import motion
            return motion.reduced()
        self.close_sheets()
        moving_after = self.on_qt(opens_moving)
        self.check("Reduce motion On: the kit reads it, and a sheet comes up with no move",
                   moving_before and self.on_qt(reduced) and not moving_after,
                   f"before: moves {moving_before}; after: reduced {self.on_qt(reduced)}, "
                   f"moves {moving_after}")
        self.close_sheets()


    # 11 ─ keys a screen-reader or keyboard player needs
    def keyboard_reach(self):
        from PySide6.QtCore import Qt
        from utils import toonkit as tk
        win = self.win
        hint = lambda: win.header.hint_btn                              # noqa: E731
        self.on_qt(lambda: win.header.buttons.buttons["accounts"].setFocus(Qt.TabFocusReason))
        self.key("shift+Tab", settle=0.5)
        on_hint = self.on_qt(lambda: self.focus() is hint())
        ring = self.on_qt(lambda: tk.FocusRing.showing_for(hint()))
        before = self.on_qt(lambda: hint().is_on())
        self.key("space", settle=0.4)
        toggled = self.on_qt(lambda: hint().is_on()) != before
        self.key("space", settle=0.4)                                   # back as it was
        self.check("Shift + Tab from Accounts reaches the hint key, ringed; Space toggles it",
                   on_hint and ring and toggled,
                   f"focus on it {on_hint}, ring {ring}, toggled {toggled}")
        time.sleep(2.5)                                                 # the toast goes

        shelf = win.launch_tab.grandstand.shelf
        first = self.on_qt(lambda: shelf.order()[0])
        self.on_qt(lambda: win.launch_tab._open_appearance_sheet("ttr", first))
        time.sleep(1.0)
        disc = lambda: win.appearance_sheet.framing.disc               # noqa: E731
        self.on_qt(lambda: win.appearance_sheet.page_.ensure_visible(disc()))
        self.on_qt(lambda: disc().setFocus(Qt.TabFocusReason))
        time.sleep(0.3)
        before = self.on_qt(lambda: disc().frame())
        self.key("shift+Right", settle=0.6)
        after = self.on_qt(lambda: disc().frame())
        ring = self.on_qt(lambda: tk.FocusRing.showing_for(disc()))
        self.check("the framing disc takes the focus, ringed; Shift + Right moves the toon right",
                   after[1] > before[1] and after[2] == before[2] and ring,
                   f"offset {before[1]:.3f},{before[2]:.3f} -> {after[1]:.3f},{after[2]:.3f}, "
                   f"ring {ring}")
        self.click(lambda: win.appearance_sheet.undo_key, settle=0.6)
        self.close_sheets()

    # 13 ─ a press into a web page (the crash D3's accessibility factory caused)
    def web_page_focus(self):
        """A real press into a QtWebEngine page inside the window, with the
        kit loaded and every surface built. Not a docked site page: the walk
        runs the fake web engine, because the real one loads the sites from
        the network, and nothing in the app points a site at a local page.
        So the page is a QWebEngineView with a local page, laid over the
        launcher: the same focus path a docked page takes (the view's
        delegate item asks for its accessibility interface as it takes the
        focus). With a Python accessibility factory the app segfaulted here."""
        from PySide6.QtWidgets import QApplication
        win = self.win
        self.close_sheets()
        box = {}

        def make():
            try:
                from PySide6.QtWebEngineWidgets import QWebEngineView
            except ImportError as exc:
                return str(exc)
            view = QWebEngineView(win.container)
            view.setGeometry(win.container.rect().adjusted(60, 140, -60, -220))
            view.loadFinished.connect(lambda ok: box.setdefault("loaded", ok))
            view.setHtml("<body style='background:#fff;font:20px sans-serif'>"
                         "<p>A local page</p><input value='hello'></body>")
            view.show()
            view.raise_()
            box["view"] = view
            return ""

        missing = self.on_qt(make)
        if missing or not self.wait(lambda: "loaded" in box, 25):
            print(f"SKIP a press into a web page: QtWebEngine "
                  f"{'is not here: ' + missing if missing else 'loaded no page here'}",
                  flush=True)
            if "view" in box:
                self.on_qt(lambda: box["view"].deleteLater())
            return
        view = box["view"]
        self.click(lambda: view, 0.3, 0.3, settle=1.5)

        def in_page():
            w = QApplication.focusWidget()
            return w is not None and (w is view or view.isAncestorOf(w))
        took = self.on_qt(in_page)
        self.key("Tab", settle=0.6)
        self.check("a press into a web page in the window takes the focus, and the app lives",
                   took and self.on_qt(lambda: view.isVisible()),
                   f"focus in page {took}, then Tab: still running")
        self.on_qt(view.deleteLater)
        time.sleep(0.3)


if __name__ == "__main__":
    sys.exit(main())
