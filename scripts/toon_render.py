"""Render the real launchpad window offscreen, one PNG per state.

The construction check for the toon redesign: the real LaunchpadWindow (not
a stand-in), seeded with the design handoff's sample data, walked through
every state the handoff has a screenshot for, plus a few it does not. Files
are named like the handoff's screenshots so a render and its reference sit
side by side; ``--compare`` also writes them as one picture.

    python scripts/toon_render.py OUTDIR [--theme light|dark|both]
                                         [--scale 1,0.8,1.25,1.5]
                                         [--only 01,07,22] [--cc two]
                                         [--compare] [--list]

Seed (docs/design/design_handoff_toon_redesign/reference/demo-launcher.js):
four TTR accounts - Hector Pepperoni / demouser27, Flossbud / demouser (the
main toon), Hiro / samplealt, Chinese Buffet / examplename with two toons -
their saved looks (CUSTOM in the demo) and their Rendition renders from
reference/assets/rendition/, put where ToonRenderStore reads them; nothing
is fetched. Corporate Clash is empty, or holds two accounts with --cc two.

Each theme and scale runs in its own process on a fresh config folder: the
scale has to be set before Qt starts (QT_SCALE_FACTOR, as utils/ui_scale
does), and a fresh folder means no state leaks from one run to the next.

A state the app does not have yet is skipped with a line saying why, so the
script works on today's window and keeps working as surfaces are converted.
Output: OUTDIR/ at scale 1, OUTDIR/scale-<s>/ otherwise, each with
index-<theme>.txt (every state: written or skipped, whether it is in the new
look yet - new, part, old - and its reference).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HANDOFF = os.path.join(ROOT, "docs", "design", "design_handoff_toon_redesign")
if not os.path.isdir(os.path.join(HANDOFF, "reference")):
    # docs/ is not tracked: a worktree reads the main checkout's copy. (A
    # renders folder made inside the worktree is not a handoff.)
    _main = os.path.join(os.path.dirname(os.path.dirname(ROOT)), "docs", "design",
                         "design_handoff_toon_redesign")
    if os.path.isdir(_main):
        HANDOFF = _main
RENDITION = os.path.join(HANDOFF, "reference", "assets", "rendition")

# ── The seed ───────────────────────────────────────────────────────────────

TTR_ACCOUNTS = (
    # id, username, toons [(name, dna, species)], look
    ("29c699ad", "demouser27", [
        ("Hector Pepperoni",
         "74130101016c1b5f1b5110250025250104002959000a0500000000202c00012b00", "duck")],
     {"accent": "#d9a04e", "pose": "portrait-surprise",
      "portrait": {"gradient": {"start": "#56c856", "end": "#e6d35a"},
                   "pattern": {"name": "chevrons", "color": "#ffffff"}}}),
    ("b724ab77", "demouser", [
        ("Flossbud",
         "7401020101030003009d1b2500252501040007000000000005c100120000000000", "dog")],
     {"portrait": {"gradient": {"start": "#82a4ff", "end": "#002a97"},
                   "pattern": {"name": "stars", "color": "#ffffff"}}}),
    ("ad6c821b", "samplealt", [
        ("Hiro",
         "740001010108200820090214000808010400202b00000000000000202c00011200", "dog")],
     {"accent": "#854ae7",
      "portrait": {"gradient": {"start": "#b1c7ff", "end": "#ff7b7b"},
                   "pattern": {"name": "dots", "color": "#000000"}}}),
    ("69430c06", "examplename", [
        # The demo says two toons and names one. The second has no render:
        # it shows the app's "no picture yet" look wherever it appears.
        ("Chinese Buffet",
         "74050102013b1b301bb31b12001212010400113800020000016000000000020800", "cat"),
        ("Lil Dumpling", "", "mouse")],
     {"accent": "#7c7cf0", "pose": "waving",
      "portrait": {"gradient": {"start": "#4a5fe7", "end": "#9c8cf2"},
                   "pattern": {"name": "dots", "color": "#ffffff"}}}),
)
MAIN_TTR = "b724ab77"           # Flossbud: the demo's GAMES.ttr.main
CC_ACCOUNTS = (                 # --cc two: Clash has no art, stock heads
    ("c1a55001", "clashdemo2", [("Professor Pickles", "", "bear")],
     {"accent": "#ff8f4d"}),
    ("c1a55002", "deku_clash", [("Captain Crumbs", "", "rabbit")], {}),
)
PASSWORD = "hunter2secret"
NO_PASSWORD = "ad6c821b"        # the account the failed sign-in state uses

# ── The states ─────────────────────────────────────────────────────────────
# (key, light file, dark file or None for "<key>-dark", reference) - the
# reference is the handoff's screenshot, or its recapture where the
# screenshot is a copy of 01.


# The surfaces each state shows, by the names converted surfaces register
# with utils.toonkit.look (the [Look] line's surfaces=). The index's "look"
# column says whether a state is already all in the new look ("new"), partly
# ("part") or not at all ("old"), so a milestone's pairs can be picked out.
STATE_SURFACES = {
    **{k: ("shell", "launcher")
       for k in ("01", "02", "03", "04", "04b", "04c", "04d", "04e", "05", "05b")},
    **{k: ("shell", "accounts") for k in ("06", "07", "07b", "07c", "07d")},
    **{k: ("shell", "appearance") for k in ("08", "08b", "08c", "08d", "08e")},
    "09": ("shell", "keysets"), "10": ("shell", "keysets"),
    **{k: ("shell", "settings") for k in ("11", "12", "13", "14", "15", "16", "18")},
    "17": ("shell", "settings", "logs"),
    **{k: ("shell", "launcher", "popups") for k in ("19", "20", "21", "22", "23", "40", "41")},
    **{k: ("shell", "update") for k in ("42", "43", "44", "45")},
    # No kit surface: the extras setup step and the web panels' windows keep
    # their own look ("own" in the index).
    **{k: () for k in ("46", "47", "48")},
}


def look_of(key: str, converted) -> str:
    if key in STATE_SURFACES and not STATE_SURFACES[key]:
        return "own"
    wanted = STATE_SURFACES.get(key, ())
    have = [s for s in wanted if s in converted]
    if wanted and len(have) == len(wanted):
        return "new"
    return "part" if have else "old"


def _ref(name: str) -> str:
    rec = os.path.join(HANDOFF, "recaptured", name + ".png")
    if os.path.exists(rec):
        return rec
    return os.path.join(HANDOFF, "screenshots", name + ".png")


STATES = [
    ("01", "01-launcher-idle", None),
    ("02", "02-launcher-selected", "24-dark-launcher"),        # 24 has three picked
    ("03", "03-launcher-launching", None),
    ("04", "04-launcher-running", None),
    ("04b", "04b-launcher-failed", None),
    ("04c", "04c-launcher-card-states", None),
    ("04d", "04d-launcher-session-states", None),
    ("04e", "04e-launcher-keyring-advisory", None),
    ("05", "05-launcher-cc-empty", None),
    ("05b", "05b-launcher-cc-two", None),
    ("06", "06-accounts", "25-dark-accounts"),
    ("07", "07-accounts-edit", None),
    ("07b", "07b-accounts-launch-question", None),
    ("07c", "07c-accounts-fix-login", None),
    ("07d", "07d-accounts-add", None),
    ("08", "08-appearance", "26-dark-appearance"),
    ("08b", "08b-appearance-palette", None),
    ("08c", "08c-appearance-pose-framing", None),
    ("08d", "08d-appearance-no-render", None),
    ("08e", "08e-appearance-clash", None),
    ("09", "09-keysets", None),
    ("10", "10-keysets-edit", "27-dark-keysets"),             # 27 has the editor open
    ("11", "11-settings-features", "28-dark-settings-features"),
    ("12", "12-settings-strips", None),
    ("13", "13-settings-sites", None),
    ("14", "14-settings-games", None),
    ("15", "15-settings-app", None),
    ("16", "16-settings-advanced", None),
    ("17", "17-settings-logs", "29-dark-settings-logs"),
    ("18", "18-settings-about", None),
    ("19", "19-popup-keep-alive", "30-dark-popup-keep-alive"),
    ("20", "20-popup-clear-credentials", None),
    ("21", "21-popup-xdotool", None),
    ("22", "22-popup-login-failed", "31-dark-popup-login-failed"),
    ("23", "23-popup-cc-update-failed", None),
    # Not in the handoff: surfaces that had no mock, drawn in its language.
    ("40", "40-popup-cc-install-picker", None),
    ("41", "41-popup-cc-compat-picker", None),
    ("42", "42-update-offer", None),
    ("43", "43-update-downloading", None),
    ("44", "44-update-paused", None),
    ("45", "45-whats-new", None),
    # Site pages keep their own look (not kit surfaces): Back on each, lit.
    ("46", "46-extras-setup-back", None),
    ("47", "47-docked-site-back", None),
    ("48", "48-popped-site-back", None),
]


def out_name(state, theme: str) -> str:
    key, light, dark = state
    if theme == "light":
        return light
    if dark:
        return dark
    num, _, rest = light.partition("-")
    return f"{num}-dark-{rest}"


def ref_for(state, theme: str) -> str | None:
    key, light, dark = state
    name = light if theme == "light" else dark
    if not name:
        return None
    path = _ref(name)
    return path if os.path.exists(path) else None


# ── Parent: one child per (scale, theme) ───────────────────────────────────

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", nargs="?")
    ap.add_argument("--theme", default="both", choices=("light", "dark", "both"))
    ap.add_argument("--scale", default="1",
                    help="comma list, e.g. 1,0.8,1.25,1.5 (default 1)")
    ap.add_argument("--only", default="",
                    help="comma list of state keys (01,04b,22) or name parts")
    ap.add_argument("--cc", default="empty", choices=("empty", "two"),
                    help="Corporate Clash accounts for the whole run "
                         "(05b always seeds two)")
    ap.add_argument("--compare", action="store_true",
                    help="also write compare/<name>.png: reference | render")
    ap.add_argument("--list", action="store_true", help="list the states and exit")
    ap.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)

    if a.list:
        for st in STATES:
            refs = [ref_for(st, t) for t in ("light", "dark")]
            print(f"{st[0]:4} {st[1]:30} ref: "
                  + ", ".join(os.path.relpath(r, HANDOFF) for r in refs if r))
        return 0
    if not a.outdir:
        ap.error("OUTDIR is required")
    if a.child:
        return child(a)

    scales = [s.strip() for s in a.scale.split(",") if s.strip()]
    themes = ("light", "dark") if a.theme == "both" else (a.theme,)
    status = 0
    for scale in scales:
        sub = a.outdir if float(scale) == 1.0 else os.path.join(a.outdir, f"scale-{scale}")
        for theme in themes:
            cmd = [sys.executable, os.path.abspath(__file__), sub, "--child",
                   "--theme", theme, "--scale", scale, "--cc", a.cc]
            if a.only:
                cmd += ["--only", a.only]
            if a.compare:
                cmd += ["--compare"]
            print(f"== scale {scale} {theme} -> {sub}", flush=True)
            rc = subprocess.call(cmd)
            if rc != 0:
                print(f"!! scale {scale} {theme}: exit {rc}", flush=True)
                status = rc
    return status


# ── Child: one theme, one scale ────────────────────────────────────────────

def _isolate(theme: str, scale: str, tmp: str) -> None:
    """Environment for a run that touches nothing of the user's and asks the
    network for nothing. Set before any Qt or app import."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["HOME"] = tmp
    os.environ["TTMT_CONFIG_DIR"] = os.path.join(tmp, "config")
    os.environ["TTMT_NO_VENV_REEXEC"] = "1"
    os.environ["TTMT_SELF_CHECK"] = "1"             # no update thread
    os.environ["TTMT_EXTRAS_CHOOSER"] = "0"         # not the first-launch chooser
    os.environ["TTMT_WEB_PANELS_FAKE"] = "1"        # no web engine, no sites
    os.environ["TTMT_GRANDSTAND"] = "1"
    os.environ["TTMT_UI_SCALE"] = "off"
    os.environ.pop("QT_SCREEN_SCALE_FACTORS", None)
    if float(scale) != 1.0:
        os.environ["QT_SCALE_FACTOR"] = scale
    else:
        os.environ.pop("QT_SCALE_FACTOR", None)
    sys.path.insert(0, ROOT)


