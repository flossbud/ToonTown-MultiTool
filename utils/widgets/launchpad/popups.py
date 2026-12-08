"""The launcher window's popups in the toon look: every question and failure
it raises, each on the kit's popup card (utils/toonkit/popup.py).

A caller that is shared with the classic window asks can_ask(parent) first
and keeps its old dialog when that is False:

    if popups.can_ask(self.window()):
        go = popups.confirm_xdotool(self.window())
    else:
        ...the QMessageBox...

Each function waits for the answer, as a dialog's exec() does. The card is
parented to the window, never to a sheet. Copy is the design's where the
design has the popup (demo-modal.js) and where it is true of this app.
"""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QLineEdit, QWidget

from utils import toonkit as tk
from utils.toonkit import look, popup

look.register("popups")

P = popup
ART_STRIPS = 1                      # the sticker the design's popups carry by default
ART_ADVANCED = 5                    # the Advanced page's toon delivers its own questions
GAME_NAMES = {"ttr": "Toontown Rewritten", "cc": "Corporate Clash"}
COPY_BACK_MS = 1500


def can_ask(parent: QWidget | None) -> bool:
    """Whether `parent`'s window shows toon popups."""
    return popup.host_for(parent) is not None


def toast(parent: QWidget | None, text: str) -> None:
    """A short notice at the bottom of `parent`'s window."""
    if parent is None:
        return
    window = parent.window()
    host = popup.host_for(window)
    tk.Toast.show_in(window, text, is_dark=host._dark if host is not None else None)


def when_free(parent: QWidget | None, ask) -> None:
    """Call `ask` now, or once the popup that is up has been answered. For a
    question the app raises on its own (not from a click), which must not be
    lost because the player happens to be answering another."""
    host = popup.host_for(parent)
    if host is None or not host.is_open():
        ask()
        return

    def later(_answer: str) -> None:
        host.finished.disconnect(later)
        QTimer.singleShot(0, lambda: when_free(parent, ask))

    host.finished.connect(later)


# ── Settings ────────────────────────────────────────────────────────────
KEEP_ALIVE_TITLE = "Enable Keep-Alive?"
KEEP_ALIVE_BODY = (
    P.text("Keep-Alive sends key presses to your toon windows while you are not playing."),
    P.risk("Toontown Rewritten and Corporate Clash both prohibit automation tools like this. "
           "Using Keep-Alive, especially in public areas, can lead to warnings, suspension "
           "or permanent termination of your account."),
    P.fine("ToonTown MultiTool is provided as-is and accepts no responsibility for what "
           "happens if you use it."),
)


def ask_keep_alive(parent: QWidget | None) -> bool:
    """The terms-of-service warning. True when the player enables it."""
    return tk.ask(parent, KEEP_ALIVE_TITLE, list(KEEP_ALIVE_BODY),
                  [tk.PopupKey("Cancel", "", default=True),
                   tk.PopupKey("Enable Keep-Alive", "ok", "warn")],
                  tone="danger", sticker="warn") == "ok"


XDOTOOL_TITLE = "Switch to xdotool?"
XDOTOOL_BODY = (
    P.risk("On GNOME Wayland, xdotool triggers repeated Remote Desktop permission prompts "
           "and will likely break input sending."),
    P.text("Xlib is strongly recommended here."),
    P.fine("Switching restarts the input service."),
)


def confirm_xdotool(parent: QWidget | None) -> bool:
    return tk.ask(parent, XDOTOOL_TITLE, list(XDOTOOL_BODY),
                  [tk.PopupKey("Keep Xlib", "", default=True),
                   tk.PopupKey("Switch anyway", "ok", "warn")],
                  art_index=ART_STRIPS) == "ok"


CLEAR_TITLE = "Clear stored credentials?"
CLEAR_BODY = (
    P.text("This deletes every saved Toontown Rewritten and Corporate Clash password from "
           "your system keyring. It can’t be undone."),
    # The design says the accounts stay in the list. Here they do not:
    # clearing takes the accounts with their passwords, and stops any launch.
    P.fine("Your accounts leave the list with them. You will need to add each one again "
           "before launching."),
)
CLEARED_TOAST = "Stored credentials cleared."


def confirm_clear_credentials(parent: QWidget | None) -> bool:
    return tk.ask(parent, CLEAR_TITLE, list(CLEAR_BODY),
                  [tk.PopupKey("Cancel", "", default=True),
                   tk.PopupKey("Clear credentials", "ok", "danger")],
                  art_index=ART_ADVANCED) == "ok"


