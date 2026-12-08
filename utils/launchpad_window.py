"""The launchpad window: the launcher, a header, and sheets that slide over it.

This is the app's main window by default (``TTMT_NEXT_UI=0`` selects the
classic window for one release, as an escape hatch). It builds the same
services the classic window builds, with a headless ``ToonSession`` where
that one has the Multitoon tab, hosts ``LaunchTab`` as its only page, and
opens Accounts, Keysets and Settings as sheets from the header. The toons'
controls live on the float strips, not in this window.

Old and new never run in one process: ``main.py`` picks one window class.
"""

from __future__ import annotations

import os
import subprocess
import sys

from PySide6.QtCore import QEvent, QRect, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QApplication, QLabel, QMainWindow, QVBoxLayout, QWidget,
)

import utils.ttr_api as ttr_api
from services.toon_session import ToonSession
from services.window_manager import WindowManager
from utils import app_style, perf_trace
from utils.build_flavor import app_name, window_title
from utils.game_registry import GameRegistry
from utils.keymap_manager import KeymapManager
from utils.profile_manager import ProfileManager
from utils.settings_manager import SettingsManager
from utils.theme_manager import (
    SystemThemeWatcher, apply_theme, get_theme_colors, resolve_theme,
)
from utils.widgets.launchpad.header import (
    HEADER_H, SHEET_ACCOUNTS, SHEET_BUTTONS, SHEET_KEYSETS, SHEET_SETTINGS,
    LaunchpadHeader, next_open_sheet,
)
from utils.toonkit.tokens import NAV
from utils.widgets.window_chrome_style import RADIUS_MAXIMIZED, RADIUS_NORMAL
from utils.window_corner_state import corner_state_signature, should_skip_restyle
from utils.settings_keys import (
    HIDE_WINDOW_WHEN_TOONS_UP, HIDE_WINDOW_WHEN_TOONS_UP_DEFAULT, TRAY_ICON,
)
from utils.widgets.launchpad import lifecycle

NEXT_UI_ENV = "TTMT_NEXT_UI"
STAMP = ("[NextUI] launchpad window + float strips "
         "(default; TTMT_NEXT_UI=0 selects the classic window)")
CLASSIC_STAMP = "[NextUI] classic window (TTMT_NEXT_UI=0)"

_OPAQUE_MASK_CHROME = (
    sys.platform == "darwin" and os.environ.get("TTMT_OPAQUE_MASK_CHROME") == "1"
)

SHEET_TITLES = {
    SHEET_ACCOUNTS: ("Accounts", "Saved logins and the toons seen on each."),
    SHEET_KEYSETS: ("Keysets", "Numbered movement-key layouts. Each toon picks "
                               "one from its strip."),
    SHEET_SETTINGS: ("Settings", ""),
}
SHEET_IDENTITY = {name: NAV[name] for name, _label, _icon in SHEET_BUTTONS}

# The toon look's window (toon redesign handoff, "Window shell"): 852 x 830,
# the area under the title band padded 0 16 22 on the sheet. The roster
# page's 6 px lip is inside its widget, so the layout keeps the other 16.
WINDOW_W = 852
WINDOW_H = 830
AREA_MARGINS = (16, 0, 16, 16)
AREA_SPACING = 10


def next_ui_enabled(environ=None) -> bool:
    """Whether this run uses the launchpad window: always, unless
    TTMT_NEXT_UI is exactly "0" (the classic window, as an escape hatch)."""
    environ = os.environ if environ is None else environ
    return environ.get(NEXT_UI_ENV, "").strip() != "0"


_RELEASES_URL = "https://github.com/flossbud/ToonTown-MultiTool/releases"


def _start_update_window(setup_path: str, *, app_pid: int, from_version: str) -> bool:
    """Start the downloaded Setup in update mode. True once its window is up
    (the app may then quit); False if it never came up."""
    try:
        from utils.rollcall.handoff import start_update_window
    except ImportError:
        return False
    return bool(start_update_window(setup_path, app_pid=app_pid, from_version=from_version))


def _quit_app() -> None:
    """Closing the main window ends the app."""
    app = QApplication.instance()
    if app is not None:
        app.quit()


class _SheetPlaceholder(QWidget):
    """Stands in for a sheet whose content has not been mounted yet."""

    def __init__(self, title: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("sheet_placeholder")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 18, 12, 18)
        self._label = QLabel(f"{title} will appear here.", self)
        self._label.setWordWrap(True)
        layout.addWidget(self._label)
        layout.addStretch(1)
        self.apply_theme(True)

    def apply_theme(self, is_dark: bool) -> None:
        color = "#b0b0b0" if is_dark else "#555555"
        self._label.setStyleSheet(
            f"background: transparent; color: {color}; font-size: 13px;")


