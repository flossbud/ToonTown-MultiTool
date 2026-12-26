"""The real app for the stand-in checks: main.py run in this process, with
nothing leaving the machine and a command line on stdin. Case Q (the app
starts, quits and restarts while games are open; scripts/standin_restart.py)
starts this in place of the checks' app role, so what starts and quits is
the product's own path: main.py, the instance guard, the Launchpad with its
tray, strips and arranger, and its shutdown.

Before main.py runs:
  - the tripwire (scripts/standin_launch.py) refuses any connect, send or
    name lookup in Python's sockets that is not loopback (the toon renders
    and the update check use them), and web panels are off
    (TTMT_WEB_PANELS=0; they are the app's only Qt networking). The X11
    check also runs everything in a network namespace with loopback only;
  - QApplication is wrapped so that a bridge object is made on the main
    thread when the app makes its QApplication; stdin lines reach it queued,
    so every command runs on the app's main thread;
  - create_arranger is wrapped so the arranger's place() calls are recorded.

Commands, one per line on stdin; answers on stdout:
  STATUS                 STATUS {json} (with the toon popup up, if any, and
                         whether the administrator strip shows)
  MOVES <since>          MOVES [[t, window, rect, ok], ...]
  QUIT tray              the tray menu's "Quit MultiTool" action is triggered
  QUIT strip <window>    the strip home menu's "Quit MultiTool" row, on that
                         toon's strip (the handler its click calls)
  KEYSET <window> <id>   the toon's keyset, as its strip's keyset menu sets it
  PASSTHRU <window> 0|1  the toon's passthru, as its strip sets it
  KEYSETS                KEYSETS [set, ...]: the game "ttr"'s keysets
  ADDKEYSET <name>       DONE ADDKEYSET <id>: a keyset with the WASD walk keys
  EDIT <game>            DONE EDIT {focus}: the launchpad's add-account form
                         opens and its password field takes the focus. The
                         username stays empty, so nothing can be written
                         (ToonAccountsSheet._commit needs one); only made-up
                         letters are typed there, never Enter
  FOCUS                  FOCUS {focus}: the widget with the keyboard focus,
                         whether it takes text, what the password field holds
  EDITCLOSE              DONE EDITCLOSE {accounts}: both fields emptied and
                         the draft dropped (close_editor(force=True))
  FOCUSPW                FOCUSPW {focus}: the password field takes the focus
                         again (the editor moves it to the username after
                         it opens; the window gives it back elsewhere)
  NOTEXT                 NOTEXT {focus}: the launchpad asks for the front and
                         no widget of it keeps the keyboard focus (no text
                         field: the text focus gate stays off)
Lines of its own: APPMAIN TRIPWIRE {...} first, APPMAIN UP pid=<pid> once the
main window exists, APPMAIN EXIT code=<code> when main.py returns. And
APPTRACE <t> <what> lines, on the stand-ins' clock (standin_common.now), for
the way to a toon's name: the window list as it changes, detection enabled,
each fetch scheduled and started, each connect to an API port (by host,
with its outcome) and each answer applied.

A test fixture: nothing here is part of the app.
"""
from __future__ import annotations

import json
import os
import runpy
import sys
import threading
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

from standin_common import now  # noqa: E402
from standin_launch import TRIPWIRE  # noqa: E402

MAIN_WINDOW = "MultiToonToolMainWindow"
MOVES: list = []
MOVES_LOCK = threading.Lock()
BRIDGE = None


def out(text: str) -> None:
    sys.stdout.write(text + "\n")              # one write: never split by another thread
    sys.stdout.flush()


def find_window():
    from PySide6.QtWidgets import QApplication
    for w in QApplication.topLevelWidgets():
        if w.objectName() == MAIN_WINDOW and hasattr(w, "session"):
            return w
    return None