def confirm_hotkey_move(parent: QWidget | None, chord: str, holder: str) -> bool:
    """`chord` is already another action's: move it here?"""
    return tk.ask(parent, "Hotkey in use",
                  [P.text(f"{chord} is already bound to {holder}."),
                   P.fine("Moving it here leaves that action without a hotkey.")],
                  [tk.PopupKey("Keep it there", "", default=True),
                   tk.PopupKey("Move it here", "ok", "primary")]) == "ok"


def notice(parent: QWidget | None, title: str, body, *, art_index: int = ART_STRIPS) -> None:
    """Something to read, with one key."""
    tk.ask(parent, title, body, [tk.PopupKey("OK", "ok", "primary", default=True)],
           art_index=art_index)


# ── Launching ───────────────────────────────────────────────────────────
def login_failed(parent: QWidget | None, game: str, position: int, message: str,
                 more: int = 0, can_edit: bool = True) -> str:
    """A sign-in that failed. Returns "edit" (open the account's sign-in),
    "ok" or "" (Esc)."""
    body = [P.text(f"Account {position} couldn’t sign in."), P.message(message)]
    if more > 0:
        body.append(P.fine(f"{more} more account{'' if more == 1 else 's'} failed the same way."))
    keys = [tk.PopupKey("Edit sign-in", "edit")] if can_edit else []
    keys.append(tk.PopupKey("OK", "ok", "primary", default=True))
    return tk.ask(parent, f"{GAME_NAMES.get(game, game)} login failed", body, keys)


def cc_update_failed(parent: QWidget | None, message: str) -> bool:
    """True when the player wants the official launcher opened."""
    return tk.ask(parent, "Corporate Clash update failed",
                  [P.text("Could not update Corporate Clash automatically."),
                   P.message(message),
                   P.text("Open the official Corporate Clash launcher to update?")],
                  [tk.PopupKey("Cancel", "", default=True),
                   tk.PopupKey("Open official launcher", "ok", "primary")]) == "ok"


def ask_toonguard(parent: QWidget | None, account_label: str, banner: str = "") -> str | None:
    """The ToonGuard (two-factor) code for `account_label`. Returns what was
    typed, or None when cancelled. `banner` is what the game's server said."""
    field = tk.Field("Code", size="editor")
    field.setEchoMode(QLineEdit.Password)
    field.setAccessibleName("ToonGuard code")
    eye = field.set_trailing("eye", "Show code")

    def flip() -> None:
        hidden = field.echoMode() == QLineEdit.Password
        field.setEchoMode(QLineEdit.Normal if hidden else QLineEdit.Password)
        field.set_trailing("eye_off" if hidden else "eye", "Hide code" if hidden else "Show code")

    eye.clicked.connect(flip)
    body = [P.text(f"{account_label} needs the code from your authenticator to sign in.")]
    if banner and banner.strip():
        body.append(P.fine(banner.strip()))
    body.append(field)
    card = tk.PopupCard("Enter your ToonGuard code", body,
                        [tk.PopupKey("Cancel", ""),
                         tk.PopupKey("Sign in", "ok", "primary", default=True)])
    card.set_first_focus(field)
    field.returnPressed.connect(lambda: card.answer("ok"))
    host = popup.host_for(parent)
    if host is None:
        raise RuntimeError("this window shows no toon popups: check popups.can_ask() first")
    answer = host.exec(card)
    return field.text() if answer == "ok" else None


def launch_error(parent: QWidget | None, account_name: str, game: str, raw_message: str) -> None:
    """What a failed launch said, with a key that copies it."""
    from utils.clipboard import copy_text

    def copy(key) -> None:
        key.setText("Copied" if copy_text(raw_message) else "Copy failed")
        QTimer.singleShot(COPY_BACK_MS, lambda: _reset(key))

    def _reset(key) -> None:
        try:
            key.setText("Copy")
        except RuntimeError:
            pass                                    # the popup is gone

    tk.ask(parent, "Launch failed",
           [P.text(f"{account_name} · {GAME_NAMES.get(game, game.upper())} · "
                   f"{datetime.now():%Y-%m-%d %H:%M}"),
            P.message(raw_message)],
           [tk.PopupKey("Copy", action=copy),
            tk.PopupKey("Close", "ok", "primary", default=True)])


def confirm_delete_account(parent: QWidget | None, name: str) -> bool:
    return tk.confirm(parent, f"Delete {name}?",
                      "Credentials for this account will be removed from this computer. "
                      "This cannot be undone.", "Delete")