class MemoryKeyring:
    """Built on first use (keyring imports late)."""

    @staticmethod
    def install():
        # Run the app's one-time native selection before overriding it.
        from utils.keyring_macos_stub import install_stub
        install_stub()
        from utils.native_keyring import keyring
        from keyring.backend import KeyringBackend

        class _Mem(KeyringBackend):
            priority = 999

            def __init__(self):
                self.store = {}

            def get_password(self, service, username):
                return self.store.get((service, username))

            def set_password(self, service, username, password):
                self.store[(service, username)] = password

            def delete_password(self, service, username):
                self.store.pop((service, username), None)

        backend = _Mem()
        keyring.set_keyring(backend)
        return backend


def seed(theme: str, cc_two: bool, keyring_store: dict) -> None:
    """Write the sample data through the app's own stores, before the window
    reads them."""
    from utils.build_flavor import config_dir, keyring_service
    from utils.recent_toons import RecentToonsStore
    from utils.settings_manager import SettingsManager
    from utils import settings_keys as sk
    from utils.toon_customizations_manager import ToonCustomizationsManager
    from utils.toon_render_store import ToonRenderStore

    cfg = config_dir()
    os.makedirs(cfg, exist_ok=True)
    rows = [(TTR_ACCOUNTS, "ttr")] + ([(CC_ACCOUNTS, "cc")] if cc_two else [])
    accounts = []
    for table, game in rows:
        for aid, user, _toons, _look in table:
            accounts.append({"id": aid, "label": "", "username": user, "game": game})
            keyring_store[(keyring_service(), aid)] = PASSWORD
    with open(os.path.join(cfg, "accounts.json"), "w") as f:
        json.dump(accounts, f, indent=4)

    settings = SettingsManager()
    settings.set(sk.THEME, theme)
    settings.set(sk.LAUNCHER_STAR_TTR, MAIN_TTR)
    settings.set(sk.LAUNCHER_ACTIVE_GAME, "ttr")
    toons = RecentToonsStore(settings)
    looks = ToonCustomizationsManager()
    store = ToonRenderStore(os.path.join(cfg, "rendition_cache"))
    files = os.listdir(RENDITION) if os.path.isdir(RENDITION) else []
    for table, game in rows:
        for aid, _user, records, look in table:
            # Oldest first: record() puts the newest at the front.
            for name, dna, species in reversed(records):
                toons.record(aid, name, game, dna, species=species,
                             accent=look.get("accent"))
            toons.set_primary(aid, records[0][0])
            if look:
                looks.set(game, records[0][0], dict(look))
            for name, dna, _species in records:
                if not dna:
                    continue
                store.note_dna(game, name, dna)
                for fn in files:
                    if not fn.startswith(dna + "__"):
                        continue
                    pose = fn.split("__")[1]
                    dest = store.path_for(game, name, dna, pose)
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    shutil.copyfile(os.path.join(RENDITION, fn), dest)
                    store.mark_landed(game, name, dna, pose)


