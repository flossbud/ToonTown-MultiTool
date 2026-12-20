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

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtWidgets import QLineEdit, QWidget

from utils import toonkit as tk
from utils.toonkit import look, popup
from utils.widget_text import qt_text

look.register("popups")

P = popup
ART_STRIPS = 1                      # the sticker the design's popups carry by default
ART_ADVANCED = 5                    # the Advanced page's toon delivers its own questions
GAME_NAMES = {"ttr": "Toontown Rewritten", "cc": "Corporate Clash"}
COPY_BACK_MS = 1500


def can_ask(parent: QWidget | None) -> bool:
    """Whether `parent`'s window shows toon popups."""
    return isinstance(parent, QWidget) and popup.host_for(parent) is not None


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
    host = popup.host_for(parent) if isinstance(parent, QWidget) else None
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
# What clearing leaves (CredentialsManager.clear_passwords); the classic
# window's dialog says the same.
CLEAR_KEEPS = ("Your accounts stay in the list. You will need to enter each password again "
               "before launching.")
CLEAR_BODY = (
    P.text("This deletes every saved Toontown Rewritten and Corporate Clash password from "
           "your system keyring. It can’t be undone."),
    P.fine(CLEAR_KEEPS),
)
CLEARED_TOAST = "Stored credentials cleared."


def confirm_clear_credentials(parent: QWidget | None) -> bool:
    return tk.ask(parent, CLEAR_TITLE, list(CLEAR_BODY),
                  [tk.PopupKey("Cancel", "", default=True),
                   tk.PopupKey("Clear credentials", "ok", "danger")],
                  art_index=ART_ADVANCED) == "ok"


# What a clear or a delete could not do (CredentialsManager.RemovalReport).
NOT_CLEARED_TITLE = "Not everything was cleared"
UNLOCK_KEYRING = "Unlock your keyring and {again}."
LEGACY_FILE_UNREADABLE = ("MultiTool couldn’t read credentials.enc in your settings folder. "
                          "It may still contain old passwords. If you no longer need it, "
                          "you can delete that file by hand.")
LEGACY_FILE_RETRY = ("MultiTool couldn’t update credentials.enc in your settings folder. "
                     "Check access to that file and try again once the login check finishes.")
UNLOCK_VAULT = "Unlock MultiTool and {again}."
KEYRING_RETRY = "Start the keyring service, restart MultiTool and try again."


def confirm_missing_keyring(parent: QWidget, *, forget: bool, clash: bool) -> bool:
    """Only an explicit choice can abandon a login in an absent store."""
    action = "Forget anyway" if forget else "Delete anyway"
    keep = "Keep login" if forget else "Keep account"
    title = action + "?"
    consequence = ("it stays there and may be used again when the keyring returns."
                   if forget else "it stays there, and MultiTool can't remove it later.")
    body = ("MultiTool can't reach a keyring. If a password for this account was saved "
            f"in one earlier, {consequence}")
    if clash:
        body += " The same goes for a saved Clash launcher token."
    if can_ask(parent):
        return tk.ask(parent, title, [P.text(body), P.fine(KEYRING_RETRY)],
                      [tk.PopupKey(keep, "", default=True),
                       tk.PopupKey(action, "ok", "danger")]) == "ok"

    from utils.widgets.confirm_dialog import ConfirmDialog
    dialog = ConfirmDialog(title, body + "\n\n" + KEYRING_RETRY, action, parent=parent)
    dialog.cancel_btn.setText(keep)
    dialog.cancel_btn.setDefault(True)
    dialog.cancel_btn.setFocus()
    return dialog.exec() == dialog.DialogCode.Accepted