class LaunchpadWindow(QMainWindow):
    _api_log = Signal(str)
    # A chat capture started or ended in the focused game (InputService).
    chat_active_changed = Signal(bool)

    def __init__(self):
        super().__init__()
        print(STAMP)
        # This window hides itself while toons are up, so the last visible
        # top-level closing (a popover, a dialog, a strip whose game exited)
        # must not end the app. Quitting is always explicit: the lifecycle's
        # quit command, quit_app, or a close with nothing running.
        app = QApplication.instance()
        if app is not None:
            app.setQuitOnLastWindowClosed(False)

        self._sleep_warning_shown = False
        self._shutdown_complete = False
        self._chat_active = False
        self._chrome = None
        self._uipi_dialog = None
        self._quitting = False
        self._launch_states: dict[str, str] = {}

        self.setWindowTitle(window_title())
        self.setObjectName("MultiToonToolMainWindow")
        from utils.usable_area import usable_geometry
        from utils.window_layout import clamp_window_height
        screen = self.screen() or QGuiApplication.primaryScreen()
        avail_h = usable_geometry(screen).height() if screen else 0
        # The toon look's window: 852 x 830 (toon redesign handoff).
        self.setGeometry(QRect(100, 100, WINDOW_W, clamp_window_height(avail_h, target=WINDOW_H)))
        self.setMinimumWidth(820)
        # Where _keep_on_screen last put the window (its client top-left);
        # anywhere else means the user moved it.
        self._placed_at: tuple[int, int] | None = None

        GameRegistry.instance()          # warm up before any launcher
        self.settings_manager = SettingsManager()
        self._hints_enabled = bool(self.settings_manager.get("hints_enabled", True))
        app_style.set_hints_enabled(self._hints_enabled)
        from utils.update_defaults import apply_first_launch_defaults
        apply_first_launch_defaults(self.settings_manager)

        import utils.motion as motion
        motion.set_settings_manager(self.settings_manager)
        self.settings_manager.on_change(motion.on_settings_change)

        self.keymap_manager = KeymapManager()
        self.profile_manager = ProfileManager()
        self.hotkeys = None

        # The default keyset follows the user's TTR config without a manual
        # "Detect" press.
        self._apply_startup_ttr_keymap()

        QTimer.singleShot(0, self._capture_multitool_window_id)

        self.window_manager = WindowManager(self.settings_manager)
        self.window_manager.start()

        # The logs console is the logger; it mounts in the Settings sheet.
        from utils.widgets.logs_console.app_log import AppLogConsole
        self.debug_tab = AppLogConsole()
        self.logger = self.debug_tab

        self.session = ToonSession(
            self.window_manager,
            settings_manager=self.settings_manager,
            keymap_manager=self.keymap_manager,
            profile_manager=self.profile_manager,
            logger=self.logger,
        )

        # The launchpad hosts the Grandstand launcher only; the previous
        # launcher's pages have no place in this window.
        from utils.widgets.grandstand import view as grandstand_view
        if not grandstand_view.grandstand_enabled():
            print(f"[NextUI] {grandstand_view._FLAG}=0 is ignored: the launchpad "
                  "window hosts the Grandstand launcher only")
            os.environ[grandstand_view._FLAG] = "1"

        from tabs.launch_tab import LaunchTab
        self.launch_tab = LaunchTab(
            settings_manager=self.settings_manager, logger=self.logger,
            window_manager=self.window_manager, toon_look=True)
        # Toons the game APIs resolve update the launching account's record.
        self.session.set_toon_capture_sink(self.launch_tab.capture_toon)
        # One looks store: the launcher's portraits and the strips' accents.
        self.launch_tab.set_customizations_manager(self.session.customizations)
        self.launch_tab.look_saved.connect(self._on_look_saved)

        self._wire_input_service()

        # The launcher as the strips' compact launcher sees it.
        from utils.launcher_port import LauncherPort
        self.launcher_port = LauncherPort(self.launch_tab, parent=self)
        # ToonHQ / TTR Tracker on the strips and in Settings, shown by the
        # QtWebEngine engine when it can start (TTMT_WEB_PANELS=0: off,
        # TTMT_WEB_PANELS_FAKE=1: a stand-in engine with no web view).
        from utils.webpanels.panels import create_web_panels
        self.web_panels = create_web_panels(self.settings_manager, parent=self)
        self.strips = self._build_strips()
        # Game windows arranged on the screens (utils/arrange): X11 and
        # Xwayland for now; elsewhere available() is False.
        from utils.arrange.controller import create_arranger
        self.arranger = create_arranger(self.settings_manager, self.window_manager,
                                        parent=self)
        # The first-launch extras chooser (utils/extras): decided now, from
        # the settings as loaded and what this build can offer; it stamps
        # "[Extras] chooser=..." whether it shows or not.
        from utils.extras.flow import ExtrasFlow
        self.extras = ExtrasFlow(self.settings_manager, self.web_panels, self.arranger,
                                 is_dark=self._is_dark(), parent=self)
        self.extras.finished.connect(self._on_extras_finished)
        self._whats_new_deferred = False

        # ── Layout: header, banners, the launcher ─────────────────────────
        root = QVBoxLayout()
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.header = LaunchpadHeader()
        self.header.hints_toggled.connect(self._toggle_hints)
        self.header.sheet_pressed.connect(self._on_sheet_button)
        root.addWidget(self.header)

        self.header.update_chip_clicked.connect(self._on_update_chip_clicked)

        # The area under the title band: padded 0 16 22 on the sheet (the
        # last 6 of the 22 are the page's own lip).
        self.area = QVBoxLayout()
        self.area.setContentsMargins(*AREA_MARGINS)
        self.area.setSpacing(AREA_SPACING)
        root.addLayout(self.area, 1)

        from utils.widgets.launchpad.shell import AdminNoticeStrip
        self.admin_notice_banner = AdminNoticeStrip()
        self.admin_notice_banner.restart_as_admin.connect(self._on_admin_notice_restart)
        self.admin_notice_banner.dismissed.connect(self._on_admin_notice_dismissed)
        self.area.addWidget(self.admin_notice_banner)

        self.area.addWidget(self.launch_tab, 1)
        # In front of the launcher until Continue: the launcher waits hidden.
        extras_screen = self.extras.start()
        if extras_screen is not None:
            root.addWidget(extras_screen, 1)
            self.launch_tab.hide()
            self.header.set_sheet_buttons_shown(False)

        # The window is the blue dotted sheet; everything sits on it.
        from utils.widgets.launchpad.shell import WindowSheet
        self.container = WindowSheet(is_dark=self._is_dark())
        self.container.setLayout(root)
        self.setCentralWidget(self.container)

        # Sheets slide over everything below the header.
        from utils.widgets.launchpad.slide_sheet import SlideSheetHost
        self.sheet_host = SlideSheetHost(self.container, top=HEADER_H,
                                         is_dark=self._is_dark())
        self.sheet_host.content_changed.connect(self._on_sheet_content_changed)
        self.sheet_host.closed.connect(self._on_sheet_closed)
        self._sheets: dict[str, QWidget] = {}
        self._sheet_names: dict[int, str] = {}
        # Sheets in the toon look open centred over the whole window, in
        # their own host. The slide-over above stays for the sheets not yet
        # converted; one sheet is open at a time across the two.
        from utils.toonkit import SheetHost
        self.toon_sheet_host = SheetHost(self.container, is_dark=self._is_dark())
        self.toon_sheet_host.opened.connect(self._on_toon_sheet_opened)
        self.toon_sheet_host.closed.connect(self._on_toon_sheet_closed)
        # Popups in the toon look belong to the window, over any sheet:
        # tk.popup.host_for() finds this host from any widget inside.
        from utils.toonkit import PopupHost, art
        from utils.widgets.launchpad import popups  # noqa: F401  (registers "popups")
        from utils.widgets.launchpad import keysets_toon  # noqa: F401  (registers "keysets")
        self.toon_popup_host = PopupHost(self.container, is_dark=self._is_dark())
        self.toon_popup_host.set_heads(lambda: art.own_heads(self.settings_manager))

        # The update sheet and What's new: toon sheets in the centred host.
        from utils.widgets.launchpad.update_toon import ToonUpdateSheets
        self.update_sheet = ToonUpdateSheets(
            self.toon_sheet_host, heads=lambda: art.own_heads(self.settings_manager))
        self.update_sheet.closed.connect(self._on_update_sheet_closed)
        self.update_sheet.open_url.connect(self._open_external_url)

        self._apply_full_theme()
        self._apply_window_chrome()
        self._refresh_session_status()

        self._system_theme_watcher = SystemThemeWatcher(self)
        self._system_theme_watcher.system_theme_changed.connect(
            self._on_system_color_scheme_changed)
        self.settings_manager.on_change(self._on_setting_changed)

        self._setup_update_checker()
        self._maybe_kick_off_startup_check()

        self._wire_hotkeys()
        self._build_settings_sheet()
        self._build_accounts_sheet()
        self._build_appearance_sheet()
        # Which look is running: the toon kit's faces, and every surface
        # drawn with it. A live check starts by reading this line.
        from utils.toonkit import look
        look_line = look.stamp(self._is_dark())
        if self.debug_tab.logging_enabled:
            self.log(look_line)                 # printed, and in the Logs tab
        else:
            print(look_line)

        self.session.toons_changed.connect(self._refresh_session_status)
        self.session.running_changed.connect(self.header.set_running)
        self.header.set_running(self.session.is_running())
        self.session.keep_alive_inhibit_status.connect(self._on_keep_alive_inhibit_status)

        if self.strips is not None:
            self.strips.start()
        self.arranger.start()
        # The web windows (docked under an emblem, popped out), when an
        # engine can show a site.
        from utils.webpanels.presenter import create_presenter
        self.web_presenter = create_presenter(self.web_panels, self.settings_manager, parent=self)
        self.extras.presenter = self.web_presenter      # the setup steps lend it pages
        self.web_panels.start()

        self._build_lifecycle_and_tray()

        self.log(f"[Debug] {app_name()} launched.")
        self._maybe_show_admin_notice()

    # ── What main.py asks of a main window ─────────────────────────────────

    def _maybe_enter_float_mode_at_startup(self) -> bool:
        """The launchpad has no Float UI mode to start in: the strips are not
        a mode of this window."""
        return False

    def _maybe_notify_float_startup_recovered(self) -> None:
        """Nothing to recover: see _maybe_enter_float_mode_at_startup."""

    def log(self, message: str, level: str | None = None) -> None:
        if not self.debug_tab.logging_enabled:
            return
        print(message)
        self.debug_tab.append_log(message, level=level)

    # ── InputService wiring ────────────────────────────────────────────────

    def _wire_input_service(self) -> None:
        input_service = self.session.input_service
        logging_on = bool(self.settings_manager.get("show_debug_tab", False))
        self.debug_tab.logging_enabled = logging_on
        input_service.logging_enabled = logging_on

        # Asked per key event, so edits to TTR's settings.json are honoured
        # without restarting: a small JSON read buys liveness.
        from utils.ttr_settings import resolve_chat_block_list

        def chat_block_list():
            settings = self._refresh_ttr_settings()
            if settings is None:
                return {"Return", "Escape"}
            return resolve_chat_block_list(settings)

        def chat_open_chords():
            # The client's OWN chat / group-chat chords; None means the
            # stock enter / alt-enter.
            settings = self._refresh_ttr_settings()
            return None if settings is None else settings.chat_open_chords

        input_service.get_chat_block_list = chat_block_list
        input_service.get_chat_open_chords = chat_open_chords

        ttr_api.set_debug(logging_on)
        self._api_log.connect(self.debug_tab.append_log)
        ttr_api.set_log_callback(self._api_log.emit)

        input_service.chat_state_changed.connect(self._on_chat_state_changed)
        input_service.uipi_blocked_movement_detected.connect(self._on_uipi_blocked)

    @Slot(bool)
    def _on_chat_state_changed(self, active: bool) -> None:
        active = bool(active)
        if active != self._chat_active:
            self._chat_active = active
            self.chat_active_changed.emit(active)

    def chat_active(self) -> bool:
        return self._chat_active

    def _on_uipi_blocked(self, details: dict) -> None:
        """Windows: input to a background toon is provably being dropped
        because the game runs elevated and this app does not. Offer to
        restart elevated, once per session unless dismissed for good."""
        from utils.settings_keys import UIPI_ELEVATION_PROMPT_DISMISSED
        settings = self.settings_manager
        if settings.get(UIPI_ELEVATION_PROMPT_DISMISSED, False):
            return
        from utils.widgets.launchpad import popups
        targets = details.get("targets") or [details]
        toons = [f"Toon {t.get('toon_index', -1) + 1}"
                 for t in targets if t.get("toon_index", -1) >= 0]

        def ask() -> None:
            # The card is inside this window: it has to be in front first.
            self.show_for(lifecycle.CURRENT)
            answer = popups.uipi_elevation(self, toons)
            if answer == "never":
                settings.set(UIPI_ELEVATION_PROMPT_DISMISSED, True)
            elif answer == "restart":
                self._restart_elevated_from_prompt()

        popups.when_free(self, ask)

    def _restart_elevated_from_prompt(self) -> None:
        """Relaunch elevated. If the prompt is cancelled the app keeps
        running and the detection is re-armed so the user can try again."""
        from utils import win32_elevation
        ok = win32_elevation.relaunch_elevated(
            flush_settings=getattr(self.settings_manager, "save", None),
            on_success_shutdown=self._shutdown_and_quit,
        )
        if not ok:
            try:
                self.session.input_service.reset_uipi_latch()
            except Exception:  # noqa: BLE001
                pass

    # ── Hotkeys ────────────────────────────────────────────────────────────

    def _wire_hotkeys(self) -> None:
        from utils.hotkey_dispatch import build_dispatch
        from utils.hotkey_wiring import HotkeyWiring
        from utils.widgets.launchpad import hotkeys
        self._hotkey_dispatch = build_dispatch(
            mode_controller=hotkeys.StripsHotkeyMode(lambda: getattr(self, "strips", None)),
            launch_tab=self.launch_tab,
            session=self.session,
            settings_manager=self.settings_manager,
            load_profile=self.load_profile_slot,
        )
        self.hotkeys = HotkeyWiring(
            window_manager=self.window_manager,
            settings_manager=self.settings_manager,
            input_service=self.session.input_service,
            key_event_queue=self.session.key_event_queue,
            on_action=self._on_hotkey_action,
            parent=self,
            exclude_actions=hotkeys.HIDDEN,
        )

    def _on_hotkey_action(self, action_id: str) -> None:
        # While a settings capture button is recording, a provider-side fire
        # of the very chord being re-recorded must not trigger its action.
        from utils import chord_capture_state
        if chord_capture_state.is_active():
            print(f"[GlobalHotkeys] {action_id} ignored (chord capture recording)")
            return
        handler = self._hotkey_dispatch.get(action_id)
        if handler is None:
            print(f"[GlobalHotkeys] unknown action {action_id!r} (dropped)")
            return
        try:
            handler()
        except Exception as e:  # noqa: BLE001
            print(f"[GlobalHotkeys] {action_id} handler error: {e}")

    @Slot(int)
    def load_profile_slot(self, index: int) -> None:
        self.session.load_profile(index)
        self.settings_manager.set("active_profile", index)
        self.log(f"[Profile] Loaded profile {index + 1}")

    # ── Looks ──────────────────────────────────────────────────────────────

    def _on_look_saved(self, game: str, toon_name: str) -> None:
        """A look was saved in the launcher's appearance editor, which has
        already repainted its own cards. The session re-resolves the accent
        of the toons playing it, for the strips."""
        self.session.customization_changed(game, toon_name)
        if self.strips is not None:
            self.strips.customization_changed(game, toon_name)

    # ── Strips ─────────────────────────────────────────────────────────────

    def _build_strips(self):
        """One float strip per toon, driven by the session. Built here and
        started once the window is assembled; None if they cannot be built
        (the window still works as a launcher)."""
        try:
            import inspect
            from utils.strips.controller import StripController
            kwargs = {"keymap_manager": self.keymap_manager,
                      "settings_manager": self.settings_manager, "parent": self}
            params = inspect.signature(StripController.__init__).parameters
            if "launcher" in params:
                kwargs["launcher"] = self.launcher_port
            if "web_panels" in params:
                kwargs["web_panels"] = getattr(self, "web_panels", None)
            strips = StripController(self.session, **kwargs)
        except Exception as e:  # noqa: BLE001
            print(f"[NextUI] float strips unavailable: {e!r}")
            return None
        strips.appearance_requested.connect(self._on_strip_appearance)
        strips.open_window_requested.connect(self._on_strip_open_window)
        quit_requested = getattr(strips, "quit_requested", None)
        if quit_requested is not None:
            quit_requested.connect(self.quit_app)
        set_chat = getattr(strips, "set_chat_active", None)
        if set_chat is not None:
            self.chat_active_changed.connect(set_chat)
        return strips

    def show_window(self) -> None:
        """Bring the window in front of the user, from hidden or minimized."""
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()

    def _on_strip_open_window(self, target: str) -> None:
        """The home block's Settings / Open MultiTool / Open full Launcher."""
        if target == "settings":
            self.show_for(lifecycle.SETTINGS)
        elif target == "launcher":
            self.show_for(lifecycle.LAUNCHER)
        else:                                   # "main": as it was left
            self.show_for(lifecycle.CURRENT)

    def _on_strip_appearance(self, game: str, toon_name: str) -> None:
        """A strip's "Change color": this window, on that toon's look."""
        self.show_for(lifecycle.LAUNCHER)
        if not self.launch_tab.open_appearance_for_toon(game, toon_name):
            self.log(f"[NextUI] no saved account has {toon_name}: "
                     "its look opens once it has been seen on an account")

    def quit_app(self) -> None:
        """Quit for good, whatever the lifecycle would do with a close: the
        home menu's and the tray's Quit. Same shutdown order as closing the
        window with nothing running (strips first)."""
        self._quitting = True
        if not self.close():
            # A close that did not reach closeEvent (the window was never
            # shown) still ends the app.
            self._shutdown_and_quit()

    # ── Lifecycle and tray ─────────────────────────────────────────────────

    def _build_lifecycle_and_tray(self) -> None:
        """One authority on when this window shows, hides, minimizes or
        quits (utils/widgets/launchpad/lifecycle.py), and the tray icon that
        brings it back."""
        from utils.widgets.launchpad.tray import LaunchpadTray
        self.tray = LaunchpadTray(self.settings_manager, parent=self)
        self.tray.launch_accounts_requested.connect(
            lambda: self.show_for(lifecycle.LAUNCHER))
        self.tray.settings_requested.connect(
            lambda: self.show_for(lifecycle.SETTINGS))
        # Open MultiTool brings the window back as it was left: hiding does
        # not close a sheet, so whatever was open is still open.
        self.tray.open_requested.connect(
            lambda: self.show_for(lifecycle.CURRENT))
        self.tray.stop_all_requested.connect(self.session.stop)
        self.tray.start_all_requested.connect(self.session.start)
        self.tray.quit_requested.connect(self.quit_app)
        self.session.running_changed.connect(self.tray.set_running)
        self.tray.set_running(self.session.is_running())

        self.lifecycle = lifecycle.WindowLifecycle(
            hide_when_toons_up=bool(self.settings_manager.get(
                HIDE_WINDOW_WHEN_TOONS_UP, HIDE_WINDOW_WHEN_TOONS_UP_DEFAULT)),
            tray_available=self.tray.reachable())
        # main.py shows the window right after building it, so the start's
        # "show on the launcher" is already what happens.
        self.lifecycle.started(live_windows=len(self.session.toons()))
        self._launch_states = self._read_launch_states()
        self._refresh_tray_count()
        self.launch_tab.launch_states_changed.connect(self._on_launch_states_changed)
        # Launch dialogs (login failed, CC update failed, 2FA) come up over
        # this window: it is brought up first through the lifecycle, and the
        # dialog stays on top while the window is not the active one (a game
        # has focus, or the window was hidden).
        self.launch_tab.set_overlay_active_provider(lambda: not self.isActiveWindow())
        self.launch_tab.set_dialog_surface_provider(
            lambda _game, _account_id: self.show_for(lifecycle.CURRENT))
        self.launcher_port.changed.connect(self._refresh_tray_count)
        self.session.toons_changed.connect(self._on_live_toons_changed)

    def show_for(self, target: str = lifecycle.LAUNCHER,
                 account_id: str | None = None) -> None:
        """Show this window on `target`: "launcher", "accounts", "keysets",
        "settings", "current" (as it was left) or "account" with an
        account id. The one way anything asks for the window (home block,
        tray, Fix login, ...), so the lifecycle stays the single authority
        on its visibility."""
        self._run_lifecycle(self.lifecycle.requested(target, account_id))

    def _sync_tray_reachability(self) -> None:
        """The tray can come and go (setting, a panel restarting): tell the
        lifecycle before it decides between hiding and minimizing."""
        self._run_lifecycle(self.lifecycle.tray_changed(self.tray.reachable()),
                            "no tray to bring it back")

    def _run_lifecycle(self, commands, reason: str = "") -> None:
        """Carry out the lifecycle's commands. The one place this window is
        shown, hidden, minimized or quit on the lifecycle's say."""
        for cmd in commands:
            if cmd.kind == lifecycle.SHOW:
                self.show_window()
                if cmd.target == lifecycle.LAUNCHER:
                    self.open_sheet(None)
                elif cmd.target == lifecycle.ACCOUNTS:
                    self.open_sheet(SHEET_ACCOUNTS)
                elif cmd.target == lifecycle.KEYSETS:
                    self.open_sheet(SHEET_KEYSETS)
                elif cmd.target == lifecycle.SETTINGS:
                    self.open_sheet(SHEET_SETTINGS)
                elif cmd.target == lifecycle.ACCOUNT:
                    # The Accounts route's own page choice: a failed login
                    # that is not running opens on Fix login.
                    self._open_account_page(cmd.account_id)
                if reason:
                    print(f"[NextUI] window shown: {reason}")
            elif cmd.kind == lifecycle.HIDE:
                self.hide()
                print(f"[NextUI] window hidden: {reason}")
            elif cmd.kind == lifecycle.MINIMIZE:
                self.showMinimized()
                print(f"[NextUI] window minimized (no tray to bring it back): {reason}")
            elif cmd.kind == lifecycle.QUIT:
                print(f"[NextUI] quitting: {reason}")
                self.quit_app()

    def _read_launch_states(self) -> dict[str, str]:
        """idle | launching | running | failed per account. Accounts waiting
        in a staggered party launch count as launching."""
        from utils.launcher_port import STATE_LAUNCHING, STATE_RUNNING, port_state
        from services.ttr_login_service import LoginState
        staged = self.launch_tab.staged_launches()
        out = {}
        for item in self.launch_tab.launch_overview():
            aid, raw = item["account_id"], item["state"]
            state = port_state(raw)
            if aid in staged or state == STATE_LAUNCHING:
                out[aid] = "launching"
            elif state == STATE_RUNNING:
                out[aid] = "running"
            elif raw == LoginState.FAILED:
                out[aid] = "failed"
            else:
                out[aid] = "idle"
        return out

    def _on_launch_states_changed(self) -> None:
        """Turn the launcher's state changes into pending / landed / failed.
        A launch that falls back to idle (cancelled) counts as failed: it
        ended without a game window, so the window stays up."""
        before, now = self._launch_states, self._read_launch_states()
        self._launch_states = now
        self._sync_tray_reachability()
        commands = []
        for aid in set(before) | set(now):
            was, is_ = before.get(aid, "idle"), now.get(aid, "idle")
            if is_ == "launching" and was != "launching":
                commands += self.lifecycle.launch_pending(aid)
            elif was == "launching" and is_ == "running":
                commands += self.lifecycle.launch_landed(aid)
            elif was == "launching" and is_ != "launching":
                commands += self.lifecycle.launch_failed(aid)
        self._run_lifecycle(commands, "all launches landed")
        self._refresh_tray_count()

    def _on_live_toons_changed(self) -> None:
        self._run_lifecycle(self.lifecycle.windows(len(self.session.toons())),
                            "last game window closed")

    def _refresh_tray_count(self) -> None:
        from utils.launcher_port import STATE_RUNNING
        tray = getattr(self, "tray", None)
        if tray is not None:
            tray.set_running_count(sum(
                1 for a in self.launcher_port.accounts() if a.state == STATE_RUNNING))

    # ── Settings sheet ─────────────────────────────────────────────────────

    def _build_settings_sheet(self) -> None:
        """The Settings sheet, wired the way the classic window wires its
        Settings tab."""
        from utils.widgets.launchpad.settings_toon import ToonSettingsSheet
        sheet = ToonSettingsSheet(
            self.settings_manager, self.keymap_manager,
            self.launch_tab.cred_manager,
            logs_widget=getattr(self.debug_tab, "card", None),
            is_dark=self._is_dark(),
            web_panels=getattr(self, "web_panels", None),
            arranger=getattr(self, "arranger", None))
        self.settings_sheet = sheet
        rows = sheet.rows
        # main.py reaches the settings rows through this name (the Corporate
        # Clash install picker refreshes them after a pick).
        self.settings_tab = rows
        self.register_sheet(SHEET_SETTINGS, sheet)

        # Theme and verbose logging are written to settings by the rows and
        # handled once in _on_setting_changed; connecting the rows' own
        # signals as well would run each handler twice.
        rows.input_backend_changed.connect(self.session.restart_router)
        rows.clear_credentials_requested.connect(self._on_clear_credentials)
        # chat_handling_mode_changed has no listener: the session reads the
        # mode from settings on every keystroke, and there are no chat
        # buttons here to show or hide.
        # The manager's own method, not a closure over this window: the sheet
        # can outlive the window (Qt holds it) and must not keep it alive.
        rows.set_hotkey_accounts_provider(self.launch_tab.cred_manager.get_accounts_basic)
        if self.hotkeys is not None:
            self.hotkeys.status_changed.connect(self._on_hotkey_status)
        if hasattr(rows, "set_update_checker"):
            rows.set_update_checker(self.update_checker)

    # ── Accounts sheet ─────────────────────────────────────────────────────

    def _build_accounts_sheet(self) -> None:
        """The Accounts sheet over the launcher's accounts, and the routes
        into it: the launcher's "Accounts" link, a card's gear, "Add
        account", and an account launched with no saved login."""
        from utils.widgets.launchpad.accounts_launcher_backend import (
            LauncherAccountsBackend,
        )
        from utils.widgets.launchpad.accounts_toon import ToonAccountsSheet
        self.accounts_backend = LauncherAccountsBackend(
            self.launch_tab, customizations=self.session.customizations,
            appearance_opener=self._open_look_from_account, parent=self)
        self.accounts_sheet = ToonAccountsSheet(self.accounts_backend, is_dark=self._is_dark())
        self.register_sheet(SHEET_ACCOUNTS, self.accounts_sheet)
        self.accounts_sheet.launch_login_finished.connect(self._on_launch_login_finished)
        # Accounts whose launch is waiting for a password, in the order they
        # were launched; the first is the one being asked for.
        self._login_requests: list[str] = []
        self._return_to_account: str | None = None
        self.launch_tab.grandstand.appearance_closed.connect(self._on_launcher_sheet_closed)
        self.launch_tab.set_accounts_router(self)

    # The launcher's router (LaunchTab.set_accounts_router).

    def _show_for_accounts(self) -> None:
        """Bring the window in front of the user for an Accounts route. The
        route opens its own page; the lifecycle only shows the window."""
        self.show_for(lifecycle.CURRENT)

    def open_list(self) -> None:
        self._show_for_accounts()
        self.accounts_sheet.show_list()
        self.open_sheet(SHEET_ACCOUNTS)

    def open_account(self, account_id: str) -> None:
        self._show_for_accounts()
        self._open_account_page(account_id)

    def _open_account_page(self, account_id: str) -> None:
        """Accounts sheet on one account (Fix login when its last sign-in
        failed and it is not running). The window is already up."""
        self.open_sheet(SHEET_ACCOUNTS)
        account = self.accounts_backend.account(account_id)
        if account is not None and account.login == "failed" and not account.running:
            self.accounts_sheet.open_fix_login(account_id)
        else:
            self.accounts_sheet.open_account(account_id)

    def open_add(self, game: str) -> None:
        self._show_for_accounts()
        self.open_sheet(SHEET_ACCOUNTS)
        self.accounts_sheet.open_add_form(game)

    def open_fix(self, account_id: str) -> None:
        self._show_for_accounts()
        self.open_sheet(SHEET_ACCOUNTS)
        self.accounts_sheet.open_fix_login(account_id)

    def request_login(self, game: str, account_id: str) -> None:
        """An account was launched with nothing to sign in with: ask for its
        password. Several at once (a party) are asked one after another;
        the accounts that have a login launch meanwhile."""
        del game
        if account_id not in self._login_requests:
            self._login_requests.append(account_id)
        if self.accounts_sheet.launch_login_account() is None:
            self._ask_next_login()

    def _ask_next_login(self) -> None:
        while self._login_requests:
            account_id = self._login_requests[0]
            self._show_for_accounts()
            self.open_sheet(SHEET_ACCOUNTS)
            if self.accounts_sheet.open_launch_login(account_id):
                return
            self._login_requests.pop(0)         # the account is gone

    def _on_launch_login_finished(self, account_id: str, launched: bool) -> None:
        if account_id in self._login_requests:
            self._login_requests.remove(account_id)
        if self._login_requests:
            # After this answer has finished being handled.
            QTimer.singleShot(0, self._ask_next_login)
        elif launched and self.open_sheet_name() == SHEET_ACCOUNTS:
            self.open_sheet(None)               # back to the launcher, logging in

    def _open_look_from_account(self, account_id: str, game: str, toon_name: str) -> None:
        """A toon slot's pencil: the Appearance sheet on that toon, in the
        Accounts sheet's place. Closing it comes back to the account's row."""
        self._return_to_account = account_id
        if not self.launch_tab.open_appearance_for_toon(game, toon_name, account_id):
            self._return_to_account = None

    # ── Appearance ─────────────────────────────────────────────────────────

    def _build_appearance_sheet(self) -> None:
        """One toon's look, in the toon host. Every route into a look opens
        it: a card's pencil, a toon's pencil in Accounts, a strip's "Change
        color"; the launcher's own editor stays for the classic window."""
        from utils.widgets.launchpad.appearance_toon import (
            LaunchTabLooks, ToonAppearanceSheet,
        )
        self.appearance_sheet = ToonAppearanceSheet(
            LaunchTabLooks(self.launch_tab, self.settings_manager), is_dark=self._is_dark())
        self.appearance_sheet.setParent(self.toon_sheet_host)
        self.appearance_sheet.hide()
        self.launch_tab.set_appearance_host(self._open_appearance)

    def _open_appearance(self, game: str, draft) -> None:
        """The launcher asks for a look: load it (a new visit) and show the
        sheet, in place of whatever sheet is open."""
        if self.extras.active():
            print("[Extras] appearance not opened: the chooser is up")
            self._return_to_account = None
            return
        self.sheet_host.close()                 # one sheet at a time
        self.appearance_sheet.load(draft)
        self.toon_sheet_host.open(self.appearance_sheet)

    def _on_appearance_closed(self) -> None:
        """Closed from the Accounts pencil: back to the list, that account's
        row in view. From anywhere else: the launcher."""
        pending, self._return_to_account = self._return_to_account, None
        if pending is not None and self.accounts_backend.account(pending) is not None:
            self.open_sheet(SHEET_ACCOUNTS)
            self.accounts_sheet.reveal_account(pending)

    def _on_launcher_sheet_closed(self, game: str, account_id: str,
                                  toon: str, saved: bool) -> None:
        pending, self._return_to_account = self._return_to_account, None
        if pending == account_id and self.accounts_backend.account(account_id) is not None:
            # Back on the list, the account's row in view: the pencil came
            # from the row, not from its sign-in editor.
            self.open_sheet(SHEET_ACCOUNTS)
            self.accounts_sheet.reveal_account(account_id)

    def _on_hotkey_status(self, failures) -> None:
        try:
            self.settings_sheet.rows.set_hotkey_status(failures)
        except Exception:  # noqa: BLE001
            pass

    def _on_clear_credentials(self) -> None:
        self.launch_tab.clear_all_credentials()
        self.log("[Credentials] All stored credentials have been cleared from "
                 "Keyring and session memory.")

    # ── Sheets ─────────────────────────────────────────────────────────────

    def register_sheet(self, name: str, content: QWidget) -> None:
        """Mount ``content`` as the sheet behind the header button ``name``
        (one of SHEET_ACCOUNTS / SHEET_KEYSETS / SHEET_SETTINGS)."""
        if name not in SHEET_TITLES:
            raise ValueError(f"unknown sheet {name!r}")
        was_open = self.open_sheet_name() == name
        if content.parent() is None:
            # Owned by the window from the start (the host adopts it when it
            # is first opened), so it goes when the window goes.
            content.setParent(self._host_for(content))
            content.hide()
        self._sheets[name] = content
        self._sheet_names = {id(widget): key for key, widget in self._sheets.items()}
        if was_open:
            self.open_sheet(name)

    def _launcher_game(self) -> str:
        """The game the launcher is showing."""
        view = getattr(self.launch_tab, "grandstand", None)
        try:
            game = view.active_game() if view is not None else None
        except Exception:  # noqa: BLE001
            game = None
        return game if game in ("ttr", "cc") else "ttr"

    def _build_sheet(self, name: str) -> QWidget:
        if name == SHEET_KEYSETS:
            from utils.widgets.launchpad.keysets_toon import ToonKeysetsSheet
            return ToonKeysetsSheet(self.keymap_manager, self.settings_manager,
                                    game=self._launcher_game(), is_dark=self._is_dark())
        placeholder = _SheetPlaceholder(SHEET_TITLES[name][0])
        placeholder.apply_theme(self._is_dark())
        return placeholder

    def _sheet_content(self, name: str) -> QWidget:
        content = self._sheets.get(name)
        if content is None:
            content = self._build_sheet(name)
            if content.parent() is None:
                content.setParent(self._host_for(content))
                content.hide()
            self._sheets[name] = content
            self._sheet_names[id(content)] = name
        return content

    def _is_toon_sheet(self, content) -> bool:
        from utils.toonkit import SheetFrame
        return isinstance(content, SheetFrame)

    def _host_for(self, content) -> QWidget:
        """The host a sheet opens in: the centred one for a sheet in the toon
        look, the slide-over for the rest."""
        return self.toon_sheet_host if self._is_toon_sheet(content) else self.sheet_host

    def open_sheet_name(self) -> str | None:
        """The sheet that is showing, or None."""
        if self.toon_sheet_host.is_open():
            return self._sheet_names.get(id(self.toon_sheet_host.current()))
        if not self.sheet_host.is_open():
            return None
        return self._sheet_names.get(id(self.sheet_host.current_content()))

    def open_sheet(self, name: str | None) -> None:
        """Show sheet ``name``; None closes whatever is open. No sheet opens
        over the extras chooser: its pills are hidden, and Settings changed
        behind its tiles would be overwritten by Continue."""
        if name is None:
            self.toon_sheet_host.close()
            self.sheet_host.close()
            return
        if self.extras.active():
            print(f"[Extras] sheet {name!r} not opened: the chooser is up")
            return
        content = self._sheet_content(name)
        if self._is_toon_sheet(content):
            self.sheet_host.close()             # one sheet at a time
            if name == SHEET_KEYSETS and self.open_sheet_name() != name:
                content.set_game(self._launcher_game())     # the game the launcher shows
                content.refresh_art()
            self.toon_sheet_host.open(content)
            return
        # The slide-over takes its place; the focus goes with it.
        self.toon_sheet_host.close(restore_focus=False)
        if name == SHEET_KEYSETS and self.open_sheet_name() != name \
                and hasattr(content, "set_game"):
            # Opens on the game the launcher is showing.
            content.set_game(self._launcher_game())
        title, sub = SHEET_TITLES[name]
        sub_of = getattr(content, "sub", None)
        title_of = getattr(content, "title", None)
        self.sheet_host.open(
            content,
            getattr(content, "IDENTITY", SHEET_IDENTITY[name]),
            title_of() if callable(title_of) else getattr(content, "TITLE", title),
            sub_of() if callable(sub_of) else getattr(content, "SUB", sub))
        attach = getattr(content, "attach_host", None)
        if callable(attach):
            # The sheet drives its own header and back button from here on.
            attach(self.sheet_host)
        else:
            self.sheet_host.set_back(None)

    def _on_sheet_button(self, name: str) -> None:
        target = next_open_sheet(self.open_sheet_name(), name)
        if target == SHEET_ACCOUNTS and hasattr(self, "accounts_sheet"):
            self.accounts_sheet.show_list()     # the button opens the list
        self.open_sheet(target)

    def _on_sheet_content_changed(self, content) -> None:
        # The lit button is the one whose sheet is open.
        self.header.set_open_sheet(
            self._sheet_names.get(id(content)) if content is not None else None)

    def _on_toon_sheet_opened(self, frame) -> None:
        self.header.set_open_sheet(self._sheet_names.get(id(frame)))
        if frame is not getattr(self, "appearance_sheet", None):
            # Another sheet took the look's place: closing that one does
            # not lead back to Accounts.
            self._return_to_account = None

    def _on_toon_sheet_closed(self, frame) -> None:
        if not self.sheet_host.is_open():
            self.header.set_open_sheet(None)
        if frame is getattr(self, "appearance_sheet", None):
            self._on_appearance_closed()
            return
        sheet = getattr(self, "accounts_sheet", None)
        if frame is sheet and sheet is not None and sheet.launch_login_account() is not None:
            # Closing the sheet on a launch question is that account's
            # Cancel; the next account waiting is asked after it.
            sheet.cancel_launch_login()

    def _on_sheet_closed(self) -> None:
        if not self.toon_sheet_host.is_open():  # else a toon sheet took its place
            self.header.set_open_sheet(None)
        sheet = getattr(self, "accounts_sheet", None)
        if sheet is not None and sheet.launch_login_account() is not None:
            # Closing the sheet on a launch question is a Cancel.
            sheet.cancel_launch_login()

    # ── Header state ───────────────────────────────────────────────────────

    def _refresh_session_status(self) -> None:
        self.header.set_toon_count(len(self.session.toons()))

    def _toggle_hints(self) -> None:
        self._hints_enabled = not self._hints_enabled
        self.settings_manager.set("hints_enabled", self._hints_enabled)
        self.header.set_hints_enabled(self._hints_enabled)
        from utils.widgets.launchpad import popups
        popups.toast(self, f"Hover hints are {'on' if self._hints_enabled else 'off'}.")
        # Tooltips stay hidden while hints are off: the application style
        # does it (utils/app_style.py), never an application event filter.
        app_style.set_hints_enabled(self._hints_enabled)

    # ── Theme ──────────────────────────────────────────────────────────────

    def _is_dark(self) -> bool:
        return resolve_theme(self.settings_manager) == "dark"

    def _theme_colors(self):
        return get_theme_colors(self._is_dark())

    def _apply_full_theme(self) -> None:
        colors = self._theme_colors()
        is_dark = self._is_dark()
        self._apply_window_corner_state(self.isMaximized(), force=True)
        self._notify_chrome_theme()
        self.container.apply_theme(is_dark)
        self.header.apply_theme(is_dark)
        self.header.set_hints_enabled(self._hints_enabled)
        self.debug_tab.apply_theme(is_dark)
        self.admin_notice_banner.apply_theme(is_dark)
        self.launch_tab.refresh_theme()
        extras = getattr(self, "extras", None)
        if extras is not None:
            extras.set_dark(is_dark)
        self.sheet_host.apply_theme(is_dark)
        self.toon_sheet_host.apply_theme(is_dark)
        self.toon_popup_host.apply_theme(is_dark)
        for content in self._sheets.values():
            if content is not self.sheet_host.current_content() \
                    and hasattr(content, "apply_theme"):
                content.apply_theme(is_dark)

    def on_theme_changed(self) -> None:
        apply_theme(QApplication.instance(), resolve_theme(self.settings_manager))
        self._apply_full_theme()

    @Slot(str)
    def _on_system_color_scheme_changed(self, _value: str) -> None:
        # Only "system" follows the OS; an explicit light or dark stays put.
        if self.settings_manager.get("theme", "system") == "system":
            self.on_theme_changed()

    def _on_setting_changed(self, key, value) -> None:
        if key == HIDE_WINDOW_WHEN_TOONS_UP and getattr(self, "lifecycle", None):
            self.lifecycle.setting_changed(bool(value))
        elif key == TRAY_ICON and getattr(self, "lifecycle", None):
            self._sync_tray_reachability()
        if key == "theme":
            self.on_theme_changed()
        elif key == "show_debug_tab":
            show = bool(value)
            self.debug_tab.logging_enabled = show
            self.session.input_service.logging_enabled = show
            ttr_api.set_debug(show)

    # ── Window chrome ──────────────────────────────────────────────────────

    def _apply_window_chrome(self) -> None:
        """Frameless window with custom controls and a rounded translucent
        shell, unless the setting asks for the native title bar. Window flags
        and translucency are set once, before the first show, so the setting
        takes effect on restart."""
        # Window-state gestures have no end signal: flush the perf trace on a
        # short debounce restarted by each state change.
        self._perf_state_flush = QTimer(self)
        self._perf_state_flush.setSingleShot(True)
        self._perf_state_flush.setInterval(150)
        self._perf_state_flush.timeout.connect(perf_trace.flush)
        self._perf_state_gid = ""
        self._perf_state_fires = 0
        if bool(self.settings_manager.get("use_system_title_bar", False)):
            self.setAttribute(Qt.WA_TranslucentBackground, False)
            self._apply_window_corner_state(self.isMaximized(), force=True)
            return
        self.setWindowFlag(Qt.FramelessWindowHint, True)
        if _OPAQUE_MASK_CHROME:
            self.setAttribute(Qt.WA_TranslucentBackground, False)
            self._mask_cache = None
        else:
            self.setAttribute(Qt.WA_TranslucentBackground, True)
        from utils.widgets.window_chrome import WindowChromeController
        self._chrome = WindowChromeController(self, self.header, toon=True)
        self._chrome.reposition()
        self._apply_window_corner_state(self.isMaximized(), force=True)
        self._update_window_mask()
        # The theme pass above ran before the controller existed.
        self._notify_chrome_theme()

    def _apply_window_corner_state(self, is_maximized: bool, force: bool = False) -> None:
        """The sheet's corners for the current state: frameless and not
        maximized is rounded 16; maximized or under a native title bar it is
        square. No outline, rim or insets: the blue sheet is the window. The
        full-tree restyle is expensive, so it is skipped when neither state
        nor theme changed."""
        colors = self._theme_colors()
        bg = colors["bg_app"]
        native = bool(self.settings_manager.get("use_system_title_bar", False))
        signature = corner_state_signature(is_maximized, native, bg)
        if should_skip_restyle(getattr(self, "_last_corner_sig", None), signature, force):
            return
        self._last_corner_sig = signature
        rounded = (not native) and (not is_maximized)
        # The sheet paints the window (rounded 16, square when maximized or
        # under a native title bar); the band on it is transparent. The
        # unprefixed QWidget rule still cascades bg_app to the launcher's
        # widgets, which rely on it until they are converted.
        cascade = (f"QWidget {{ background: {bg}; }}\n"
                   "QFrame#app_header { background: transparent; border: none; }")
        gid = getattr(self, "_perf_state_gid", "")
        with perf_trace.perf_span("apply_corner_state", gid):
            self.container.setStyleSheet(cascade)
            self.container.set_corner_radius(RADIUS_NORMAL if rounded else RADIUS_MAXIMIZED)
            if rounded:
                self._frame_sheet_host(0, RADIUS_NORMAL)
            else:
                self._frame_sheet_host(0, 0)
        self._update_window_mask()

    def _frame_sheet_host(self, inset: int, bottom_radius: int) -> None:
        """The sheet and its scrim follow the card's rounded bottom corners."""
        host = getattr(self, "sheet_host", None)
        if host is not None and hasattr(host, "set_frame"):
            host.set_frame(inset, bottom_radius)
        toon_host = getattr(self, "toon_sheet_host", None)
        if toon_host is not None:
            toon_host.set_frame(inset, bottom_radius)
        popup_host = getattr(self, "toon_popup_host", None)
        if popup_host is not None:
            popup_host.set_frame(inset, bottom_radius)

    def _update_window_mask(self) -> None:
        """Opaque-chrome experiment only (TTMT_OPAQUE_MASK_CHROME): mask the
        top-level to rounded corners, or clear the mask when maximized."""
        if not _OPAQUE_MASK_CHROME:
            return
        from utils.window_chrome_mask import rounded_region
        native = bool(self.settings_manager.get("use_system_title_bar", False))
        if native or self.isMaximized():
            if getattr(self, "_mask_cache", None) is not None:
                self.clearMask()
                self._mask_cache = None
            return
        key = (self.width(), self.height(), RADIUS_NORMAL)
        if key == getattr(self, "_mask_cache", None):
            return
        self.setMask(rounded_region(*key))
        self._mask_cache = key

    def _notify_chrome_theme(self) -> None:
        chrome = getattr(self, "_chrome", None)
        if chrome is not None and hasattr(chrome, "set_theme"):
            # The lights sit on the blue sheet in both themes: an unfocused
            # window's dots go the light grey that reads on it.
            chrome.set_theme(False)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.WindowStateChange:
            self._observe_window()
        if event.type() != QEvent.WindowStateChange or self._chrome is None:
            return
        flush_timer = getattr(self, "_perf_state_flush", None)
        if flush_timer is not None:
            if not flush_timer.isActive():
                self._perf_state_gid = perf_trace.begin_gesture("window_state")
                self._perf_state_fires = 0
            self._perf_state_fires += 1
            perf_trace.mark("statechange_fires", self._perf_state_gid,
                            self._perf_state_fires)
        self._apply_window_corner_state(self.isMaximized())
        if flush_timer is not None:
            flush_timer.start()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_window_mask()

    def showEvent(self, event) -> None:
        if not event.spontaneous():
            self._keep_on_screen()
        super().showEvent(event)
        self._observe_window()

    def _keep_on_screen(self) -> None:
        """A show from hidden (the first one, or the lifecycle bringing the
        window back) keeps the whole window inside the usable area of the
        screen it opens on, so its bottom edge never sits under the taskbar
        and its top never under GNOME's top bar (utils/usable_area.py: with
        several monitors Qt reports each one whole there).
        A window that already fits stays exactly where it is, and only a
        position this method chose is ever changed: once the user has moved
        the window, it stays where they put it. Wayland gives a client no say
        in where its window goes, and a maximized or full-screen window
        belongs to the system."""
        if QGuiApplication.platformName().startswith("wayland"):
            return
        if self.windowState() & (Qt.WindowMaximized | Qt.WindowFullScreen
                                 | Qt.WindowMinimized):
            return
        here = self.geometry().topLeft()
        if self._placed_at is not None and (here.x(), here.y()) != self._placed_at:
            return
        screen = self.screen() or QGuiApplication.primaryScreen()
        if screen is not None:
            from utils.usable_area import usable_geometry
            from utils.window_layout import position_inside
            frame, area = self.frameGeometry(), usable_geometry(screen)
            x, y = position_inside(
                (frame.x(), frame.y(), frame.width(), frame.height()),
                (area.x(), area.y(), area.width(), area.height()))
            if (x, y) != (frame.x(), frame.y()):
                self.move(self.x() + x - frame.x(), self.y() + y - frame.y())
                print(f"[NextUI] window kept on screen: {frame.x()},{frame.y()} "
                      f"{frame.width()}x{frame.height()} -> {x},{y} (usable "
                      f"{area.x()},{area.y()} {area.width()}x{area.height()})")
        here = self.geometry().topLeft()
        self._placed_at = (here.x(), here.y())

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._observe_window()

    def _observe_window(self) -> None:
        """The user minimized or restored the window (or the lifecycle did):
        keep the lifecycle's idea of it true."""
        lc = getattr(self, "lifecycle", None)
        if lc is None:
            return
        if self.isMinimized():
            lc.observed(lifecycle.MINIMIZED)
        elif self.isVisible():
            lc.observed(lifecycle.VISIBLE)
        else:
            lc.observed(lifecycle.HIDDEN)

    def _capture_multitool_window_id(self) -> None:
        # xdotool is X11-only; the gate is the Qt platform, not the session
        # type: under the default xcb platform a Wayland session runs this
        # window through XWayland, which xdotool can drive.
        if sys.platform != "linux":
            return
        if os.environ.get("QT_QPA_PLATFORM", "").lower() == "wayland":
            return
        try:
            win_id = subprocess.check_output(
                ["xdotool", "search", "--name", "ToonTown MultiTool"],
                stderr=subprocess.DEVNULL, timeout=0.5,
            ).decode().strip().split("\n")[0]
            self.settings_manager.set("multitool_window_id", win_id)
        except Exception:  # noqa: BLE001
            print("[Main] Warning: Failed to get MultiTool window ID.")

    # ── Updates ────────────────────────────────────────────────────────────

    def _setup_update_checker(self) -> None:
        from utils import install_method
        from utils.update_checker import UpdateChecker
        from utils.update_download import UpdateDownloader
        from utils.update_flow import UpdateFlow
        from utils.update_runner import UpdateRunner
        from utils.version import APP_VERSION
        self.update_checker = UpdateChecker(self.settings_manager, parent=self)
        self.update_runner = UpdateRunner(self)
        self.update_flow = UpdateFlow(
            self.settings_manager,
            install_method=install_method.detect(),
            local_tag=f"v{APP_VERSION}",
            downloader=UpdateDownloader(self),
            run_native_update=self.update_runner.run_update,
            start_update_window=_start_update_window,
            toons_running=lambda: len(self.session.toons()) > 0,
            parent=self)
        flow = self.update_flow
        self.update_checker.check_started.connect(flow.on_check_started)
        self.update_checker.update_available.connect(flow.on_update_available)
        self.update_checker.no_update.connect(flow.on_no_update)
        self.update_checker.check_failed.connect(flow.on_check_failed)
        flow.changed.connect(self._refresh_update_chip)
        flow.sheet_requested.connect(self._on_update_sheet_requested)
        flow.recheck_requested.connect(
            lambda: self.update_checker.check_async(manual=True))
        flow.whats_new_requested.connect(self._show_whats_new)
        flow.quit_requested.connect(self._quit_for_update)
        self.update_sheet.set_flow(flow)
        print(f"[Update] chip + sheet flow active ({install_method.detect().value})")

    def _maybe_kick_off_startup_check(self) -> None:
        # --self-check must not start the update thread: it can block
        # mid-flight and abort at interpreter teardown.
        if os.environ.get("TTMT_SELF_CHECK"):
            return
        QTimer.singleShot(900, self._maybe_show_whats_new)
        if not bool(self.settings_manager.get("check_for_updates_at_startup", False)):
            return
        self.update_checker.check_async(manual=False)

    def _refresh_update_chip(self) -> None:
        self.header.set_update_chip(self.update_flow.chip())

    def _on_update_chip_clicked(self) -> None:
        """An update chip toggles the sheet."""
        from utils.widgets.launchpad.update_toon import UPDATE
        if self.update_sheet.mode() == UPDATE:
            self.update_sheet.hide_sheet()
        else:
            self.update_flow.chip_clicked()

    def _on_update_sheet_requested(self, show: bool) -> None:
        if show:
            self.sheet_host.close()             # one sheet at a time
            self.update_sheet.show_update()
        else:
            self.update_sheet.hide_sheet()

    def _on_update_sheet_closed(self, mode: str) -> None:
        from utils.widgets.launchpad.update_toon import WHATS_NEW
        if mode == WHATS_NEW and self._whats_new_notes is not None:
            # Seen: the chip keeps it one click away for the session.
            self.update_flow.mark_whats_new_seen(self._whats_new_notes)

    _whats_new_notes = None

    def _on_extras_finished(self) -> None:
        """Continue went through: the launcher, then What's new if it was
        held back for the chooser (extras first: the handoff is silent on
        the order)."""
        self.launch_tab.show()
        self.header.set_sheet_buttons_shown(True)
        if self._whats_new_deferred:
            self._whats_new_deferred = False
            self._maybe_show_whats_new()

    def _maybe_show_whats_new(self) -> None:
        """Once, on the first launch of a new version."""
        if self.extras.active():
            self._whats_new_deferred = True
            return
        from utils import release_highlights
        from utils.update_flow import is_first_run, whats_new_to_show
        notes = whats_new_to_show(
            self.settings_manager, release_highlights.shipped(),
            self.update_flow.local_tag, is_first_run(self.settings_manager))
        if notes is None or self.update_sheet.is_open():
            return
        self._whats_new_notes = notes
        self._show_whats_new()

    def _show_whats_new(self) -> None:
        notes = self._whats_new_notes or self.update_flow.whats_new
        if notes is None:
            return
        self._whats_new_notes = notes
        self.sheet_host.close()                 # one sheet at a time
        self.update_sheet.show_whats_new(
            notes, f"{_RELEASES_URL}/tag/{self.update_flow.local_tag}")

    def _open_external_url(self, url: str) -> None:
        from utils.open_url import open_url
        open_url(url)

    def _quit_for_update(self) -> None:
        """The update window is on screen and waiting for this process."""
        print("[Update] handing over to the update window")
        self.quit_app()

    # ── Administrator notice (Windows) ─────────────────────────────────────

    def _maybe_show_admin_notice(self) -> None:
        from utils.settings_keys import WINDOWS_ADMIN_NOTICE_DISMISSED
        from utils.win32_elevation import startup_prompt_declined
        from utils.win32_integrity import is_running_elevated, should_show_admin_notice
        dismissed = bool(self.settings_manager.get(WINDOWS_ADMIN_NOTICE_DISMISSED, False))
        # A launch that just declined the administrator prompt always gets
        # the warning, even if the banner was dismissed on an earlier launch.
        dismissed = dismissed and not startup_prompt_declined()
        if should_show_admin_notice(sys.platform == "win32", is_running_elevated(), dismissed):
            self.admin_notice_banner.show()

    def _on_admin_notice_restart(self) -> None:
        from utils import win32_elevation
        self.admin_notice_banner.set_restart_enabled(False)
        ok = win32_elevation.relaunch_elevated(
            flush_settings=getattr(self.settings_manager, "save", None),
            on_success_shutdown=self._shutdown_and_quit,
        )
        if not ok:
            self.admin_notice_banner.set_restart_enabled(True)

    def _on_admin_notice_dismissed(self) -> None:
        from utils.settings_keys import WINDOWS_ADMIN_NOTICE_DISMISSED
        self.settings_manager.set(WINDOWS_ADMIN_NOTICE_DISMISSED, True)
        self.admin_notice_banner.hide()

    def _shutdown_and_quit(self) -> None:
        try:
            self.shutdown()
        finally:
            _quit_app()

    # ── Keep-alive ─────────────────────────────────────────────────────────

    def _on_keep_alive_inhibit_status(self, status) -> None:
        """Warn once per launch when keep-alive runs but the machine's sleep
        could not be held off. A held sleep lock never warns."""
        if status.sleep_blocked or self._sleep_warning_shown:
            return
        self._sleep_warning_shown = True
        from utils.widgets.launchpad import popups

        def tell() -> None:
            # The card is inside this window: it has to be in front first.
            self.show_for(lifecycle.CURRENT)
            popups.notice(self, "Keep-Alive cannot block sleep", [
                popups.P.risk("Keep-Alive is running, but this computer's sleep or "
                              "hibernate setting could not be held off. Your toons may "
                              "be disconnected if the machine sleeps."),
                popups.P.fine("This is unexpected. You can keep the machine awake in "
                              "your system's power settings as a workaround.")])

        popups.when_free(self, tell)

    # ── TTR settings ───────────────────────────────────────────────────────

    def _apply_startup_ttr_keymap(self) -> int:
        """Fill keyset 0 from TTR's settings.json, or from the copy cached by
        the last run that could read it. Returns the number of controls
        applied."""
        from utils.ttr_settings import apply_ttr_controls_to_set
        live = self._refresh_ttr_settings()
        if live is not None:
            count = apply_ttr_controls_to_set(self.keymap_manager, 0, live.controls)
            self.settings_manager.set("last_detected_keymap", live.controls)
            print(f"[main] TTR settings auto-detected from {live.source_path} "
                  f"({count} controls)")
            return count
        cached = self.settings_manager.get("last_detected_keymap", None)
        if isinstance(cached, dict) and cached:
            count = apply_ttr_controls_to_set(self.keymap_manager, 0, cached)
            print(f"[main] TTR settings.json unreadable; applied cached keymap "
                  f"({count} controls)")
            return count
        return 0

    def _refresh_ttr_settings(self):
        """Locate and parse TTR's settings.json; None when it cannot be read.
        Tries the stored engine directory, then auto-detection."""
        from services.ttr_login_service import find_engine_path
        from utils.ttr_settings import locate_settings_file, parse_ttr_settings
        engine_dir = self.settings_manager.get("ttr_engine_dir", "") or None
        if not engine_dir:
            engine_dir = find_engine_path() or None
        path = locate_settings_file(engine_dir=engine_dir)
        if not path:
            return None
        try:
            return parse_ttr_settings(path)
        except Exception as e:  # noqa: BLE001
            print(f"[main] TTR settings parse failed: {e}")
            return None

    # ── Lifecycle ──────────────────────────────────────────────────────────

    def shutdown(self) -> None:
        print(f"[shutdown] entered pid={os.getpid()} complete={self._shutdown_complete}")
        if self._shutdown_complete:
            return
        self._shutdown_complete = True
        # Each step is isolated so one failure cannot skip the rest: leaving
        # the window manager's poll thread alive locks the terminal. The
        # getattr guard covers a quit that lands while __init__ is still
        # partway through.
        for label, attribute, method in (
            ("strips", "strips", "shutdown"),
            ("arranger", "arranger", "shutdown"),
            ("extras", "extras", "shutdown"),             # a setup step's page goes back
            ("web_presenter", "web_presenter", "shutdown"),
            ("web_panels", "web_panels", "shutdown"),
            ("tray", "tray", "shutdown"),
            ("hotkeys", "hotkeys", "stop"),
            ("launch_tab", "launch_tab", "shutdown"),
            ("session", "session", "shutdown"),
            ("window_manager", "window_manager", "stop"),
            ("update_checker", "update_checker", "shutdown"),
            ("update_flow", "update_flow", "shutdown"),
        ):
            target = getattr(self, attribute, None)
            if target is None:
                print(f"[shutdown]    skipped: {attribute} not set yet")
                continue
            print(f"[shutdown] -> {label}.{method}()")
            try:
                getattr(target, method)()
                print(f"[shutdown]    {label}.{method}() returned")
            except Exception as e:  # noqa: BLE001
                print(f"[CloseEvent] {label} shutdown error: {e}")
        self._release_references()
        print(f"[shutdown] complete pid={os.getpid()}")

    def _release_references(self) -> None:
        """Let this window be collected once it is gone. Parts that can
        outlive it (Qt keeps some alive through connections to long-lived
        senders, and utils.motion keeps the settings manager in a module
        global) hold change callbacks and back-references into the window,
        so without this the whole window graph (about 30 MB) outlives it.
        Only matters where one process builds more than one window; checked
        by scripts/launchpad_lifetime_probe.py."""
        sm = getattr(self, "settings_manager", None)
        if sm is not None:
            clear = getattr(sm, "clear_callbacks", None)
            if clear is not None:
                clear()
            import utils.motion as motion
            if getattr(motion, "_settings", None) is sm:
                motion.set_settings_manager(None)
        self._disconnect_tree()

    def _disconnect_tree(self) -> None:
        """Disconnect every signal of this window, its child objects and the
        session. Parts connect lambdas that capture themselves to signals of
        objects they own (StripController to session.running_changed, ...);
        Qt holds those lambdas where Python's collector cannot see them, so
        such cycles are never freed while connected. Once the window is shut
        down nothing should receive these signals. `destroyed` is left alone:
        PySide relies on it."""
        import warnings
        from PySide6.QtCore import QMetaMethod, QObject
        objects = [self, getattr(self, "session", None)]
        objects += self.findChildren(QObject)
        seen = set()
        for obj in objects:
            if obj is None or id(obj) in seen:
                continue
            seen.add(id(obj))
            try:
                meta = obj.metaObject()
            except RuntimeError:
                continue                       # already deleted
            names = set()
            for i in range(meta.methodCount()):
                method = meta.method(i)
                if method.methodType() == QMetaMethod.Signal:
                    names.add(bytes(method.name()).decode())
            names.discard("destroyed")
            for name in names:
                signal = getattr(obj, name, None)
                if signal is None or not hasattr(signal, "disconnect"):
                    continue
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    try:
                        signal.disconnect()
                    except (RuntimeError, TypeError):
                        pass

    def closeEvent(self, event) -> None:
        print(f"[closeEvent] entered pid={os.getpid()}")
        lc = getattr(self, "lifecycle", None)
        if not self._quitting and lc is not None and not self._shutdown_complete:
            self._sync_tray_reachability()
            commands = lc.close_requested()
            if not any(c.kind == lifecycle.QUIT for c in commands):
                # Game windows (or launches) are still up: the window steps
                # aside, the app keeps running behind the strips and tray.
                event.ignore()
                # A setup step still up counts as Skip: no page of a site
                # left unconnected stays loaded in the hidden window.
                extras = getattr(self, "extras", None)
                if extras is not None:
                    extras.window_closed()
                self._run_lifecycle(commands, "closed while toons are up")
                print(f"[closeEvent] kept running pid={os.getpid()}")
                return
            self._quitting = True
            print("[NextUI] quitting: closed with no game windows and nothing launching")
        self.shutdown()
        super().closeEvent(event)
        if event.isAccepted():
            _quit_app()
        print(f"[closeEvent] exiting pid={os.getpid()}")