def confirm_quit_game(parent: QWidget | None) -> tuple[bool, bool]:
    """(quit, don't ask again)."""
    answer = tk.ask(parent, "Quit this game?",
                    "The running game window will be closed immediately.",
                    [tk.PopupKey("Cancel", "", default=True),
                     tk.PopupKey("Quit, and don’t ask again", "never"),
                     tk.PopupKey("Quit", "ok", "danger")])
    return answer in ("ok", "never"), answer == "never"


# ── The window's own ────────────────────────────────────────────────────
def uipi_elevation(parent: QWidget | None, affected_toons=()) -> str:
    """Windows blocks input to a game that runs as administrator. Returns
    "restart" (restart MultiTool as administrator), "never" (don't ask
    again) or "" (not now)."""
    from utils.widgets import uipi_elevation_dialog as old
    body = [P.text(old._BODY)]
    if affected_toons:
        body.append(P.message("Affected: " + ", ".join(affected_toons)))
    body.append(P.fine(old._REMEDIATION))
    return tk.ask(parent, "Background toons can’t move", body,
                  [tk.PopupKey("Don’t ask again", "never"),
                   tk.PopupKey("Not now", "", default=True),
                   tk.PopupKey("Restart as administrator", "restart", "primary")])


def confirm_install_update(parent: QWidget | None, tag: str) -> bool:
    return tk.ask(parent, "Install update",
                  [P.text(f"Install {tag} now?"),
                   P.fine("The app will close while the installer runs, then reopen "
                          "automatically when the update finishes.")],
                  [tk.PopupKey("Cancel", ""),
                   tk.PopupKey("Install", "ok", "primary", default=True)]) == "ok"


def copy_command(parent: QWidget | None, title: str, command: str, note: str) -> None:
    """A command the player has to run themselves, with a key that copies it."""
    from utils.clipboard import copy_text

    def copy(key) -> None:
        key.setText("Copied" if copy_text(command) else "Copy failed")

    tk.ask(parent, title, [P.text(note), P.message(command)],
           [tk.PopupKey("Copy command", action=copy),
            tk.PopupKey("OK", "ok", "primary", default=True)])


def macos_permissions(parent: QWidget | None, manager, location_ok: bool, *,
                      clt_probe=None, refresh_ms: int = 1000) -> None:
    """The macOS permissions the app needs, each with its state and a key
    that asks for it. The states refresh while the popup is up, because the
    player grants them in System Settings."""
    from utils import macos_clt
    from utils.widgets import macos_permissions_dialog as old
    probe = clt_probe or old.CltProbe()
    body: list = []
    if not location_ok:
        body.append(P.risk(old.MOVE_WARNING))
    body.append(P.text(old.INTRO))
    rows = {}
    for perm in manager.PERMS:
        row = tk.Row(old._LABELS[perm], "…", rule=False)
        key = tk.SoftKey("Grant", "primary", "sheet")
        key.clicked.connect(lambda p=perm: (old.grant(manager, p), refresh()))
        row.set_control(key)
        rows[perm] = (row, key)
        body.append(row)
    clt_row = tk.Row(old.CLT_NAME, old.CLT_HELPER, rule=False)
    clt_key = tk.SoftKey("Install", "plain", "sheet")
    clt_key.clicked.connect(lambda: (macos_clt.open_clt_installer(), refresh()))
    clt_row.set_control(clt_key)
    body.append(clt_row)

    def refresh() -> None:
        for perm, (row, key) in rows.items():
            state = manager.next_action(perm)
            row.set_description(old.status_text(state),
                                tone="ok_text" if state == "granted" else "danger_text")
            key.setText(old.button_text(state))
            key.setEnabled(location_ok and state != "granted")
        present = probe.present()
        clt_row.set_description(
            f"{old.CLT_HELPER} · {'Installed' if present else 'Not installed'}")
        clt_key.setText("Installed" if present else "Install")
        clt_key.setEnabled(not present)

    card = tk.PopupCard("macOS Permissions", body,
                        [tk.PopupKey("Close", "ok", "primary", default=True)])
    timer = QTimer(card)
    timer.setInterval(refresh_ms)
    timer.timeout.connect(refresh)
    refresh()
    timer.start()
    host = popup.host_for(parent)
    if host is None:
        raise RuntimeError("this window shows no toon popups: check popups.can_ask() first")
    host.exec(card)
    timer.stop()