def removal_lines(still_saved, not_revoked, *, again: str, vault: bool,
                  blocked_files=(), no_keyring=False) -> list:
    """`still_saved`: (name, why) per account whose entry or login remains;
    `not_revoked`: names whose Corporate Clash sign-out was not confirmed.
    The last line is what to do, when there is anything to do."""
    from utils.credentials_manager import (ACCOUNT_FILE_ERRORS, LINKED_V1, NOT_REMOVED_FILE,
                                           NOT_REMOVED_NO_SERVICE, NOT_REMOVED_STILL_THERE,
                                           NOT_REMOVED_V1)
    lines = []
    file_error = False
    offline = []
    for name, why in still_saved:
        if why == NOT_REMOVED_NO_SERVICE:
            offline.append(name)
        elif why == LINKED_V1:
            lines.append("Another copy of the old password file exists. It may still contain "
                         "passwords. Delete that copy by hand if you no longer need it.")
        elif why == NOT_REMOVED_V1:
            lines.append(LEGACY_FILE_RETRY)
        elif why in ACCOUNT_FILE_ERRORS:
            file_error = True
            lines.append(f"{name} is still in your list: {why}.")
            if why == NOT_REMOVED_FILE:
                lines.append("Check accounts.json in your settings folder.")
            else:
                lines.extend(f"Check the recovery file {filename}." for filename in blocked_files)
        elif why == NOT_REMOVED_STILL_THERE:
            lines.append(f"{name}: still saved, {why}.")
        else:
            lines.append(f"Login removal for {name} could not be confirmed because {why}.")
    if offline:
        lines.append("MultiTool can't reach a keyring. If a password or launcher token "
                     f"for {', '.join(offline)} was saved in one earlier, it stays there.")
    if not_revoked:
        lines.append("Corporate Clash did not confirm the sign-out of "
                     + ", ".join(not_revoked) + ".")
    if file_error:
        confirmed = "" if no_keyring else "This account has no saved login. "
        lines.append(f"{confirmed}Check access to the settings folder and {again}.")
    elif offline:
        lines.append(KEYRING_RETRY)
    elif any(why not in (NOT_REMOVED_V1, LINKED_V1) for _, why in still_saved):
        lines.append((UNLOCK_VAULT if vault else UNLOCK_KEYRING).format(again=again))
    return lines


def removal_body(still_saved, not_revoked, *, again: str, vault: bool,
                  blocked_files=(), no_keyring=False) -> list:
    lines = removal_lines(still_saved, not_revoked, again=again, vault=vault,
                          blocked_files=blocked_files, no_keyring=no_keyring)
    if still_saved:
        return [P.text(line) for line in lines[:-1]] + [P.fine(lines[-1])]
    return [P.text(line) for line in lines]


def unreadable_v1(parent: QWidget) -> None:
    title = "Old login file could not be read"
    if can_ask(parent):
        notice(parent, title, [P.text(LEGACY_FILE_UNREADABLE)])
    else:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.warning(parent, title, qt_text(LEGACY_FILE_UNREADABLE))


def not_forgotten(parent: QWidget | None, reason: str) -> None:
    from utils.credentials_manager import NOT_REMOVED_VAULT
    title = "Login was not removed"
    lines = removal_lines([("this account", reason)], [], again="try again",
                          vault=reason == NOT_REMOVED_VAULT)
    if can_ask(parent):
        notice(parent, title, [P.text(line) for line in lines])
    else:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.warning(parent, title, qt_text("\n".join(lines)))


def clear_warning_title(still_saved, not_revoked) -> str:
    from utils.credentials_manager import NOT_REMOVED_NO_SERVICE
    if not not_revoked and still_saved and all(why == NOT_REMOVED_NO_SERVICE for _, why in still_saved):
        return "Keyring unavailable"
    return NOT_CLEARED_TITLE


def not_cleared(parent: QWidget | None, still_saved, not_revoked, *, vault: bool = False) -> None:
    notice(parent, clear_warning_title(still_saved, not_revoked),
           removal_body(still_saved, not_revoked, again="clear again", vault=vault),
           art_index=ART_ADVANCED)