def status(w) -> dict:
    from standin_windows import arrange_strips_state
    st: dict = {"pid": os.getpid(), "tripwire": TRIPWIRE.status(), "t": now()}
    if w is None:
        st["window"] = None
        return st
    g = w.frameGeometry()
    st["window"] = {"visible": w.isVisible(), "minimized": w.isMinimized(),
                    "xid": int(w.winId()), "geom": [g.x(), g.y(), g.width(), g.height()]}
    wm, session = w.window_manager, w.session
    svc = session.input_service
    st["windows"] = [str(x) for x in wm.get_window_ids()]
    st["launch_order"] = bool(wm.launch_order())
    waiting = list(getattr(session, "_slot_waiting", []) or [])
    st["seats"] = [{"wid": t.window_id, "slot": t.slot, "keyset": t.keyset_id,
                    "passthru": t.passthru, "name": t.name,
                    "waiting": bool(t.slot < len(waiting) and waiting[t.slot])}
                   for t in session.toons()]
    st.update(arrange_strips_state(getattr(w, "arranger", None), getattr(w, "strips", None)))
    try:
        st["holds"] = [[h.key, [list(p) for p in (h.sends or ())], h.focus]
                       for h in list(svc.holds.entries())]
    except RuntimeError:
        st["holds"] = None
    led = getattr(svc, "_ledger", None)
    st["lines"] = ({w: how for w, (how, _src) in led.snapshot().items()}
                   if led is not None else None)
    fsm = getattr(svc, "_chat_fsm", None)
    st["fsm"] = fsm.state.name if fsm is not None else None
    thread = getattr(svc, "thread", None)
    st["input"] = {"running": bool(getattr(svc, "running", False)),
                   "alive": bool(thread is not None and thread.is_alive())}
    tray = getattr(w, "tray", None)
    try:
        from PySide6.QtWidgets import QSystemTrayIcon
        st["tray"] = {"available": QSystemTrayIcon.isSystemTrayAvailable(),
                      "shown": bool(tray is not None and tray.tray.isVisible())}
    except Exception as e:  # noqa: BLE001
        st["tray"] = repr(e)
    try:
        st["cards"] = json.loads(json.dumps(w.launch_tab.launch_overview(), default=str))
    except Exception as e:  # noqa: BLE001
        st["cards"] = repr(e)
    try:
        host = getattr(w, "toon_popup_host", None)
        card = host.current() if host is not None else None
        st["popup"] = ({"title": card.title(), "keys": [k.text() for k in card.keys()]}
                       if card is not None else None)
    except Exception as e:  # noqa: BLE001
        st["popup"] = repr(e)
    strip = getattr(w, "admin_notice_banner", None)
    st["admin_strip"] = bool(strip is not None and strip.isVisible())
    return st


def focus_info(w) -> dict:
    from PySide6.QtWidgets import QApplication, QLineEdit
    fw = QApplication.focusWidget()
    sheet = getattr(w, "accounts_sheet", None) if w is not None else None
    ed = getattr(sheet, "_editor", None)
    pw = getattr(ed, "password", None)
    return {"widget": type(fw).__name__ if fw is not None else None,
            "takes_text": isinstance(fw, QLineEdit),
            "password_field": fw is not None and fw is pw,
            "password_text": pw.text() if pw is not None else None,
            "username_text": ed.username.text() if ed is not None else None,
            "username_read_only": bool(ed is not None and ed.username.isReadOnly()),
            "window_active": bool(w is not None and w.isActiveWindow()),
            "window_xid": int(w.winId()) if w is not None else None}