def install_offline_renders() -> None:
    """The app's render facade over the seeded cache, with a prefetcher that
    never asks the network for anything."""
    from utils.build_flavor import config_dir
    from utils.render_prefetcher import RenderPrefetcher
    from utils.toon_render_store import ToonRenderStore
    from utils.toon_renders import ToonRenders

    class OfflinePrefetcher(RenderPrefetcher):
        def _enqueue(self, key, priority):          # noqa: ARG002
            return

        def _ensure_probe(self):
            return

    store = ToonRenderStore(os.path.join(config_dir(), "rendition_cache"))
    ToonRenders.install_for_tests(ToonRenders(store, OfflinePrefetcher(store)))


def app_setup():
    """What main.py does to the QApplication before the window: identity,
    the app style, the bundled UI font, the theme. Keep in step with
    main.py's startup."""
    from PySide6.QtGui import QFont, QFontDatabase
    from PySide6.QtWidgets import QApplication
    from utils.build_flavor import app_name
    from utils.settings_manager import SettingsManager
    from utils.theme_manager import apply_theme, resolve_theme

    QApplication.setApplicationName(app_name())
    QApplication.setApplicationDisplayName(app_name())
    QApplication.setOrganizationName("flossbud")
    app = QApplication.instance() or QApplication([sys.argv[0]])
    from utils.app_style import AppStyle
    app.setStyle(AppStyle(app.style()))
    for fn in ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf"):
        path = os.path.join(ROOT, "assets", "fonts", fn)
        if os.path.exists(path):
            QFontDatabase.addApplicationFont(path)
    app.setFont(QFont("DejaVu Sans"))
    apply_theme(app, resolve_theme(SettingsManager()))
    return app