def not_deleted(parent: QWidget | None, name: str, still_saved, not_revoked,
                *, vault: bool = False, blocked_files=(), no_keyring=False) -> None:
    """The account stayed because its login or entry could not be removed. Or it went and
    Corporate Clash did not confirm its sign-out (`still_saved` empty)."""
    title = f"{name} was not deleted" if still_saved else "Sign-out not confirmed"
    notice(parent, title,
           removal_body(still_saved, not_revoked, again="delete it again", vault=vault,
                        blocked_files=blocked_files, no_keyring=no_keyring))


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
def login_failed_body(position: int, message: str, more: int = 0) -> list:
    """Account N, the server's words, and how many more failed the same way."""
    body = [P.text(f"Account {position} couldn’t sign in."), P.message(message)]
    if more > 0:
        body.append(P.fine(f"{more} more account{'' if more == 1 else 's'} failed the same way."))
    return body


def login_failed_card(game: str, position: int, message: str, more: int = 0,
                      can_edit: bool = True) -> tk.PopupCard:
    """The card for a sign-in that failed. Its keys answer "edit" (open the
    account's sign-in) and "ok"; Esc answers ""."""
    keys = [tk.PopupKey("Edit sign-in", "edit")] if can_edit else []
    keys.append(tk.PopupKey("OK", "ok", "primary", default=True))
    return tk.PopupCard(f"{GAME_NAMES.get(game, game)} login failed",
                        login_failed_body(position, message, more), keys)


class _FailedBatch:
    """The accounts of one game that failed with one message, under one card."""

    def __init__(self, game: str, account_id: str, position: int, message: str):
        self.game, self.account_id = game, account_id
        self.position, self.message = position, message
        self.more = 0
        self.card: tk.PopupCard | None = None


class LoginFailedCards:
    """The toon window's login-failed cards: one per reason, not one per
    account.

    While a card is up, or waiting for another popup to be answered, a
    further failure of the same game with the same message joins it, and
    the card's fine print counts the others as they land. A failure with
    another message gets its own card once the one before it is answered.
    A batch ends when its card is answered: nothing is gathered across
    that. "Edit sign-in" is for the first account of the batch.

    `on_edit(account_id)` opens that account's sign-in; None leaves the
    key out."""

    def __init__(self, window: QWidget, on_edit=None):
        self._window = window
        self._on_edit = on_edit
        self._batches: list[_FailedBatch] = []
        self._waiting = False

    def add(self, game: str, account_id: str, position: int, message: str) -> None:
        host = popup.host_for(self._window)
        for batch in self._batches:
            answered = batch.card is not None and (host is None or host.current() is not batch.card)
            if answered or batch.game != game or batch.message != message:
                continue
            batch.more += 1
            if batch.card is not None:
                batch.card.set_body(login_failed_body(batch.position, message, batch.more))
            return
        self._batches.append(_FailedBatch(game, account_id, position, message))
        self._show_next()

    def waiting(self) -> list[tuple[str, str, int]]:
        """(game, message, more) of every batch not yet answered, the one up first."""
        return [(b.game, b.message, b.more) for b in self._batches]

    def _show_next(self) -> None:
        if not self._batches or self._batches[0].card is not None:
            return
        host = popup.host_for(self._window)
        if host is None:
            self._batches.clear()
            return
        if host.is_open():
            if not self._waiting:
                self._waiting = True

                def later(_answer: str) -> None:
                    host.finished.disconnect(later)
                    self._waiting = False
                    QTimer.singleShot(0, self._show_next)

                host.finished.connect(later)
            return
        batch = self._batches[0]
        batch.card = login_failed_card(batch.game, batch.position, batch.message,
                                       batch.more, can_edit=self._on_edit is not None)
        host.open(batch.card, lambda answer, b=batch: self._answered(b, answer),
                  art_index=ART_STRIPS)

    def _answered(self, batch: _FailedBatch, answer: str) -> None:
        if batch in self._batches:
            self._batches.remove(batch)
        if answer == "edit" and self._on_edit is not None:
            self._on_edit(batch.account_id)
        QTimer.singleShot(0, self._show_next)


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
def uipi_elevation(parent: QWidget | None, can_restart: bool = True, *, line=None) -> str:
    """A game runs as administrator (utils/elevation_offer.py). Returns
    "restart" (restart MultiTool as administrator) or "" (not now / OK).
    An account that cannot restart as itself gets OK only."""
    from utils import elevation_offer as offer
    if can_restart:
        keys = [tk.PopupKey(offer.NOT_NOW, "", default=True),
                tk.PopupKey(offer.RESTART, "restart", "primary")]
    else:
        keys = [tk.PopupKey(offer.OK, "", default=True)]
    return tk.ask(parent, offer.TITLE, [P.text(line or offer.LINE)], keys) or ""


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


