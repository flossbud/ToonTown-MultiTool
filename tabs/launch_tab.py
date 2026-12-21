"""
Launch Tab - Manage TTR and Corporate Clash accounts and launch game instances.

Accounts are tagged per-game ("ttr" or "cc") and displayed in two LaunchSection
widgets (TTR + CC) stacked inside a single scroll area. Each section owns a
2-column tile grid plus its own launcher-button + add-account UI. Workers and
launchers are stored per-game so TTR and CC never interfere.
"""
from __future__ import annotations

import os
import sys
import threading
from dataclasses import dataclass
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QInputDialog, QLineEdit, QPushButton,
    QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)
from PySide6.QtCore import Qt, QObject, Signal, Slot, QTimer
from PySide6.QtGui import QColor

from utils.gui_job import GuiJob
from utils.widget_text import plain_label, qt_text
from utils.theme_manager import resolve_theme, get_theme_colors
from utils.asset_paths import asset_path as _asset_path
from utils.color_math import alpha
from utils.credentials_manager import CredentialsManager, set_debug_log_callback
from utils.credential_copy import KEYRING_WARNING_COPY, MACOS_VAULT_COPY
from utils.open_url import open_url
from services.ttr_login_service import (
    TTRLoginWorker, LoginState, find_engine_path, get_engine_executable_name,
    engine_binary_path,
)
from services.ttr_launcher import TTRLauncher
from services.ttr_patcher import TTRPatcher
from services.cc_patcher import CCPatcher
from services.cc_login_service import (
    CCLoginWorker,
    find_cc_engine_path,
    get_cc_engine_executable_name,
    revoke_launcher_token,
)
from services.cc_launcher import CCLauncher
from services.wine_runtimes import (
    classify_path,
    discover_cc_installs,
    install_signature,
    WineInstall,
)
from services.launcher_runners import (
    run_official_ttr_launcher,
    run_official_cc_launcher,
)
from utils.settings_keys import (
    CC_ENGINE_INSTALL_SIGNATURE,
    LAUNCH_QUIT_CONFIRM_DISMISSED,
    LAUNCH_SECTION_TTR_COLLAPSED,
    LAUNCH_SECTION_CC_COLLAPSED,
)
from utils.widgets import install_modern_scrollbar
from utils.widgets.cc_install_picker import CCInstallPickerDialog  # noqa: F401
from utils.widgets.launch_section import LaunchSection, PAGE_SIZE, page_count
from utils.widgets.account_editor import AccountEditor
from utils.widgets.account_reorder_dialog import AccountReorderDialog
from utils.widgets.confirm_dialog import ConfirmDialog
from utils.widgets.error_modal import ErrorModal
from utils.widgets.grandstand.party import LaunchParty
from utils.widgets.grandstand.view import GrandstandView, grandstand_enabled
from utils.widgets.grandstand.appearance_draft import AppearanceDraft
from utils.widgets.grandstand.draft import (
    MODE_ADD, MODE_EDIT, AccountDraft, shown_record, unique_toons,
)
from utils.launch_tab_demo_mode import get_demo_fixtures


MAX_PER_GAME = 16  # hard ceiling per game (TTR / CC)
# Delay between party launches: toons go in one at a time in card order
# (toon redesign handoff). Concurrency is already safe — TTRPatcher holds a
# module-level lock on the shared engine dir — but firing every login in the
# same tick would randomise arrival order at the server, and with it the
# order the game windows come up in.
PARTY_STAGGER_MS = 650

# States that mean a launch is already under way for this account.
_IN_FLIGHT_STATES = frozenset({"logging_in", "launching", "loading", "queued",
                               "need_2fa"})
# Before the server accepted the login: what clearing the logins cancels.
_SIGNING_IN_STATES = frozenset({"logging_in", "queued", "need_2fa"})
LINUX_KEYRING_HELP_URL = "https://wiki.archlinux.org/title/Secret_Service"


def _raise_active_modal() -> None:
    """Raise and activate the modal dialog that is up, if any: run from the
    event loop a launch dialog's exec() starts, once its window exists."""
    from PySide6.QtWidgets import QApplication
    modal = QApplication.activeModalWidget()
    if modal is not None:
        modal.raise_()
        modal.activateWindow()


@dataclass
class AccountSlot:
    """Per-account runtime state, keyed by stable account id."""
    account_id: str
    state: str = LoginState.IDLE
    message: str = ""
    raw_error: str = ""
    worker: object = None
    launcher: object = None
    loading_timer: object = None   # QTimer or None; non-None == active pending
    dot_state: str = ""


# ── CC multi-install launch gate ──────────────────────────────────────────

def _cc_launch_gate(settings_manager, parent) -> bool:
    """Decide whether a CC launch can proceed.

    Returns True if the launch may proceed. Returns False when multiple
    installs are detected and the user did not pick one via the inline
    picker.
    """
    installs = discover_cc_installs()
    stored_sig = settings_manager.get(CC_ENGINE_INSTALL_SIGNATURE, "")
    if len(installs) > 1:
        sig_match = any(install_signature(i) == stored_sig for i in installs)
        if not sig_match:
            return _prompt_inline_picker(parent, installs, settings_manager)
    elif len(installs) == 1:
        expected = install_signature(installs[0])
        if stored_sig != expected:
            settings_manager.set(CC_ENGINE_INSTALL_SIGNATURE, expected)
    return True


def _prompt_inline_picker(parent, installs, settings_manager) -> bool:
    """Open the install picker directly. Persist the user's choice on
    accept and return True; return False on cancel."""
    stored = settings_manager.get(CC_ENGINE_INSTALL_SIGNATURE, "")
    from utils.widgets.launchpad import popups
    window = parent.window() if parent is not None else None
    if popups.can_ask(window):
        picked = popups.pick_cc_install(window, installs, stored or None)
    else:
        dlg = CCInstallPickerDialog(
            installs, parent=parent, active_signature=stored or None,
        )
        if dlg.exec() != dlg.DialogCode.Accepted:
            return False
        picked = dlg.selected_install()
    if picked is None:
        return False
    settings_manager.set("cc_engine_dir", os.path.dirname(picked.exe_path))
    settings_manager.set(
        CC_ENGINE_INSTALL_SIGNATURE,
        install_signature(picked),
    )
    settings_manager.set("cc_engine_dir_approved_custom_dir", "")
    return True


# ── Keyring banners ────────────────────────────────────────────────────────

# Launch v2 banner accents: fixed semantic colors, independent of the
# light/dark theme's own accent tokens.
INFO_BLUE = "#0077ff"
WARNING_ORANGE = "#ff9500"


def _tinted_card_qss(object_name: str, accent_hex: str, is_dark: bool) -> str:
    """Tinted-card frame QSS: a translucent accent wash + matching border,
    no left-border stripe. Used by all three keyring/vault banners."""
    bg_fraction = 0.14 if is_dark else 0.10
    border_fraction = 0.45 if is_dark else 0.40
    return (
        f"QFrame#{object_name} {{"
        f" background: {alpha(accent_hex, bg_fraction)};"
        f" border: 1px solid {alpha(accent_hex, border_fraction)};"
        " border-radius: 12px;"
        "}"
    )


class _Revokes(QObject):
    """The /revoke_self calls of one clear or delete, each on its own thread
    (revoke_launcher_token's own timeout bounds each). ``on_done(failed)``
    runs on the GUI thread once every one has answered, with the ids whose
    sign-out Corporate Clash did not confirm."""

    _answered = Signal(str, bool)

    def __init__(self, tokens: dict, on_done, parent=None):
        super().__init__(parent)
        self._waiting = set(tokens)
        self._failed: list[str] = []
        self._on_done = on_done
        self._answered.connect(self._on_answer)       # queued: emitted from the threads
        for account_id, token in tokens.items():
            threading.Thread(target=self._run, args=(account_id, token), daemon=True,
                             name="ttmt-cc-revoke").start()

    def _run(self, account_id: str, token: str) -> None:
        try:
            ok = revoke_launcher_token(token) is True
        except Exception:  # noqa: BLE001
            ok = False
        self._answered.emit(account_id, ok)

    @Slot(str, bool)
    def _on_answer(self, account_id: str, ok: bool) -> None:
        self._waiting.discard(account_id)
        if not ok:
            self._failed.append(account_id)
        if self._waiting:
            return
        on_done, self._on_done = self._on_done, None
        self.deleteLater()
        if on_done is not None:
            on_done(list(self._failed))


def revoke_then(tokens: dict, on_done=None, parent=None) -> None:
    """Revoke each token; ``on_done(failed_ids)`` when all have answered (at
    once when there is none)."""
    if not tokens:
        if on_done is not None:
            on_done([])
        return
    _Revokes(dict(tokens), on_done, parent)


def _probe_keyring(stop, manager):
    return manager.run_probe(timeout=45.0)


class KeyringPendingBanner(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("keyring_pending_banner")
        self.setMaximumWidth(480)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)

        self.header_label = plain_label("⏳  Checking credential storage...")
        self.header_label.setWordWrap(True)
        layout.addWidget(self.header_label)

        self.body_label = plain_label(
            "Waiting for your wallet to respond. You may need to enter\n"
            "your wallet password in the dialog that appeared."
        )
        self.body_label.setWordWrap(True)
        layout.addWidget(self.body_label)

        self.apply_theme(get_theme_colors(True))

    def apply_theme(self, c: dict) -> None:
        """Rebuild QSS from the theme dict `c`."""
        is_dark = QColor(c["text_primary"]).lightnessF() > 0.5
        self.setStyleSheet(
            _tinted_card_qss("keyring_pending_banner", INFO_BLUE, is_dark)
        )
        self.header_label.setStyleSheet(
            f"font-size: 13px; font-weight: 700; color: {c['text_primary']};"
            " background: transparent; border: none;"
        )
        self.body_label.setStyleSheet(
            f"font-size: 11px; color: {c['text_secondary']};"
            " background: transparent; border: none;"
        )


class KeyringWarningBanner(QFrame):
    def __init__(self, cred_manager, parent=None):
        super().__init__(parent)
        self.cred_manager = cred_manager
        self.setObjectName("keyring_warning_banner")
        self.setMaximumWidth(480)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)

        self.header_label = plain_label(KEYRING_WARNING_COPY.header)
        self.header_label.setWordWrap(True)
        layout.addWidget(self.header_label)

        self.body_label = plain_label(KEYRING_WARNING_COPY.body)
        self.body_label.setWordWrap(True)
        layout.addWidget(self.body_label)

        self.fix_label = plain_label(self._instruction_text())
        self.fix_label.setWordWrap(True)
        layout.addWidget(self.fix_label)

        self.link_label = plain_label()
        self.link_label.setTextFormat(Qt.RichText)
        self.link_label.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.link_label.linkActivated.connect(open_url)
        self.link_label.setVisible(sys.platform not in ("win32", "darwin"))
        if self.link_label.isVisible():
            self.link_label.setText(f'<a href="{LINUX_KEYRING_HELP_URL}">Open Secret Service setup resources</a>')
            layout.addWidget(self.link_label)

        self.legacy_label = plain_label(
            "A previous insecure credential file was found and deleted. Please re-enter your passwords."
        )
        self.legacy_label.setWordWrap(True)
        self.legacy_label.setVisible(bool(getattr(self.cred_manager, "_legacy_fallback_deleted", False)))
        if self.legacy_label.isVisible():
            layout.addWidget(self.legacy_label)

        self.apply_theme(get_theme_colors(True))

    def _instruction_text(self) -> str:
        if sys.platform == "win32":
            return (
                "Windows Credential Locker stopped responding. Try restarting TTMT.\n"
                "If it keeps happening, please share the keyring-debug.log file when\n"
                "reporting."
            )
        if sys.platform == "darwin":
            return (
                "macOS Keychain was unavailable. Check Keychain Access and ensure\n"
                "your login keychain is unlocked."
            )
        return (
            "To enable password saving, set up a Secret Service wallet:\n\n"
            "• KDE Plasma:   Enable KWallet in System Settings -> KDE Wallet\n"
            "• GNOME:        Install gnome-keyring (usually pre-installed)\n"
            "• Other:        KeePassXC with Secret Service integration enabled,\n"
            "                or Seahorse (GNOME Passwords & Keys)"
        )

    def apply_theme(self, c: dict) -> None:
        """Rebuild QSS from the theme dict `c`."""
        is_dark = QColor(c["text_primary"]).lightnessF() > 0.5
        self.setStyleSheet(
            _tinted_card_qss("keyring_warning_banner", WARNING_ORANGE, is_dark)
        )
        self.header_label.setStyleSheet(
            f"font-size: 13px; font-weight: 700;"
            f" color: {c['text_primary']};"
            " background: transparent; border: none;"
        )
        self.body_label.setStyleSheet(
            f"font-size: 11px; color: {c['text_primary']};"
            " background: transparent; border: none;"
        )
        self.fix_label.setStyleSheet(
            f"font-size: 11px; color: {c['text_secondary']};"
            " background: transparent; border: none;"
        )
        self.link_label.setStyleSheet(
            f"font-size: 10px; color: {c['accent_blue_btn']};"
            " background: transparent; border: none;"
        )
        self.legacy_label.setStyleSheet(
            f"font-size: 10px; color: {c['text_muted']};"
            " background: transparent; border: none;"
        )


class MacOSVaultLockedBanner(QFrame):
    """Darwin-only banner for the two non-loaded vault outcomes.

    ``"denied"``  - the launch-time biometric gate was cancelled or failed.
                    Retriable: shows an "Unlock accounts" button that re-runs
                    the probe worker (which re-gates).
    ``"corrupt"`` - the gate passed but the vault could not be read. No data was
                    lost (the raw file is preserved); points at recovery.

    Chrome and theming mirror the sibling keyring banners so it slots into the
    same ``_keyring_banner`` machinery (``apply_theme`` is called from
    ``refresh_theme``).
    """

    def __init__(self, mode: str, on_unlock, parent=None):
        super().__init__(parent)
        self._mode = "corrupt" if mode == "corrupt" else "denied"
        self._on_unlock = on_unlock
        self.setObjectName("macos_vault_locked_banner")
        self.setMaximumWidth(480)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)

        copy = MACOS_VAULT_COPY[self._mode]

        self.header_label = plain_label(copy.header)
        self.header_label.setWordWrap(True)
        layout.addWidget(self.header_label)

        self.body_label = plain_label(copy.body)
        self.body_label.setWordWrap(True)
        layout.addWidget(self.body_label)

        self.unlock_button = None
        if copy.action_text:
            self.unlock_button = QPushButton(copy.action_text)
            self.unlock_button.setCursor(Qt.PointingHandCursor)
            self.unlock_button.clicked.connect(self._on_click)
            layout.addWidget(self.unlock_button, alignment=Qt.AlignLeft)

        self.apply_theme(get_theme_colors(True))

    def _on_click(self):
        # Give immediate feedback and prevent a double-start; the probe worker
        # rebuilds the UI when it finishes (clearing this banner on success).
        if self.unlock_button is not None:
            self.unlock_button.setEnabled(False)
            self.unlock_button.setText("Unlocking...")
        if self._on_unlock is not None:
            self._on_unlock()

    def apply_theme(self, c: dict) -> None:
        is_dark = QColor(c["text_primary"]).lightnessF() > 0.5
        self.setStyleSheet(
            _tinted_card_qss("macos_vault_locked_banner", WARNING_ORANGE, is_dark)
        )
        self.header_label.setStyleSheet(
            f"font-size: 13px; font-weight: 700; color: {c['text_primary']};"
            " background: transparent; border: none;"
        )
        self.body_label.setStyleSheet(
            f"font-size: 11px; color: {c['text_secondary']};"
            " background: transparent; border: none;"
        )
        if self.unlock_button is not None:
            self.unlock_button.setStyleSheet(
                "QPushButton {"
                f" background: {c['accent_blue_btn']};"
                f" border: 1px solid {c['accent_blue_btn_border']};"
                " border-radius: 6px; padding: 5px 14px;"
                " font-size: 12px; font-weight: 600; color: #ffffff;"
                "}"
                "QPushButton:hover {"
                f" background: {c['accent_blue_btn_hover']};"
                "}"
                "QPushButton:disabled {"
                f" background: {c['bg_card_inner']}; color: {c['text_secondary']};"
                f" border: 1px solid {c['border_card']};"
                "}"
            )


# Left, top, right, bottom around the Grandstand view inside the tab's scroll
# area. Sides only: see _build_grandstand.
GRANDSTAND_TAB_MARGINS = (16, 0, 16, 0)