def child(a) -> int:
    tmp = tempfile.mkdtemp(prefix="toon-render-")
    _isolate(a.theme, a.scale, tmp)
    try:
        return _child_run(a, tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _child_run(a, tmp) -> int:
    keyring = MemoryKeyring.install()
    seed(a.theme, a.cc == "two", keyring.store)
    install_offline_renders()
    app = app_setup()
    import utils.motion as motion
    motion.is_reduced = lambda: True          # every animation at its end state
    import utils.launchpad_window as lw
    lw._quit_app = lambda: None
    import utils.update_checker as uc
    uc.UpdateChecker.check_async = lambda self, *, manual: True

    stage = Stage(app, a)
    try:
        stage.run()
    finally:
        stage.close()
    return 0


# ── Driving the window ─────────────────────────────────────────────────────

class Skip(Exception):
    """This state does not exist in the app yet (or not in this run)."""


class Stage:
    W, H = 852, 830           # the design's window (toon redesign handoff)

    def __init__(self, app, a):
        from utils.launchpad_window import LaunchpadWindow
        self.app = app
        self.a = a
        self.theme = a.theme
        self.outdir = a.outdir
        os.makedirs(self.outdir, exist_ok=True)
        self.win = LaunchpadWindow()
        self.win.resize(self.W, self.H)
        self.win.show()
        self.tab = self.win.launch_tab
        self._quiet_launches()
        self._finish_keyring_probe()
        self.pump(0.3)

    # ── plumbing ────────────────────────────────────────────────────────

    def pump(self, seconds: float = 0.05) -> None:
        from PySide6.QtCore import QCoreApplication, QEvent
        end = time.monotonic() + seconds
        while True:
            self.app.processEvents()
            # deleteLater() only runs from an event loop; this is not one.
            try:
                QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            except RuntimeError as exc:
                # An app event handler raising on a widget mid-delete: the
                # real event loop prints it and goes on; so does this.
                self._note(f"handler error during a delete: {exc}")
            if time.monotonic() >= end:
                break
            time.sleep(0.01)

    def wait(self, cond, seconds: float, what: str) -> bool:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        print(f"   (gave up waiting for {what})")
        return False

    def _finish_keyring_probe(self) -> None:
        """TTMT_SELF_CHECK keeps the probe thread from starting (it would
        look through every keyring on the machine); finish it the way the
        probe does, on the in-memory keyring."""
        creds = self.tab.cred_manager
        creds._probe_complete = True
        creds._use_keyring = True
        creds._recover_password_from_compatible_backends = lambda account_id: ""
        self.tab._on_keyring_probe_complete(True)

    def _quiet_launches(self) -> None:
        """Nothing is ever started: a launch stops at a stand-in worker,
        and the game install is a folder of empty files."""
        import tabs.launch_tab as lt
        tab = self.tab

        class _Signal:
            def connect(self, *_a):
                pass

        class _Worker:
            launcher_token_obtained = _Signal()

            def login(self, *_a):
                pass

            def login_with_token(self, *_a):
                pass

            def register_and_login(self, *_a, **_k):
                pass

            def cancel(self):
                pass

        class _Launcher:
            running = False

            def is_running(self):
                return self.running

            def kill(self):
                self.running = False

        self.Launcher = _Launcher

        def make(game, account_id):
            slot = tab._slots[game][account_id]
            slot.worker = _Worker()
            slot.launcher = _Launcher()
            return slot.worker, slot.launcher

        engine = os.path.join(os.environ["HOME"], "engine")
        for binary in (lt.engine_binary_path(engine),
                       os.path.join(engine, lt.get_cc_engine_executable_name())):
            os.makedirs(os.path.dirname(binary), exist_ok=True)
            open(binary, "w").close()
        tab._make_launchers = make
        tab._get_engine_dir = lambda game: engine
        tab._cc_gate_ok = lambda game, account_id: True

    def grab(self, widget=None):
        widget = widget or self.win
        self.pump(0.15)
        return widget.grab()

    def save(self, state, pixmap) -> str:
        name = out_name(state, self.theme)
        path = os.path.join(self.outdir, name + ".png")
        pixmap.save(path)
        if self.a.compare:
            ref = ref_for(state, self.theme)
            if ref:
                self._compare(ref, pixmap, os.path.join(self.outdir, "compare",
                                                        name + ".png"))
        return path

    def _compare(self, ref_path, pixmap, path) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QColor, QImage, QPainter
        ref = QImage(ref_path)
        img = pixmap.toImage()
        h = max(img.height(), 1)
        ref = ref.scaledToHeight(h, Qt.SmoothTransformation)
        gap = 16
        out = QImage(ref.width() + gap + img.width(), h, QImage.Format_RGB32)
        out.fill(QColor("#808080"))
        p = QPainter(out)
        p.drawImage(0, 0, ref)
        p.drawImage(ref.width() + gap, 0, img)
        p.end()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        out.save(path)

    # ── the walk ─────────────────────────────────────────────────────────

    def run(self) -> None:
        only = [s.strip() for s in self.a.only.split(",") if s.strip()]
        from utils.toonkit import look
        converted = set(look.surfaces())
        index = [f"# surfaces in the new look: {', '.join(sorted(converted)) or 'none'}"]
        for state in STATES:
            key, light, _dark = state
            if only and not any(o == key or o in light for o in only):
                continue
            fn = getattr(self, "state_" + key, None)
            name = out_name(state, self.theme)
            ref = ref_for(state, self.theme)
            ref_txt = os.path.relpath(ref, HANDOFF) if ref else "-"
            looks = f"look {look_of(key, converted):<4}"
            try:
                if fn is None:
                    raise Skip("no driver for this state yet")
                pixmap = fn()
                path = self.save(state, pixmap)
                line = f"wrote   {name}.png   {looks}   ref {ref_txt}"
            except Skip as why:
                line = f"skipped {name}: {why}   {looks}   ref {ref_txt}"
            except Exception as exc:              # noqa: BLE001
                import traceback
                traceback.print_exc()
                line = f"FAILED  {name}: {type(exc).__name__}: {exc}"
            finally:
                try:
                    self.reset()
                except Exception:                 # noqa: BLE001
                    import traceback
                    traceback.print_exc()
            print("   " + line, flush=True)
            index.append(line)
        with open(os.path.join(self.outdir, f"index-{self.theme}.txt"), "w") as f:
            f.write("\n".join(index) + "\n")

    def state_40(self):
        from services.wine_runtimes import WineInstall, install_signature
        from utils.widgets.launchpad import popups
        root = os.path.join(os.environ["HOME"], "Games")
        installs = []
        for launcher, name, sub in (
                ("bottles", "Bottles \u00b7 Corporate-Clash", "bottles/Corporate-Clash"),
                ("steam-proton", "Steam \u00b7 Proton", "steam/steamapps/common/Corporate Clash"),
                ("lutris", "Lutris \u00b7 corporate-clash", "lutris/corporate-clash")):
            folder = os.path.join(root, sub)
            os.makedirs(folder, exist_ok=True)
            exe = os.path.join(folder, "CorporateClash.exe")
            if launcher != "lutris":                 # the Lutris one is gone from disk
                open(exe, "w").close()
            installs.append(WineInstall(exe_path=exe, launcher=launcher, prefix_path=folder,
                                        display_name=name, metadata={}))
        installs.append(installs.pop(1))             # the stale one in the middle
        stale = install_signature(installs[1])
        return self.capture_popup(lambda: popups.pick_cc_install(self.win, installs, stale))

    def state_41(self):
        from services.steam_proton_tools import ProtonTool
        from utils.widgets.launchpad import popups
        names = [("Proton 9.0", "official"), ("Proton Experimental", "official"),
                 ("GE-Proton 9-20", "compatibilitytools.d"),
                 ("Proton CachyOS", "compatibilitytools.d"), ("Proton 8.0", "official"),
                 ("Proton 7.0", "official")]
        tools = [ProtonTool(name=f"p{i}", display_name=n, nickname=n, proton_dir=f"/steam/{i}",
                            source=src, steam_root="/steam", version_key=(i,))
                 for i, (n, src) in enumerate(names)]
        return self.capture_popup(
            lambda: popups.pick_cc_compat(self.win, tools, "/steam/2", "Proton 9.0"))

    def _update_state(self, view):
        flow = self.win.update_flow
        flow.view = lambda: view                     # this run's flow only
        try:
            self.win.update_sheet.show_update()
            self.pump(0.2)
            return self.grab()
        finally:
            del flow.view

    def state_42(self):
        from utils.update_flow import SheetView
        return self._update_state(SheetView(
            key="offer", micro="Update \u00b7 v2.3.0 \u2192 v2.4.0",
            headline="A new build is ready.",
            highlights=("The whole app in the toon look", "Keysets you can drag to renumber",
                        "ToonHQ and TTR Tracker on the strips"),
            primary=("Update now", "update_now"), secondary=("Later", "later"),
            link=("Skip this version", "skip"),
            floor_label="48 MB \u00b7 installs after a restart"))

    def state_43(self):
        from utils.update_flow import SheetView
        return self._update_state(SheetView(
            key="dl", micro="Downloading v2.4.0", headline="Getting it ready.",
            body="Keep playing. Nothing changes until you restart.",
            secondary=("Hide", "later"),
            floor_label="Downloading \u00b7 31 of 48 MB", floor_tail="64%", fraction=0.64))

    def state_44(self):
        from utils.update_flow import SheetView
        return self._update_state(SheetView(
            key="fail", micro="Download paused", micro_bad=True,
            headline="Lost the connection.",
            body="What\u2019s downloaded is kept, so it picks up where it stopped.",
            primary=("Try again", "try_again"), secondary=("Later", "later"),
            floor_label="Paused \u00b7 31 of 48 MB", fraction=0.64, floor_bad=True))

    def state_45(self):
        from utils import release_highlights
        notes = release_highlights._parse({
            "highlights": [
                {"title": "The whole app in the toon look",
                 "text": "Paper pages, soft keys and your own toons on every sheet."},
                {"title": "Keysets you can drag to renumber",
                 "text": "Grab a set by its grip. All ten actions are in the editor."},
                {"title": "ToonHQ and TTR Tracker on the strips",
                 "text": "Dock them beside a toon or pop them out."}],
            "fixes": ["a"] * 7}, version="v2.4.0")
        self.win.update_sheet.show_whats_new(notes, "https://example.invalid/notes")
        self.pump(0.2)
        return self.grab()

    # ── site pages: Back (their own look; the fake engine's page) ──────────

    @staticmethod
    def _loose_settings():
        """Settings for a surface drawn on its own: nothing of the run's
        config is read or written."""
        class _Settings(dict):
            loaded_keys = frozenset()

            def set(self, key, value):
                self[key] = value
        return _Settings()

    def _site_panels(self, pins):
        from utils.webpanels.panels import FakeWebPanels
        return FakeWebPanels(self._loose_settings(), pins=pins, load_ms=5)

    def state_46(self):
        """The extras setup step for ToonHQ, its page moved off the start:
        Back is lit at the left of the address row."""
        from utils.extras.flow import ENV, ExtrasFlow

        class _Arranger:
            def available(self):
                return True
        panels = self._site_panels({"toonhq": "not_connected"})
        flow = ExtrasFlow(self._loose_settings(), panels, _Arranger(),
                          is_dark=self.theme == "dark", environ={ENV: "1"})
        screen = None
        try:
            flow.start()
            screen = flow.screen
            screen.resize(880, 776)
            screen.show()
            flow.widget.tile("toonhq").click()
            flow.widget.press_continue()
            self.pump(0.3)
            page = panels.page_widget(flow._step_key) if flow._step_key else None
            if page is None:
                raise Skip("the setup step got no page")
            page.set_path("/invasions/")
            self.pump(0.2)
            if not flow.step.back_button.isEnabled():
                raise RuntimeError("Back is not lit after the page moved")
            return self.grab(screen)
        finally:
            flow.shutdown()
            if screen is not None:
                screen.close()
                screen.deleteLater()
            panels.shutdown()

    def state_47(self):
        """A docked ToonHQ window over a game, its page moved off the start:
        Back first in the header's buttons, lit."""
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QWidget
        from utils.webpanels import state as S
        from utils.webpanels.sites import site
        from utils.webpanels.window import DockedCard, address_line
        panels = self._site_panels({"toonhq": "ready"})
        key = "toonhq@0"
        backdrop = QWidget()
        backdrop.setAttribute(Qt.WA_StyledBackground, True)
        backdrop.setStyleSheet("background: #4a5363;")        # the game behind it
        card = DockedCard(site("toonhq"), parent=backdrop)
        try:
            page = panels.page_widget(key)
            page.set_path("/invasions/")
            card.host.set_view(S.V_LIVE)
            card.host.set_page(page)
            card.set_address(address_line(panels.page_url(key)))
            card.set_back(panels.can_go_back(key))
            card.set_caret_x(card.sizeHint().width() / 2)
            card.move(24, 12)
            backdrop.resize(card.sizeHint().width() + 48, card.sizeHint().height() + 36)
            backdrop.show()
            self.pump(0.2)
            return self.grab(backdrop)
        finally:
            card.host.release_page()
            backdrop.close()
            backdrop.deleteLater()
            panels.shutdown()

    def state_48(self):
        """A popped-out ToonHQ window on a sign-in page that replaced its
        history: Back lit, and it says "Back to ToonHQ"."""
        from utils.webpanels import state as S
        from utils.webpanels.sites import site
        from utils.webpanels.window import PoppedWindow, address_line
        panels = self._site_panels({"toonhq": "ready"})
        key = "toonhq@0"
        win = PoppedWindow(site("toonhq"))
        try:
            page = panels.page_widget(key)
            page.navigate("https://toonhq.org/accounts/login/", replace=True)
            win.host.set_view(S.V_LIVE)
            win.host.set_page(page)
            win.set_address(address_line(panels.page_url(key)))
            win.set_back(panels.can_go_back(key))
            if win.title.back.toolTip() != "Back to ToonHQ":
                raise RuntimeError(f"Back says {win.title.back.toolTip()!r}")
            win.resize(win.page_size_for(420, 420))
            win.show()
            self.pump(0.2)
            return self.grab(win)
        finally:
            win.host.release_page()
            win.dispose()
            panels.shutdown()

    def reset(self) -> None:
        """Back to the idle launcher on TTR, nothing picked, nothing
        running, no sheet, no popup, no extra accounts."""
        from services.ttr_login_service import LoginState
        self.drop_focus()
        self.close_dialogs()
        self.win.open_sheet(None)
        view = self.view
        if view.in_focus_mode() or view.browser_open():
            view.close_sheet()
        for aid in list(self._added):
            self.remove_account(aid)
        for aid, *_rest in TTR_ACCOUNTS:
            self.tab.cred_manager.set_login_failed(aid, False)
        self.tab._render_current_view("ttr")     # the cards read it at render time
        self.show_game("ttr")
        for game in ("ttr", "cc"):
            for aid, slot in self.tab._slots[game].items():
                slot.launcher = None
                if slot.state != LoginState.IDLE:
                    self.tab._update_status(game, aid, LoginState.IDLE, "")
            self.tab._party_pending.clear()
            view.party().clear(game)
        view.party().set_star("ttr", MAIN_TTR)
        view.refresh("ttr")
        self.pump(0.05)
        self.clear_overlays()               # last: closing a sheet may have raised a toast

    def close(self) -> None:
        try:
            self.win.shutdown()
            self.win.close()
            self.pump(0.1)
        except Exception:                         # noqa: BLE001
            pass

    # ── helpers ───────────────────────────────────────────────────────────

    _added: list = []

    @property
    def view(self):
        return self.tab.grandstand

    _noted: set = set()

    def _note(self, text: str) -> None:
        if text not in self._noted:
            self._noted = self._noted | {text}
            print(f"   note: {text}", flush=True)

    def drop_focus(self) -> None:
        """A focused roster card restyles itself on focus-out; if a rebuild
        deletes it first, that runs on a dead object (the suite's _dispose
        does the same). Take the focus away before the shelf is rebuilt."""
        focused = self.app.focusWidget()
        if focused is not None:
            focused.clearFocus()

    def show_game(self, game: str) -> None:
        self.drop_focus()
        if self.view.active_game() != game:
            self.view._on_game_clicked(game)      # the game key's own path
        self.pump(0.05)

    def pick(self, *ids) -> None:
        for aid in ids:
            self.view._on_card_clicked(aid)       # a card's click
        self.pump(0.05)

    def set_state(self, aid, state, message="", game="ttr", running=False) -> None:
        if running:
            launcher = self.Launcher()
            launcher.running = True
            self.tab._slots[game][aid].launcher = launcher
        self.tab._update_status(game, aid, state, message)

    def add_account(self, game, username, toon, species, look=None) -> str:
        """An account added the way the Accounts sheet adds one, with one
        toon seen on it."""
        self.drop_focus()
        creds = self.tab.cred_manager
        before = {a.id for a in creds.get_accounts_metadata(game)}
        creds.add_account(label="", username=username, password=PASSWORD, game=game)
        aid = next(a.id for a in creds.get_accounts_metadata(game) if a.id not in before)
        self.tab._recent_toons.record(aid, toon, game, "", species=species,
                                      accent=(look or {}).get("accent"))
        if look:
            self.win.session.customizations.set(game, toon, dict(look))
        self.tab._reconcile_slots()
        self.tab._render_current_view(game)
        self._added = self._added + [aid]
        self.pump(0.05)
        return aid

    def remove_account(self, aid) -> None:
        self.drop_focus()
        game = self.tab.game_of_account(aid)
        if game is not None:
            self.tab.delete_account_confirmed(game, aid)
        self._added = [a for a in self._added if a != aid]
        self.pump(0.05)

    def open_sheet(self, name: str):
        self.win.open_sheet(name)
        self.pump(0.1)
        # A sheet in the toon look opens in its own host; before the toon
        # look (an older tree), the slide-over held it.
        toon = getattr(self.win, "toon_sheet_host", None)
        content = toon.current() if toon is not None and toon.is_open() else None
        if content is None and hasattr(self.win, "sheet_host"):
            content = self.win.sheet_host.current_content()
        if content is None:
            raise Skip(f"the {name} sheet did not open")
        return content

    @staticmethod
    def pages_of(sheet) -> dict:
        """A tabbed sheet's pages by key: a dict, or a method giving one."""
        pages = getattr(sheet, "pages", None)
        return (pages() if callable(pages) else pages) or {}

    def settings_page(self, key: str, *cards: str):
        """A Settings page. Today's sheet is one scrolling page of group
        cards (plus Logs and About chips): the page's card is scrolled to
        the top. A tabbed sheet that has the page is switched to it."""
        from utils.widgets.launchpad.header import SHEET_SETTINGS
        sheet = self.open_sheet(SHEET_SETTINGS)
        pages = self.pages_of(sheet)
        if key in pages:
            sheet.set_tab(key)
            self.pump(0.1)
            return sheet
        sheet.set_tab("settings")
        self.pump(0.05)
        have = getattr(sheet, "_cards", {}) or {}
        target = next((have[c] for c in cards
                       if c in have and not have[c].isHidden()), None)
        if target is None:
            raise Skip(f"no {key!r} page and no {'/'.join(cards)} card "
                       "in the Settings sheet")
        self.scroll_to(target)
        return sheet

    def scroll_to(self, widget) -> None:
        from PySide6.QtWidgets import QScrollArea
        area = widget.parentWidget()
        while area is not None and not isinstance(area, QScrollArea):
            area = area.parentWidget()
        if area is None:
            return
        self.pump(0.05)
        y = widget.mapTo(area.widget(), widget.rect().topLeft()).y()
        area.verticalScrollBar().setValue(max(0, y - 8))
        self.pump(0.05)

    # ── popups ───────────────────────────────────────────────────────────
    # Today's popups are QMessageBox / QDialog windows run with exec(). For
    # a render, exec() shows the box, takes its picture over the window,
    # and answers Cancel, so nothing a popup guards is ever done. A popup
    # drawn inside the window (the redesign's popup card) needs none of
    # this: the window's own picture has it.

    _captured = None
    _open_dialogs: list = []

    def capture_popup(self, trigger):
        from PySide6.QtWidgets import QDialog, QMessageBox
        stage = self
        self._captured = None
        saved = {cls: cls.__dict__.get("exec") for cls in (QDialog, QMessageBox)}

        def fake_exec(dialog, *_a, **_k):
            dialog.show()
            stage.pump(0.15)
            if stage._captured is None:
                stage._captured = stage._over_window(dialog)
            dialog.hide()
            return 0                      # Rejected / Cancel

        # The popup card waits in the window's own popup host: shown, left
        # to land, pictured with the window, then answered as Esc would.
        from utils.toonkit.popup import PopupHost
        host_exec = PopupHost.exec

        def card_exec(host, card, sticker="toon", art_index=1):
            if not host.open(card, None, sticker, art_index):
                return ""
            stage.pump(0.25)
            if stage._captured is None:
                stage._captured = stage.grab()
            host.abort()
            return ""

        PopupHost.exec = card_exec
        for cls in saved:
            setattr(cls, "exec", fake_exec)
        try:
            trigger()
            self.pump(0.1)
        finally:
            PopupHost.exec = host_exec
            for cls, original in saved.items():
                if original is not None:
                    setattr(cls, "exec", original)
        if self._captured is not None:
            return self._captured
        return self.grab()

    def _over_window(self, dialog):
        """The window's picture with the popup's drawn over its centre."""
        from PySide6.QtGui import QPainter
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QPalette
        base = self.win.grab()
        pop = dialog.grab()
        dpr = base.devicePixelRatio() or 1.0
        pw = pop.width() / (pop.devicePixelRatio() or 1.0)
        ph = pop.height() / (pop.devicePixelRatio() or 1.0)
        x = (base.width() / dpr - pw) / 2
        y = (base.height() / dpr - ph) / 2
        p = QPainter(base)
        corner = pop.toImage().pixelColor(2, 2)
        if corner.alpha() < 255:
            # A dialog parented under a "background: transparent" sheet
            # grabs with no background of its own; its words would sit on
            # the page behind. Drawn on the app's window colour, and said so.
            self._note(f"{type(dialog).__name__} '{dialog.windowTitle()}' grabs with a "
                       "transparent background (parent stylesheet); drawn on the "
                       "app palette's window colour")
            p.fillRect(QRectF(x, y, pw, ph), self.app.palette().color(QPalette.Window))
        p.drawPixmap(int(x), int(y), pop)
        p.end()
        return base

    def clear_overlays(self) -> None:
        """A toast or a popup card a state left (a dropped draft's toast,
        say) goes at once, so it cannot show in the next state's picture."""
        try:
            from utils.toonkit.popup import PopupHost
            from utils.toonkit.toast import Toast
        except ImportError:                       # a tree before the kit
            return
        for toast in self.win.findChildren(Toast):
            if hasattr(toast, "clear"):
                toast.clear()
            else:
                toast.hide()
        for host in self.win.findChildren(PopupHost):
            if host.is_open():
                host.abort()

    def close_dialogs(self) -> None:
        from PySide6.QtWidgets import QApplication, QDialog
        for w in QApplication.topLevelWidgets():
            if isinstance(w, QDialog) and w.isVisible():
                w.hide()

    # ── states ────────────────────────────────────────────────────────────

    HECTOR, FLOSSBUD, HIRO, BUFFET = (a[0] for a in TTR_ACCOUNTS)

    def state_01(self):
        return self.grab()

    def state_02(self):
        self.pick(self.HECTOR, self.FLOSSBUD, self.HIRO)
        return self.grab()

    def state_03(self):
        """The demo's moment: the first toon is in, the next two wait their
        turn (today: one signing in, one reserved by the party)."""
        from services.ttr_login_service import LoginState
        self.pick(self.HECTOR, self.FLOSSBUD, self.HIRO)
        self.set_state(self.HECTOR, LoginState.RUNNING, "Game running", running=True)
        self.set_state(self.FLOSSBUD, LoginState.LOGGING_IN, "Logging in…")
        self.tab._party_pending.add(("ttr", self.HIRO))
        self.tab.launch_states_changed.emit()
        return self.grab()

    def state_04(self):
        from services.ttr_login_service import LoginState
        self.set_state(self.HECTOR, LoginState.RUNNING, "Game running", running=True)
        self.set_state(self.FLOSSBUD, LoginState.RUNNING, "Game running", running=True)
        return self.grab()

    def state_04b(self):
        from services.ttr_login_service import LoginState
        self.set_state(self.HECTOR, LoginState.RUNNING, "Game running", running=True)
        self.set_state(self.FLOSSBUD, LoginState.RUNNING, "Game running", running=True)
        self.set_state(self.HIRO, LoginState.FAILED, "No password is saved for samplealt.")
        return self.grab()

    def state_04c(self):
        """The card states the handoff's screenshots do not show: the
        pointer on Hector (pencil, gear, Launch), keyboard focus on
        Flossbud, Hiro's rejected sign-in (Fix login), and a new account
        with no toon data yet."""
        from PySide6.QtCore import QPointF, Qt
        from PySide6.QtGui import QEnterEvent
        from utils import toonkit as tk
        creds = self.tab.cred_manager
        creds.set_login_failed(self.HIRO, True, "Incorrect username or password.")
        before = {a.id for a in creds.get_accounts_metadata("ttr")}
        creds.add_account(label="", username="newdemo1", password=PASSWORD, game="ttr")
        new = next(a.id for a in creds.get_accounts_metadata("ttr") if a.id not in before)
        self._added = self._added + [new]
        self.tab._reconcile_slots()
        self.tab._render_current_view("ttr")
        self.pump(0.05)
        shelf = self.view.shelf
        hector = shelf.card_for(self.HECTOR)
        hector.enterEvent(QEnterEvent(QPointF(40, 40), QPointF(40, 40), QPointF(40, 40)))
        tk.FocusRing.keyboard_used()
        shelf.card_for(self.FLOSSBUD).setFocus(Qt.TabFocusReason)
        self.pump(0.05)
        return self.grab()

    def state_04d(self):
        """Sign-in on its way: Hector launching, Flossbud in the queue, Hiro
        waiting for a ToonGuard code, Chinese Buffet signing in."""
        from services.ttr_login_service import LoginState
        self.pick(self.BUFFET)
        self.set_state(self.HECTOR, LoginState.LAUNCHING, "Launching…")
        self.set_state(self.FLOSSBUD, LoginState.QUEUED, "#3 (~20s)")
        self.set_state(self.HIRO, LoginState.NEED_2FA, "Enter your ToonGuard code")
        self.set_state(self.BUFFET, LoginState.LOGGING_IN, "Logging in…")
        return self.grab()

    def state_04e(self):
        """The keyring works but warns (degraded, still launchable): the
        warn strip over the launcher, one line, the rest as its tooltip."""
        self.view.set_credential_state("advisory")
        try:
            return self.grab()
        finally:
            self.view.set_credential_state("ok")

    def state_05(self):
        if self.tab._ordered_accounts("cc"):
            raise Skip("Corporate Clash has accounts in this run (--cc two)")
        self.show_game("cc")
        return self.grab()

    def state_05b(self):
        if not self.tab._ordered_accounts("cc"):
            for _aid, user, toons, look in CC_ACCOUNTS:
                self.add_account("cc", user, toons[0][0], toons[0][2], look)
        self.show_game("cc")
        return self.grab()

    def state_06(self):
        from utils.widgets.launchpad.header import SHEET_ACCOUNTS
        self.open_sheet(SHEET_ACCOUNTS)
        return self.grab()

    def state_07(self):
        """Hector's sign-in open under his row, as the demo has it."""
        self.win.open_account(self.HECTOR)
        self.pump(0.4)
        return self.grab()

    def state_07b(self):
        """An account launched with no saved password: its editor asks for
        the password alone (Cancel / Launch)."""
        sheet = getattr(self.win, "accounts_sheet", None)
        if not hasattr(sheet, "open_launch_login"):
            raise Skip("no launch question on this Accounts sheet")
        from utils.widgets.launchpad.header import SHEET_ACCOUNTS
        self.open_sheet(SHEET_ACCOUNTS)
        if not sheet.open_launch_login(self.BUFFET):
            raise Skip("the launch question did not open")
        self.pump(0.4)
        image = self.grab()
        sheet.cancel_launch_login()
        return image

    def state_07c(self):
        """A rejected sign-in: the gear opens the fix, with the server's words."""
        self.tab.cred_manager.set_login_failed(self.HIRO, True, "Incorrect password.")
        self.tab._render_current_view("ttr")
        self.win.open_account(self.HIRO)
        self.pump(0.4)
        return self.grab()

    def state_07d(self):
        """+ Add account: a new row at the end, its editor open and empty."""
        sheet = getattr(self.win, "accounts_sheet", None)
        if not hasattr(sheet, "open_add_form"):
            raise Skip("no add form on this Accounts sheet")
        self.win.open_add("ttr")
        self.pump(0.4)
        image = self.grab()
        sheet.close_editor(force=True)
        return image

    def state_08(self):
        self._open_look("ttr", "Flossbud", self.FLOSSBUD)
        return self.grab()

    def _open_look(self, game: str, toon: str, account_id: str):
        if not self.tab.open_appearance_for_toon(game, toon, account_id):
            raise Skip(f"the Appearance editor did not open for {toon}")
        self.pump(0.15)
        return getattr(self.win, "appearance_sheet", None)

    def _toon_look(self, game: str, toon: str, account_id: str):
        sheet = self._open_look(game, toon, account_id)
        if sheet is None or not hasattr(sheet, "framing"):
            raise Skip("no toon Appearance sheet in this window")
        return sheet

    def state_08b(self):
        """Hector's gradient start well open, its palette under the row."""
        sheet = self._toon_look("ttr", "Hector Pepperoni", self.HECTOR)
        sheet.well_g0.click()
        self.pump(0.4)
        return self.grab()

    def state_08c(self):
        """The bottom of the page: poses, framing and the sheet's keys."""
        sheet = self._toon_look("ttr", "Flossbud", self.FLOSSBUD)
        sheet.page_.ensure_visible(sheet.acts)
        self.pump(0.4)
        return self.grab()

    def state_08d(self):
        """A toon the launcher has no look for yet (Lil Dumpling, no DNA)."""
        self._toon_look("ttr", "Lil Dumpling", self.BUFFET)
        return self.grab()

    def state_08e(self):
        """A Clash toon: the race icon, no poses or framing."""
        accounts = self.tab._ordered_accounts("cc")
        _aid, user, toons, look = CC_ACCOUNTS[0]
        if accounts:
            aid = accounts[0].id
        else:
            aid = self.add_account("cc", user, toons[0][0], toons[0][2], look)
        self.show_game("cc")
        self._toon_look("cc", toons[0][0], aid)
        return self.grab()

    def _seed_keysets(self) -> None:
        """The demo's TTR sets: 1 WASD (the default), 2 arrows, 3 IJKL,
        4 the number pad (hidden). Added once per run."""
        km = self.win.keymap_manager
        if len(km.get_sets("ttr")) >= 4:
            return
        km.add_set("ttr", keys={"forward": "Up", "left": "Left", "reverse": "Down",
                                "right": "Right", "jump": "Control_L"})
        km.add_set("ttr", keys={"forward": "i", "left": "j", "reverse": "k",
                                "right": "l", "jump": "Shift_R"})
        four = km.add_set("ttr", keys={"forward": "KP_8", "left": "KP_4",
                                       "reverse": "KP_5", "right": "KP_6",
                                       "jump": "KP_0"})
        if four:
            km.set_hidden("ttr", four, True)

    def state_09(self):
        from utils.widgets.launchpad.header import SHEET_KEYSETS
        self._seed_keysets()
        self.open_sheet(SHEET_KEYSETS)
        return self.grab()

    def state_10(self):
        from utils.widgets.launchpad.header import SHEET_KEYSETS
        self._seed_keysets()
        sheet = self.open_sheet(SHEET_KEYSETS)
        if not hasattr(sheet, "expand_index"):
            raise Skip("the Keysets sheet has no editor to open (expand_index)")
        sheet.expand_index(0)
        self.pump(0.15)
        return self.grab()

    def state_11(self):
        self.settings_page("features", "features")
        return self.grab()

    def state_12(self):
        self.settings_page("strips", "strips")
        return self.grab()

    def state_13(self):
        self.settings_page("sites", "integrations")
        return self.grab()

    def state_14(self):
        self.settings_page("games", "game_windows", "ttr")
        return self.grab()

    def state_15(self):
        self.settings_page("app", "app")
        return self.grab()

    def state_16(self):
        """Advanced: today the logging switch, input backend and Clear
        stored credentials sit at the end of the App card."""
        sheet = self.settings_page("advanced", "app")
        if "advanced" not in self.pages_of(sheet):
            rows = getattr(sheet, "rows", None)
            target = getattr(rows, "_backend_segment", None)
            if target is not None:
                self.scroll_to(target)
        return self.grab()

    def state_17(self):
        self.settings_page("logs")
        return self.grab()

    def state_18(self):
        self.settings_page("about")
        return self.grab()

    def state_19(self):
        sheet = self.settings_page("features", "features")
        rows = getattr(sheet, "rows", None)
        toggle = getattr(rows, "_on_keep_alive_master_toggle", None)
        if toggle is None:
            raise Skip("no Keep-Alive switch handler on the Settings rows")
        return self.capture_popup(lambda: toggle(True))

    def state_20(self):
        sheet = self.settings_page("advanced", "app")
        rows = getattr(sheet, "rows", None)
        ask = getattr(rows, "_on_clear_credentials_clicked", None)
        if ask is None:
            raise Skip("no Clear stored credentials handler on the Settings rows")
        return self.capture_popup(ask)

    def state_21(self):
        if sys.platform == "win32":
            raise Skip("there is no xdotool on Windows")
        sheet = self.settings_page("advanced", "app")
        rows = getattr(sheet, "rows", None)
        switch = getattr(rows, "_on_input_backend_changed", None)
        if switch is None:
            raise Skip("no input backend handler on the Settings rows")
        saved = {k: os.environ.get(k) for k in ("XDG_SESSION_TYPE", "XDG_CURRENT_DESKTOP")}
        os.environ["XDG_SESSION_TYPE"] = "wayland"      # the popup is GNOME Wayland's
        os.environ["XDG_CURRENT_DESKTOP"] = "GNOME"
        try:
            return self.capture_popup(lambda: switch(1))
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def state_22(self):
        # The handoff's popup is account 1's: demouser27 (Hector).
        from services.ttr_login_service import LoginState
        msg = "No password is saved for demouser27."
        self.set_state(self.HECTOR, LoginState.FAILED, msg)
        return self.capture_popup(
            lambda: self.tab._show_failure_dialog("ttr", self.HECTOR, msg))

    def state_23(self):
        accounts = self.tab._ordered_accounts("cc")
        if accounts:
            aid = accounts[0].id
        else:
            _aid, user, toons, look = CC_ACCOUNTS[0]
            aid = self.add_account("cc", user, toons[0][0], toons[0][2], look)
        self.show_game("cc")
        offer = getattr(self.tab, "_offer_cc_launcher_fallback", None)
        if offer is None:
            raise Skip("no CC update failure handler on the launcher")
        return self.capture_popup(
            lambda: offer(aid, "Patch server timed out after 30 s (manifest.json)."))


if __name__ == "__main__":
    sys.exit(main())
