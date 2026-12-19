"""The Roll Call program: one of the three windows, picked by ``--mode``.

    --mode install|update|uninstall|glowup
                                      which window (default install; glowup is
                                      the updater window, glowup.py)
    --demo [scenario]                 play it on a timer, touching nothing:
                                      fresh, upgrade, same, newer, running, fail;
                                      glowup also: unsure, declined, handoff, stuck
    --toon FILE                       glowup --demo: show this PNG as the toon
    --auto                            click the forward path unattended and exit
                                      0 finished / 1 failed / 2 cancelled
    --auto-wipe                       uninstall --auto: also remove user data
    --shots DIR                       save a PNG of the window at every state
    --self-check                      build and paint every window off screen,
                                      exit 0 if the art and the type loaded

Anything else on the command line belongs to the engine (what Setup passes).
Exit 3 means the window could not start at all; Setup then falls back to its
own wizard.
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
import time

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_CANCELLED = 2
EXIT_COULD_NOT_START = 3

MODES = ("install", "update", "uninstall", "glowup")
DEMOS = ("fresh", "upgrade", "same", "newer", "running", "fail",
         "unsure", "declined", "handoff", "stuck")
DEFAULT_DEMO = {"glowup": "upgrade"}

# The updater window (glowup.py) takes every update: the app's own "Restart &
# update" (Setup passes --mode update) and Setup double-clicked over an OLDER
# install (--mode install). False puts both back on the Roll Call update and
# install windows, whose code stays until the design is settled.
GLOWUP_FOR_UPDATES = True


def window_for(mode: str, engine) -> tuple[str, bool]:
    """(window, handoff) for Setup's --mode. The Updater exe passes glowup.
    A same or newer install stays with the install window (Repair, Install
    anyway); no install at all is a fresh install."""
    if mode == "glowup":
        return "glowup", False
    if not GLOWUP_FOR_UPDATES:
        return mode, False
    if mode == "update":
        return "glowup", True
    if mode == "install":
        from utils.rollcall.glowup import relation
        if relation(engine.installed(), engine.flavor()) == "older":
            return "glowup", False
    return mode, False


def _elevated() -> bool:
    try:
        from utils.game_start import running_elevated
        return running_elevated()
    except Exception:  # noqa: BLE001 (unreadable counts as elevated)
        return True


def log(message: str) -> None:
    """Print, and append to ttmt-rollcall.log in the temp directory: the
    frozen build has no console. Not when this process runs as
    administrator: the player's %TEMP% is theirs to point anywhere (the
    engine keeps its own admin-only log then)."""
    line = f"[RollCall] {message}"
    try:
        print(line, flush=True)
    except Exception:  # noqa: BLE001
        pass
    if _elevated():
        return
    try:
        path = os.path.join(tempfile.gettempdir(), "ttmt-rollcall.log")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {line}\n")
    except OSError:
        pass


def _parse(argv):
    parser = argparse.ArgumentParser(prog="rollcall", add_help=True)
    parser.add_argument("--mode", choices=MODES, default="install")
    parser.add_argument("--demo", nargs="?", const="", choices=DEMOS + ("",), default=None)
    parser.add_argument("--toon", default="")
    parser.add_argument("--auto", action="store_true")
    parser.add_argument("--auto-wipe", action="store_true")
    parser.add_argument("--shots", default="")
    parser.add_argument("--self-check", action="store_true")
    return parser.parse_known_args(argv)


def _os_reduced_motion() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        enabled = ctypes.c_int(1)
        # SPI_GETCLIENTAREAANIMATION
        if ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0):
            return not bool(enabled.value)
    except Exception:  # noqa: BLE001
        pass
    return False


def _demo_engine(mode: str, scenario: str):
    from utils.rollcall.engine import FakeEngine, Flavor, Installed
    flavor = Flavor(version="v0.8.0-alpha.2", build=412, payload_bytes=221_000_000)
    directory = "C:\\Users\\Flossbud\\AppData\\Local\\Programs\\ToonTown MultiTool"
    if mode == "glowup":
        return _glowup_demo_engine(flavor, directory, scenario)
    installed = None
    if mode != "install" or scenario in ("same", "running"):
        installed = Installed("v0.8.0-alpha.2", 412, directory, False)
    if scenario == "upgrade":
        installed = Installed("v0.8.0-alpha.1", 380, directory, False)
    elif scenario == "newer":
        installed = Installed("v0.8.1", 460, directory, False)
    return FakeEngine(
        flavor=flavor, installed=installed, running=scenario == "running",
        fail_at=1 if scenario == "fail" else None,
        duration_ms=6000 if mode != "install" else 7500,
        previous_version="v0.8.0-alpha.1" if mode == "update" else "")


def _glowup_demo_engine(flavor, directory: str, scenario: str):
    """The updater window's scenarios: upgrade (the whole run), running,
    stuck (the app will not close), fail, unsure (a failure that cannot
    vouch for the restore), declined (the elevation prompt), handoff (the
    app's own Restart & update), fresh (not installed), same, newer."""
    from utils.rollcall.engine import FakeEngine, Installed
    old = {"same": ("v0.8.0-alpha.2", 412), "newer": ("v0.8.1", 460)}.get(
        scenario, ("v0.8.0-alpha.1", 380))
    installed = None if scenario == "fresh" else Installed(old[0], old[1], directory, False)
    return FakeEngine(
        flavor=flavor, installed=installed,
        running=scenario in ("running", "stuck", "handoff"),
        fail_at=2 if scenario in ("fail", "unsure") else None,
        intact=scenario != "unsure", declined=scenario == "declined",
        close_fails=scenario == "stuck", close_ms=1500 if scenario in ("running", "stuck") else 0,
        duration_ms=9000, previous_version="v0.8.0-alpha.1" if scenario == "handoff" else "")


def _toon_file(path: str):
    """A ToonPick for --toon (demos and renders)."""
    from utils.rollcall import glowup_toon as toons
    if not path:
        return None
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError:
        return toons.default(toons.NO_CONFIG)
    if not toons.valid_png(data):
        return toons.default(toons.BAD_IMAGE)
    return toons.ToonPick("file", "", data)


def build_window(mode: str, engine, *, engine_name: str = "fake", handoff: bool = False,
                 toon=None):
    if mode == "glowup":
        from utils.rollcall.glowup import GlowupWindow
        return GlowupWindow(engine, handoff=handoff, engine_name=engine_name, toon=toon, log=log)
    if mode == "update":
        from utils.rollcall.updater import UpdateWindow
        return UpdateWindow(engine)
    if mode == "uninstall":
        from utils.rollcall.uninstaller import UninstallerWindow
        return UninstallerWindow(engine)
    from utils.rollcall.installer import InstallerWindow
    return InstallerWindow(engine)


class Shots:
    """Saves the window as a PNG a moment after every state change."""

    SETTLE_MS = 900

    def __init__(self, window, directory: str):
        from PySide6.QtCore import QTimer
        self._window = window
        self._dir = directory
        self._n = 0
        self._QTimer = QTimer
        os.makedirs(directory, exist_ok=True)
        window.state_changed.connect(self._on_state)
        self._on_state(window.state)

    def _on_state(self, state: str) -> None:
        self._QTimer.singleShot(self.SETTLE_MS, lambda s=state: self.save(s))

    def save(self, label: str) -> str:
        self._n += 1
        path = os.path.join(self._dir, f"{self._n:02d}-{label}.png")
        try:
            self._window.grab().save(path)
        except Exception as error:  # noqa: BLE001
            log(f"shot failed: {error}")
        return path


def _log_auto_state(write, state: str) -> None:
    # All local users can read an elevated run's log. Only fixed state
    # names may go there, never the displayed text or a toon stamp.
    if state in ("idle", "newer", "maint", "busy", "run", "ask", "stopping",
                 "undone", "fail", "done", "check", "closing", "ready", "unpack",
                 "install", "running", "absent", "current"):
        write(f"state: {state}")


class AutoDriver:
    """Clicks the forward path so a machine can run the whole window."""

    CLICK_MS = 700
    LINGER_MS = 1800
    GLOWUP_DONE_MS = 4000        # glowup.DONE_OPEN_MS, then the app starting

    def __init__(self, app, window, mode: str, wipe: bool, state_log=log):
        from PySide6.QtCore import QTimer
        self._app = app
        self._window = window
        self._mode = mode
        self._wipe = wipe
        self._state_log = state_log
        self._QTimer = QTimer
        self.exit_code: int | None = None
        self._readies = 0
        window.state_changed.connect(self._on_state)
        self._on_state(window.state)

    def _controls(self):
        own = getattr(self._window, "controls", None)
        return own() if own is not None else self._window.stage.copy.controls()

    def _button(self, kinds, text: str = ""):
        for control in self._controls():
            if getattr(control, "kind", "") in kinds and (not text or control.text() == text):
                return control
        return None

    def _click(self, kinds, text: str = "") -> None:
        def go():
            button = self._button(kinds, text)
            if button is not None and button.isEnabled():
                button.click()
        self._QTimer.singleShot(self.CLICK_MS, go)

    def _exit(self, code: int, linger_ms: int = 0) -> None:
        self.exit_code = code
        log(f"auto: exit {code}")
        self._QTimer.singleShot(linger_ms or self.LINGER_MS, lambda: self._app.exit(code))

    def _on_state(self, state: str) -> None:
        _log_auto_state(self._state_log, state)
        if state == "fail":
            self._exit(EXIT_FAILED)
        elif state == "undone":
            self._exit(EXIT_CANCELLED)
        elif self._mode == "install":
            if state == "idle":
                self._click(("gold",))
            elif state == "newer":
                self._click(("ghost",), "Install anyway")
            elif state == "maint":
                self._click(("ghost",), "Repair")
            elif state == "busy":
                self._click(("gold",))
            elif state == "done":
                self._exit(EXIT_OK)
        elif self._mode == "uninstall":
            if state == "idle":
                self._window.set_wipe(self._wipe)
                self._click(("red",))
            elif state == "busy":
                self._click(("red",))
            elif state == "done":
                self._exit(EXIT_OK)
        elif self._mode == "update":
            if state == "done":
                self._exit(EXIT_OK)
        elif self._mode == "glowup":
            if state == "ready":
                self._readies += 1
                if self._readies > 1:
                    self._exit(EXIT_CANCELLED)      # a cancel or a declined prompt
                else:
                    self._click(("gold",))
            elif state == "running":
                if getattr(self._window, "copy_key", "") == "running_stuck":
                    self._exit(EXIT_CANCELLED)      # the app would not close: nothing changed
                else:
                    self._click(("gold",))
            elif state == "done":
                # Done opens the app after a moment and closes the window,
                # which ends the program: give it that moment.
                self._exit(EXIT_OK, linger_ms=self.GLOWUP_DONE_MS)
            elif state in ("absent", "current", "newer"):
                self._exit(EXIT_OK)


def self_check(shots: str = "") -> int:
    """Build and paint every window with the timer engine. Proves the frozen
    build carries its art and its type."""
    from PySide6.QtGui import QImage
    from utils.rollcall import fonts, paint
    problems = []
    if not fonts.ensure_loaded():
        problems.append("fonts missing: " + ", ".join(fonts.missing()))
    for index in range(1, 5):
        for pose in ("wave", "bust"):
            if paint.toon_pixmap(index, pose, 64, 1.0).isNull():
                problems.append(f"toon{index}-{pose}.png missing")
    if paint.wordmark(32, 1.0).isNull():
        problems.append("wordmark missing")
    from utils.rollcall import glowup
    for name in glowup.assets_missing():
        problems.append(f"{name} missing")
    for mode in MODES:
        window = build_window(mode, _demo_engine(mode, DEFAULT_DEMO.get(mode, "fresh")))
        image: QImage = window.grab().toImage()
        if image.isNull() or image.width() < 100:
            problems.append(f"{mode} window did not paint")
        elif shots:
            os.makedirs(shots, exist_ok=True)
            image.save(os.path.join(shots, f"self-check-{mode}.png"))
        window.close_now()
    if problems:
        for problem in problems:
            log(f"self-check: {problem}")
        return EXIT_COULD_NOT_START
    log("self-check OK")
    return EXIT_OK


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    pre = argparse.ArgumentParser(add_help=False)
    pre.add_argument("--mode", default="")
    early, rest = pre.parse_known_args(argv)
    if early.mode == "remove-settings":
        # No window: an elevated uninstall window starts this at the
        # player's level to remove the settings folder (engine_inno).
        from utils.rollcall.engine_inno import remove_settings_main
        return remove_settings_main(rest)
    args, extra = _parse(argv)
    if _elevated():
        args.shots = ""
    try:
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication(sys.argv[:1])
        from utils import gui_gc
        gui_gc.install(app, label="Roll Call")
        from utils.rollcall import motion
        motion.set_reduced(_os_reduced_motion())
        if args.self_check:
            return self_check(args.shots)
        if args.demo is not None:
            scenario = args.demo or DEFAULT_DEMO.get(args.mode, "fresh")
            engine, engine_name = _demo_engine(args.mode, scenario), "fake"
            mode, handoff = args.mode, scenario == "handoff"
        else:
            from utils.rollcall.engine_inno import build_engine
            engine, engine_name = build_engine(args.mode, extra), "inno"
            mode, handoff = window_for(args.mode, engine)
            if mode != args.mode:
                log(f"{args.mode} run: the updater window takes it")
        window = build_window(mode, engine, engine_name=engine_name, handoff=handoff,
                              toon=_toon_file(args.toon) if args.demo is not None else None)
    except Exception as error:  # noqa: BLE001
        import traceback
        log(f"could not start: {error}\n{traceback.format_exc()}")
        return EXIT_COULD_NOT_START

    if mode != "glowup":          # the updater window stamps itself once it knows its toon
        log(f"{mode} window, engine={engine_name}, {engine.flavor().version}")
    shots = Shots(window, args.shots) if args.shots else None
    state_log = engine.log if engine_name == "inno" else log
    driver = AutoDriver(app, window, mode, args.auto_wipe, state_log) if args.auto else None
    window.centre_on_screen()
    window.show()
    window.raise_()
    window.activateWindow()
    if mode in ("update", "glowup"):
        # On screen first; only then is the app asked to go.
        QTimer.singleShot(0, window.start)
    code = app.exec()
    if shots is not None:
        shots.save("exit")
    if driver is not None and driver.exit_code is not None:
        code = driver.exit_code
    return int(code)


if __name__ == "__main__":
    sys.exit(main())