def handle(line: str) -> None:
    w = BRIDGE.window if BRIDGE is not None else None
    cmd, _, rest = line.strip().partition(" ")
    try:
        if cmd == "STATUS":
            out("STATUS " + json.dumps(status(w), default=str))
        elif cmd == "MOVES":
            since = float(rest) if rest else 0.0
            with MOVES_LOCK:
                moves = [m for m in MOVES if m[0] >= since]
            out("MOVES " + json.dumps(moves))
        elif cmd == "QUIT":
            how, _, wid = rest.partition(" ")
            out(f"DONE QUIT {how}")                # before: the quit may not come back
            if how == "tray":
                w.tray.quit_action.trigger()
            elif how == "strip":
                from utils.strips.popovers import home as home_mod
                w.strips._home_row(wid, home_mod.QUIT)
            else:
                out(f"ERROR QUIT {how}?")
        elif cmd == "KEYSET":
            wid, keyset = rest.split()
            w.session.set_keyset(wid, keyset)
            out(f"DONE KEYSET {wid} {keyset}")
        elif cmd == "PASSTHRU":
            wid, on = rest.split()
            w.session.set_passthru(wid, on == "1")
            out(f"DONE PASSTHRU {wid} {on}")
        elif cmd == "ARRANGENOW":
            w.arranger.arrange_now()
            out("DONE ARRANGENOW")
        elif cmd == "KEYSETS":
            out("KEYSETS " + json.dumps(w.keymap_manager.get_sets("ttr"), default=str))
        elif cmd == "ADDKEYSET":
            from standin_common import WASD
            sid = w.keymap_manager.add_set("ttr", rest or "WASD", WASD)
            out(f"DONE ADDKEYSET {sid}")
        elif cmd == "EDIT":
            from PySide6.QtCore import Qt
            if w.accounts_sheet._editor is None:
                w.open_add(rest or "ttr")
            ed = w.accounts_sheet._editor
            # Read-only: no stray letter can land in the one field that
            # would let a close write an account.
            ed.username.setReadOnly(True)
            ed.username.clear()
            ed.password.clear()
            w.raise_()
            w.activateWindow()
            ed.password.setFocus(Qt.OtherFocusReason)
            out("DONE EDIT " + json.dumps(focus_info(w)))
        elif cmd == "MENUITEM":
            # The open strip menu of a toon: its items, and where one of
            # them is on the screen (a real click goes there).
            wid, key = rest.split()
            menu = w.strips.popovers.open_content(wid)
            if menu is None or not hasattr(menu, "items"):
                out("MENUITEM " + json.dumps({"open": False}))
            else:
                items = list(menu.items())
                i = next((n for n, it in enumerate(items) if it.key == key), None)
                at = None
                if i is not None:
                    from standin_windows import native_point
                    at = native_point(menu, menu.mapToGlobal(menu.pill_rect(i).center()
                                                             .toPoint()))
                out("MENUITEM " + json.dumps({
                    "open": True, "labels": [it.label for it in items],
                    "checked": items[i].checked if i is not None else None, "at": at}))
        elif cmd == "STRIPPIC":
            # A picture of a toon's strip as it is on the screen now.
            wid, path = rest.split(" ", 1)
            surface = w.strips.follower.surface(wid)
            ok = surface is not None and surface.grab().save(path)
            out(f"DONE STRIPPIC {bool(ok)}")
        elif cmd == "FOCUS":
            out("FOCUS " + json.dumps(focus_info(w)))
        elif cmd == "FOCUSPW":
            from PySide6.QtCore import Qt
            w.accounts_sheet._editor.password.setFocus(Qt.OtherFocusReason)
            out("FOCUSPW " + json.dumps(focus_info(w)))
        elif cmd == "NOTEXT":
            from PySide6.QtWidgets import QApplication
            w.raise_()
            w.activateWindow()
            fw = QApplication.focusWidget()
            if fw is not None:
                fw.clearFocus()
            out("NOTEXT " + json.dumps(focus_info(w)))
        elif cmd == "SAVEDIALOG":
            # The Logs page's Export: the system's own Save dialog on
            # Windows. Opened from the event loop, so this answers at once.
            from PySide6.QtCore import QTimer
            card = w.debug_tab.card
            card.append("[Check] a line to export")
            w.raise_()
            w.activateWindow()
            QTimer.singleShot(0, card._on_export)
            out("SAVEDIALOG opening")
        elif cmd == "EDITCLOSE":
            ed = w.accounts_sheet._editor
            if ed is not None:
                ed.username.clear()
                ed.password.clear()
            w.accounts_sheet.close_editor(force=True)
            out("DONE EDITCLOSE " + json.dumps(
                {"accounts": len(w.accounts_backend.accounts("ttr")),
                 "editor": w.accounts_sheet._editor is not None}))
        else:
            out(f"ERROR unknown command {cmd!r}")
    except Exception as e:  # noqa: BLE001
        out(f"ERROR {cmd}: {e!r} " + traceback.format_exc().replace("\n", " | ")[-600:])


def install_bridge(app) -> None:
    """On the main thread, inside the app's own QApplication(): the object
    stdin lines are handed to, and a look every 200 ms for the main window."""
    global BRIDGE
    from PySide6.QtCore import QObject, QTimer, Signal

    class Bridge(QObject):
        line = Signal(str)

        def __init__(self) -> None:
            super().__init__()
            self.window = None
            self.line.connect(handle)
            self.timer = QTimer(self)
            self.timer.timeout.connect(self.look)
            self.timer.start(200)

        def look(self) -> None:
            if self.window is None:
                self.window = find_window()
                if self.window is not None:
                    self.timer.stop()
                    trace("up")
                    out(f"APPMAIN UP pid={os.getpid()}")

    BRIDGE = Bridge()

    def read() -> None:
        for raw in sys.stdin:
            BRIDGE.line.emit(raw.rstrip("\n"))   # queued to the main thread

    threading.Thread(target=read, daemon=True).start()