LIST_ROOM = 330                     # what a popup's title, copy, keys and margins take
LIST_MIN, LIST_MAX = 150, 360       # a list of choices scrolls past this height
ART_GAMES = 3                       # the Games page's toon asks about game installs


def _pick_from(parent: QWidget | None, title: str, intro: str, items: list[tuple[str, str, str]],
               value: str, confirm_text, *, disabled=(), art_index: int = ART_GAMES) -> str | None:
    """A popup with a one-column list of choices (value, title, description)
    under one line of copy, Cancel and a primary key. `confirm_text(value)`
    names the primary key for the choice that is on; it is dimmed while none
    is. A double click takes a choice at once. Returns the value, or None."""
    host = popup.host_for(parent)
    if host is None:
        raise RuntimeError("this window shows no toon popups: check popups.can_ask() first")
    picker = tk.OptionPicker(items, value, columns=1)
    for v in disabled:
        picker.set_option_enabled(v, False)
    box = tk.ScrollBox(picker, max(LIST_MIN, min(LIST_MAX, host.height() - LIST_ROOM)))
    card = tk.PopupCard(title, [P.text(intro), box],
                        [tk.PopupKey("Cancel", ""),
                         tk.PopupKey(confirm_text(picker.value()), "ok", "primary", default=True)])
    card.picker, card.list_box = picker, box           # for tests and renders
    ok = card.key("ok")

    def follow(_value: str = "") -> None:
        ok.setText(confirm_text(picker.value()))
        ok.setEnabled(bool(picker.value()))

    def take(_value: str) -> None:
        follow()
        card.answer("ok")

    picker.value_changed.connect(follow)
    picker.activated.connect(take)
    follow()
    if picker.value():
        on = picker.keys()[[v for v, _t, _d in items].index(picker.value())]
        QTimer.singleShot(0, on, lambda: box.ensure_visible(on))
    else:
        first = next((k for k in picker.keys() if k.isEnabled()), None)
        card.set_first_focus(first)
    answer = host.exec(card, art_index=art_index)
    return picker.value() if answer == "ok" and picker.value() else None


def pick_cc_install(parent: QWidget | None, installs, active_signature: str | None = None):
    """Which Corporate Clash install to use: the WineInstall picked, or None.
    The rules are CCInstallPickerDialog's (the classic window's picker): an
    install gone from disk is left out unless it is the one in use, which
    is listed but cannot be picked; the one in use starts picked."""
    from utils.widgets import cc_install_picker as rules
    active = active_signature or None
    rows = rules.listed(installs, active)
    by_value = {str(i): inst for i, (inst, _a, _s) in enumerate(rows)}
    items, disabled, value = [], [], ""
    for i, (inst, is_active, is_stale) in enumerate(rows):
        where = rules._short_path(inst.exe_path)
        if is_stale:
            where += " · No longer on disk"
            disabled.append(str(i))
        elif is_active:
            where += " · In use now"
            value = value or str(i)
        items.append((str(i), inst.display_name, where))

    def confirm_text(v: str) -> str:
        return rules.confirm_text(by_value.get(v), active)

    picked = _pick_from(parent, rules.TITLE, rules.INTRO, items, value, confirm_text,
                        disabled=disabled)
    return by_value.get(picked) if picked is not None else None


