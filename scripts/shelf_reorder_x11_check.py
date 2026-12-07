"""Check card reorder on the real launchpad window under X11, with XTEST.

Card order is launch order (toon redesign handoff): drag a card sideways or
press Alt + Left / Right on it, and the shelf, the stored order, the
Accounts list and Play's launch order all follow. This starts the real
LaunchpadWindow on the xcb platform, seeded like scripts/toon_render.py
(the handoff's four TTR accounts), and drives it with real pointer and key
events through the XTEST extension, then reads back what changed. It also
clicks the title band's keys (a key press is its own click, never a window
drag) and drags the band's bare stretch (that moves the window).

    python scripts/shelf_reorder_x11_check.py --xvfb      # own Xvfb + openbox
    python scripts/shelf_reorder_x11_check.py             # the current DISPLAY

Under --xvfb this is a construction check (openbox, no compositor). It never
starts a game: a launch stops at a stand-in that records the sign-in.
Needs python-xlib. Qt's xcb plugin needs the libraries in
~/.local/share/ttmt-xcb-libs on the build server (see the script's env).
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
XCB_LIBS = os.path.expanduser(
    "~/.local/share/ttmt-xcb-libs/root/usr/lib/x86_64-linux-gnu")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--xvfb", action="store_true",
                    help="start a private Xvfb and openbox and run inside them")
    ap.add_argument("--display", default=None)
    ap.add_argument("--shots", default=None,
                    help="save the window mid-drag and after each step here")
    ap.add_argument("--inside", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.inside:
        return inside(a.shots)

    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "xcb"
    env.pop("QT_SCALE_FACTOR", None)
    if os.path.isdir(XCB_LIBS):
        env["LD_LIBRARY_PATH"] = XCB_LIBS + (
            ":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
    servers = []
    try:
        if a.xvfb:
            display = a.display
            if not display:
                n = 97                    # two checks on one display collide
                while os.path.exists(f"/tmp/.X11-unix/X{n}") or \
                        os.path.exists(f"/tmp/.X{n}-lock"):
                    n += 1
                display = f":{n}"
            env["DISPLAY"] = display
            env.pop("XAUTHORITY", None)
            env.pop("WAYLAND_DISPLAY", None)
            servers.append(subprocess.Popen(
                ["Xvfb", display, "-screen", "0", "1600x1000x24", "-nolisten", "tcp"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
            time.sleep(1.0)
            servers.append(subprocess.Popen(["openbox"], env=env,
                                            stdout=subprocess.DEVNULL,
                                            stderr=subprocess.DEVNULL))
            time.sleep(1.0)
        cmd = [sys.executable, os.path.abspath(__file__), "--inside"]
        if a.shots:
            cmd += ["--shots", os.path.abspath(a.shots)]
        return subprocess.call(cmd, env=env)
    finally:
        for s in reversed(servers):
            s.terminate()
            try:
                s.wait(timeout=3)
            except subprocess.TimeoutExpired:
                s.kill()


# ── Inside the display ─────────────────────────────────────────────────────

class X:
    """XTEST pointer and keys on the display Qt is using."""

    def __init__(self):
        from Xlib import X as XC, XK, display
        from Xlib.ext import xtest
        self.XC, self.XK, self.xtest = XC, XK, xtest
        self.d = display.Display()

    def _sync(self):
        self.d.sync()

    def move(self, x, y):
        self.xtest.fake_input(self.d, self.XC.MotionNotify, x=int(x), y=int(y))
        self._sync()

    def button(self, down: bool):
        self.xtest.fake_input(self.d, self.XC.ButtonPress if down else self.XC.ButtonRelease, 1)
        self._sync()

    def key(self, name: str, down: bool):
        code = self.d.keysym_to_keycode(self.XK.string_to_keysym(name))
        self.xtest.fake_input(self.d, self.XC.KeyPress if down else self.XC.KeyRelease, code)
        self._sync()


def inside(shots=None) -> int:
    sys.path.insert(0, ROOT)
    sys.path.insert(0, HERE)
    tmp = tempfile.mkdtemp(prefix="shelf-reorder-")
    os.environ["HOME"] = tmp
    os.environ["TTMT_CONFIG_DIR"] = os.path.join(tmp, "config")
    for k, v in (("TTMT_NO_VENV_REEXEC", "1"), ("TTMT_SELF_CHECK", "1"),
                 ("TTMT_EXTRAS_CHOOSER", "0"), ("TTMT_WEB_PANELS_FAKE", "1"),
                 ("TTMT_GRANDSTAND", "1"), ("TTMT_UI_SCALE", "off")):
        os.environ[k] = v
    try:
        return _run(tmp, shots)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _run(tmp, shots=None) -> int:
    import toon_render as tr
    keyring = tr.MemoryKeyring.install()
    tr.seed("light", False, keyring.store)
    # The app holds a keyboard grab while a game is focused under strict
    # separation; no game here, but keep the check free of it.
    from utils.settings_manager import SettingsManager
    SettingsManager().set("strict_ttr_separation", False)
    tr.install_offline_renders()
    app = tr.app_setup()
    import utils.launchpad_window as lw
    lw._quit_app = lambda: None
    import utils.update_checker as uc
    uc.UpdateChecker.check_async = lambda self, *, manual: True

    from PySide6.QtCore import QCoreApplication, QEvent, QPoint
    from PySide6.QtWidgets import QApplication

    def pump(seconds=0.05):
        end = time.monotonic() + seconds
        while True:
            app.processEvents()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            if time.monotonic() >= end:
                return
            time.sleep(0.01)

    win = lw.LaunchpadWindow()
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

    signed_in, signed_at = [], []

    class _Sig:
        def connect(self, *_a):
            pass

    class _Worker:
        launcher_token_obtained = _Sig()

        def __init__(self, aid):
            self.aid = aid

        def login(self, *_a):
            signed_in.append(self.aid)
            signed_at.append(time.monotonic())

        def login_with_token(self, *_a):
            self.login()

        def register_and_login(self, *_a, **_k):
            self.login()

        def cancel(self):
            pass

    class _Launcher:
        def is_running(self):
            return False

        def kill(self):
            pass

    def make(game, account_id):
        slot = tab._slots[game][account_id]
        slot.worker, slot.launcher = _Worker(account_id), _Launcher()
        return slot.worker, slot.launcher

    import tabs.launch_tab as lt
    engine = os.path.join(tmp, "engine")
    binary = lt.engine_binary_path(engine)
    os.makedirs(os.path.dirname(binary), exist_ok=True)
    open(binary, "w").close()
    tab._make_launchers = make
    tab._get_engine_dir = lambda game: engine
    pump(1.5)

    view = tab.grandstand
    shelf = view.shelf
    names = {a[0]: a[2][0][0] for a in tr.TTR_ACCOUNTS}
    HECTOR, FLOSSBUD, HIRO, BUFFET = (a[0] for a in tr.TTR_ACCOUNTS)

    def show(ids):
        return [names.get(i, i) for i in ids]

    def stored():
        return [a.id for a in creds.get_accounts_metadata("ttr")]

    results = []

    def check(what, ok, detail=""):
        results.append(ok)
        print(f"{'PASS' if ok else 'FAIL'}  {what}" + (f"   ({detail})" if detail else ""),
              flush=True)

    x = X()
    print(f"[Check] display {os.environ.get('DISPLAY')} platform "
          f"{QApplication.platformName()}  window {win.isVisible()}", flush=True)

    def centre(widget, dx=0, dy=0):
        g = widget.mapToGlobal(QPoint(widget.width() // 2, widget.height() // 2))
        return g.x() + dx, g.y() + dy

    def shot(name):
        if shots:
            os.makedirs(shots, exist_ok=True)
            win.grab().save(os.path.join(shots, name + ".png"))
            # And the screen as X shows it: the frameless window, its corners.
            if shutil.which("import"):
                subprocess.run(["import", "-window", "root",
                                os.path.join(shots, name + "-screen.png")],
                               check=False, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=20)

    shot("0-start")

    def body(card):
        """A point on the card's art, clear of its chips."""
        g = card.mapToGlobal(QPoint(card.width() // 2, card.height() // 2 + 10))
        return g.x(), g.y()

    # 1 ─ drag Hiro (third) to the front, in 12 pointer steps
    before = shelf.order()
    hiro = shelf.card_for(HIRO)
    pitch = shelf.card_for(FLOSSBUD).x() - shelf.card_for(HECTOR).x()
    sx, sy = body(hiro)
    x.move(sx, sy)
    pump(0.15)
    x.button(True)
    pump(0.1)
    for i in range(1, 13):
        x.move(sx - round(2 * pitch * i / 12), sy)
        pump(0.03)
    mid = shelf.is_dragging()
    shot("1-mid-drag")
    x.button(False)
    pump(0.6)
    shot("2-dropped")
    check("a sideways drag starts a drag", mid)
    want = [HIRO, HECTOR, FLOSSBUD, BUFFET]
    check("the drop puts Hiro first on the shelf", shelf.order() == want,
          f"{show(before)} -> {show(shelf.order())}")
    check("the order is stored (credentials)", stored() == want, str(show(stored())))
    check("the Accounts list has the same order",
          [a.id for a in win.accounts_backend.accounts("ttr")] == want)
    check("dropping is not picking", view.party().selected("ttr") == [])
    xs = [shelf.card_for(a).x() for a in want]
    check("the cards stand in their slots after the drop",
          all(b - a == pitch for a, b in zip(xs, xs[1:])), str(xs))

    # 2 ─ a 3 px wobble on Chinese Buffet is a pick, not a drag
    bx, by = body(shelf.card_for(BUFFET))
    x.move(bx, by)
    pump(0.1)
    x.button(True)
    pump(0.05)
    x.move(bx - 3, by)
    pump(0.05)
    x.button(False)
    pump(0.3)
    check("a 3 px wobble picks the card", view.party().selected("ttr") == [BUFFET])
    check("... and moves nothing", shelf.order() == want)

    # 3 ─ click Flossbud (picks and focuses it), then Alt + Left twice
    fx, fy = body(shelf.card_for(FLOSSBUD))
    x.move(fx, fy)
    pump(0.1)
    x.button(True)
    pump(0.05)
    x.button(False)
    pump(0.3)
    flossbud = shelf.card_for(FLOSSBUD)
    focus = QApplication.focusWidget()
    check("the click focused Flossbud's card",
          focus is flossbud or (focus is not None and flossbud.isAncestorOf(focus)),
          f"focus: {type(focus).__name__ if focus else None}")
    for _ in range(2):
        x.key("Alt_L", True)
        x.key("Left", True)
        x.key("Left", False)
        x.key("Alt_L", False)
        pump(0.5)
    want = [FLOSSBUD, HIRO, HECTOR, BUFFET]
    check("Alt + Left twice moves Flossbud to the front", shelf.order() == want,
          str(show(shelf.order())))
    check("... stored", stored() == want)
    focus = QApplication.focusWidget()
    check("... and the moved card keeps the keyboard",
          shelf.card_for(FLOSSBUD) is flossbud and (
              focus is flossbud or (focus is not None and flossbud.isAncestorOf(focus))),
          f"focus: {type(focus).__name__ if focus else None}")
    x.key("Alt_L", True)
    x.key("Right", True)
    x.key("Right", False)
    x.key("Alt_L", False)
    pump(0.5)
    want = [HIRO, FLOSSBUD, HECTOR, BUFFET]
    check("Alt + Right moves it back one place", shelf.order() == want,
          str(show(shelf.order())))

    # 4 ─ Play: picked Buffet then Flossbud, the star on Flossbud; the cards
    #     stand Hiro, Flossbud, Hector, Buffet -> Flossbud signs in first
    #     because of where its card is, Buffet second
    check("the star is on Flossbud", view.party().star("ttr") == FLOSSBUD)
    ribbons = [shelf.card_for(a).ribbon_text() for a in (FLOSSBUD, BUFFET)]
    check("the ribbons follow card order", ribbons == ["1", "2"], str(ribbons))
    px, py = centre(view.hero.play_button) if hasattr(view.hero, "play_button") \
        else (None, None)
    if px is None:
        view.hero.play_clicked.emit()
    else:
        x.move(px, py)
        pump(0.1)
        x.button(True)
        pump(0.05)
        x.button(False)
    pump(lt.PARTY_STAGGER_MS / 1000 + 0.5)
    gap = round((signed_at[1] - signed_at[0]) * 1000) if len(signed_at) == 2 else None
    check("Play signs in by card order", signed_in == [FLOSSBUD, BUFFET],
          str(show(signed_in)))
    check("... 650 ms apart", gap is not None and 640 <= gap <= 800, f"{gap} ms")
    shot("3-after-play")

    # 5 ─ the title band: a key press is the key's click, never a window
    #     drag (the kit's keys are painted widgets, not QAbstractButtons);
    #     the band's bare stretch still drags the window
    header = win.header

    def where():
        pump(0.3)
        g = win.mapToGlobal(QPoint(0, 0))
        return g.x(), g.y()

    def click_at(px, py):
        x.move(px, py)
        pump(0.1)
        x.button(True)
        pump(0.08)
        x.button(False)
        pump(0.5)

    start = where()
    settings_key = header.buttons.buttons["settings"]
    click_at(*centre(settings_key))
    check("a click on the Settings key opens Settings",
          win.open_sheet_name() == "settings", str(win.open_sheet_name()))
    check("... and does not move the window", where() == start, f"{start} -> {where()}")
    pump(0.6)
    click_at(*centre(settings_key))
    pump(0.6)
    check("a second click closes it", win.open_sheet_name() is None,
          str(win.open_sheet_name()))
    hints_before = header.hint_btn.is_on()
    click_at(*centre(header.hint_btn))
    check("a click on the hint key toggles hover hints",
          header.hint_btn.is_on() != hints_before)
    check("... and does not move the window", where() == start, f"{start} -> {where()}")
    click_at(*centre(header.hint_btn))                 # back as it was

    blank = QPoint(int(header.width() * 0.72), 44)
    while header.childAt(blank) is not None and blank.x() > 40:
        blank -= QPoint(13, 0)
    g = header.mapToGlobal(blank)
    x.move(g.x(), g.y())
    pump(0.1)
    x.button(True)
    pump(0.15)
    for i in range(1, 11):
        x.move(g.x() + 4 * i, g.y() + 3 * i)
        pump(0.03)
    x.button(False)
    moved = where()
    check("a drag on the band's bare stretch moves the window",
          abs(moved[0] - start[0] - 40) <= 3 and abs(moved[1] - start[1] - 30) <= 3,
          f"{start} -> {moved}")
    shot("4-band")

    # 6 ─ a fresh window reads the stored order back
    win.shutdown()
    win.close()
    pump(0.3)
    from utils.credentials_manager import CredentialsManager
    again = [a.id for a in CredentialsManager().get_accounts_metadata("ttr")]
    check("the order survives a restart", again == want, str(show(again)))

    ok = all(results)
    print(f"[Check] {'ALL PASS' if ok else 'FAILED'}: {sum(results)}/{len(results)}",
          flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