def wrap_qapplication() -> None:
    import PySide6.QtWidgets as qw
    real = qw.QApplication

    class CheckedApplication(real):
        def __init__(self, *a, **k) -> None:
            super().__init__(*a, **k)
            install_bridge(self)

    qw.QApplication = CheckedApplication


def wrap_arranger() -> None:
    import utils.arrange.controller as ac
    real = ac.create_arranger

    def create_arranger(*a, **k):
        arranger = real(*a, **k)
        backend = getattr(arranger, "_backend", None)
        if backend is not None:
            real_place = backend.place

            def place(wid, outer):
                ok = real_place(wid, outer)
                with MOVES_LOCK:
                    MOVES.append((now(), str(wid), list(outer), bool(ok)))
                return ok
            backend.place = place
        return arranger

    ac.create_arranger = create_arranger


def trace(what: str) -> None:
    out(f"APPTRACE {now():.1f} {what}")


def wrap_name_trace() -> None:
    import http.client
    import services.toon_session as ts
    import services.window_manager as wm_mod
    import utils.ttr_api as api

    real_assign = wm_mod.WindowManager.assign_windows
    real_enable = wm_mod.WindowManager.enable_detection

    def assign_windows(self, *a, **k):
        before = list(self.ttr_window_ids)
        r = real_assign(self, *a, **k)
        if list(self.ttr_window_ids) != before:
            trace(f"wm-list {list(self.ttr_window_ids)}")
        return r

    def enable_detection(self, *a, **k):
        trace("wm-detection-enabled")
        return real_enable(self, *a, **k)

    wm_mod.WindowManager.assign_windows = assign_windows
    wm_mod.WindowManager.enable_detection = enable_detection

    real_schedule = ts.ToonSession._schedule_fetch
    real_fetch = ts.ToonSession._fetch_toon_data
    real_apply = ts.ToonSession._apply_ttr_data

    def _schedule_fetch(self, delay_ms=None):
        f = sys._getframe(1)
        trace(f"fetch-scheduled delay={self.FETCH_DELAY_MS if delay_ms is None else delay_ms}"
              f" active={self._fetch_timer.isActive()} by {f.f_code.co_name}"
              f" < {f.f_back.f_code.co_name if f.f_back else '?'}")
        return real_schedule(self, delay_ms)

    def _fetch_toon_data(self):
        trace(f"fetch-start wids={list(self._order)}")
        return real_fetch(self)

    def _apply_ttr_data(self, payload):
        trace(f"names-applied {payload[2][0] if payload and len(payload) > 2 else None}")
        return real_apply(self, payload)

    ts.ToonSession._schedule_fetch = _schedule_fetch
    ts.ToonSession._fetch_toon_data = _fetch_toon_data
    ts.ToonSession._apply_ttr_data = _apply_ttr_data

    class TracedConnection(http.client.HTTPConnection):
        def connect(self):
            t0 = now()
            try:
                super().connect()
            except OSError as e:
                trace(f"api-connect {self.host} {self.port} refused-or-failed "
                      f"{now() - t0:.0f}ms {type(e).__name__}")
                raise
            trace(f"api-connect {self.host} {self.port} ok {now() - t0:.0f}ms")

    # ttr_api's own name only: http.client itself is untouched for everyone else.
    import types
    api.http = types.SimpleNamespace(client=types.SimpleNamespace(
        HTTPConnection=TracedConnection, HTTPException=http.client.HTTPException))


def main() -> int:
    TRIPWIRE.install()
    out("APPMAIN TRIPWIRE " + json.dumps(TRIPWIRE.status()))
    if not (TRIPWIRE.in_place() and TRIPWIRE.selftest):
        out("ERROR the tripwire is not in place: main.py is not started")
        return 2
    os.environ["TTMT_WEB_PANELS"] = "0"
    os.environ["TTMT_NO_VENV_REEXEC"] = "1"
    from scripts.rig_keyring import install_null_keyring
    install_null_keyring()
    wrap_qapplication()
    wrap_arranger()
    wrap_name_trace()
    sys.argv = [os.path.join(ROOT, "main.py")]
    code = 0
    try:
        runpy.run_path(os.path.join(ROOT, "main.py"), run_name="__main__")
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    out(f"APPMAIN EXIT code={code} tripwire={json.dumps(TRIPWIRE.status())}")
    return code


if __name__ == "__main__":
    sys.exit(main())