def pick_cc_compat(parent: QWidget | None, tools, current_override: str,
                   steam_default_display: str) -> str | None:
    """Which Proton build launches Corporate Clash through Steam: "" for
    Steam's own selection, a build's proton_dir, or None when cancelled (as
    CCCompatPickerDialog.chosen_override())."""
    from utils.widgets import cc_compat_picker as rules
    kinds = {"USER": "Added by you", "OFFICIAL": "From Steam"}
    items = [("0", rules.AUTO_NAME, rules.auto_sub(steam_default_display))]
    for i, tool in enumerate(tools, start=1):
        tag = rules.source_tag(tool.source)
        items.append((str(i), tool.nickname, kinds.get(tag, tag.title())))
    picked = _pick_from(parent, rules.TITLE, rules.INTRO, items,
                        str(rules.initial_index(tools, current_override)), lambda _v: "Save")
    if picked is None:
        return None
    index = int(picked)
    return "" if index == 0 else tools[index - 1].proton_dir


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


ONBOARDING_SHOWN = "macos_permissions_onboarding_shown"


def macos_permissions_due(settings, manager) -> bool:
    """The start-up permissions question is due on the first run, and on any
    later run while a grant is still missing (it nags until granted)."""
    return not settings.get(ONBOARDING_SHOWN, False) or not manager.all_granted()


def offer_macos_permissions(window: QWidget, manager, location_ok: bool, settings) -> str:
    """The start-up permissions question (macOS), when due; main calls it
    after the window is shown. A window with toon popups asks it as the
    card, a turn later and only while the window is up: after the extras
    chooser and its setup steps, and behind any popup being answered
    (when_free). The classic window shows its dialog, not blocking, as
    before. ONBOARDING_SHOWN is set when the question is put. Returns
    "card" (asked or waiting to be), "dialog", or "" (not due)."""
    if not macos_permissions_due(settings, manager):
        return ""
    if not can_ask(window):
        from utils.widgets.macos_permissions_dialog import MacOSPermissionsDialog
        dialog = MacOSPermissionsDialog(manager, location_ok=location_ok, parent=window)
        dialog.show()
        settings.set(ONBOARDING_SHOWN, True)
        print("[Permissions] start-up question: the dialog (classic window)", flush=True)
        return "dialog"

    def ask() -> None:
        if not window.isVisible():          # hidden or closing meanwhile: wait
            _once_shown(window, soon)
            return
        settings.set(ONBOARDING_SHOWN, True)
        print("[Permissions] start-up question: the card", flush=True)
        macos_permissions(window, manager, location_ok)

    def when_up() -> None:
        if not window.isVisible():
            _once_shown(window, soon)
            return
        extras = getattr(window, "extras", None)
        if extras is not None and extras.active():
            def after() -> None:
                extras.finished.disconnect(after)
                soon()
            extras.finished.connect(after)
            return
        when_free(window, ask)

    def soon() -> None:
        QTimer.singleShot(0, window, when_up)

    _once_shown(window, soon)
    return "card"


class _ShownOnce(QObject):
    """Runs `fn` the first time `widget` is shown, then goes (a filter on
    that widget alone, never on the application)."""

    def __init__(self, widget: QWidget, fn) -> None:
        super().__init__(widget)
        self._fn = fn
        widget.installEventFilter(self)

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Show and self._fn is not None:
            fn, self._fn = self._fn, None
            obj.removeEventFilter(self)
            self.deleteLater()
            fn()
        return False


def _once_shown(widget: QWidget, fn) -> None:
    if widget.isVisible():
        fn()
    else:
        _ShownOnce(widget, fn)