class LaunchTab(QWidget):
    # Credential diagnostics from callers outside the startup probe can
    # still come from other threads.
    _log_to_debug_tab = Signal(str)
    # game, toon name, dna ("" when unknown), species | None. The window owns
    # the customizer overlay; the tab only says whose look to open.
    appearance_requested = Signal(str, str, str, object)
    # game, toon name: a look was saved from the launcher's own appearance
    # editor (Grandstand). The window refreshes the Multitoon slots playing
    # that toon; this tab has already repainted its cards.
    look_saved = Signal(str, str)
    # The roster of some game was re-rendered: an account was added, removed
    # or renamed, or an account's launch state or shown toon changed.
    accounts_changed = Signal()
    discard_login_edits = Signal(str)    # account id, including a partial removal
    # Some account's launch state changed, or an account was reserved for /
    # released from a staggered party launch. GUI thread. Read the states
    # with launch_overview() and staged_launches().
    launch_states_changed = Signal()
    # The launcher's own focus page (appearance editor, account page) closed
    # and the roster is showing again.
    launcher_sheet_closed = Signal()

    LOADING_WINDOW_TIMEOUT_MS = 30000

    def __init__(self, settings_manager=None, logger=None, parent=None,
                 credentials_manager=None, cred_manager=None,
                 window_manager=None, toon_look=False):
        super().__init__(parent)
        # The launchpad window shows the launcher in the toon look on its
        # blue sheet; the classic window keeps the look it had. Kept on the
        # tab so the view's rebuilds keep it too.
        self._toon_look = bool(toon_look)
        # A window with its own Appearance sheet opens looks there
        # (set_appearance_host); without one the launcher's editor does.
        self._appearance_host = None
        self.setObjectName("launch_tab")
        self.settings_manager = settings_manager
        self.logger = logger
        if self.logger is not None:
            self._log_to_debug_tab.connect(self.logger.append_log)
            set_debug_log_callback(self._log_to_debug_tab.emit)
        # Accept either kwarg name; `cred_manager` is the newer alias.
        self.cred_manager = (
            credentials_manager or cred_manager or CredentialsManager()
        )
        # Recent-launch MRU for the emblem right-click launch menu.
        from utils.recent_launches import RecentLaunchesStore
        self._recent_launches = RecentLaunchesStore(self.settings_manager)
        # account_id <-> running game bridge for the radial menu's last-toon capture.
        from utils.recent_toons import RecentToonsStore
        from utils.toon_capture_bridge import ToonCaptureBridge
        self._recent_toons = RecentToonsStore(self.settings_manager)
        self._toon_bridge = ToonCaptureBridge(self._recent_toons)
        # ToonCustomizationsManager (shared with the Multitoon tab, injected by
        # the app shell) so primary-toon portraits render the saved pose.
        self._customizations = None
        # Predicate set by the app shell so failure dialogs can sit above the
        # transparent-mode overlay. Defaults to "not in overlay mode".
        self._overlay_active = lambda: False
        self._dialog_surface = None

        from services.wine_console_hider import WineConsoleHider
        self._wine_console_hider = WineConsoleHider(
            self.settings_manager, parent=self
        )

        # Per-account runtime state, keyed by stable account id. Workers,
        # launchers, and loading timers all live on the AccountSlot.
        self._slots: dict[str, dict[str, AccountSlot]] = {"ttr": {}, "cc": {}}
        self._visible_tiles: dict[str, dict[str, object]] = {"ttr": {}, "cc": {}}
        self._page: dict[str, int] = {"ttr": 0, "cc": 0}
        self._keyring_banner = None
        self._grandstand_credential_kind = "ok"
        # Demo fixtures (TTMT_DEMO_LAUNCH_TAB) when Grandstand renders them
        # instead of the credential store; None on the real roster.
        self._grandstand_demo = None
        from utils.credentials_manager import _dbg
        self._probe_job = GuiJob(self, "keyring-probe")
        self._probe_job.message.connect(_dbg)
        self._probe_job.finished.connect(self._probe_result)
        self._pending_2fa: set = set()
        self._party_timers: list = []
        self._party_gate_ok: set[tuple[str, str]] = set()
        self._party_pending: set[tuple[str, str]] = set()
        self._shutting_down = False
        # Set by a window that has an Accounts sheet: account pages, adding
        # an account and a missing login are routed there (set_accounts_router).
        self._accounts_router = None
        self._sheet_edit = None
        # Accounts being launched on a password typed for that launch only:
        # nothing about the login is persisted for them.
        self._one_time_logins: set[str] = set()
        # account_id -> toon names last announced, so a newly discovered toon
        # (not only a change to the card) is announced once.
        self._toon_names_seen: dict[str, tuple] = {}

        # Loading-state orchestration. _loading[game] is a launch-ordered list
        # of account_ids (the timer itself lives on each slot.loading_timer);
        # _window_credit[game] is the count of windows already accounted for at
        # the start of the current loading episode (so pre-existing/other
        # windows don't false-promote a loader).
        self.window_manager = window_manager
        self._loading: dict[str, list] = {"ttr": [], "cc": []}
        self._window_credit: dict[str, int] = {"ttr": 0, "cc": 0}
        if self.window_manager is not None:
            self.window_manager.window_ids_updated.connect(self._on_windows_changed)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._scroll = QScrollArea()
        self._scroll.setObjectName("launch_tab_scroll")
        self._scroll.setAccessibleName("Launcher")
        if self._toon_look:
            # Not a stop of its own on Tab: the keys and cards inside are.
            self._scroll.setFocusPolicy(Qt.NoFocus)
        self._scroll.viewport().setObjectName("launch_tab_viewport")
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._scroll.setFrameShape(QFrame.NoFrame)

        is_dark = resolve_theme(self.settings_manager) == "dark"
        install_modern_scrollbar(self._scroll, is_dark=is_dark)

        self._scroll_widget = QWidget()
        self._scroll_widget.setObjectName("launch_tab_body")
        self._layout = QVBoxLayout(self._scroll_widget)
        self._layout.setContentsMargins(16, 16, 16, 16)
        self._layout.setSpacing(12)
        self._layout.setAlignment(Qt.AlignTop)

        self._scroll.setWidget(self._scroll_widget)
        outer.addWidget(self._scroll)

        # Construct the two LaunchSection widgets up front so external code
        # (and tests) can address them as ttr_section / cc_section.
        self.ttr_section = LaunchSection(
            game="ttr", icon_path=_asset_path("ttr.png"),
            parent=self._scroll_widget,
        )
        self.cc_section = LaunchSection(
            game="cc", icon_path=_asset_path("cc.png"),
            parent=self._scroll_widget,
        )
        self._sections = {"ttr": self.ttr_section, "cc": self.cc_section}
        self._layout_mode = "compact"
        self._sections_container: QWidget | None = None

        self._wire_section(self.ttr_section, "ttr")
        self._wire_section(self.cc_section, "cc")

        self._build_ui()
        self.refresh_theme()
        # Restore persisted collapsed state. animate=False to avoid a flash
        # on startup. set_collapsed is a no-op when the value already
        # matches the section's default (expanded), so this is cheap.
        if self.settings_manager is not None:
            self.ttr_section.set_collapsed(
                bool(self.settings_manager.get(LAUNCH_SECTION_TTR_COLLAPSED, False)),
                animate=False,
            )
            self.cc_section.set_collapsed(
                bool(self.settings_manager.get(LAUNCH_SECTION_CC_COLLAPSED, False)),
                animate=False,
            )
        # Diagnostics are logged from _on_keyring_probe_complete after the
        # timed/threaded probe has finished. Calling them here would hit
        # format_backend_diagnostics on the main thread before app.exec(),
        # which can hang on a locked/uninitialized SecretService collection.
        self._start_keyring_probe()

    # ── Helpers ────────────────────────────────────────────────────────────

    def _max_per_game(self) -> int:
        return MAX_PER_GAME

    def _get_engine_dir(self, game: str) -> str:
        """Read the engine directory for a game from settings, with auto-detect fallback."""
        if game == "ttr":
            key, exe_fn, find_fn = "ttr_engine_dir", get_engine_executable_name, find_engine_path
        else:
            key, exe_fn, find_fn = "cc_engine_dir", get_cc_engine_executable_name, find_cc_engine_path

        path = self.settings_manager.get(key, "") if self.settings_manager else ""
        if path:
            engine_bin = (engine_binary_path(path) if game == "ttr"
                          else os.path.join(path, exe_fn()))
            if os.path.isfile(engine_bin):
                return path
        detected = find_fn()
        return detected or ""

    def _build_cc_install(self) -> "WineInstall | None":
        """Construct a WineInstall record for the current CC engine_dir setting.

        Returns None when the setting is empty or the path no longer points at
        a real CorporateClash.exe.
        """
        engine_dir = self.settings_manager.get("cc_engine_dir", "") if self.settings_manager else ""
        print(f"[Launch] _build_cc_install: cc_engine_dir setting={engine_dir!r}")
        if not engine_dir:
            print("[Launch] _build_cc_install: engine_dir empty -> None")
            return None
        exe = os.path.join(engine_dir, get_cc_engine_executable_name())
        if not os.path.isfile(exe):
            print(f"[Launch] _build_cc_install: exe missing at {exe!r} -> None")
            return None
        classified = classify_path(exe)
        print(f"[Launch] _build_cc_install: classify_path -> {classified!r}")
        if classified is not None:
            return classified
        print("[Launch] _build_cc_install: falling back to native WineInstall")
        return WineInstall(
            exe_path=exe,
            launcher="native",
            prefix_path=None,
            display_name=f"Corporate Clash ({engine_dir})",
            metadata={},
        )

    def _ordered_accounts(self, game: str):
        """Accounts for one game in flat cred order (metadata objects)."""
        return [a for a in self.cred_manager.get_accounts_metadata() if a.game == game]

    def _reconcile_slots(self) -> None:
        """Ensure a slot exists for each current account (by id) and drop
        slots whose account is gone. Existing slots (with live workers/
        launchers/timers) are preserved by id."""
        for game in ("ttr", "cc"):
            current = {a.id for a in self._ordered_accounts(game)}
            slots = self._slots[game]
            for aid in current:
                if aid not in slots:
                    slots[aid] = AccountSlot(account_id=aid)
            for aid in list(slots):
                if aid not in current:
                    # Drop any pending loader for a removed account so a stale id
                    # can't linger in _loading[game] (which would spin
                    # _on_windows_changed's promote loop forever).
                    self._discard_loader(game, aid)
                    del slots[aid]

    def _discard_loader(self, game: str, account_id: str) -> None:
        """Stop+clear a slot's loading timer and remove the id from the loading
        queue. Safe whether or not the slot/timer exists."""
        slot = self._slots[game].get(account_id)
        if slot is not None and slot.loading_timer is not None:
            slot.loading_timer.stop()
            slot.loading_timer.deleteLater()
            slot.loading_timer = None
        self._loading_remove(game, account_id)

    def _global_index_of(self, account_id: str) -> int | None:
        for i, a in enumerate(self.cred_manager.get_accounts_metadata()):
            if a.id == account_id:
                return i
        return None

    def is_account_running(self, game: str, account_id: str) -> bool:
        """True if a launcher for this account is currently running."""
        slot = self._slots.get(game, {}).get(account_id)
        return bool(slot and getattr(slot, "launcher", None)
                    and slot.launcher.is_running())

    def launch_account(self, game: str, account_id: str) -> None:
        """Public entry for coordinator-triggered launches (e.g. the emblem
        right-click menu). Forwards to the internal launch handler."""
        self._on_launch(game, account_id)

    def account_for_pid(self, pid: int):
        return self._toon_bridge.account_for_pid(pid)

    def capture_toon(self, pid: int, toon_name: str, dna: str = "", *,
                     laff=None, max_laff=None, species=None, accent=None) -> None:
        """Record the in-world toon for whatever account owns ``pid`` (no-op if unknown)."""
        affected = self._toon_bridge.capture(
            pid, toon_name, dna, laff=laff, max_laff=max_laff,
            species=species, accent=accent)
        if affected is None or not self._grandstand_mounted():
            return
        names = tuple(rec.toon_name for rec in self._recent_toons.list(affected[1]))
        new_toon = self._toon_names_seen.get(affected[1]) != names
        self._toon_names_seen[affected[1]] = names
        # Captures arrive on every laff tick of every running toon. Repaint
        # only when one changed something the view draws: RosterEntry carries
        # no laff, so a laff-only capture compares equal and the cards — and
        # any hover or focus on them — are left alone.
        game, account_id = affected
        acct = next((a for a in self._ordered_accounts(game)
                     if a.id == account_id), None)
        if acct is None:
            return
        if self._grandstand_entry(game, acct) != \
                self.grandstand.entry_for(game, account_id):
            self._render_current_view(game)       # announces accounts_changed
        elif new_toon:
            self.accounts_changed.emit()          # a toon the card does not show

    def set_overlay_active_provider(self, fn) -> None:
        """Install a ``() -> bool`` predicate reporting whether the transparent
        overlay is active (so failure dialogs raise above it)."""
        self._overlay_active = fn

    def set_dialog_surface_provider(self, fn) -> None:
        """Install ``(game, account_id) -> None``, called before a launch
        dialog (login failed, CC update failed, 2FA) so the host can bring its
        window up first: a dialog parented to a hidden window is not seen."""
        self._dialog_surface = fn

    def _prepare_launch_dialog(self, game, account_id) -> None:
        """The one place launch dialogs (login failed, CC update failed, 2FA)
        are readied: the host brings its window up before the dialog is
        parented to it, and whatever modal is up once the dialog's own loop
        shows it is raised and activated (raise_ before exec() is a no-op:
        the native window does not exist yet). Callers keep the stay-on-top
        flag for when the overlay-active provider says something would
        cover the dialog."""
        if self._dialog_surface is not None:
            try:
                self._dialog_surface(game, account_id)
            except Exception as e:  # noqa: BLE001
                print(f"[Launch] dialog surface failed: {type(e).__name__}: {e}")
        QTimer.singleShot(0, _raise_active_modal)

    def account_games(self) -> list[str]:
        """Games that have at least one saved account, in the app's canonical
        order. Drives the radial menu's game-selector sub-ring (shown only
        when more than one game qualifies). Metadata-only: no keyring."""
        present = {g for (_aid, g, _label) in self.cred_manager.get_accounts_basic()}
        return [g for g in ("ttr", "cc") if g in present]

    def recent_account_ring_model(self, limit: int = 8, game: str | None = None):
        """Build the emblem radial menu's Accounts sub-ring from the recent-launch
        MRU. Uses only in-memory, keyring-free metadata, so opening the emblem
        wheel performs NO credential reads (the password is read only at launch).
        Includes running accounts (carrying a ``running`` flag) and attaches each
        account's last in-world toon (name + DNA) for its portrait. Works even
        when the keyring is locked.

        ``game`` filters the ring to one game's accounts (the game-selector
        flow): out-of-game recents drop out naturally because ``account_for``
        cannot resolve them against the filtered account map."""
        from utils.radial_menu_model import build_account_ring
        basics = list(self.cred_manager.get_accounts_basic(game))
        basic_by_id = {aid: (g, label) for (aid, g, label) in basics}

        def account_for(aid):
            return basic_by_id.get(aid)      # (game, label) or None (deleted)

        def toon_for(aid):
            rec = self._recent_toons.get(aid)
            return (rec.toon_name, rec.dna) if rec else None

        return build_account_ring(
            self._recent_launches.ordered_ids(),
            account_for,
            toon_for,
            self.is_account_running,
            limit=limit,
            # Saved accounts (list order) fill any spare ring capacity, so a
            # first launch with no recorded recents still shows every account.
            fallback_ids=[aid for (aid, _game, _label) in basics],
        )

    def game_of_account(self, account_id: str) -> str | None:
        """Resolve an account's game ("ttr"/"cc") from metadata, or None if the
        account is unknown. Used by the radial launch path, which only carries an
        account_id, to recover the game needed by ``launch_account``."""
        for a in self.cred_manager.get_accounts_metadata():
            if a.id == account_id:
                return a.game
        return None

    def _position_of(self, game: str, account_id: str) -> int:
        """1-based position within the game (for 'Account N' user-facing text)."""
        for i, a in enumerate(self._ordered_accounts(game)):
            if a.id == account_id:
                return i + 1
        return 0

    def _loading_add(self, game, account_id):
        if account_id not in self._loading[game]:
            self._loading[game].append(account_id)

    def _loading_remove(self, game, account_id):
        self._loading[game] = [a for a in self._loading[game] if a != account_id]

    def _refresh_activity(self, game: str) -> None:
        ordered = self._ordered_accounts(game)
        pc = page_count(len(ordered))
        self._sections[game].set_activity(self._page_activity(game, ordered, pc))

    def _disconnect_worker_signals(self, worker):
        if not worker:
            return
        for signal_name in ("state_changed", "queue_update", "need_2fa",
                            "login_success", "login_failed",
                            "launcher_token_obtained"):
            try:
                getattr(worker, signal_name).disconnect()
            except Exception:
                pass

    def _disconnect_launcher_signals(self, launcher):
        if not launcher:
            return
        for signal_name in ("game_launched", "game_exited", "launch_failed"):
            try:
                getattr(launcher, signal_name).disconnect()
            except Exception:
                pass

    def _start_keyring_probe(self):
        # A frozen self-check must never touch the user's keychain.
        if not os.environ.get("TTMT_SELF_CHECK"):
            self._probe_job.start(_probe_keyring, self.cred_manager)

    def _probe_result(self, result):
        self._on_keyring_probe_complete(bool(result))

    def _log_keyring_backend_state(self, stage: str):
        from utils.credentials_manager import _dbg
        lines = [f"[Credentials] Keyring diagnostics ({stage})"]
        lines.extend(self.cred_manager.format_backend_diagnostics())
        for line in lines:
            _dbg(line)

    def _build_macos_vault_banner(self) -> bool:
        """Darwin: add the locked / recovery vault banner when the launch-time
        biometric gate was denied ("denied") or the vault could not be read
        ("corrupt"), and return True. Return False for every other state so the
        generic keyring banner logic runs unchanged. Never called off darwin."""
        if not self._macos_vault_is_locked():
            return False
        state = getattr(self.cred_manager, "macos_unlock_state", None)
        self._keyring_banner = MacOSVaultLockedBanner(
            state, self._on_unlock_accounts_clicked, parent=self
        )
        self._layout.addWidget(self._keyring_banner, alignment=Qt.AlignHCenter)
        return True

    def _macos_vault_is_locked(self) -> bool:
        """Darwin: the launch-time biometric gate was denied, or the vault
        could not be read. Both mean no account can launch."""
        state = getattr(self.cred_manager, "macos_unlock_state", None)
        return state in ("denied", "corrupt")

    def _push_credential_state(self) -> None:
        """Translate the keyring/vault situation into a Grandstand credential
        state. Blocking conditions take the hero; advisory ones take the strip.
        The old banner widgets stay for the legacy path."""
        gs = getattr(self, "grandstand", None)
        if gs is None:
            return
        if sys.platform == "darwin" and self._macos_vault_is_locked():
            state = getattr(self.cred_manager, "macos_unlock_state", None)
            copy = MACOS_VAULT_COPY[state]
            self._set_grandstand_credential_state(
                "blocked",
                copy.hero_reason(), copy.action_text,
                self._on_unlock_accounts_clicked if copy.action_text else None)
            return
        if getattr(self.cred_manager, "keyring_probe_pending", False):
            self._set_grandstand_credential_state(
                "advisory", "Checking your keyring…")
            return
        if not getattr(self.cred_manager, "keyring_available", True):
            self._set_grandstand_credential_state("advisory")
            return
        self._set_grandstand_credential_state("ok")

    def _set_grandstand_credential_state(
            self, kind: str, reason: str = "", action_text: str = "",
            on_action=None) -> None:
        """Keep the tab's dispatch state synchronized with its mounted view."""
        gs = getattr(self, "grandstand", None)
        if gs is None:
            return
        self._grandstand_credential_kind = kind
        gs.set_credential_state(kind, reason, action_text, on_action)

    def _grandstand_mounted(self) -> bool:
        """Whether the flagged launcher is the mounted view. Guards that
        exist only for Grandstand key off this, so the legacy path is
        byte-for-byte unchanged with the flag unset."""
        return getattr(self, "grandstand", None) is not None

    def _grandstand_launch_is_blocked(self) -> bool:
        """Block only the flagged launcher; the legacy path stays unchanged."""
        return (self._grandstand_mounted()
                and getattr(self, "_grandstand_credential_kind", "ok")
                == "blocked")

    def _on_unlock_accounts_clicked(self):
        """Re-run the probe worker, which re-fires the single biometric gate.
        The completion handler rebuilds the UI, clearing the locked banner on a
        successful unlock."""
        self._start_keyring_probe()

    def _set_launch_buttons_enabled(self, enabled: bool):
        # Only visible tiles carry buttons; off-page tiles don't exist and
        # their buttons are created enabled on the next render.
        for game in ("ttr", "cc"):
            for account_id, tile in self._visible_tiles[game].items():
                slot = self._slots[game].get(account_id)
                if slot is not None and slot.state in (
                    LoginState.LOGGING_IN, LoginState.QUEUED, LoginState.LAUNCHING
                ):
                    continue
                btn = getattr(tile, "primary_button", None)
                if btn is None:
                    continue
                btn.setEnabled(enabled)
                if enabled:
                    btn.setToolTip("Log in and launch this account")
                else:
                    btn.setToolTip("Waiting for credential storage...")

    # ── Build UI ───────────────────────────────────────────────────────────

    def _wire_section(self, section: LaunchSection, game: str) -> None:
        # Resolve the runner lazily at click time. Looking the function up on
        # the module each click means monkeypatched tests can swap the
        # implementation between construction and the actual click.
        section.launcher_clicked.connect(lambda g=game: self._on_launcher_clicked(g))
        section.add_account_clicked.connect(lambda g=game: self._on_add_account(g))
        section.tile_launch.connect(lambda a, g=game: self._on_launch(g, a))
        section.tile_quit.connect(lambda a, g=game: self._on_tile_quit(g, a))
        section.tile_cancel.connect(lambda a, g=game: self._on_tile_cancel(g, a))
        section.tile_retry.connect(lambda a, g=game: self._on_launch(g, a))
        section.tile_enter_2fa.connect(lambda a, g=game: self._on_tile_enter_2fa(g, a))
        section.tile_edit.connect(lambda a, g=game: self._on_tile_edit(g, a))
        section.tile_delete.connect(lambda a, g=game: self._on_delete(g, a))
        section.tile_expand_error.connect(lambda a, g=game: self._on_tile_expand_error(g, a))
        section.page_changed.connect(lambda p, g=game: self._on_page_changed(g, p))
        section.reorder_clicked.connect(lambda g=game: self._on_reorder(g))
        section.tile_portrait_clicked.connect(
            lambda a, g=game: self._on_tile_portrait_clicked(g, a))
        # When a section's natural size changes (e.g. resize bumped its
        # content_scale and grew tile min-heights), re-equalize sibling
        # heights in compact mode so the populated card doesn't outgrow
        # the empty card.
        section.content_size_changed.connect(self._sync_compact_section_heights)
        # Persist collapsed-state changes triggered by the user clicking
        # the header. set_collapsed(...) calls from this tab's own
        # restore-on-init path do NOT emit, so the loop is one-directional.
        section.collapsed_changed.connect(
            lambda v, g=game: self._on_section_collapsed_changed(g, v)
        )

    def _on_section_collapsed_changed(self, game: str, value: bool) -> None:
        """Persist the section's new collapsed state. Triggered by the
        section emitting `collapsed_changed` on a user header click."""
        if self.settings_manager is None:
            return
        key = (LAUNCH_SECTION_TTR_COLLAPSED if game == "ttr"
               else LAUNCH_SECTION_CC_COLLAPSED)
        self.settings_manager.set(key, value)
        # Collapsed sections must drop out of the compact-mode height match
        # so a populated sibling can take its natural taller height.
        self._sync_compact_section_heights()

    def _on_launcher_clicked(self, game: str) -> None:
        """Invoke the runner for the section-header 'Launch X Launcher' button.
        Resolved through the module namespace so tests can monkeypatch it.

        For CC, run the same multi-install gate used by per-account launches so
        the button respects the user's chosen install method
        (Faugus/Bottles/Wine/Lutris/Steam-Proton/Native) instead of always
        picking the first discovered install."""
        if self._grandstand_launch_is_blocked():
            return
        import tabs.launch_tab as _m
        if game == "cc":
            if not _m._cc_launch_gate(self.settings_manager, parent=self.window()):
                return
            if self._grandstand_launch_is_blocked():
                return
            runner = _m.run_official_cc_launcher
            runner_kwargs = {"settings_manager": self.settings_manager}
        else:
            runner = _m.run_official_ttr_launcher
            runner_kwargs = {}
        ok = False
        try:
            ok = bool(runner(**runner_kwargs))
        except Exception as exc:  # noqa: BLE001
            self.log(f"[Launch] launcher_runner({game}) raised: {exc!r}", level="error")
        if not ok:
            self.log(f"[Launch] Official {game.upper()} launcher could not be started.")

    def _effective_state(self, game: str, slot) -> tuple[str, str, str]:
        """Rehydration precedence: live launcher -> active loading timer ->
        stored slot state (stored-RUNNING-but-dead falls back to IDLE)."""
        if slot.launcher is not None and slot.launcher.is_running():
            return LoginState.RUNNING, "Game running", ""
        if slot.loading_timer is not None:
            return LoginState.LOADING, "", ""
        if slot.state == LoginState.RUNNING and (
                slot.launcher is None or not slot.launcher.is_running()):
            return LoginState.IDLE, "", ""
        return slot.state, slot.message, slot.raw_error

    def _page_activity(self, game: str, ordered, pc: int) -> list[bool]:
        flags = [False] * pc
        for idx, acct in enumerate(ordered):
            slot = self._slots[game].get(acct.id)
            if slot is None:
                continue
            st, _, _ = self._effective_state(game, slot)
            if st in (LoginState.RUNNING, LoginState.LOADING):
                p = idx // PAGE_SIZE
                # Guard is load-bearing: clamps any out-of-range page (e.g. if
                # account count ever exceeded the ceiling) to the dot count.
                if p < pc:
                    flags[p] = True
        return flags

    def set_customizations_manager(self, manager) -> None:
        """Inject the shared ToonCustomizationsManager (from the Multitoon tab) so
        primary-toon portraits on the tiles + picker render the saved pose, exactly
        as the emblem radial accounts ring does. Forwarded to both game sections."""
        self._customizations = manager
        for section in self._sections.values():
            section.set_customizations_manager(manager)
        if self._grandstand_mounted():
            for game in ("ttr", "cc"):
                self._render_current_view(game)

    def _primary_toon_fields(self, account_id: str) -> dict:
        """Primary-toon display fields for a tile, resolved from the recent-toons
        store. An account with no captured toon yields ``primary_is_set: False``
        so the tile shows the dashed numbered slot + "Set a primary toon"."""
        rec = self._recent_toons.get(account_id)
        if rec is None:
            return {"primary_is_set": False}
        return {
            "primary_is_set": True,
            "primary_name": rec.toon_name,
            "primary_dna": rec.dna,
            "primary_species": rec.species,
            "primary_accent": rec.accent,
        }

    def _on_tile_portrait_clicked(self, game: str, account_id: str) -> None:
        """Open the primary-toon picker under the tile portrait. Picking a toon
        pins it as the account's primary and re-renders. No-op when the account
        has no captured toons yet (the dashed slot stays)."""
        toons = self._recent_toons.list(account_id)
        if not toons:
            return
        tile = self._visible_tiles.get(game, {}).get(account_id)
        if tile is None or not hasattr(tile, "portrait"):
            return
        from utils.widgets.toon_picker_popover import ToonPickerPopover
        from utils.theme_manager import resolve_theme
        is_dark = resolve_theme(self.settings_manager) == "dark"
        pop = ToonPickerPopover(
            toons, primary_name=self._recent_toons.primary_name(account_id),
            is_dark=is_dark, customizations=self._customizations, parent=self)
        pop.picked.connect(
            lambda name, g=game, a=account_id: self._on_primary_picked(g, a, name))
        self._toon_picker = pop  # hold a reference so the popup is not GC'd
        anchor = tile.portrait.mapToGlobal(tile.portrait.rect().bottomLeft())
        pop.open_at(anchor)

    def _on_primary_picked(self, game: str, account_id: str, toon_name: str) -> None:
        self._recent_toons.set_primary(account_id, toon_name)
        self._render_current_view(game)
        self.refresh_theme()

    def _render_section(self, game: str) -> None:
        section = self._sections[game]
        ordered = self._ordered_accounts(game)
        n = len(ordered)
        pc = page_count(n)
        self._page[game] = max(0, min(self._page[game], pc - 1))
        page = self._page[game]
        base = page * PAGE_SIZE
        slice_ = ordered[base:base + PAGE_SIZE]
        dicts = []
        self._visible_tiles[game] = {}
        for acct in slice_:
            slot = self._slots[game].get(acct.id)
            if slot is None:
                slot = AccountSlot(account_id=acct.id)
                self._slots[game][acct.id] = slot
            st, msg, raw = self._effective_state(game, slot)
            entry = {"label": acct.label or "", "username": acct.username or "",
                     "id": acct.id, "state": st, "message": msg, "raw_error": raw}
            entry.update(self._primary_toon_fields(acct.id))
            dicts.append(entry)
        activity = self._page_activity(game, ordered, pc)
        section.set_page(dicts, page=page, page_count=pc, base_index=base,
                         activity=activity, show_empty_state=(n == 0),
                         at_ceiling=(n >= MAX_PER_GAME), total_count=n,
                         show_reorder=(n >= 2))
        for local, acct in enumerate(slice_):
            if local < len(section.tiles):
                self._visible_tiles[game][acct.id] = section.tiles[local]

    def _render_current_view(self, game: str) -> None:
        """Repaint whichever launcher is mounted. Account mutations (add, edit,
        reorder, delete) must reach the view the user is actually looking at."""
        if self._grandstand_mounted():
            self._render_grandstand(game)
        else:
            self._render_section(game)

    def _reapply_visible_dots(self, game: str) -> None:
        """Re-apply each visible running account's last Multitoon dot_state.
        Must run AFTER refresh_theme(): AccountTile.apply_theme re-runs set_state
        for non-idle tiles, which resets the status dot to the plain running
        color and would clobber an earlier dot override."""
        for account_id, tile in self._visible_tiles[game].items():
            slot = self._slots[game].get(account_id)
            if (slot is not None and slot.dot_state
                    and slot.launcher is not None and slot.launcher.is_running()):
                self._apply_dot_color(tile, slot.dot_state)

    def _on_page_changed(self, game: str, page: int) -> None:
        # Demo mode renders fixtures (not cred_manager); _render_section would
        # replace them with real/empty account data, so pagination is a no-op
        # there. Demo fixtures are single-page anyway.
        if get_demo_fixtures() is not None:
            return
        self._page[game] = page
        self._render_section(game)
        self.refresh_theme()  # re-applies Multitoon dot_state last (see refresh_theme)

    @staticmethod
    def _demo_accounts(demo, game: str) -> list[tuple[str, dict]]:
        """(account_id, fixture) pairs for one game's demo fixtures, in fixture
        order. Both launchers key their demo slots by these ids."""
        return [(fixture.get("id", f"demo_{game}_{i}"), fixture)
                for i, fixture in enumerate(demo.get(game, []))]

    @staticmethod
    def _demo_slot(account_id: str, fixture: dict) -> AccountSlot:
        """A slot pinned to the fixture's state; no worker ever moves it."""
        return AccountSlot(account_id=account_id,
                           state=fixture.get("state", LoginState.IDLE),
                           message=fixture.get("message", ""),
                           raw_error=fixture.get("raw", ""))

    def _build_demo(self, demo):
        for game in ("ttr", "cc"):
            self._slots[game] = {}
            self._loading[game] = []
            accounts = demo.get(game, [])
            dicts = []
            for aid, acct in self._demo_accounts(demo, game):
                slot = self._demo_slot(aid, acct)
                self._slots[game][aid] = slot
                dicts.append({"label": acct.get("label", ""), "username": acct.get("username", ""),
                              "id": aid, "state": slot.state, "message": slot.message,
                              "raw_error": slot.raw_error})
            pc = page_count(len(accounts))
            self._sections[game].set_page(dicts[:PAGE_SIZE], page=0, page_count=pc,
                base_index=0, activity=[False] * pc,
                show_empty_state=(len(accounts) == 0),
                at_ceiling=(len(accounts) >= MAX_PER_GAME),
                total_count=len(accounts))

    def _build_ui(self):
        # Drop any old children from the scroll layout so we can re-add the
        # banner + sections in the right order.
        while self._layout.count():
            item = self._layout.takeAt(0)
            w = item.widget()
            if w is None:
                continue
            if w is self._sections_container:
                # Detach sections from the old container before it is
                # destroyed, so external attribute references survive.
                self.ttr_section.setParent(None)
                self.cc_section.setParent(None)
                w.deleteLater()
                self._sections_container = None
            else:
                w.deleteLater()
        self._keyring_banner = None

        demo = get_demo_fixtures()
        # The toon look (the launchpad window) has no other launcher.
        if self._toon_look or grandstand_enabled():
            self._build_grandstand(demo)
            return

        # Banner (pending / warning / darwin-locked) at top. On darwin a denied
        # or corrupt vault state takes precedence over the generic keyring
        # banners; otherwise the pending/warning logic is byte-identical.
        if sys.platform == "darwin" and self._build_macos_vault_banner():
            pass
        elif getattr(self.cred_manager, "keyring_probe_pending", False):
            self._keyring_banner = KeyringPendingBanner(parent=self)
            self._layout.addWidget(self._keyring_banner, alignment=Qt.AlignHCenter)
        elif not getattr(self.cred_manager, "keyring_available", True):
            self._keyring_banner = KeyringWarningBanner(self.cred_manager, parent=self)
            self._layout.addWidget(self._keyring_banner, alignment=Qt.AlignHCenter)

        if demo is not None:
            self._build_demo(demo)
            self._rebuild_sections_container()
            self._layout.addStretch()
            return

        self._reconcile_slots()
        self._rebuild_sections_container()
        self._render_section("ttr")
        self._render_section("cc")
        self._layout.addStretch()

    def _build_grandstand(self, demo=None) -> None:
        """Mount the Grandstand roster view (the default; TTMT_GRANDSTAND=0
        selects the previous launcher instead). The old
        section/tile path is left entirely untouched behind the flag until the
        cut-over task removes it."""
        self._party = LaunchParty(self.settings_manager)
        self._grandstand_demo = demo
        if demo is None:
            self._reconcile_slots()
            valid_ids = {
                game: {a.id for a in self._ordered_accounts(game)}
                for game in ("ttr", "cc")
            }
        else:
            # Demo fixtures replace the credential store as the data source;
            # the same fixture module drives both launchers.
            valid_ids = {}
            for game in ("ttr", "cc"):
                self._slots[game] = {
                    aid: self._demo_slot(aid, fixture)
                    for aid, fixture in self._demo_accounts(demo, game)}
                valid_ids[game] = set(self._slots[game])
        for game in ("ttr", "cc"):
            self._party.prune(game, valid_ids[game])

        self.grandstand = GrandstandView(self._party, log=self.log, parent=self,
                                         toon=self._toon_look)
        # The view brings its own top and bottom margins. Stacked on the
        # tab's 16px they made the roster need 678px, more than the content
        # band has once a banner is showing (measured live on Windows: the
        # tab's scroll bar appeared for a few pixels of travel and took an
        # 18px gutter out of the right side only).
        # In the toon look the window's area already pads the launcher.
        self._layout.setContentsMargins(
            *((0, 0, 0, 0) if self._toon_look else GRANDSTAND_TAB_MARGINS))
        self._push_credential_state()
        # star_changed needs no handler here: LaunchParty persists the star
        # and the view restyles its own surfaces; a rerender would only
        # rebuild every card and drop hover/focus.
        self.grandstand.add_account_requested.connect(self._on_add_account)
        self.grandstand.manage_requested.connect(self._on_manage)
        self.grandstand.fix_login_requested.connect(self._on_fix_login)
        self.grandstand.game_changed.connect(self._render_grandstand)
        self.grandstand.edit_requested.connect(self._on_grandstand_edit)
        self.grandstand.official_launcher_requested.connect(self._on_launcher_clicked)
        self.grandstand.cancel_requested.connect(self._on_tile_cancel)
        self.grandstand.quit_requested.connect(self._on_tile_quit)
        self.grandstand.enter_2fa_requested.connect(self._on_tile_enter_2fa)
        self.grandstand.retry_requested.connect(self._on_launch)
        self.grandstand.launch_requested.connect(self._on_launch)
        self.grandstand.party_launch_requested.connect(self._on_party_launch)
        self.grandstand.order_changed.connect(self.reorder_accounts)
        # Accounts a party launch holds back for their turn are idle on
        # their own; the view needs them to say a launch is under way.
        self.launch_states_changed.connect(
            lambda: self.grandstand.set_staged_launches(self.staged_launches()))
        # Sub-project C: the sheet's intents. Every handler re-checks
        # _grandstand_mounted() so the legacy path is byte-for-byte.
        self.grandstand.account_save_requested.connect(self._on_account_save)
        self.grandstand.account_remove_requested.connect(self._on_account_remove)
        self.grandstand.toon_chosen.connect(self._on_toon_chosen)
        # Sub-project B: the appearance editor's intents, on the same terms.
        self.grandstand.appearance_save_requested.connect(self._on_appearance_save)
        self.grandstand.subject_toon_chosen.connect(self._on_subject_toon_chosen)
        self._layout.addWidget(self.grandstand, 1)
        # The legacy sections remain parented for external callers, but without
        # a layout Qt shows them at (0, 0) over Grandstand when their parent is
        # shown. Keep them explicitly hidden until the eventual cut-over.
        self.ttr_section.hide()
        self.cc_section.hide()
        self._apply_accounts_router()
        self.grandstand.pages.currentChanged.connect(self._on_grandstand_page)
        for game in ("ttr", "cc"):
            self._render_grandstand(game)

    def _grandstand_entry(self, game: str, acct):
        """One account's RosterEntry from the stores that own the truth."""
        from utils.widgets.grandstand.model import roster_entry
        slot = self._slots[game].get(acct.id)
        st, msg, raw = self._effective_state(game, slot) if slot else ("idle", "", "")
        rec = self._recent_toons.get(acct.id)
        primary = self._recent_toons.primary_name(acct.id)
        cust = {}
        if self._customizations is not None and rec is not None:
            cust = self._customizations.get(game, rec.toon_name) or {}
        return roster_entry(
            account_id=acct.id, game=game, label=acct.label or "",
            username=acct.username or "", rec=rec, entry=cust,
            state=st, message=msg, raw_error=raw,
            is_primary=(rec is not None and rec.toon_name == primary),
            login_failed=self._shows_login_failed(acct.id),
            toons=self._recent_toons.list(acct.id))

    def _shows_login_failed(self, account_id: str) -> bool:
        """Whether this account's card is the "Fix login" card: its last
        sign-in was rejected and there is an Accounts sheet to fix it in."""
        if self._accounts_router is None:
            return False
        check = getattr(self.cred_manager, "is_login_failed", None)
        try:
            return bool(check is not None and check(account_id))
        except Exception:  # noqa: BLE001
            return False

    def _unstage_failed_logins(self, game: str) -> None:
        """A rejected sign-in is not selected for launch."""
        party = getattr(self, "_party", None)
        if party is None or self._accounts_router is None:
            return
        for account_id in list(party.selected(game)):
            if self._shows_login_failed(account_id) and \
                    not self.is_account_running(game, account_id) and \
                    not self._is_in_flight(game, account_id):
                party.toggle(game, account_id)

    def _on_fix_login(self, game: str, account_id: str) -> None:
        del game
        router = self._accounts_router
        if router is not None:
            open_fix = getattr(router, "open_fix", None) or router.open_account
            open_fix(account_id)

    def _render_grandstand(self, game: str) -> None:
        """Build RosterEntry values for one game and hand them to the view."""
        from utils.widgets.grandstand.model import roster_entry
        entries = []
        if self._grandstand_demo is not None:
            # Fixture slots are pinned, so their state is read directly rather
            # than through _effective_state (no launcher or timer to consult).
            # A reconcile drops them (their ids are not in the credential
            # store), so a missing slot is rebuilt from its fixture.
            for aid, fixture in self._demo_accounts(self._grandstand_demo, game):
                slot = self._slots[game].get(aid) or self._demo_slot(aid, fixture)
                entries.append(roster_entry(
                    account_id=aid, game=game,
                    label=fixture.get("label", ""),
                    username=fixture.get("username", ""), rec=None, entry={},
                    state=slot.state, message=slot.message,
                    raw_error=slot.raw_error, is_primary=False))
            self.grandstand.set_accounts(game, entries)
            self.grandstand.set_main_toon_names(game, {})
            self.accounts_changed.emit()
            return
        self._unstage_failed_logins(game)
        for acct in self._ordered_accounts(game):
            entries.append(self._grandstand_entry(game, acct))
        self.grandstand.set_accounts(game, entries)
        names = {}
        for acct in self._ordered_accounts(game):
            rec = self._recent_toons.get(acct.id)
            if rec is not None:
                names[acct.id] = rec.toon_name
        self.grandstand.set_main_toon_names(game, names)
        self.accounts_changed.emit()

    def staged_launches(self) -> set:
        """Account ids reserved by a staggered party launch and still waiting
        for their turn (their own state stays idle until they start)."""
        return {aid for _game, aid in self._party_pending}

    def launch_overview(self) -> list[dict]:
        """Every saved account in the launcher's order (Toontown Rewritten,
        then Corporate Clash) with its launch state, for a surface outside
        the tab that lists and launches accounts.

        Each item: ``account_id``, ``game``, ``label`` (what the card shows),
        ``state`` (a ``LoginState`` value, after the same rehydration the
        cards use) and ``toon`` (the toon the account shows, or "")."""
        out = []
        for game in ("ttr", "cc"):
            for acct in self._ordered_accounts(game):
                slot = self._slots[game].get(acct.id)
                state = self._effective_state(game, slot)[0] if slot is not None \
                    else LoginState.IDLE
                rec = self._recent_toons.get(acct.id)
                out.append({
                    "account_id": acct.id, "game": game,
                    "label": acct.label or acct.username or "",
                    "state": state,
                    "toon": rec.toon_name if rec is not None else "",
                })
        return out

    def open_appearance_for_toon(self, game: str, toon_name: str,
                                 account_id: str | None = None) -> bool:
        """Open the appearance editor on one toon, by name: from a float
        strip's "Change color", or a toon slot's pencil. Without an account
        id the account is found from its toon history, preferring one that
        shows this toon on its card. False when no account has that toon."""
        if not self._grandstand_mounted() or not toon_name:
            return False
        if account_id is None:
            shows, has = None, None
            for acct in self._ordered_accounts(game):
                records = self._recent_toons.list(acct.id)
                if not any(rec.toon_name == toon_name for rec in records):
                    continue
                has = has or acct.id
                shown = self._recent_toons.get(acct.id)
                if shown is not None and shown.toon_name == toon_name:
                    shows = shows or acct.id
            account_id = shows or has
        if account_id is None or self._global_index_of(account_id) is None:
            return False
        if game != self._party.active_game():
            self.grandstand._on_game_clicked(game)
        self._open_appearance_sheet(game, account_id, toon_name=toon_name)
        return True

    # ── For a window with an Accounts sheet ────────────────────────────────

    def set_accounts_router(self, router) -> None:
        """Hand account pages to an Accounts sheet outside this tab.

        ``router`` has ``open_list()``, ``open_account(account_id)``,
        ``open_add(game)`` and ``request_login(game, account_id)``. With one
        set, the chooser's link reads "Accounts" and opens the list, a card's
        gear opens that account, "Add account" opens the add form, and
        launching an account with no saved login asks for it there instead
        of failing. None restores this tab's own pages."""
        self._accounts_router = router
        self._apply_accounts_router()
        if self._grandstand_mounted():
            for game in ("ttr", "cc"):
                self._render_grandstand(game)

    def _apply_accounts_router(self) -> None:
        if not self._grandstand_mounted():
            return
        link = getattr(self.grandstand.shelf, "manage_link", None)
        if link is not None:
            link.setText("Accounts" if self._accounts_router is not None else "Manage")
        self.grandstand.set_accounts_elsewhere(self._accounts_router is not None)

    def _on_grandstand_page(self, index: int) -> None:
        if index == 0:                      # the roster page
            self.launcher_sheet_closed.emit()

    def _on_manage(self, game: str) -> None:
        if self._accounts_router is not None:
            self._accounts_router.open_list()
        else:
            self._on_reorder(game)

    def _ask_for_login(self, game: str, account_id: str) -> bool:
        """An account with nothing to sign in with was launched. True when
        someone took the question (the launch then waits for the answer)."""
        router = self._accounts_router
        if router is None:
            return False
        try:
            router.request_login(game, account_id)
        except Exception as exc:  # noqa: BLE001
            self.log(f"[Launch] could not ask for a login: {exc!r}")
            return False
        return True

    def sheet_accounts(self, game: str) -> list[dict]:
        """One game's accounts for the Accounts sheet, in launcher order:
        ``account`` (metadata, no password), ``state`` (LoginState),
        ``records`` (the toons seen on it, rename ghosts collapsed, most
        recent first) and ``primary`` (the starred toon's name or None)."""
        out = []
        for acct in self._ordered_accounts(game):
            slot = self._slots[game].get(acct.id)
            state = self._effective_state(game, slot)[0] if slot is not None \
                else LoginState.IDLE
            out.append({
                "account": acct, "state": state,
                "records": unique_toons(self._recent_toons.list(acct.id)),
                "primary": self._recent_toons.primary_name(acct.id),
            })
        return out

    def sheet_add_account(self, game: str, username: str, password: str) -> str | None:
        """Add an account from the Accounts sheet; its id, or None when it
        could not be added (the game is full, or storage refused)."""
        if len(self._ordered_accounts(game)) >= MAX_PER_GAME:
            return None
        before = {a.id for a in self._ordered_accounts(game)}
        ok = self.cred_manager.add_account(
            label="", username=username, password=password, game=game)
        if ok is False:
            self.log(f"[Launch] Could not add {game.upper()} account.")
            return None
        self._reconcile_slots()
        added = [a.id for a in self._ordered_accounts(game) if a.id not in before]
        if added:
            self._navigate_to_account(game, added[-1])
        else:
            self._render_current_view(game)
            self.refresh_theme()
        return added[-1] if added else None

    def _remove_with_keyring_choice(self, account_id: str, game: str, *, forget: bool):
        from utils.widgets.launchpad import popups
        index = self._global_index_of(account_id)
        if index is None:
            return None
        remove = self.cred_manager.forget_login if forget else self.cred_manager.delete_account
        report = remove(index)
        if report is None or not report.needs_confirmation:
            return report
        if not popups.confirm_missing_keyring(self.window(), forget=forget, clash=game == "cc"):
            return None
        # A modal event loop can reorder or remove rows. Never act by stale index.
        index = self._global_index_of(account_id)
        if index is None:
            return None
        return remove(index, allow_missing_keyring=True)

    def sheet_update_account(self, account_id: str, *, label: str | None = None,
                             username: str | None = None,
                             password: str | None = None) -> bool:
        """Change an account's label, username or stored password (None
        leaves a field alone; an empty password removes the stored one)."""
        global_idx = self._global_index_of(account_id)
        game = self.game_of_account(account_id)
        if global_idx is None or game is None:
            return False
        if password == "":
            report = self._remove_with_keyring_choice(account_id, game, forget=True)
            if report is None:
                return False
            if report.unreadable_v1:
                self._warn_unreadable_v1()
            if not report.complete:
                from utils.widgets.launchpad import popups
                win = self.window()
                why = report.not_removed[account_id]
                popups.when_free(win, lambda: popups.not_forgotten(win, why))
                return False
            slot = self._slots[game].get(account_id)
            if (slot is not None and str(slot.state) in _SIGNING_IN_STATES
                    and not (slot.launcher is not None and slot.launcher.is_running())):
                self._detach_login(account_id, slot)
                self._update_status(game, account_id, LoginState.IDLE, "")
            global_idx = self._global_index_of(account_id)
            if global_idx is None:
                return False
            password = None
        if any(value is not None for value in (label, username, password)):
            self.cred_manager.update_account(
                global_idx, label=label, username=username, password=password)
        self._reconcile_slots()
        self._render_current_view(game)
        self.refresh_theme()
        return True

    def set_primary_toon(self, account_id: str, toon_name: str) -> None:
        """Make ``toon_name`` the toon this account shows on the launcher."""
        game = self.game_of_account(account_id)
        if game is not None:
            self._on_primary_picked(game, account_id, toon_name)

    def launch_account_once(self, game: str, account_id: str, password: str) -> None:
        """Launch on a password typed for this launch only. It is held in
        memory for the moment the launch reads it and dropped again; nothing
        is written to the keyring, including the token a Corporate Clash
        sign-in earns."""
        creds = self.cred_manager
        if not creds.hold_password_for_session(account_id, password):
            return
        self._one_time_logins.add(account_id)
        try:
            self._on_launch(game, account_id)
        finally:
            creds.drop_session_password(account_id)
            slot = self._slots[game].get(account_id)
            if game != "cc" or slot is None or slot.worker is None:
                # No Clash sign-in is under way that could earn a token.
                self._one_time_logins.discard(account_id)

    def _on_grandstand_edit(self, game: str, account_id: str, surface: str) -> None:
        """The gear opens the account sheet; the pencil opens the appearance
        editor. Each sheet's cross-link routes here too, asking for the
        surface it is not on."""
        if not self._grandstand_mounted():
            self._on_tile_edit(game, account_id)
            return
        if surface == "account":
            if self._accounts_router is not None:
                self._accounts_router.open_account(account_id)
            else:
                self._open_account_sheet(game, account_id)
            return
        self._open_appearance_sheet(game, account_id)

    def _open_appearance_sheet(self, game: str, account_id: str,
                               identity_changed: bool = False,
                               toon_name: str | None = None) -> None:
        """Build the appearance draft from the stores and enter focus mode on
        the toon this account shows. A look is stored per toon
        (`game::toon_name`), so an account with no discovered toon opens the
        editor's explanatory state with nothing to edit or save."""
        if not self._grandstand_mounted():
            return
        global_idx = self._global_index_of(account_id)
        if global_idx is None:
            return
        acct = self.cred_manager.get_account(global_idx)
        if acct is None:
            return
        if self._repair_renamed_primary(game, account_id):
            self._render_grandstand(game)
        records = self._recent_toons.list(account_id)
        primary = self._recent_toons.primary_name(account_id)
        # The same record the sheet, the browser and the card resolve to,
        # unless a particular toon of the account was asked for.
        rec = shown_record(unique_toons(records), primary)
        if toon_name:
            rec = next((r for r in unique_toons(records)
                        if r.toon_name == toon_name), rec)
        entry = {}
        if self._customizations is not None and rec is not None:
            entry = self._customizations.get(game, rec.toon_name) or {}
        draft = AppearanceDraft.for_record(
            account_id=account_id,
            account_name=acct.label or acct.username or "",
            game=game, rec=rec, entry=entry)
        if self._appearance_host is not None:
            self._appearance_host(game, draft)
            return
        self.grandstand.open_appearance_sheet(
            game, draft, records, primary, identity_changed=identity_changed)

    def set_appearance_host(self, host) -> None:
        """`host(game, draft)` opens a look in the window's own Appearance
        sheet (the toon window); None goes back to the launcher's editor."""
        self._appearance_host = host

    def _on_appearance_save(self, game: str, draft) -> None:
        """The launcher editor's Save: write, then close the editor."""
        if not self._grandstand_mounted():
            return
        self.write_look(game, draft)
        self.grandstand.close_sheet()

    def write_look(self, game: str, draft):
        """The one place a look edited in the launcher is written (the
        editor's Save, and each change in the window's Appearance sheet).
        The draft's changes are merged onto the entry in the store *now*, so
        keys the editor does not expose, and a look saved from the Multitoon
        tab while the sheet was open, survive. Then both readers follow:
        this tab's cards, and through look_saved the window's Multitoon slots
        playing that toon. Returns the entry now stored, None when there is
        nowhere to store it."""
        if self._customizations is None or not draft.has_toon:
            return None
        current = self._customizations.get(game, draft.toon_name)
        entry = draft.apply_to(current)
        if entry != current:
            self._customizations.set(game, draft.toon_name, entry)
            self._look_written(game, draft.toon_name, f"saved: {draft.store_key}")
        return self._customizations.get(game, draft.toon_name)

    def restore_look(self, game: str, toon_name: str, entry: dict) -> None:
        """Put a toon's stored look back whole (the Appearance sheet's Undo
        changes); an empty entry removes it."""
        if self._customizations is None or not toon_name:
            return
        if self._customizations.get(game, toon_name) == (entry or {}):
            return
        self._customizations.set(game, toon_name, entry or {})
        self._look_written(game, toon_name, f"restored: {game}::{toon_name}")

    def _look_written(self, game: str, toon_name: str, what: str) -> None:
        line = f"[Grandstand] appearance {what}"
        self.log(line)
        print(line, flush=True)
        self.on_customization_changed(game)
        self.look_saved.emit(game, toon_name)

    def _on_subject_toon_chosen(self, game: str, account_id: str,
                                toon_name: str) -> None:
        """The appearance editor's toon switcher (handoff §4.3, §6.3): pin
        the pick, rebuild the roster for the new identity, and re-enter the
        editor on that toon's saved look. Unsaved edits to the previous
        toon's look are dropped, as the switcher warned."""
        if not self._grandstand_mounted():
            return
        if self._accounts_router is not None:
            # With an Accounts sheet the switcher only picks whose look is
            # edited; the primary toon is set with the star there.
            self._open_appearance_sheet(game, account_id, identity_changed=False,
                                        toon_name=toon_name)
            return
        self._recent_toons.set_primary(account_id, toon_name)
        self._render_grandstand(game)
        self._open_appearance_sheet(game, account_id, identity_changed=True)

    def _request_appearance(self, game: str, account_id: str) -> None:
        """Ask the window to open the legacy appearance customizer (the
        overlay the Multitoon tab uses) on the toon this account shows. The
        pencil no longer routes here: with Grandstand mounted it opens the
        appearance editor in the sheet. Kept as the window's entry point for
        opening the full customizer by toon identity."""
        rec = self._recent_toons.get(account_id)
        if rec is None or not rec.toon_name:
            self.log("[Grandstand] appearance: no toon discovered for this "
                     "account yet")
            return
        print(f"[Grandstand] appearance: {game}::{rec.toon_name}", flush=True)
        self.appearance_requested.emit(
            game, rec.toon_name, rec.dna or "", rec.species)

    def on_customization_changed(self, game: str) -> None:
        """A toon's look was saved somewhere (the customizer, from either
        tab). Rebuild the game's entries so the accent and pose follow; the
        view re-seeds an open sheet's preview from the fresh entry."""
        if self._grandstand_mounted() and game in ("ttr", "cc"):
            self._render_grandstand(game)

    def _open_account_sheet(self, game: str, account_id: str) -> None:
        """Build the edit draft from the store (spec §3 "Open (edit)") and
        enter focus mode. Password semantics are _on_tile_edit's: prefilled
        from the keyring when it can be read, blank otherwise."""
        global_idx = self._global_index_of(account_id)
        if global_idx is None:
            return
        acct = self.cred_manager.get_account(global_idx)
        if acct is None:
            return
        if self._repair_renamed_primary(game, account_id):
            self._render_grandstand(game)
        readable = bool(getattr(self.cred_manager, "keyring_available", True))
        password = (getattr(acct, "password", "") or "") if readable else ""
        draft = AccountDraft(
            id=account_id, game=game, mode=MODE_EDIT,
            label=acct.label or "", username=acct.username or "",
            password=password, keyring_has_password=bool(password),
            keyring_readable=readable)
        self._sheet_edit = (account_id, draft.edit_token)
        self.grandstand.open_account_sheet(
            game, draft, self._recent_toons.list(account_id),
            self._recent_toons.primary_name(account_id))

    def _repair_renamed_primary(self, game: str, account_id: str) -> bool:
        """Repoint a primary that a rename merged away. Returns True on a fix.

        Two records on one account with one DNA are one toon renamed (spec
        §3). RecentToonsStore.get resolves the primary from the *raw* list,
        which still holds the old name, while the sheet and the browser
        resolve from the deduped one — so the card could say "Blue Cat" while
        the sheet, the preview and the browser's check all said "Katsuro",
        and the browser's checked card is inert, so the new UI could not
        repair it. Healing the store here makes all four agree by
        construction; LaunchTab is the only writer, so it belongs here.
        """
        primary = self._recent_toons.primary_name(account_id)
        if not primary:
            return False
        records = self._recent_toons.list(account_id)
        survivors = unique_toons(records)
        if any(rec.toon_name == primary for rec in survivors):
            return False                     # still a toon the launcher shows
        ghost = next((rec for rec in records if rec.toon_name == primary), None)
        if ghost is None or not ghost.dna:
            return False                     # gone, or a CC record: not a rename
        survivor = next((rec for rec in survivors if rec.dna == ghost.dna), None)
        if survivor is None:
            return False
        self._recent_toons.set_primary(account_id, survivor.toon_name)
        game_label = "TTR" if game == "ttr" else "CC"
        # self.log routes to the Debug tab, which drops this unless logging
        # is switched on, so print it plainly too — the way the Grandstand
        # sheet stamps and utils/toon_renders.py do.
        repair_line = (f"[Launch] {game_label} account "
                       f"{self._position_of(game, account_id)}:"
                       f" primary toon renamed to {survivor.toon_name}.")
        self.log(repair_line)
        print(repair_line)
        return True

    def _open_add_sheet(self, game: str) -> None:
        """Spec §3 "Open (add)": an empty draft, no toons, the same sheet."""
        readable = bool(getattr(self.cred_manager, "keyring_available", True))
        draft = AccountDraft(id="", game=game, mode=MODE_ADD,
                             keyring_readable=readable)
        self.grandstand.open_account_sheet(game, draft, [], None)

    def _save_new_account(self, game: str, draft) -> None:
        """Sheet Save in add mode. Mirrors _on_add_account's _save closure
        line for line; that closure stays untouched for the unflagged launcher."""
        if len(self._ordered_accounts(game)) >= MAX_PER_GAME:
            self.grandstand.close_sheet()
            return
        ok = self.cred_manager.add_account(
            label=draft.label, username=draft.username, password=draft.password,
            game=game,
        )
        if ok is False:
            # add_account refused (its own capacity guard or a storage
            # failure). Nothing was written: keep the sheet and the draft so
            # the user can retry or Back out.
            self.log(f"[Launch] Could not add {game.upper()} account.")
            return
        self._reconcile_slots()
        target = self._newest_account_id(game)
        if target is not None:
            self._navigate_to_account(game, target)
        else:
            self._render_current_view(game)
            self.refresh_theme()
        self.grandstand.close_sheet()

    def _on_account_save(self, game: str, draft) -> None:
        """Sheet Save (spec §3). Mirrors _on_tile_edit's _save closure line for
        line; that closure stays untouched for the unflagged launcher."""
        if not self._grandstand_mounted():
            return
        if draft.mode == MODE_ADD:
            self._save_new_account(game, draft)
            return
        # The appearance half of a joint Save may already have closed the
        # sheet. Check the snapshot's token, not the sheet's visibility.
        if self._sheet_edit != (draft.id, draft.edit_token):
            return
        self._sheet_edit = None
        global_idx = self._global_index_of(draft.id)
        if global_idx is None:
            self.grandstand.close_sheet()     # removed underneath: nothing to write
            return
        # Blank or whitespace-only means "keep current"; None preserves the
        # stored one. The rule lives in AccountDraft.password_for_save().
        pw = draft.password_for_save()
        self.cred_manager.update_account(
            global_idx, label=draft.label, username=draft.username, password=pw,
        )
        self._reconcile_slots()
        self._render_current_view(game)
        self.refresh_theme()
        game_label = "TTR" if game == "ttr" else "CC"
        self.log(f"[Launch] {game_label} account {self._position_of(game, draft.id)} updated.")
        self.grandstand.close_sheet()

    def _on_account_remove(self, game: str, account_id: str) -> None:
        """Only a confirmed removal invalidates the open editor."""
        if not self._grandstand_mounted():
            return
        self._on_delete(game, account_id)

    def _on_toon_chosen(self, game: str, account_id: str, toon_name: str) -> None:
        """The primary-toon write (spec §3 "Choose toon", handoff §6.3): pin
        the pick, rebuild the roster for the new identity, return the view to
        the sheet with the same draft."""
        if not self._grandstand_mounted():
            return
        self._recent_toons.set_primary(account_id, toon_name)
        self._render_grandstand(game)
        self.grandstand.close_toon_browser(
            primary_name=self._recent_toons.primary_name(account_id))

    # ── Layout mode ────────────────────────────────────────────────────────

    def set_layout_mode(self, mode: str) -> None:
        """Switch between compact (stacked) and full (side-by-side) layouts.
        Cheap to call repeatedly: if mode matches the current state, no-op.
        """
        # Grandstand is compact-only (spec Q5): one fluid layout at every size.
        # The legacy body below rebuilds the section container, which would
        # mount the old launcher alongside the new view on any resize.
        if self._grandstand_mounted():
            return
        if mode not in ("compact", "full"):
            return
        if mode == self._layout_mode and self._sections_container is not None:
            return
        self._layout_mode = mode
        self.ttr_section.set_layout_mode(mode)
        self.cc_section.set_layout_mode(mode)
        self._rebuild_sections_container()

    def _rebuild_sections_container(self) -> None:
        """(Re)build the widget that holds the two sections. In compact
        mode it's a QVBoxLayout; in full mode it's a QHBoxLayout. We
        re-parent the section widgets without destroying them, so all
        signals and child-tile state survive the swap."""
        # Find the current position of the container in self._layout so we
        # can re-insert the replacement at the same slot. Default to the
        # current count (appended) when no container exists yet; addStretch
        # hasn't been called yet during the _build_ui first-init path.
        insert_index = self._layout.count()
        if self._sections_container is not None:
            insert_index = self._layout.indexOf(self._sections_container)
            # Rescue the sections from the about-to-be-destroyed container
            # BEFORE scheduling the container's deleteLater, matching the
            # ordering used in _build_ui's cleanup loop.
            self.ttr_section.setParent(None)
            self.cc_section.setParent(None)
            self._sections_container.setParent(None)
            self._sections_container.deleteLater()
            self._sections_container = None
        else:
            # First-init path: sections still have their original parent.
            self.ttr_section.setParent(None)
            self.cc_section.setParent(None)

        container = QWidget()
        if self._layout_mode == "full":
            lay = QHBoxLayout(container)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(12)
            # AlignTop on each section prevents Qt's QHBoxLayout default
            # of vertically centering items whose sizeHint is smaller
            # than the row height. Without it, a collapsed section (which
            # has vertical sizePolicy=Preferred and sizeHint=header_height)
            # would float in the middle of its column, making the collapse
            # animation appear to grow/shrink from the center instead of
            # downward from the header.
            lay.addWidget(self.ttr_section, 1, Qt.AlignTop)
            lay.addWidget(self.cc_section, 1, Qt.AlignTop)
        else:
            # Compact: sections stack vertically. Use a centered max-width
            # inner wrapper so both sections fill the SAME width (the
            # wrapper's width, capped at 720). Without the wrapper, adding
            # sections with alignment=Qt.AlignHCenter would give each
            # section its own sizeHint width — and since populated +
            # empty sections have different content, their hints differ,
            # producing visibly different card widths.
            outer_lay = QHBoxLayout(container)
            outer_lay.setContentsMargins(0, 0, 0, 0)
            outer_lay.setSpacing(0)
            inner = QWidget()
            inner.setMaximumWidth(720)
            inner.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            inner_lay = QVBoxLayout(inner)
            inner_lay.setContentsMargins(0, 0, 0, 0)
            inner_lay.setSpacing(12)
            inner_lay.addWidget(self.ttr_section)
            inner_lay.addWidget(self.cc_section)
            # Terminal stretch absorbs any spare vertical space in the
            # viewport. Without it, both sections (Preferred vertical
            # policy) share the extra space equally — so when one section
            # grows during the collapse animation, the other gets squeezed
            # to maintain the split. The stretch keeps both cards at their
            # natural sizeHint and parks empty space below.
            inner_lay.addStretch(1)
            # Stretch factor 100 vs side stretches 1 lets the inner card
            # column fill almost all available space until it hits its
            # 720 cap, then the side stretches absorb the remainder and
            # the inner is centered. Same pattern used by MultiToon's
            # compact layout (_compact_layout.py:71-79).
            outer_lay.addStretch(1)
            outer_lay.addWidget(inner, 100)
            outer_lay.addStretch(1)
        self._sections_container = container
        self._layout.insertWidget(insert_index, container)
        self._sync_compact_section_heights()

    def _sync_compact_section_heights(self) -> None:
        """In compact mode, expanded cards must share a height so a
        populated TTR card and an empty CC card don't look uneven.
        Collapsed cards are excluded from the match — they shrink to
        their header bar (min-height 0).

        QVBoxLayout with alignment=AlignHCenter gives each section its
        own sizeHint, so without intervention the empty card collapses
        to its content height while the populated card grows. Force
        expanded sections' min-height up to the taller expanded
        sibling's hint (or the per-section absolute floor of 380,
        whichever is greater)."""
        if self._layout_mode != "compact":
            return
        expanded = [s for s in (self.ttr_section, self.cc_section)
                    if not s.is_collapsed]
        if expanded:
            target = max(
                max(s.sizeHint().height() for s in expanded),
                380,
            )
        else:
            target = 0
        for s in (self.ttr_section, self.cc_section):
            if s.is_collapsed:
                s.setMinimumHeight(0)
            else:
                s.setMinimumHeight(target)

    # ── Account actions ────────────────────────────────────────────────────

    def _navigate_to_account(self, game: str, account_id: str) -> None:
        ordered = self._ordered_accounts(game)
        for i, a in enumerate(ordered):
            if a.id == account_id:
                self._page[game] = i // PAGE_SIZE
                break
        self._reconcile_slots()
        self._render_current_view(game)
        self.refresh_theme()

    def _newest_account_id(self, game: str) -> str | None:
        ordered = self._ordered_accounts(game)
        return ordered[-1].id if ordered else None

    def _on_add_account(self, game: str):
        if len(self._ordered_accounts(game)) >= MAX_PER_GAME:
            return  # hard ceiling (the footer Add button is also hidden at 16)
        if self._grandstand_mounted():
            if self._accounts_router is not None:
                self._accounts_router.open_add(game)
            else:
                self._open_add_sheet(game)    # sub-project C: the sheet, add mode
            return
        editor = AccountEditor(game=game, mode="add", parent=self.window())

        def _save(label: str, username: str, password: str):
            ok = self.cred_manager.add_account(
                label=label, username=username, password=password, game=game,
            )
            if ok is False:
                # add_account refused (e.g. its own capacity guard or a storage
                # failure). Do NOT navigate — _newest_account_id would point at a
                # pre-existing account as if the add succeeded.
                self.log(f"[Launch] Could not add {game.upper()} account.")
                return
            self._reconcile_slots()
            target = self._newest_account_id(game)
            if target is not None:
                self._navigate_to_account(game, target)
            else:
                self._render_current_view(game)
                self.refresh_theme()

        editor.account_saved.connect(_save)
        editor.exec()

    def reorder_accounts(self, game: str, ordered_ids: list) -> bool:
        """One account order per game, set from the shelf (drag, Alt +
        arrows), the Accounts sheet or the reorder dialog: the cards, the
        crew, the Accounts list and Play's launch sequence all read it. An
        id-less legacy entry is not reorderable and keeps its place. False
        when the store refuses; the view is then put back as stored."""
        ids = [aid for aid in ordered_ids if aid]
        ok = self.cred_manager.reorder_game(game, ids)
        if not ok:
            self.log(f"[Launch] Reorder of {game.upper()} accounts was rejected.",
                     level="warn")
        self._reconcile_slots()
        self._render_current_view(game)
        self.refresh_theme()
        return ok

    def _on_reorder(self, game: str) -> None:
        # Only id-bearing accounts are reorderable. reorder_game validates
        # against id-bearing entries, so the dialog must offer exactly those —
        # otherwise an id-less legacy entry would make ordered_ids() mismatch
        # the validation set and the reorder would be silently rejected.
        ordered = [a for a in self._ordered_accounts(game) if a.id]
        if len(ordered) < 2:
            return
        accounts = []
        for a in ordered:
            entry = {"id": a.id, "label": a.label or "", "username": a.username or ""}
            entry.update(self._primary_toon_fields(a.id))
            accounts.append(entry)
        dlg = AccountReorderDialog(game=game, accounts=accounts, parent=self.window(),
                                   customizations=self._customizations)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        self.reorder_accounts(game, dlg.ordered_ids())

    def _on_tile_edit(self, game: str, account_id: str):
        global_idx = self._global_index_of(account_id)
        if global_idx is None:
            return
        acct = self.cred_manager.get_account(global_idx)
        if acct is None:
            return
        initial_password = getattr(acct, "password", "") or ""
        editor = AccountEditor(
            game=game, mode="edit",
            initial_label=acct.label or "",
            initial_username=acct.username or "",
            initial_password=initial_password,
            parent=self.window(),
        )

        active = True

        def discard(removed_id):
            nonlocal active
            if removed_id == account_id:
                active = False
                editor.password_input.setText("")
                editor.reject()

        def _save(label: str, username: str, password: str):
            if not active:
                return
            current = self._global_index_of(account_id)
            if current is None:
                return
            # Empty password means "keep current"; pass None to preserve
            # the existing stored password.
            pw = password if password else None
            self.cred_manager.update_account(
                current, label=label, username=username, password=pw,
            )
            self._reconcile_slots()
            self._render_current_view(game)
            self.refresh_theme()
            game_label = "TTR" if game == "ttr" else "CC"
            self.log(f"[Launch] {game_label} account {self._position_of(game, account_id)} updated.")

        editor.account_saved.connect(_save)
        self.discard_login_edits.connect(discard)
        try:
            editor.exec()
        finally:
            active = False
            self.discard_login_edits.disconnect(discard)

    def _discard_login_edits(self, account_id):
        # A failed read-back may mean the password is already gone. Never
        # let an open editor or queued Save put the old login back.
        if self._sheet_edit and self._sheet_edit[0] == account_id:
            self._sheet_edit = None
        draft = self.grandstand.account_sheet.draft() if self._grandstand_mounted() else None
        if draft is not None and draft.id == account_id:
            draft.password = ""
            self.grandstand.close_sheet()
        self.discard_login_edits.emit(account_id)

    def _detach_login(self, account_id: str, slot: AccountSlot) -> None:
        """Retire the worker so even a queued token cannot restore the login.
        Disconnecting a launcher leaves the game process alone."""
        self._one_time_logins.discard(account_id)
        if slot.worker is not None:
            self._disconnect_worker_signals(slot.worker)
            slot.worker.cancel()
            slot.worker = None
        if slot.launcher is not None:
            self._disconnect_launcher_signals(slot.launcher)
            slot.launcher = None

    def clear_all_credentials(self, on_done=None):
        """Settings' "Clear stored credentials": every saved password and
        Corporate Clash launcher token is deleted; the accounts stay where
        they are, each reads as having no password and is asked for one at
        its next launch. Returns the CredentialsManager's RemovalReport.
        ``on_done(report, not_revoked_ids, names)`` runs once every launcher
        token's revoke has answered; ``names`` maps the ids to what the
        window calls them.

        A sign-in still under way, and party accounts still waiting for
        their turn, are cancelled: they would go on with the login just
        cleared. Once a sign-in has succeeded the game is starting with the
        server's own token; it is left alone, like every running game."""
        for timer in self._party_timers:
            timer.stop()
            timer.deleteLater()
        self._party_timers.clear()
        self._party_pending.clear()
        self._party_gate_ok.clear()
        for game in ("ttr", "cc"):
            for account_id, slot in list(self._slots[game].items()):
                if slot.launcher is not None and slot.launcher.is_running():
                    continue
                if str(slot.state) in _SIGNING_IN_STATES:
                    self._detach_login(account_id, slot)
                    self._update_status(game, account_id, LoginState.IDLE, "")
                elif slot.state == LoginState.FAILED:
                    # The failure was this login's; the next try asks afresh.
                    self._update_status(game, account_id, LoginState.IDLE, "")
        names = {a.id: self._account_name(a) for a in self.cred_manager.get_accounts_metadata()}
        report = self.cred_manager.clear_passwords()
        for account_id in names:
            self._discard_login_edits(account_id)

        def _revoked(failed):
            if on_done is not None:
                on_done(report, failed + list(report.unread), names)

        revoke_then(report.tokens, _revoked, self)
        for game in ("ttr", "cc"):
            self._render_current_view(game)
        self.refresh_theme()
        self.launch_states_changed.emit()
        return report

    @staticmethod
    def _account_name(acct) -> str:
        return (getattr(acct, "label", "") or getattr(acct, "username", "")
                or "An account")

    def removal_outcome(self, report, not_revoked, names):
        """(still_saved, not_revoked_names, vault, log_line) for a clear or a
        delete that did not remove everything; log_line names accounts by the
        8-character id the keyring log uses."""
        from utils.credentials_manager import NOT_REMOVED_VAULT
        still = [(names.get(i, "An account"), why) for i, why in report.not_removed.items()]
        revoked_names = [names.get(i, "An account") for i in not_revoked]
        vault = any(why == NOT_REMOVED_VAULT for why in report.not_removed.values())
        parts = []
        if report.not_removed:
            parts.append(report.failure_log())
        if not_revoked:
            parts.append(f"Corporate Clash did not confirm {len(not_revoked)} sign-out(s) ("
                         + ", ".join(i[:8] for i in not_revoked) + ")")
        return still, revoked_names, vault, "; ".join(parts)

    def _on_delete(self, game: str, account_id: str):
        global_idx = self._global_index_of(account_id)
        if global_idx is None:
            return
        acct = self.cred_manager.get_account_metadata(global_idx)
        name = (acct.label or acct.username) if acct else f"account {self._position_of(game, account_id)}"

        from utils.widgets.launchpad import popups
        if popups.can_ask(self.window()):               # the toon look's popup card
            if not popups.confirm_delete_account(self.window(), name):
                return
            self.delete_account_confirmed(game, account_id)
            return
        dlg = ConfirmDialog(
            title=f"Delete {name}?",
            body=(
                "Credentials for this account will be removed from this "
                "computer. This cannot be undone."
            ),
            confirm_label="Delete",
            show_dont_ask_again=False,
            parent=self.window(),
        )
        if dlg.exec() != dlg.DialogCode.Accepted:
            return
        self.delete_account_confirmed(game, account_id)

    def delete_account_confirmed(self, game: str, account_id: str) -> bool:
        """Remove an account the user has already confirmed removing (this
        tab's own dialog, or the Accounts sheet's question). Its login goes
        first. Cancel its sign-in even if only a list entry remains.
        A running game is left alone. The window explains any failure. True
        when the account went; False when it was not there or stayed."""
        global_idx = self._global_index_of(account_id)
        if global_idx is None:
            return False
        acct = self.cred_manager.get_account_metadata(global_idx)
        name = self._account_name(acct) if acct is not None else "An account"

        report = self._remove_with_keyring_choice(account_id, game, forget=False)
        if report is None:
            return False
        if report.complete:
            # A running window still belongs to the session. Only retire
            # its link to this account before any later capture can arrive.
            self._toon_bridge.clear_account(game, account_id)
            self._recent_toons.remove_account(account_id)
            self._recent_launches.remove_account(account_id)
        if report.unreadable_v1:
            self._warn_unreadable_v1()
        slot = self._slots[game].get(account_id)
        if slot is not None:
            if report.complete:
                self._detach_login(account_id, slot)
                self._discard_loader(game, account_id)
            elif (report.account_only_remains and str(slot.state) in _SIGNING_IN_STATES
                  and not (slot.launcher is not None and slot.launcher.is_running())):
                self._detach_login(account_id, slot)
                self._update_status(game, account_id, LoginState.IDLE, "")
        self._discard_login_edits(account_id)

        def _revoked(failed, report=report, name=name):
            failed = failed + list(report.unread)
            if report.complete and not failed:
                return
            self._tell_removal(name, report, failed)

        revoke_then(report.tokens, _revoked, self)
        if not report.complete:
            if report.account_only_remains:
                self._render_current_view(game)
                self.refresh_theme()
            return False

        self._reconcile_slots()
        party = getattr(self, "_party", None)
        if party is not None:
            party.prune(game, {a.id for a in self._ordered_accounts(game)})
        self._render_current_view(game)
        self.refresh_theme()
        return True

    def _warn_unreadable_v1(self) -> None:
        from utils.widgets.launchpad import popups
        win = self.window()
        QTimer.singleShot(0, win, lambda: popups.when_free(win, lambda: popups.unreadable_v1(win)))

    def _tell_removal(self, name: str, report, not_revoked) -> None:
        """A delete that left something: one log line, then the popup (after
        the caller's own flow, and after any popup that is up)."""
        from utils.widgets.launchpad import popups
        still, revoked_names, vault, line = self.removal_outcome(
            report, not_revoked, {report.account_id: name})
        self.log(f"[Credentials] Delete: {line}")
        win = self.window()
        blocked = report.copies.blocked_files

        def ask():
            if popups.can_ask(win):
                popups.not_deleted(win, name, still, revoked_names, vault=vault,
                                   blocked_files=blocked, no_keyring=report.no_keyring)
                return
            from PySide6.QtWidgets import QMessageBox
            title = f"{name} was not deleted" if still else "Sign-out not confirmed"
            QMessageBox.warning(win, title, qt_text("\n".join(popups.removal_lines(
                still, revoked_names, again="delete it again", vault=vault,
                blocked_files=blocked, no_keyring=report.no_keyring))))

        QTimer.singleShot(0, lambda: popups.when_free(win, ask))

    def _on_tile_quit(self, game: str, account_id: str):
        """Quit the running launcher for this slot, with optional confirm."""
        slot = self._slots[game].get(account_id)
        launcher = slot.launcher if slot is not None else None
        if launcher is None or not launcher.is_running():
            return
        dismissed = False
        if self.settings_manager is not None:
            dismissed = bool(self.settings_manager.get(LAUNCH_QUIT_CONFIRM_DISMISSED, False))
        from utils.widgets.launchpad import popups
        if not dismissed and popups.can_ask(self.window()):   # the toon look's popup card
            quit_it, never_again = popups.confirm_quit_game(self.window())
            if not quit_it:
                return
            if never_again and self.settings_manager is not None:
                self.settings_manager.set(LAUNCH_QUIT_CONFIRM_DISMISSED, True)
            # The popup ran a nested event loop: the game may have closed.
            slot = self._slots[game].get(account_id)
            launcher = slot.launcher if slot is not None else None
            if launcher is None or not launcher.is_running():
                return
        elif not dismissed:
            dlg = ConfirmDialog(
                title="Quit this game?",
                body="The running game window will be closed immediately.",
                confirm_label="Quit",
                show_dont_ask_again=True,
                parent=self.window(),
            )
            if dlg.exec() != dlg.DialogCode.Accepted:
                return
            if dlg.dont_ask_again_checked() and self.settings_manager is not None:
                self.settings_manager.set(LAUNCH_QUIT_CONFIRM_DISMISSED, True)
        game_label = "TTR" if game == "ttr" else "CC"
        self.log(f"[Launch] Terminating {game_label} game {self._position_of(game, account_id)}…")
        launcher.kill()
        if popups.can_ask(self.window()):
            # The player pressed Stop on this card: say so. A game that
            # exits by itself, or a "Stop all", is no toast.
            popups.toast(self.window(), f"{self._card_name(game, account_id)} has left the game.")

    def _card_name(self, game: str, account_id: str) -> str:
        """The name the account's card shows (its toon, else its label)."""
        grandstand = getattr(self, "grandstand", None)
        entry = grandstand.entry_for(game, account_id) if grandstand is not None else None
        if entry is not None and entry.display_name:
            return entry.display_name
        index = self._global_index_of(account_id)
        acct = self.cred_manager.get_account_metadata(index) if index is not None else None
        return (acct.label or acct.username) if acct else f"Account {self._position_of(game, account_id)}"

    def _on_tile_cancel(self, game: str, account_id: str):
        slot = self._slots[game].get(account_id)
        worker = slot.worker if slot is not None else None
        if worker is not None:
            try:
                worker.cancel()
            except Exception:  # noqa: BLE001
                pass
            # Detach the cancelled worker so any already-queued late signal
            # (e.g. a login_success that beat the cancel) fails the
            # `slot.worker is worker` guard and can't launch/mutate state.
            self._disconnect_worker_signals(worker)
            if slot is not None:
                slot.worker = None
        self._update_status(game, account_id, LoginState.IDLE, "")

    def _on_tile_enter_2fa(self, game: str, account_id: str):
        slot = self._slots[game].get(account_id)
        worker = slot.worker if slot is not None else None
        if worker is None:
            self.log(f"[2fa] no active worker for {game}/{account_id[:8]}; nothing to prompt", level="warn")
            return
        banner = "Two-Factor Authentication required"
        self._prompt_2fa(game, account_id, banner)

    def _on_tile_expand_error(self, game: str, account_id: str):
        global_idx = self._global_index_of(account_id)
        slot = self._slots[game].get(account_id)
        acct = self.cred_manager.get_account_metadata(global_idx) if global_idx is not None else None
        name = (acct.label or acct.username) if acct else f"Account {self._position_of(game, account_id)}"
        raw = (slot.raw_error if slot is not None else "")
        if not raw:
            tile = self._visible_tiles[game].get(account_id)
            raw = getattr(tile, "raw_error_message", "") if tile is not None else ""
        raw = raw or "No additional detail."
        from utils.widgets.launchpad import popups
        if popups.can_ask(self.window()):               # the toon look's popup card
            popups.launch_error(self.window(), name, game, raw)
            return
        ErrorModal(
            account_name=name, game=game, raw_message=raw, parent=self.window(),
        ).exec()

    # ── Launch flow ────────────────────────────────────────────────────────

    def _is_in_flight(self, game: str, account_id: str) -> bool:
        slot = self._slots[game].get(account_id)
        if slot is None:
            return False
        state, _, _ = self._effective_state(game, slot)
        return str(state) in _IN_FLIGHT_STATES

    def _party_dispatch_targets(self, game: str, account_ids: list) -> list:
        """The subset of a party that Play should actually start. Membership is
        about who is on the stage; a toon already playing belongs there but
        must not be relaunched (spec §6)."""
        return [aid for aid in account_ids
                if not self.is_account_running(game, aid)
                and not self._is_in_flight(game, aid)
                and (game, aid) not in self._party_pending]

    def _cc_gate_ok(self, game: str, account_id: str) -> bool:
        """The Clash install gate, asked once per user intent. A party is ONE
        intent: `_on_party_launch` answers for the batch and pre-authorizes each
        account it dispatches. Authorization is keyed to the exact dispatch and
        consumed on use, so it cannot leak to an unrelated solo launch that runs
        inside a nested modal loop.
        """
        key = (game, account_id)
        if key in self._party_gate_ok:
            self._party_gate_ok.discard(key)
            return True
        return _cc_launch_gate(self.settings_manager, parent=self.window())

    def _on_party_launch(self, game: str, account_ids: list) -> None:
        """Play. Dispatches through the same per-account entry point a single
        card uses, in the order given (card order), PARTY_STAGGER_MS apart.
        An account that fails does not stop the ones after it."""
        if self._shutting_down or self._grandstand_launch_is_blocked():
            return
        targets = self._party_dispatch_targets(game, list(account_ids))
        if not targets:
            return
        # The Clash install gate is a property of the batch, not the account.
        if game == "cc" and not _cc_launch_gate(
                self.settings_manager, parent=self.window()):
            return
        if self._shutting_down or self._grandstand_launch_is_blocked():
            return
        # The gate ran a nested event loop; anything could have started while
        # it was open. Re-check before committing to the accounts we picked.
        targets = self._party_dispatch_targets(game, targets)
        if not targets:
            return
        if game == "cc":
            self._party_gate_ok.update((game, aid) for aid in targets)
        # Reserve staggered accounts before starting the first one. A second
        # Play (or a card click) must not pull an account forward or schedule
        # it twice while it is waiting for its turn.
        delayed = targets[1:]
        self._party_pending.update((game, aid) for aid in delayed)
        self.launch_states_changed.emit()
        # Every timer is armed BEFORE the first account goes: one that fails
        # at once (no game path, no username) opens a modal box, and the
        # box's own event loop then runs the others' timers, so a failure
        # never holds back the accounts after it.
        armed = []
        try:
            for index, account_id in enumerate(delayed, start=1):
                timer = QTimer(self)
                timer.setSingleShot(True)
                # A coarse timer may fire 5 % early (65 ms by the third toon).
                timer.setTimerType(Qt.PreciseTimer)
                last = index == len(targets) - 1
                timer.timeout.connect(
                    lambda t=timer, g=game, a=account_id, fin=last:
                        self._party_timeout(t, g, a, fin))
                timer.start(PARTY_STAGGER_MS * index)
                self._party_timers.append(timer)
                armed.append(timer)
            self._launch_party_account(game, targets[0])
        except Exception:
            self._cancel_party_timers(game, armed, delayed)
            raise
        if self._shutting_down or self._grandstand_launch_is_blocked():
            self._cancel_party_timers(game, armed, delayed)
            return

    def _cancel_party_timers(self, game: str, timers: list,
                             account_ids: list) -> None:
        """Stop a batch's timers that have not fired and free the accounts
        still waiting on them."""
        for timer in timers:
            if timer in self._party_timers:
                self._party_timers.remove(timer)
                timer.stop()
                timer.deleteLater()
        self._release_party_reservations(
            game, [aid for aid in account_ids
                   if (game, aid) in self._party_pending])

    def _release_party_reservations(self, game: str,
                                    account_ids: list) -> None:
        for account_id in account_ids:
            self._party_pending.discard((game, account_id))
            self._party_gate_ok.discard((game, account_id))
        self.launch_states_changed.emit()

    def _launch_party_account(self, game: str, account_id: str) -> None:
        """Enter the normal launch path with this batch's gate authorization.

        Authorization was keyed to this exact dispatch by `_on_party_launch`.
        Discard it afterward in case `_on_launch` returned before reaching the
        Clash gate, so no stale grant can survive to a later launch.
        """
        try:
            self._on_launch(game, account_id)
        finally:
            self._party_gate_ok.discard((game, account_id))

    def _party_timeout(self, timer: QTimer, game: str, account_id: str,
                       last: bool) -> None:
        try:
            self._party_step(game, account_id, last)
        finally:
            if timer in self._party_timers:
                self._party_timers.remove(timer)
            timer.deleteLater()

    def _party_step(self, game: str, account_id: str, last: bool) -> None:
        self._party_pending.discard((game, account_id))
        self.launch_states_changed.emit()
        try:
            if self._shutting_down or self._grandstand_launch_is_blocked():
                return
            # State may have changed while this account waited (for example a
            # card launch or another party). Never relaunch a live/in-flight
            # account when its original timer eventually fires.
            if self._party_dispatch_targets(game, [account_id]):
                self._launch_party_account(game, account_id)
        finally:
            self._party_gate_ok.discard((game, account_id))

    def _on_launch(self, game: str, account_id: str):
        if self._grandstand_launch_is_blocked():
            return
        from utils.credentials_manager import _dbg
        _dbg(f"[Credentials] _on_launch click: game={game} account={account_id[:8]} "
             f"probe_pending={getattr(self.cred_manager, 'keyring_probe_pending', False)} "
             f"available={getattr(self.cred_manager, 'keyring_available', True)}")
        if (game, account_id) in self._party_pending:
            _dbg(f"[Credentials] _on_launch: party launch pending for "
                 f"{game}/{account_id}")
            return
        slot = self._slots[game].get(account_id)
        if slot is None:
            _dbg(f"[Credentials] _on_launch: no slot for {game}/{account_id[:8]}")
            return
        global_idx = self._global_index_of(account_id)
        if global_idx is None:
            _dbg(f"[Credentials] _on_launch: no global index for {account_id[:8]}")
            return

        # CC: block launch when multi-install is ambiguous (no stored pick).
        if game == "cc":
            if not self._cc_gate_ok(game, account_id):
                return
            # The gate ran a nested event loop. Anything resolved above is
            # stale: the roster may have been rebuilt (a shifted index would
            # fetch another account's credentials), the tab may be shutting
            # down, and a global hotkey may already have started this account.
            if self._shutting_down or self._grandstand_launch_is_blocked():
                return
            slot = self._slots[game].get(account_id)
            global_idx = self._global_index_of(account_id)
            if slot is None or global_idx is None:
                _dbg(f"[Credentials] _on_launch: {game}/{account_id[:8]} left the "
                     "roster while the install gate was open")
                return
            # Grandstand never relaunches a live account (Task 13). The
            # legacy launcher keeps its own behaviour below: a running
            # account proceeds to the relaunch-terminates branch as it always
            # has, so this bail is flagged-path only.
            if self._grandstand_mounted() and (
                    self.is_account_running(game, account_id)
                    or self._is_in_flight(game, account_id)):
                _dbg(f"[Credentials] _on_launch: {game}/{account_id[:8]} started "
                     "while the install gate was open")
                return

        # Check engine path
        engine_dir = self._get_engine_dir(game)
        exe_fn = get_engine_executable_name if game == "ttr" else get_cc_engine_executable_name
        if not engine_dir:
            engine_bin = ""
        elif game == "ttr":
            engine_bin = engine_binary_path(engine_dir)
        else:
            engine_bin = os.path.join(engine_dir, exe_fn())
        if not engine_dir or not os.path.isfile(engine_bin):
            _dbg(f"[Credentials] _on_launch: engine not found (dir='{engine_dir}' bin='{engine_bin}')")
            msg = "Game path not set. Configure in Settings."
            self._update_status(game, account_id, LoginState.FAILED, msg)
            self._show_failure_dialog(game, account_id, msg)
            return

        acct = self.cred_manager.get_account(global_idx)
        acct_desc = (
            f"acct_exists={acct is not None} "
            f"username={'present' if (acct and acct.username) else 'empty'} "
            f"password={'present' if (acct and acct.password) else 'empty'}"
            if acct is not None else "acct_exists=False"
        )
        _dbg(f"[Credentials] _on_launch account={account_id[:8]} {acct_desc}")
        if not acct or not acct.username:
            msg = "Missing username. Click Edit."
            self._update_status(game, account_id, LoginState.FAILED, msg)
            self._show_failure_dialog(game, account_id, msg)
            return
        # TTR still requires a password up front. CC accounts may legitimately
        # have no password (token-only model after register_and_login).
        if game == "ttr" and not acct.password:
            if self._ask_for_login(game, account_id):
                return
            msg = "Missing username or password. Click Edit."
            self._update_status(game, account_id, LoginState.FAILED, msg)
            self._show_failure_dialog(game, account_id, msg)
            return
        if game == "cc" and not acct.launcher_token and not acct.password \
                and self._ask_for_login(game, account_id):
            return

        # Check if already running
        if slot.launcher and slot.launcher.is_running():
            game_label = "TTR" if game == "ttr" else "CC"
            self.log(f"[Launch] Terminating {game_label} game {self._position_of(game, account_id)}…")
            slot.launcher.kill()
            return

        # Cancel any previous worker/launcher
        if slot.worker:
            self._disconnect_worker_signals(slot.worker)
            slot.worker.cancel()
            slot.worker = None
        if slot.launcher:
            self._disconnect_launcher_signals(slot.launcher)
            slot.launcher = None

        # Create game-specific worker and launcher, wire signals.
        self._make_launchers(game, account_id)

        # Start login
        if game == "ttr":
            slot.worker.login(acct.username, acct.password)
        else:
            # CC: dispatch by stored credential shape.
            print(f"[Launch] CC dispatch account={account_id[:8]} "
                  f"has_token={bool(acct.launcher_token)} has_password={bool(acct.password)}")
            if acct.launcher_token:
                print("[Launch] CC dispatch: -> login_with_token (token-only path)")
                slot.worker.login_with_token(acct.launcher_token)
            elif acct.password:
                print("[Launch] CC dispatch: -> register_and_login (legacy migration path)")
                slot.worker.launcher_token_obtained.connect(
                    lambda tok, aid=acct.id, w=slot.worker:
                        self._on_token_obtained("cc", aid, w, tok)
                )
                slot.worker.register_and_login(acct.username, acct.password,
                                               label=acct.label or "")
            else:
                print("[Launch] CC dispatch: -> error branch, no credentials")
                msg = "No CC credentials stored. Click Edit on this account."
                self._update_status(game, account_id, LoginState.FAILED, msg)
                self._show_failure_dialog(game, account_id, msg)
                return
        game_label = "TTR" if game == "ttr" else "CC"
        self.log(f"[Launch] Logging in {game_label} account {self._position_of(game, account_id)}…")

    def _make_launchers(self, game: str, account_id: str):
        """Create a fresh worker/launcher pair for *game*/*account_id*, store
        them on the slot, connect their signals, and return ``(worker,
        launcher)``. Signal handlers carry the worker/launcher object so a
        superseded attempt's late signals can be ignored (object-identity
        stale guards).
        """
        slot = self._slots[game][account_id]
        if game == "ttr":
            worker = TTRLoginWorker(self)
            launcher = TTRLauncher(self, settings_manager=self.settings_manager)
        else:
            worker = CCLoginWorker(self)
            launcher = CCLauncher(self, settings_manager=self.settings_manager)
            self._wine_console_hider.attach(launcher)

        slot.worker, slot.launcher = worker, launcher

        # Connect signals (worker/launcher passed for stale-signal guards).
        worker.state_changed.connect(lambda s, m, g=game, a=account_id, w=worker: self._on_worker_state(g, a, w, s, m))
        worker.queue_update.connect(lambda p, e, g=game, a=account_id, w=worker: self._on_worker_queue(g, a, w, p, e))
        worker.need_2fa.connect(lambda b, g=game, a=account_id, w=worker: self._on_worker_2fa(g, a, w, b))
        worker.login_success.connect(lambda gs, ck, g=game, a=account_id, w=worker: self._on_login_success(g, a, w, gs, ck))
        worker.login_failed.connect(lambda msg, g=game, a=account_id, w=worker: self._on_login_failed(g, a, w, msg))

        launcher.game_launched.connect(lambda pid, g=game, a=account_id, l=launcher: self._on_game_launched(g, a, l, pid))
        launcher.game_exited.connect(lambda rc, raw, g=game, a=account_id, l=launcher: self._on_game_exited(g, a, l, rc, raw))
        launcher.launch_failed.connect(lambda msg, g=game, a=account_id, l=launcher: self._on_launcher_failed(g, a, l, msg))

        return worker, launcher

    def _on_worker_state(self, game, account_id, worker, state, message):
        slot = self._slots[game].get(account_id)
        if slot is None or slot.worker is not worker:
            return  # stale signal from a superseded/cancelled attempt
        self._update_status(game, account_id, state, message)

    def _on_worker_queue(self, game, account_id, worker, position, eta):
        slot = self._slots[game].get(account_id)
        if slot is None or slot.worker is not worker:
            return
        self._update_queue(game, account_id, position, eta)

    def _on_worker_2fa(self, game, account_id, worker, banner):
        slot = self._slots[game].get(account_id)
        if slot is None or slot.worker is not worker:
            return
        self._prompt_2fa(game, account_id, banner)

    def _on_token_obtained(self, game, account_id, worker, token):
        """Guarded launcher_token_obtained handler: ignore a token from a
        superseded/cancelled register worker so it can't persist a token and
        clear the password after the attempt was replaced."""
        slot = self._slots[game].get(account_id)
        if slot is None or slot.worker is not worker:
            return
        if account_id in self._one_time_logins:
            # Launched on a password typed for this launch only: the token
            # it earned is not kept either.
            self._one_time_logins.discard(account_id)
            return
        self._persist_launcher_token(account_id, token)

    def _persist_launcher_token(self, account_id: str, token: str) -> None:
        """Save a CC launcher token to keyring AND clear the now-redundant
        password (token-only model). Best-effort: keyring errors are logged
        but don't block the launch.
        """
        print(f"[Launch] _persist_launcher_token: aid={account_id[:8]} has_token={bool(token)}")
        try:
            self.cred_manager.set_launcher_token(account_id, token)
            print(f"[Launch] _persist_launcher_token: set_launcher_token ok")
            idx = self._global_index_of(account_id)
            print(f"[Launch] _persist_launcher_token: account index={idx}")
            if idx is not None:
                self.cred_manager.update_account(idx, password="")
                print(f"[Launch] _persist_launcher_token: cleared password for idx={idx}")
        except Exception as e:
            from utils.credentials_manager import _dbg
            print(f"[Launch] _persist_launcher_token: FAILED {type(e).__name__}: {e}")
            _dbg(f"[Credentials] _persist_launcher_token({account_id[:8]}) failed: {type(e).__name__}: {e}")

    def _on_login_success(self, game, account_id, worker, gameserver, token):
        slot = self._slots[game].get(account_id)
        if slot is None or slot.worker is not worker:
            return  # stale signal from a superseded/cancelled attempt
        self._record_login_rejected(account_id, False)
        game_label = "TTR" if game == "ttr" else "CC"
        print(f"[Launch] _on_login_success: game={game} account={account_id[:8]} "
              f"gameserver='{gameserver}'")
        self.log(f"[Launch] {game_label} account {self._position_of(game, account_id)} "
                 f"authenticated. Launching game…")
        launcher = slot.launcher
        print(f"[Launch] _on_login_success: launcher_ref={launcher!r}")
        if launcher:
            if game == "cc":
                install = self._build_cc_install()
                print(f"[Launch] _on_login_success: cc install={install!r}")
                if install is None:
                    msg = "Game path not set. Configure in Settings."
                    self._update_status(game, account_id, LoginState.FAILED, msg)
                    self._show_failure_dialog(game, account_id, msg)
                    return
                username = ""
                for acct in self._ordered_accounts("cc"):
                    if acct.id == account_id:
                        username = acct.username or ""
                        break
                print(f"[Launch] _on_login_success: invoking CC patch+launch username_len={len(username)}")
                from services.cc_login_service import CC_DEFAULT_REALM
                self._launch_cc_with_patch(account_id, gameserver, token,
                                           install, username, CC_DEFAULT_REALM, launcher)
            else:
                engine_dir = self._get_engine_dir(game)
                self._launch_ttr_with_patch(account_id, gameserver, token, engine_dir, launcher)

    def _launch_ttr_with_patch(self, account_id, gameserver, token, engine_dir, launcher):
        """Verify/repair TTR game files against the official manifest, then
        launch on success. A stale phase file would otherwise fail the engine's
        integrity check. See docs/superpowers/specs/2026-05-28-ttr-game-file-patching-design.md.
        """
        patcher = TTRPatcher(self)
        # Keep the patcher alive through its background thread two ways: Qt
        # parents it to this tab (TTRPatcher(self)), and a Python strong ref is
        # held on the retained launcher so it can't be GC'd before it finishes.
        launcher._ttr_patcher = patcher

        def _go():
            # Stale-guard: a superseded patcher (the slot was relaunched) must
            # not launch the old launcher after slot.launcher was reassigned.
            slot = self._slots["ttr"].get(account_id)
            if slot is None or slot.launcher is not launcher:
                return
            launcher.launch(gameserver, token, engine_dir)

        patcher.progress.connect(
            lambda msg, pct, a=account_id, l=launcher: self._patch_progress("ttr", a, l, msg)
        )
        patcher.up_to_date.connect(_go)
        patcher.patched.connect(
            lambda files: (self.log(f"[Launch] Updated TTR game files: {', '.join(files)}"), _go())
        )
        patcher.failed.connect(
            lambda msg, a=account_id, l=launcher: self._on_launcher_failed("ttr", a, l, msg)
        )
        patcher.verify_and_patch(engine_dir)

    def _patch_progress(self, game, account_id, launcher, msg):
        """Guarded patcher-progress update: drop progress from a patcher whose
        launcher was superseded by a relaunch (stale-signal guard)."""
        slot = self._slots[game].get(account_id)
        if slot is None or slot.launcher is not launcher:
            return
        self._update_status(game, account_id, LoginState.LAUNCHING, msg)

    def _launch_cc_with_patch(self, account_id, gameserver, token, install,
                              username, realm_slug, launcher):
        """Verify/repair CC game files against CC's official manifest, then
        launch on success. On hard failure, block the launch and offer the
        official CC launcher (which patches via CC's own flow).
        See docs/superpowers/specs/2026-05-29-cc-verify-repair-design.md.
        """
        patcher = CCPatcher(self)
        launcher._cc_patcher = patcher   # strong ref through the bg thread

        def _go():
            # Stale-guard: a superseded patcher must not launch the old launcher.
            slot = self._slots["cc"].get(account_id)
            if slot is None or slot.launcher is not launcher:
                return
            launcher.launch(gameserver, token, install,
                            username=username, realm_slug=realm_slug)

        patcher.progress.connect(
            lambda msg, pct, a=account_id, l=launcher: self._patch_progress("cc", a, l, msg)
        )
        patcher.up_to_date.connect(_go)
        patcher.patched.connect(
            lambda files: (self.log(f"[Launch] Updated CC game files: {', '.join(files)}"), _go())
        )
        patcher.failed.connect(
            lambda msg, a=account_id, l=launcher: self._offer_cc_launcher_fallback(a, msg, l)
        )
        game_dir = os.path.dirname(install.exe_path)
        patcher.verify_and_patch(game_dir, token, realm_slug)

    def _offer_cc_launcher_fallback(self, account_id, msg, launcher=None):
        """Hard patch failure: mark the slot failed and offer to open CC's
        official launcher, which performs CC's own update flow. Guarded against a
        superseded launcher (relaunch) so a stale patcher can't clobber state."""
        from PySide6.QtWidgets import QMessageBox
        slot = self._slots["cc"].get(account_id)
        if slot is None or (launcher is not None and slot.launcher is not launcher):
            return
        self._update_status("cc", account_id, LoginState.FAILED, msg)
        self._prepare_launch_dialog("cc", account_id)   # window up before parenting
        from utils.widgets.launchpad import popups
        if popups.can_ask(self.window()):               # the toon look's popup card
            if not popups.cc_update_failed(self.window(), msg):
                return
        else:
            box = QMessageBox(self.window())
            box.setTextFormat(Qt.PlainText)
            box.setIcon(QMessageBox.Warning)
            box.setWindowTitle("Corporate Clash update failed")
            box.setText("Could not update Corporate Clash automatically.")
            box.setInformativeText(
                f"{msg}\n\nOpen the official Corporate Clash launcher to update?"
            )
            open_btn = box.addButton("Open official launcher", QMessageBox.AcceptRole)
            box.addButton("Cancel", QMessageBox.RejectRole)
            if self._overlay_active():
                box.setWindowFlag(Qt.WindowStaysOnTopHint, True)
            box.exec()
            if box.clickedButton() is not open_btn:
                return
        if self._grandstand_mounted():
            # The box ran a nested event loop. On the flagged path opening
            # the launcher is the same action as the hero's button, so it
            # takes the same guarded boundary — credential blocking cannot be
            # skipped by arriving from here.
            if not self._shutting_down:
                self._on_launcher_clicked("cc")
            return
        if not run_official_cc_launcher(self.settings_manager):
            self.log("[Launch] Could not start the official CC launcher.")

    def _on_login_failed(self, game, account_id, worker, msg):
        slot = self._slots[game].get(account_id)
        if slot is None or slot.worker is not worker:
            return  # stale signal from a superseded/cancelled attempt
        game_label = "TTR" if game == "ttr" else "CC"
        print(f"[Launch] _on_login_failed: game={game} account={account_id[:8]} msg={msg!r}")
        self.log(f"[Launch] {game_label} account {self._position_of(game, account_id)} login failed: {msg}")
        if getattr(worker, "credentials_rejected", False) is True:
            reason = getattr(worker, "rejection_reason", None)
            self._record_login_rejected(
                account_id, True, reason if isinstance(reason, str) else None)
        self._update_status(game, account_id, LoginState.FAILED, msg)
        self._show_failure_dialog(game, account_id, msg)

    def _record_login_rejected(self, account_id, rejected: bool,
                               reason: str | None = None) -> None:
        """Persist (or clear) a rejected sign-in, with the server's message,
        so it survives a restart. Network, queue and launch failures never
        reach here as rejected."""
        setter = getattr(self.cred_manager, "set_login_failed", None)
        if setter is None:
            return
        try:
            if rejected:
                setter(account_id, True, reason)
            else:
                setter(account_id, False)
        except Exception as e:
            print(f"[Launch] could not record login state for {account_id[:8]}: "
                  f"{type(e).__name__}: {e}")

    def _on_launcher_failed(self, game, account_id, launcher, msg):
        slot = self._slots[game].get(account_id)
        if slot is None or slot.launcher is not launcher:
            return  # stale signal from a superseded/cancelled attempt
        game_label = "TTR" if game == "ttr" else "CC"
        self.log(f"[Launch] {game_label} account {self._position_of(game, account_id)} launch failed: {msg}")
        self._update_status(game, account_id, LoginState.FAILED, msg)
        self._show_failure_dialog(game, account_id, msg)

    def _show_failure_dialog(self, game, account_id, msg):
        """Pop a modal warning dialog with the full failure message.

        Called from every terminal failure dispatch site. See spec
        docs/superpowers/specs/2026-05-17-login-failure-dialog-design.md.
        """
        from PySide6.QtWidgets import QMessageBox
        game_label = "Toontown Rewritten" if game == "ttr" else "Corporate Clash"
        self._prepare_launch_dialog(game, account_id)   # window up before parenting
        from utils.widgets.launchpad import popups
        if popups.can_ask(self.window()):               # the toon look's popup card
            # One card per reason: the accounts of a party that fail the
            # same way share it, counted as they land.
            self._login_failed_cards().add(
                game, account_id, self._position_of(game, account_id), msg)
            return
        box = QMessageBox(self.window())
        box.setTextFormat(Qt.PlainText)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle(f"{game_label} login failed")
        box.setText(f"Account {self._position_of(game, account_id)} couldn't sign in.")
        box.setInformativeText(msg)
        box.setStandardButtons(QMessageBox.Ok)
        # In transparent mode the always-on-top overlay would cover a normal
        # dialog; the stay-on-top flag keeps the popup above it, and
        # _prepare_launch_dialog raises + activates it once exec() shows it.
        if self._overlay_active():
            box.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        box.exec()

    def _login_failed_cards(self):
        """The window's login-failed cards (the toon look only)."""
        from utils.widgets.launchpad import popups
        window = self.window()
        on_edit = self._edit_failed_sign_in if self._accounts_router is not None else None
        cards = getattr(self, "_failed_cards", None)
        if cards is None or cards._window is not window or (cards._on_edit is None) != (on_edit is None):
            cards = self._failed_cards = popups.LoginFailedCards(window, on_edit)
        return cards

    def _edit_failed_sign_in(self, account_id) -> None:
        """A login-failed card's "Edit sign-in". The card waited for its
        answer: the account may be gone by now."""
        router = self._accounts_router
        if router is None or self._global_index_of(account_id) is None:
            return
        (getattr(router, "open_fix", None) or router.open_account)(account_id)

    def _on_game_launched(self, game, account_id, launcher, pid):
        slot = self._slots[game].get(account_id)
        if slot is None or slot.launcher is not launcher:
            return  # stale signal from a superseded/cancelled attempt
        # Record the successful launch for the emblem right-click MRU. Single
        # hook -> covers both Launch-tab and emblem-menu launches.
        self._recent_launches.record(account_id)
        # Map this pid to its account so the radial menu can capture the last toon.
        self._toon_bridge.record_launch(pid, game, account_id)
        game_label = "TTR" if game == "ttr" else "CC"
        pos = self._position_of(game, account_id)
        if self.window_manager is None:
            self.log(f"[Launch] {game_label} account {pos} game running (PID {pid})", level="ok")
            self._update_status(game, account_id, LoginState.RUNNING, "Game running")
            return
        self.log(f"[Launch] {game_label} account {pos} process started "
                 f"(PID {pid}); waiting for window")
        # Ensure the shared detector is active even if the Multitoon tab was
        # never opened (its only other caller). Idempotent; nothing disables it.
        self.window_manager.enable_detection()
        # Relaunch into a slot already loading: drop the stale timer first.
        if slot.loading_timer is not None:
            slot.loading_timer.stop()
            slot.loading_timer.deleteLater()
            slot.loading_timer = None
            self._loading_remove(game, account_id)
        # Start of a loading episode -> baseline the windows already present.
        if not self._loading[game]:
            self._window_credit[game] = self.window_manager.count_for_game(game)
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(
            lambda g=game, a=account_id: self._promote_loader(g, a, "timeout")
        )
        slot.loading_timer = timer
        self._loading_add(game, account_id)
        self._update_status(game, account_id, LoginState.LOADING, "")
        timer.start(self.LOADING_WINDOW_TIMEOUT_MS)

    def _promote_loader(self, game, account_id, reason):
        """Flip a loading slot to RUNNING. Consumes one window credit so a later
        phantom window cannot double-promote and a timeout-promoted slot's
        eventual real window is a no-op."""
        slot = self._slots[game].get(account_id)
        if slot is None:
            # The account was deleted/cleared while loading. Drop the orphaned
            # id so _on_windows_changed's promote loop can make progress instead
            # of spinning on a stale entry forever.
            self._loading_remove(game, account_id)
            return
        if account_id not in self._loading[game]:
            return  # already promoted or exited
        if slot.loading_timer is not None:
            slot.loading_timer.stop()
            slot.loading_timer.deleteLater()
            slot.loading_timer = None
        self._loading_remove(game, account_id)
        self._window_credit[game] += 1
        game_label = "TTR" if game == "ttr" else "CC"
        detail = "window detected" if reason == "window" else "window wait timed out"
        self.log(f"[Launch] {game_label} account {self._position_of(game, account_id)} "
                 f"{detail}; marking running")
        self._update_status(game, account_id, LoginState.RUNNING, "Game running")

    def _on_windows_changed(self, _ids):
        """A WindowManager detection pass changed the window set. Promote the
        oldest loading slot of each game for every window beyond the baseline."""
        if self.window_manager is None:
            return
        for game in ("ttr", "cc"):
            while self._loading[game] and (
                self.window_manager.count_for_game(game) - self._window_credit[game] > 0
            ):
                self._promote_loader(game, self._loading[game][0], "window")

    def _on_game_exited(self, game, account_id, launcher, retcode, raw_log=""):
        # Stale-signal guard: a superseded launcher (the slot was relaunched and
        # reassigned) can still be alive and fire game_exited later; ignore it so
        # it can't reset the new launcher's live RUNNING/LOADING state.
        slot = self._slots[game].get(account_id)
        if slot is None or slot.launcher is not launcher:
            return
        # Drop this account's pid<->account bridge entry (radial-menu capture).
        # game_exited carries no pid, so clear by the (game, account_id) value.
        self._toon_bridge.clear_account(game, account_id)
        # If the process exits while still loading, drop its pending timer so it
        # cannot later flip a re-used slot to running. Do NOT touch the window
        # credit -- no window was consumed.
        if slot.loading_timer is not None:
            slot.loading_timer.stop()
            slot.loading_timer.deleteLater()
            slot.loading_timer = None
            self._loading_remove(game, account_id)
        game_label = "TTR" if game == "ttr" else "CC"
        # Ended by our own kill (the card's Quit, a relaunch): a stop, not a
        # crash, whatever the code (Windows ends a killed process with 1).
        stopped = bool(getattr(launcher, "stopped_by_request", lambda: False)())
        self.log(f"[Launch] {game_label} account {self._position_of(game, account_id)} "
                 f"game exited (code {retcode}{', stopped' if stopped else ''})")
        # game crash: status band carries the exit code; no login-failure dialog (post-launch is out of scope)
        if retcode not in (0, -9, -15, None) and not stopped:
            # Pass raw_log as BOTH the band message and the modal raw:
            # the band's summarize_error() heuristics ("not installed" →
            # "Runtime missing", "network" → "Network error", etc.)
            # categorize the failure for the user, and the modal shows
            # the full stderr/stdout tail for diagnosis. When the launcher
            # has no captured log (TTRLauncher uses DEVNULL), fall back
            # to the bare "Failed: code N" string.
            payload = raw_log or f"Failed: code {retcode}"
            self._update_status(game, account_id, LoginState.FAILED,
                                payload, raw=payload)
        else:
            self._update_status(game, account_id, LoginState.IDLE, "")

    def _prompt_2fa(self, game, account_id, banner):
        """Show 2FA input dialog."""
        key = (game, account_id)
        if key in self._pending_2fa:
            return
        self._pending_2fa.add(key)

        game_label = "TTR" if game == "ttr" else "CC"
        self.log(f"[Launch] {game_label} account {self._position_of(game, account_id)} requires 2FA.")
        slot = self._slots[game].get(account_id)
        asker = slot.worker if slot is not None else None
        self._prepare_launch_dialog(game, account_id)
        from utils.widgets.launchpad import popups
        if popups.can_ask(self.window()):               # the toon look's popup card
            name = self._account_display_name(game, account_id)

            def ask() -> None:
                answer = popups.ask_toonguard(self.window(), name, banner or "")
                self._finish_2fa(game, account_id, asker, answer)

            # A code is asked for by the sign-in, not by a click: wait for a
            # popup that is up (another account's code, say) to be answered.
            popups.when_free(self.window(), ask)
            return
        token, ok = QInputDialog.getText(
            self, "Two-Factor Authentication",
            qt_text(f"{banner}\n\nEnter your authenticator code:"),
            QLineEdit.Password,
        )
        self._finish_2fa(game, account_id, asker, token if ok else None)

    def _account_display_name(self, game: str, account_id: str) -> str:
        """The name a question about an account uses: the toon it shows,
        else its label, else its username (as the Accounts sheet's rows)."""
        try:
            shown = self._recent_toons.get(account_id)
        except Exception:  # noqa: BLE001
            shown = None
        if shown is not None and getattr(shown, "toon_name", ""):
            return shown.toon_name
        global_idx = self._global_index_of(account_id)
        acct = self.cred_manager.get_account_metadata(global_idx) \
            if global_idx is not None else None
        if acct is not None and (acct.label or acct.username):
            return acct.label or acct.username
        return f"Account {self._position_of(game, account_id)}"

    def _finish_2fa(self, game, account_id, asker, token) -> None:
        """The answer to a code question: `token` as typed, or None when it
        was cancelled."""
        key = (game, account_id)
        game_label = "TTR" if game == "ttr" else "CC"
        self._pending_2fa.discard(key)
        ok = token is not None
        token = token or ""
        # The question ran a nested event loop. A relaunch meanwhile put a new
        # worker on the slot; on the flagged path the answer belongs to the
        # one that asked, so the newcomer gets neither the token nor a
        # cancellation. The legacy launcher keeps delivering to whichever
        # worker the slot holds, as it always has.
        slot = self._slots[game].get(account_id)
        worker = slot.worker if slot is not None else None
        if self._grandstand_mounted() and worker is not asker:
            self.log(f"[Launch] {game_label} account "
                     f"{self._position_of(game, account_id)} 2FA prompt was "
                     "superseded by a newer launch; answer discarded.")
            return
        if ok and token.strip():
            if worker:
                worker.submit_2fa(token.strip())
        else:
            if worker:
                worker.cancel()
            self._update_status(game, account_id, LoginState.IDLE, "2FA cancelled")

    @Slot(bool)
    def _on_keyring_probe_complete(self, available: bool):
        if available:
            self.cred_manager.run_deferred_v1_migration()
        self._build_ui()
        self._push_credential_state()
        self.refresh_theme()
        self._set_launch_buttons_enabled(True)
        from utils.credentials_manager import _dbg
        _dbg(f"[Credentials] Keyring probe completed: available={available}")
        self._log_keyring_backend_state("post-probe")

    # ── Status updates ─────────────────────────────────────────────────────

    def set_elevated_windows(self, window_ids) -> None:
        """Windows: these game windows run as administrator and this app does
        not (utils/elevation_offer.py). The card of the account each was
        launched for says so while it runs; a game not launched from here has
        no card. Joined window -> its process -> the account it was launched
        as."""
        from utils.elevation_offer import CARD_LINE
        from utils.game_registry import GameRegistry
        now = set()
        for wid in window_ids:
            pid = GameRegistry.pid_for_window(str(wid))
            ga = self._toon_bridge.account_for_pid(pid) if pid else None
            if ga is not None:
                now.add(ga)
        before = getattr(self, "_elevated_accounts", set())
        self._elevated_accounts = now
        gs = getattr(self, "grandstand", None)
        if gs is None:
            return
        for game, aid in before - now:
            gs.set_account_notice(game, aid, "")
        for game, aid in now:
            gs.set_account_notice(game, aid, CARD_LINE)

    def _update_status(self, game, account_id, state, message, raw=None):
        slot = self._slots[game].get(account_id)
        if slot is None:
            return
        if raw is None:
            raw = message if state == LoginState.FAILED else ""
        slot.state, slot.message, slot.raw_error = state, message or "", raw
        # AccountTile expects the same lowercase string used by LoginState's
        # class attributes (idle/logging_in/queued/launching/running/failed/
        # need_2fa).
        tile = self._visible_tiles[game].get(account_id)
        if tile is not None:
            tile.set_state(state, message or "", raw)
        gs = getattr(self, "grandstand", None)
        if gs is not None:
            gs.set_account_state(game, account_id, str(state), message, raw or "")
        self._refresh_activity(game)
        self.launch_states_changed.emit()

    def update_dot_state(self, index: int, state_str: str):
        """Called from multitoon tab - index is the global TTR slot position.

        For now, only TTR slots are updated since CC has no companion API.
        The new AccountTile drives its own running-state pulse; this stamps
        the sync_state onto the slot and, when the slot's launcher is alive
        and the tile is on the visible page, drives the status dot.
        """
        ordered = self._ordered_accounts("ttr")
        if index < 0 or index >= len(ordered):
            return  # out of range (e.g. after a delete) -> ignore safely
        account_id = ordered[index].id
        slot = self._slots["ttr"].get(account_id)
        if slot is None:
            return
        slot.dot_state = state_str

        if slot.launcher and slot.launcher.is_running():
            tile = self._visible_tiles["ttr"].get(account_id)
            if tile is not None:
                self._apply_dot_color(tile, state_str)

    def _apply_dot_color(self, tile, state_str: str) -> None:
        """Paint a tile's status dot for a Multitoon sync state. Shared by
        update_dot_state and the render path (so a flip back to an off-page
        running account re-applies its last dot_state)."""
        dot = getattr(tile, "status_dot", None)
        if dot is None:
            return
        color = {
            "active": "#56c856",
            "idle":   "#888888",
            "warn":   "#E8A838",
            "error":  "#E05252",
        }.get(state_str, "#56c856")
        dot.set_color(color, pulse=(state_str == "active"))

    def _update_queue(self, game, account_id, position, eta):
        slot = self._slots[game].get(account_id)
        if slot is None:
            return
        msg = f"#{position} (~{eta}s)"
        slot.state = LoginState.QUEUED
        # Store the queue detail on the slot so flipping to an off-page queued
        # account rehydrates the position/ETA, not a bare "In queue".
        slot.message = msg
        tile = self._visible_tiles[game].get(account_id)
        if tile is not None:
            tile.set_state(LoginState.QUEUED, msg)
        self.launch_states_changed.emit()

    # ── Theme ──────────────────────────────────────────────────────────────

    def _c(self):
        return get_theme_colors(resolve_theme(self.settings_manager) == "dark")

    def refresh_theme(self):
        c = self._c()
        is_dark = resolve_theme(self.settings_manager) == "dark"

        if self._toon_look:
            # The launcher sits on the window's blue sheet: the tab, its
            # scroll area and body paint nothing. Pieces not yet in the toon
            # look still get the page colour from the QWidget rule.
            self.setStyleSheet(
                f"QWidget {{ background: {c['bg_app']}; color: {c['text_primary']}; }}\n"
                "#launch_tab, #launch_tab_scroll, #launch_tab_viewport,"
                " #launch_tab_body { background: transparent; }")
        else:
            self.setStyleSheet(f"background: {c['bg_app']}; color: {c['text_primary']};")
        self._scroll.setStyleSheet(self._scroll.styleSheet())
        bar = getattr(self._scroll, "_auto_hide_scrollbar", None)
        if bar is not None:
            bar.set_theme(is_dark)
        if self._toon_look:
            self._scroll_widget.setStyleSheet("#launch_tab_body { background: transparent; }")
        else:
            self._scroll_widget.setStyleSheet(f"background: {c['bg_app']};")

        # Propagate the theme dict to every theme-aware child.
        for section in (self.ttr_section, self.cc_section):
            if section is not None and hasattr(section, "apply_theme"):
                section.apply_theme(c)

        grandstand = getattr(self, "grandstand", None)
        if grandstand is not None:
            grandstand.apply_theme(is_dark)

        if self._keyring_banner is not None:
            if hasattr(self._keyring_banner, "apply_theme"):
                self._keyring_banner.apply_theme(c)

        # AccountTile.apply_theme re-runs set_state for non-idle tiles, resetting
        # the status dot to the plain running color. Re-apply any Multitoon
        # dot_state LAST so a theme change (from anywhere) doesn't clobber it.
        for game in ("ttr", "cc"):
            self._reapply_visible_dots(game)

    # ── Logging ────────────────────────────────────────────────────────────

    def log(self, msg, level=None):
        if self.logger:
            self.logger.append_log(msg, level=level)
        else:
            print(msg)

    def shutdown(self):
        self._shutting_down = True
        from utils.credentials_manager import append_probe_log
        self.cred_manager.finish_moves()
        self._probe_job.shutdown(save_message=append_probe_log)
        # Tear down the tab's own transient resources. Deliberately does NOT
        # kill running game launchers: closing the TTMT UI leaves already-running
        # games alive (a multitoon launcher you can close while still playing).
        for timer in self._party_timers:
            timer.stop()
            timer.deleteLater()
        self._party_timers.clear()
        self._party_gate_ok.clear()
        self._party_pending.clear()
        for game in ("ttr", "cc"):
            for slot in self._slots[game].values():
                if slot.loading_timer is not None:
                    slot.loading_timer.stop()
                    slot.loading_timer.deleteLater()
                    slot.loading_timer = None
                if slot.worker is not None:
                    # Cancel + detach an in-flight login (not a running game) so a
                    # request that completes after shutdown fails the
                    # `slot.worker is worker` guard and can't mutate UI / launch.
                    self._disconnect_worker_signals(slot.worker)
                    try:
                        slot.worker.cancel()
                    except Exception:  # noqa: BLE001
                        pass
                    slot.worker = None
            self._loading[game] = []
