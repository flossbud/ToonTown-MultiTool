"""The Accounts sheet in the toon look (toon redesign handoff, "Accounts
sheet"; demo-ui.js RA() and demo-sheets.css .k-row / .k-edit / .a-*).

One page per game behind the TTR / CC tabs: the game's name on the plate,
"Toons launch top to bottom. Drag a row to change the order.", the count,
then a row per account (grip, launch number, the toon's disc, name and
username, status, then the gear, pencil and trash keys), "+ Add account"
and the footnote. The gear opens the account's editor under its row: label,
username, password with its eye, the account's toons, and a foot with the
"Save password" switch and Done. Everything today's one-account page did
lives in that editor (the B3 mapping note): the failed sign-in's words,
Fix login, Forget password, the launch login, the toon the card shows.

Reads and writes go through an AccountsBackend, as the classic sheet's do;
this module keeps only what is on screen. The order is the launcher's one
order (reorder_accounts): the shelf, the crew and Play follow it.

The window calls the same routes as on the classic sheet: show_list,
open_account, open_fix_login, open_add_form, open_launch_login,
launch_login_account, cancel_launch_login, and listens to
launch_login_finished(account_id, launched).
"""
from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from utils import toonkit as tk
from utils.asset_paths import asset_path
from utils.toon_customization_resolve import resolve_pose
from utils.toonkit import look
from utils.toonkit import tokens as T
from utils.widgets.launchpad import accounts_model as m

look.register("accounts")

TITLE = "Accounts"
PAGE_COPY = "Toons launch top to bottom. Drag a row to change the order."
NOTE = "The pencil changes a toon’s backdrop and pose. The gear edits the sign-in."
EMPTY_TITLE = "No {game} accounts yet"
EMPTY_BODY = "Add one to see its toons on the launcher."
ADD_TEXT = "Add account"
FULL_TOOLTIP = f"{m.MAX_ACCOUNTS_PER_GAME} accounts is the most a game can hold"
DROPPED_TOAST = "An account without a username was not added."
NO_USERNAME = "no username yet"

FOOT_SAVED = "Saved as you type. Passwords are kept in your system keyring."
FOOT_ONCE_LAUNCH = "The password is used for this launch and not saved."
FOOT_ONCE = "The password is not saved. You will be asked for it at launch."
FOOT_NO_KEYRING = m.KEYRING_UNAVAILABLE
FOOT_SAVED_LAUNCH = "The password is kept in your system keyring."
LAUNCH_PROMPT = "Enter the password to launch {name}."
NEW_ACCOUNT = "New account"
SAVE_PASSWORD = "Save password"
SAVED_PLACEHOLDER = "Saved · type a new one to replace it"
FAILED_LINE = "The last sign-in was rejected."
FORGET = "Forget password"
FORGET_ASK = "Forget the saved password?"
REMOVE_TITLE = "Remove this account?"
REMOVE_BODY = m.REMOVE_DETAIL
TOONS_LABEL = "Toons"
TOONS_HELP = "Click a toon to show it on this account’s card."

GAME_LOGO = {"ttr": "ttr.png", "cc": "cc.png"}
ACCENT = "#0070f0"                  # --k: the numbers and the editor
RUN_TEXT = QColor("#157a36")
RUN_TEXT_DARK = QColor("#6fe08a")
RUN_DOT = QColor("#22b455")

# .k-row
ROW_PAD = 10
RULE = 2
GAP = 10
GRIP = 16
NUM = 34
DISC = 40
KEY = 34
NAME_PX = 16
USER_PX = 11
STATUS_PX = 11.5
ROW_H = RULE + ROW_PAD + DISC + ROW_PAD
# .k-edit and .a-f
PANEL_TOP = 2
PANEL_BOTTOM = 14
FIELD_H = 38
FIELD_R = 11
FIELD_GAP_X = 14
FIELD_GAP_Y = 12
CAPTION_PX = 10.5
CAPTION_H = 13
CAPTION_GAP = 5
ERROR_PX = 11.5
FORGET_ROW_H = 31                   # the password's caption line, with Forget on its right
TOON_PICK = 44
TOON_PICK_GAP = 8
# .k-new, .s-note, .a-empty
ADD_H = 44
ADD_TOP = 4
ADD_BOTTOM = 14
EMPTY_PAD = (30, 22)

DRAG_THRESHOLD = 6
MS_SLIDE = 200
TYPE_DELAY_MS = 300                 # a label or username is written this long after typing


def _field(placeholder: str, parent: QWidget):
    return tk.Field(placeholder, size="editor", parent=parent)


def _confirm(parent: QWidget, title: str, body: str, yes: str, on_yes: Callable[[], None]) -> None:
    """Ask before something that cannot be undone: the kit popup (Cancel the
    default, `yes` in the danger tone) where the window shows toon popups,
    else today's question dialog."""
    if tk.popup.host_for(parent) is not None:
        if tk.confirm(parent, title, body, yes):
            on_yes()
        return
    from utils.widgets.confirm_dialog import ConfirmDialog
    dialog = ConfirmDialog(title=title, body=body, confirm_label=yes, parent=parent.window())
    if dialog.exec() == dialog.DialogCode.Accepted:
        on_yes()


# ── pictures ────────────────────────────────────────────────────────────────

def _race_art(toon) -> Optional[QPixmap]:
    """A Corporate Clash toon's race icon."""
    if toon is None:
        return None
    try:
        from utils import cc_race_assets
        stem = cc_race_assets.asset_stem_for_species(toon.species)
        return cc_race_assets.load_race_pixmap(stem) if stem else None
    except Exception:  # noqa: BLE001 (a picture never stops the sheet)
        return None


def paint_disc(p: QPainter, rect: QRectF, toon, look_entry: dict, t, ring: QColor,
               ring_w: float = 2.0) -> None:
    """.a-disc: the toon's backdrop and pattern (at 40 %) in a circle, its
    saved pose over it, a 2 px ring; with no toon a dashed empty circle."""
    from utils.widgets.grandstand.look_paint import paint_look_panel
    if toon is None:
        tk.paint.dashed_outline(p, rect.adjusted(1, 1, -1, -1), rect.width() / 2 - 1, ring)
        return
    art = None
    if toon.game == "ttr" and toon.dna:
        from utils.toon_renders import ToonRenders
        hit = ToonRenders.instance().pixmap_for(toon.game, toon.name,
                                                resolve_pose(look_entry or {}))
        art = hit[0] if hit is not None else None
    else:
        art = _race_art(toon)
    accent = QColor(toon.accent or m.GAME_COLORS.get(toon.game, m.IDENTITY))
    fallback = T.mix(QColor("#ffffff"), accent, 0.30)
    paint_look_panel(p, rect, rect.width() / 2, look_entry or {}, fill_fallback=fallback,
                     art=art, art_rect=QRectF(rect), pattern_opacity=0.4)
    p.save()
    p.setBrush(Qt.NoBrush)
    from PySide6.QtGui import QPen
    p.setPen(QPen(ring, ring_w))
    p.drawEllipse(rect.adjusted(ring_w / 2, ring_w / 2, -ring_w / 2, -ring_w / 2))
    p.restore()


def _renders_landed(widget: QWidget) -> None:
    """Repaint `widget` when a render lands (the disc asked for it)."""
    try:
        from utils.toon_renders import ToonRenders
        ToonRenders.instance().render_landed.connect(lambda *_a, w=widget: w.update())
    except Exception:  # noqa: BLE001
        pass


# ── a row's own moves (rowNew, rowOut) ───────────────────────────────────────

ROW_NEW_DY = -12.0
ROW_OUT_DX = 24.0
ROW_SCALE = 0.96


def row_new(row: QWidget) -> bool:
    """rowNew: a new row drops in from 12 px up at 96 %, fading in."""
    from utils.widgets.grandstand.toon import motion as fx
    curve = T.ease_plate()

    def frame(layer, _v, t):
        eased = curve.valueForProgress(t)
        layer.alpha = min(1.0, max(0.0, t * 1.6))
        layer.dy = ROW_NEW_DY * (1.0 - eased)
        layer.sx = layer.sy = ROW_SCALE + (1.0 - ROW_SCALE) * eased

    return fx.play(row, "row", T.MS_ROW_NEW, None, None, frame)


def row_out(row: QWidget, on_done: Callable[[], None]) -> None:
    """rowOut: the row slides 24 px right to 96 % and fades, then on_done.
    At once under reduced motion."""
    from utils.widgets.grandstand.toon import motion as fx
    curve = T.ease_css_in()
    row.setEnabled(False)

    def frame(layer, _v, t):
        eased = curve.valueForProgress(t)
        layer.alpha = 1.0 - eased
        layer.dx = ROW_OUT_DX * eased
        layer.sx = layer.sy = 1.0 - (1.0 - ROW_SCALE) * eased

    if not fx.play(row, "row", T.MS_ROW_OUT, None, None, frame, on_done=on_done):
        on_done()


# ── the row ─────────────────────────────────────────────────────────────────

class AccountRow(tk.ToonWidget):
    """.k-row: grip, launch number, disc, name and username, status, then
    gear (edit sign-in), pencil (backdrop and pose) and trash keys."""

    edit_clicked = Signal(str)
    look_clicked = Signal(str)
    remove_clicked = Signal(str)
    move_requested = Signal(str, int)            # Alt + Up / Down

    def __init__(self, account, look_entry: dict | None, number: int, parent=None,
                 is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self.account = account
        self.look_entry = dict(look_entry or {})
        self._open = False
        self.num = tk.NumKey(number, ACCENT, parent=self, is_dark=is_dark)
        self.gear = tk.IconKey("gear", tooltip="Edit sign-in", parent=self)
        self.pencil = tk.IconKey("pencil", tooltip="Change backdrop and pose", parent=self)
        self.trash = tk.IconKey("trash", danger_hover=True, tooltip="Remove account",
                                parent=self)
        self.gear.clicked.connect(lambda: self.edit_clicked.emit(self.account_id()))
        self.pencil.clicked.connect(lambda: self.look_clicked.emit(self.account_id()))
        self.trash.clicked.connect(lambda: self.remove_clicked.emit(self.account_id()))
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.OpenHandCursor)
        self.setSizePolicy(self.sizePolicy().horizontalPolicy(),
                           self.sizePolicy().verticalPolicy())
        _renders_landed(self)
        self.set_account(account, look_entry)

    # ── content ─────────────────────────────────────────────────────────
    def account_id(self) -> str:
        return self.account.id

    def set_account(self, account, look_entry: dict | None) -> None:
        self.account = account
        self.look_entry = dict(look_entry or {})
        name = self.title()
        has_toon = account.primary is not None
        self.pencil.setEnabled(has_toon)
        self.pencil.setToolTip("Change backdrop and pose" if has_toon
                               else "Play once to discover a toon")
        self.trash.setEnabled(not account.running)
        self.trash.setToolTip("Stop the game before removing" if account.running
                              else "Remove account")
        self.gear.setAccessibleName(f"Edit sign-in for {name}")
        self.trash.setAccessibleName(f"Remove {name}")
        self.setAccessibleName(f"{name}, launches number {self.number()}")
        failed = account.login == m.LOGIN_FAILED and not account.running
        set_tone = getattr(self.gear, "set_tone", None)
        if set_tone is not None:
            set_tone("warn" if failed else "plain")
        self.update()

    def is_draft(self) -> bool:
        return self.account.id.startswith("draft:")

    def title(self) -> str:
        """The account's toon, else its label, else its username (the
        mock's nameOf)."""
        primary = self.account.primary
        if primary is not None and not self.is_draft():
            return primary.name
        return self.account.title or NEW_ACCOUNT

    def set_number(self, n: int, pop: bool = False) -> None:
        if self.number() != n:
            self.num.set_number(n)
            if pop:
                self.num.pop()

    def number(self) -> int:
        getter = getattr(self.num, "number", None)
        return int(getter()) if getter is not None else 0

    def set_open(self, open_: bool) -> None:
        self._open = bool(open_)
        self.gear.set_on(self._open)

    def is_open(self) -> bool:
        return self._open

    def status(self) -> tuple[str, str]:
        """(text, tone): Running, a failed sign-in, or no saved password."""
        a = self.account
        if self.is_draft():
            return "", ""
        if a.running:
            return "Running", "run"
        if a.login == m.LOGIN_FAILED:
            return "Sign-in failed", "bad"
        if a.login == m.LOGIN_NONE:
            return "No password", "quiet"
        return "", ""

    # ── geometry ────────────────────────────────────────────────────────
    def height_for(self, _width: int) -> int:
        return ROW_H

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(480, ROW_H)

    def _centre(self) -> float:
        return RULE + ROW_PAD + DISC / 2

    def _status_width(self) -> int:
        text, _tone = self.status()
        if not text:
            return 0
        lead = 12 if self.account.running else 0
        return lead + round(tk.paint.text_width(text, tk.fonts.ui(STATUS_PX, 700))) + GAP

    def _text_rect(self) -> QRectF:
        left = GRIP + GAP + NUM + GAP + DISC + GAP
        right = self.width() - 3 * KEY - 2 * GAP - GAP - self._status_width()
        return QRectF(left, RULE + ROW_PAD, max(0, right - left), DISC)

    def disc_rect(self) -> QRectF:
        return QRectF(GRIP + GAP + NUM + GAP, RULE + ROW_PAD, DISC, DISC)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._place()

    def _place(self) -> None:
        cy = self._centre()
        self.num.move(GRIP + GAP, round(cy - NUM / 2))
        x = self.width()
        for key in (self.trash, self.pencil, self.gear):
            hint = key.sizeHint()
            x -= hint.width()
            key.setGeometry(x, round(cy - KEY / 2), hint.width(), hint.height())
            x -= GAP

    # ── input ───────────────────────────────────────────────────────────
    def keyPressEvent(self, e) -> None:
        tk.FocusRing.keyboard_used()
        if e.modifiers() & Qt.AltModifier and e.key() in (Qt.Key_Up, Qt.Key_Down):
            self.move_requested.emit(self.account_id(), -1 if e.key() == Qt.Key_Up else 1)
            e.accept()
            return
        super().keyPressEvent(e)

    def focusInEvent(self, e) -> None:
        super().focusInEvent(e)
        tk.FocusRing.focus_in(self, e.reason())

    def focusOutEvent(self, e) -> None:
        super().focusOutEvent(e)
        tk.FocusRing.focus_out(self)

    def focus_shape(self):
        return QRectF(0, RULE + 4, self.width(), ROW_H - RULE - 8), 12

    # ── paint ───────────────────────────────────────────────────────────
    def paintEvent(self, _e) -> None:
        t = self.t
        p = self.painter()
        tk.paint.dashed_rule(p, 0, self.width(), RULE / 2, t.ln, width=RULE)
        cy = self._centre()
        grip = t.tx2 if t.is_dark else t.offd
        tk.icons.paint(p, "grip", QRectF(0, cy - GRIP / 2, GRIP, GRIP), grip)
        ring = t.edge if t.is_dark else t.kbd
        paint_disc(p, self.disc_rect(), self.account.primary, self.look_entry, t, ring)
        text = self._text_rect()
        name = self.title()
        tk.paint.text_line(p, QRectF(text.x(), text.y(), text.width(), 20), name,
                           tk.fonts.display(NAME_PX, 600), t.tx)
        tk.paint.text_line(p, QRectF(text.x(), text.y() + 21, text.width(), 15),
                           self.account.username or NO_USERNAME,
                           tk.fonts.mono(USER_PX), t.tx2)
        label, tone = self.status()
        if label:
            font = tk.fonts.ui(STATUS_PX, 700)
            right = self.width() - 3 * KEY - 2 * GAP - GAP
            width = tk.paint.text_width(label, font)
            x = right - width
            colour = {"run": RUN_TEXT_DARK if t.is_dark else RUN_TEXT,
                      "bad": t.danger_text}.get(tone, t.tx2)
            if tone == "run":
                p.setPen(Qt.NoPen)
                p.setBrush(RUN_DOT)
                p.drawEllipse(QRectF(x - 12, cy - 3.5, 7, 7))
            tk.paint.text_line(p, QRectF(x, cy - 9, width + 1, 18), label, font, colour,
                               elide=False)
        p.end()


# ── the editor ──────────────────────────────────────────────────────────────

class _ToonPick(tk.ToonWidget):
    """One toon in the editor's strip: its disc; the ring and a star on the
    one the account's card shows. Click (or Space) picks it."""

    clicked = Signal(str)

    def __init__(self, toon, look_entry: dict, shown: bool, tooltip: str, parent=None):
        super().__init__(parent)
        self.toon = toon
        self.look_entry = dict(look_entry or {})
        self.shown = bool(shown)
        self._hover = False
        self.setFixedSize(TOON_PICK, TOON_PICK)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tooltip)
        self.setAccessibleName(toon.name + (" (shown on the card)" if shown else ""))
        _renders_landed(self)

    def enterEvent(self, e) -> None:
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit(self.toon.name)

    def keyPressEvent(self, e) -> None:
        tk.FocusRing.keyboard_used()
        if e.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            self.clicked.emit(self.toon.name)
            return
        super().keyPressEvent(e)

    def focusInEvent(self, e) -> None:
        super().focusInEvent(e)
        tk.FocusRing.focus_in(self, e.reason())

    def focusOutEvent(self, e) -> None:
        super().focusOutEvent(e)
        tk.FocusRing.focus_out(self)

    def focus_shape(self):
        return QRectF(2, 2, TOON_PICK - 4, TOON_PICK - 4), (TOON_PICK - 4) / 2

    def paintEvent(self, _e) -> None:
        t = self.t
        p = self.painter()
        ring = t.sel if self.shown else (t.edge if t.is_dark else t.kbd)
        width = 3.0 if self.shown else 2.0
        rect = QRectF(3, 3, TOON_PICK - 6, TOON_PICK - 6)
        if self._hover and not self.shown:
            ring = t.tx2
        paint_disc(p, rect, self.toon, self.look_entry, t, ring, width)
        if self.shown:
            tk.icons.paint(p, "star", QRectF(TOON_PICK - 15, 0, 14, 14), QColor("#f5b300"))
        p.end()


class AccountEditor(tk.ToonWidget):
    """The editor's body: the failed sign-in's words, Label and Username,
    Password with its eye, and the account's toons. The foot (switch,
    Forget, Done or Cancel + Launch) is the panel's; the sheet fills it."""

    def __init__(self, parent=None, is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self.failed = ""
        self.banner_tone = "bad"
        self.username_error = ""
        self.password_error = ""
        self.label = _field(m.LABEL_PLACEHOLDER, self)
        self.label.setMaxLength(48)
        self.label.setAccessibleName("Label (optional)")
        self.username = _field("", self)
        self.username.setAccessibleName("Username")
        self.password = _field("", self)
        self.password.setAccessibleName("Password")
        self.password.setEchoMode(self.password.EchoMode.Password)
        self.eye = self.password.set_trailing("eye", "Show password")
        self.eye.setAccessibleName("Show password")
        self.eye.clicked.connect(self.toggle_eye)
        self.forget_key = tk.SoftKey(FORGET, size="jump", parent=self)
        self.forget_key.hide()
        self.picks: list[_ToonPick] = []
        self._toons_note = ""

    # ── content ─────────────────────────────────────────────────────────
    def toggle_eye(self) -> None:
        shown = self.password.echoMode() == self.password.EchoMode.Normal
        self.password.setEchoMode(self.password.EchoMode.Password if shown
                                  else self.password.EchoMode.Normal)
        word = "Show password" if shown else "Hide password"
        self.eye.set_icon("eye" if shown else "eye_off")
        self.eye.set_tooltip(word)
        self.eye.setAccessibleName(word)

    def set_forget_visible(self, visible: bool) -> None:
        if visible != self.forget_key.isVisibleTo(self):
            self.forget_key.setVisible(bool(visible))
            self._changed()

    def _pw_caption_h(self) -> int:
        return FORGET_ROW_H if not self.forget_key.isHidden() else CAPTION_H

    def password_shown(self) -> bool:
        return self.password.echoMode() == self.password.EchoMode.Normal

    def set_failed(self, text: str, tone: str = "bad") -> None:
        """The line over the fields: a failed sign-in's words ("bad", the
        danger text) or the launch question ("ask")."""
        self.failed = text or ""
        self.banner_tone = tone
        self._changed()

    def set_username_error(self, text: str) -> None:
        self.username_error = text or ""
        self.username.set_bad(bool(text))
        self._changed()

    def set_password_error(self, text: str) -> None:
        self.password_error = text or ""
        self.password.set_bad(bool(text))
        self._changed()

    def set_toons(self, toons, shown_name: str | None, looks: dict, note: str,
                  on_pick: Callable[[str], None]) -> None:
        for pick in self.picks:
            pick.hide()
            pick.deleteLater()
        self.picks = []
        self._toons_note = note
        for toon in toons:
            tip = m.toon_line(toon)
            pick = _ToonPick(toon, looks.get(toon.name, {}), toon.name == shown_name, tip,
                             parent=self)
            pick.clicked.connect(on_pick)
            pick.show()
            self.picks.append(pick)
        self._changed()

    def shows_toons(self) -> bool:
        return bool(self.picks) or bool(self._toons_note)

    def _changed(self) -> None:
        self._place()
        self.updateGeometry()
        parent = self.parentWidget()
        while parent is not None:
            relayout = getattr(parent, "relayout", None)
            if relayout is not None:
                relayout()
                break
            parent = parent.parentWidget()
        self.update()

    # ── geometry ────────────────────────────────────────────────────────
    def _wrapped_h(self, text: str, px: float, width: int) -> int:
        if not text:
            return 0
        return tk.paint.Wrapped(text, tk.fonts.ui(px, 700), 1.35).layout(width)

    def height_for(self, width: int) -> int:
        h = 0
        if self.failed:
            h += self._wrapped_h(self.failed, 12, width) + FIELD_GAP_Y
        h += CAPTION_H + CAPTION_GAP + FIELD_H
        if self.username_error:
            h += 4 + 15
        h += FIELD_GAP_Y + self._pw_caption_h() + CAPTION_GAP + FIELD_H
        if self.password_error:
            h += 4 + 15
        if self.shows_toons():
            h += FIELD_GAP_Y + CAPTION_H + CAPTION_GAP
            if self.picks:
                h += TOON_PICK
            if self._toons_note:
                h += (4 if self.picks else 0) + self._wrapped_h(self._toons_note, 11.5, width)
        return h

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._place()

    def _place(self) -> None:
        w = self.width()
        y = 0
        if self.failed:
            y += self._wrapped_h(self.failed, 12, w) + FIELD_GAP_Y
        col = (w - FIELD_GAP_X) // 2
        top = y + CAPTION_H + CAPTION_GAP
        self.label.setGeometry(0, top, col, FIELD_H)
        self.username.setGeometry(w - col, top, col, FIELD_H)
        y = top + FIELD_H + (4 + 15 if self.username_error else 0)
        hint = self.forget_key.sizeHint()
        self.forget_key.setGeometry(w - hint.width(), y + FIELD_GAP_Y, hint.width(), hint.height())
        top = y + FIELD_GAP_Y + self._pw_caption_h() + CAPTION_GAP
        self.password.setGeometry(0, top, w, FIELD_H)
        y = top + FIELD_H + (4 + 15 if self.password_error else 0)
        self._toons_top = y + FIELD_GAP_Y
        x = 0
        for pick in self.picks:
            pick.move(x, self._toons_top + CAPTION_H + CAPTION_GAP)
            x += TOON_PICK + TOON_PICK_GAP

    # ── paint ───────────────────────────────────────────────────────────
    def paintEvent(self, _e) -> None:
        t = self.t
        p = self.painter()
        w = self.width()
        cap = tk.fonts.ui(CAPTION_PX, 700)
        cap.setLetterSpacing(cap.SpacingType.PercentageSpacing, 108)
        err = tk.fonts.ui(ERROR_PX, 700)
        y = 0
        if self.failed:
            wrapped = tk.paint.Wrapped(self.failed, tk.fonts.ui(12, 700), 1.35)
            h = wrapped.layout(w)
            wrapped.draw(p, 0, 0, t.danger_text if self.banner_tone == "bad" else t.tx)
            y = h + FIELD_GAP_Y
        col = (w - FIELD_GAP_X) // 2
        tk.paint.text_line(p, QRectF(0, y, col, CAPTION_H), "LABEL (OPTIONAL)", cap, t.tx2)
        tk.paint.text_line(p, QRectF(w - col, y, col, CAPTION_H), "USERNAME", cap, t.tx2)
        y += CAPTION_H + CAPTION_GAP + FIELD_H
        if self.username_error:
            tk.paint.text_line(p, QRectF(w - col, y + 4, col, 15), self.username_error, err,
                               t.danger_text)
            y += 4 + 15
        y += FIELD_GAP_Y
        row_h = self._pw_caption_h()
        tk.paint.text_line(p, QRectF(0, y + row_h - CAPTION_H, w, CAPTION_H), "PASSWORD", cap,
                           t.tx2)
        y += row_h + CAPTION_GAP + FIELD_H
        if self.password_error:
            tk.paint.text_line(p, QRectF(0, y + 4, w, 15), self.password_error, err,
                               t.danger_text)
            y += 4 + 15
        if self.shows_toons():
            y += FIELD_GAP_Y
            tk.paint.text_line(p, QRectF(0, y, w, CAPTION_H), TOONS_LABEL.upper(), cap, t.tx2)
            y += CAPTION_H + CAPTION_GAP
            if self.picks:
                y += TOON_PICK + 4
            if self._toons_note:
                tk.paint.Wrapped(self._toons_note, tk.fonts.ui(11.5, 700), 1.35).layout(w)
                note = tk.paint.Wrapped(self._toons_note, tk.fonts.ui(11.5, 500), 1.35)
                note.layout(w)
                note.draw(p, 0, y, t.tx2)
        p.end()


# ── a game's list ───────────────────────────────────────────────────────────

class AccountList(tk.ToonWidget):
    """A game's rows, the open editor under its row, "+ Add account" and the
    footnote (or the empty block). Lays itself out; drag a row to reorder."""

    reordered = Signal(str, list)            # game, ids in the new order

    def __init__(self, game: str, parent=None, is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self.game = game
        self.rows: list[AccountRow] = []
        self.panel: QWidget | None = None
        self.panel_row: AccountRow | None = None
        self.add_key = tk.AddKey(ADD_TEXT, height=ADD_H, parent=self)
        self.add_key.setAccessibleName("Add account")
        self.note = tk.Note(NOTE, rule=True, parent=self)
        self._press: tuple | None = None     # (row, start global y, start row y)
        self._drag: AccountRow | None = None
        self._slot = 0
        self._slots: dict = {}                # row -> its y in the current layout
        self._empty = True
        self.setSizePolicy(self.sizePolicy().horizontalPolicy(),
                           self.sizePolicy().verticalPolicy())

    # ── content ─────────────────────────────────────────────────────────
    def set_rows(self, rows: list[AccountRow]) -> None:
        for row in self.rows:
            if row not in rows:
                row.removeEventFilter(self)
        kept = set(self.rows)
        self.rows = list(rows)
        for row in self.rows:
            if row.parentWidget() is not self:
                row.setParent(self)        # (re-parenting hides a row and drops its focus)
            if row not in kept:
                row.installEventFilter(self)
            if row.isHidden():
                row.show()
        self._empty = not self.rows
        self.relayout()

    def set_panel(self, row: AccountRow | None, panel: QWidget | None) -> None:
        self.panel_row = row
        self.panel = panel
        if panel is not None:
            panel.setParent(self)
            panel.show()
        self.relayout()

    def order(self) -> list[str]:
        return [r.account_id() for r in self.rows]

    # ── layout ──────────────────────────────────────────────────────────
    def _panel_h(self, width: int) -> int:
        panel = self.panel
        if panel is None:
            return 0
        getter = getattr(panel, "height_for", None)
        return getter(width) if getter is not None else panel.sizeHint().height()

    def _empty_h(self, width: int) -> int:
        return RULE + EMPTY_PAD[0] + 23 + 3 + 17 + EMPTY_PAD[1]

    def _layout(self, width: int) -> dict:
        """Every piece's y (and the total height) at `width`."""
        y = 0
        out: dict = {"rows": {}}
        if self._empty:
            out["empty"] = y
            y += self._empty_h(width)
        for row in self.rows:
            out["rows"][row] = y
            y += ROW_H
            if row is self.panel_row and self.panel is not None:
                # The widget is the pointer's height taller on top and the
                # lip's at the bottom: the pointer stands in the row's
                # padding, the lip in the margin under it (.k-edit).
                out["panel"] = y + PANEL_TOP - T.EDIT_POINTER_H
                y += PANEL_TOP + self._panel_h(width) - T.EDIT_POINTER_H \
                    - tk.EditPanel.lip + PANEL_BOTTOM
        out["add"] = y + ADD_TOP
        y += ADD_TOP + ADD_H + ADD_BOTTOM
        out["note"] = y
        y += self.note.height_for(width)
        out["height"] = y
        return out

    def height_for(self, width: int) -> int:
        return self._layout(width)["height"]

    def relayout(self) -> None:
        w = self.width()
        if w <= 0:
            self.updateGeometry()
            return
        lay = self._layout(w)
        self._slots = dict(lay["rows"])
        for row, y in lay["rows"].items():
            if row is not self._drag:
                tk.motion.stop(row, "slide")
                row.setGeometry(0, y, w, ROW_H)
        if self.panel is not None and "panel" in lay:
            self.panel.setGeometry(0, lay["panel"], w, self._panel_h(w))
            self.panel.raise_()
        elif self.panel is not None:
            self.panel.hide()                  # its row went (a dropped draft)
        self.add_key.setGeometry(0, lay["add"], w, ADD_H)
        self.note.setGeometry(0, lay["note"], w, self.note.height_for(w))
        if self.height() != lay["height"]:
            self.setFixedHeight(lay["height"])
            stack = self.parentWidget()
            relayout = getattr(stack, "relayout", None)
            if relayout is not None:
                relayout()
        self.update()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        if e.oldSize().width() != e.size().width():
            self.relayout()

    # ── drag to reorder ─────────────────────────────────────────────────
    def eventFilter(self, obj, event) -> bool:
        if not isinstance(obj, AccountRow) or obj not in self.rows:
            return False
        kind = event.type()
        if kind == event.Type.MouseButtonPress and event.button() == Qt.LeftButton:
            self._press = (obj, event.globalPosition().y(), obj.y())
            return False
        if kind == event.Type.MouseMove and self._press is not None:
            row, gy, ry = self._press
            dy = event.globalPosition().y() - gy
            if self._drag is None:
                if abs(dy) < DRAG_THRESHOLD or len(self.rows) < 2:
                    return False
                self._start_drag(row)
                if self._drag is None:
                    self._press = None
                    return False
            self._follow(ry + dy)
            return True
        if kind == event.Type.MouseButtonRelease and self._press is not None:
            self._press = None
            if self._drag is not None:
                self._drop()
                return True
        return False

    def _start_drag(self, row: AccountRow) -> None:
        sheet = self._sheet()
        if sheet is not None and not sheet.close_editor():
            return                           # a draft that cannot close yet
        self._drag = row
        self._slot = self.rows.index(row)
        row.setCursor(Qt.ClosedHandCursor)
        row.raise_()

    def _sheet(self):
        w = self.parentWidget()
        while w is not None and not isinstance(w, ToonAccountsSheet):
            w = w.parentWidget()
        return w

    def _follow(self, y: float) -> None:
        row = self._drag
        top = 0
        bottom = (len(self.rows) - 1) * ROW_H
        y = max(top, min(bottom, y))
        row.move(0, round(y))
        slot = max(0, min(len(self.rows) - 1, round(y / ROW_H)))
        if slot != self._slot:
            self._slot = slot
            others = [r for r in self.rows if r is not row]
            others.insert(slot, row)
            for index, other in enumerate(others):
                if other is not row:
                    self._slide(other, index * ROW_H)

    def _slide(self, row: AccountRow, y: int) -> None:
        start = row.y()
        if start == y:
            return
        tk.motion.run(row, "slide", MS_SLIDE, T.ease_slide(),
                      lambda v, r=row: r.move(0, round(v)), start=start, end=y)

    def _drop(self) -> None:
        row = self._drag
        self._drag = None
        row.setCursor(Qt.OpenHandCursor)
        new = [r for r in self.rows if r is not row]
        new.insert(self._slot, row)
        changed = new != self.rows
        self.rows = new
        self._slide(row, self._slot * ROW_H)
        if changed:
            self.reordered.emit(self.game, self.order())

    def is_dragging(self) -> bool:
        return self._drag is not None

    # ── paint ───────────────────────────────────────────────────────────
    def paintEvent(self, _e) -> None:
        if not self._empty:
            return
        t = self.t
        p = self.painter()
        w = self.width()
        tk.paint.dashed_rule(p, 0, w, RULE / 2, t.ln, width=RULE)
        y = RULE + EMPTY_PAD[0]
        name = m.GAME_NAMES.get(self.game, self.game)
        tk.paint.text_line(p, QRectF(0, y, w, 23), EMPTY_TITLE.format(game=name),
                           tk.fonts.display(18, 600), t.tx, Qt.AlignCenter)
        tk.paint.text_line(p, QRectF(0, y + 26, w, 17), EMPTY_BODY, tk.fonts.ui(12.5),
                           t.tx2, Qt.AlignCenter)
        p.end()


class _CountLine(tk.ToonWidget):
    """.k-count: "4 accounts" under the page's copy."""

    def __init__(self, parent=None, is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._text = ""

    def set_text(self, text: str) -> None:
        self._text = text
        self.update()

    def text(self) -> str:
        return self._text

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(200, 16)

    def paintEvent(self, _e) -> None:
        p = self.painter()
        tk.paint.text_line(p, QRectF(self.rect()), self._text, tk.fonts.ui(12, 600), self.t.tx)
        p.end()


def count_text(n: int) -> str:
    if not n:
        return "No accounts yet"
    return f"{n} account" + ("" if n == 1 else "s")


# ── the sheet ───────────────────────────────────────────────────────────────

class _Draft:
    """An account being added: nothing is stored until it has a username."""

    def __init__(self, game: str):
        self.game = game
        self.id = f"draft:{game}"


class ToonAccountsSheet(tk.SheetFrame):
    launch_login_finished = Signal(str, bool)    # account id, launched

    EDIT = "edit"
    FIX = "fix"
    LAUNCH = "launch"
    ADD = "add"

    def __init__(self, backend, is_dark: bool | None = None, parent=None):
        super().__init__(TITLE, parent, is_dark)
        self._backend = backend
        self._open: tuple[str, str] | None = None    # (game, account id or draft id)
        self._mode = self.EDIT
        self._draft: _Draft | None = None
        self._dropped = 0
        self._launch_id: str | None = None
        self._confirm_forget = False
        self._editor: AccountEditor | None = None
        self._panel: QWidget | None = None
        self._loaded: dict = {}                       # what the open editor was filled with
        self._typing = QTimer(self)
        self._typing.setSingleShot(True)
        self._typing.setInterval(TYPE_DELAY_MS)
        self._typing.timeout.connect(self._write_typed)
        self.lists: dict[str, AccountList] = {}
        self.counts: dict[str, _CountLine] = {}
        tabs = []
        for game in m.GAMES:
            logo = QPixmap(asset_path(GAME_LOGO[game]))
            tabs.append(tk.Tab(game, m.GAME_SHORT[game], m.GAME_COLORS[game],
                               logo=None if logo.isNull() else logo,
                               accessible=f"{m.GAME_NAMES[game]} accounts"))
        self.set_tabs(tabs, "ttr")
        for game in m.GAMES:
            page = tk.Page(m.GAME_NAMES[game], PAGE_COPY, is_dark=self._dark)
            count = _CountLine(is_dark=self._dark)
            page.set_header_widget(count)
            self.counts[game] = count
            lst = AccountList(game, is_dark=self._dark)
            lst.reordered.connect(self._on_reordered)
            lst.add_key.clicked.connect(lambda g=game: self.open_add_form(g))
            page.add(lst)
            self.lists[game] = lst
            self.add_page(game, page)
        self.page_changed.connect(self._on_tab)
        backend.changed.connect(self.refresh)
        self.refresh()

    # ── the window's routes ─────────────────────────────────────────────
    def show_list(self) -> None:
        """The list, on the game the launcher shows, with nothing open."""
        self.close_editor(force=True)

    def open_account(self, account_id: str, form: str | None = None) -> bool:
        info = self._backend.account(account_id)
        if info is None:
            return False
        return self._open_editor(info.game, account_id, self.EDIT)

    def open_fix_login(self, account_id: str) -> bool:
        info = self._backend.account(account_id)
        if info is None:
            return False
        return self._open_editor(info.game, account_id, self.FIX)

    def open_add_form(self, game: str) -> bool:
        if game not in m.GAMES:
            return False
        if len(self._backend.accounts(game)) >= m.MAX_ACCOUNTS_PER_GAME:
            return False
        if not self.close_editor():
            return False
        self._draft = _Draft(game)
        if not self._open_editor(game, self._draft.id, self.ADD):
            return False
        row = self.row(self._draft.id)
        if row is not None:
            row_new(row)
        return True

    def open_launch_login(self, account_id: str) -> bool:
        info = self._backend.account(account_id)
        if info is None:
            return False
        if self._launch_id is not None and self._launch_id != account_id:
            self.cancel_launch_login()
        self.close_editor(force=True)
        self._launch_id = account_id
        return self._open_editor(info.game, account_id, self.LAUNCH)

    def reveal_account(self, account_id: str) -> bool:
        """The list on the account's game with its row in view and the
        focus (back from its look editor)."""
        info = self._backend.account(account_id)
        if info is None:
            return False
        self.close_editor(force=True)
        if self.current() != info.game:
            self.show_page(info.game, animate=False)
        row = self.row(account_id)
        if row is None:
            return False
        page = self.page(info.game)
        if page is not None:
            QTimer.singleShot(0, lambda: row.isVisible() and page.ensure_visible(row, 24))
        row.setFocus(Qt.OtherFocusReason)
        return True

    def launch_login_account(self) -> str | None:
        return self._launch_id

    def cancel_launch_login(self) -> None:
        """The launch question was not answered (Cancel, Esc, the sheet
        closed): this account stays idle; the window asks the next one."""
        account_id = self._launch_id
        if account_id is None:
            return
        self._launch_id = None
        self._mode = self.EDIT
        self._drop_editor()
        self.launch_login_finished.emit(account_id, False)

    def account_id(self) -> str | None:
        return self._open[1] if self._open is not None and self._draft is None else None

    def open_mode(self) -> str | None:
        return self._mode if self._open is not None else None

    def editor(self) -> AccountEditor | None:
        return self._editor

    def panel(self) -> QWidget | None:
        return self._panel

    def row(self, account_id: str) -> AccountRow | None:
        for lst in self.lists.values():
            for row in lst.rows:
                if row.account_id() == account_id:
                    return row
        return None

    # ── building ────────────────────────────────────────────────────────
    def refresh(self) -> None:
        """Rows from the backend. An open editor stays open on its account
        (typed text is kept); one whose account went is dropped."""
        if any(lst.is_dragging() for lst in self.lists.values()):
            return
        for game in m.GAMES:
            accounts = self._backend.accounts(game)
            lst = self.lists[game]
            old = {r.account_id(): r for r in lst.rows}
            rows = []
            for number, info in enumerate(accounts, start=1):
                entry = self._backend.look_entry(game, info.primary.name) \
                    if info.primary is not None else {}
                row = old.pop(info.id, None)
                if row is None:
                    row = AccountRow(info, entry, number, is_dark=self._dark)
                    row.edit_clicked.connect(self._on_gear)
                    row.look_clicked.connect(self._on_pencil)
                    row.remove_clicked.connect(self._on_trash)
                    row.move_requested.connect(self._on_move_key)
                else:
                    row.set_account(info, entry)
                row.set_number(number)
                rows.append(row)
            for gone in old.values():
                gone.hide()
                gone.deleteLater()
            if self._draft is not None and self._draft.game == game:
                rows.append(self._draft_row(game, len(rows) + 1))
            lst.set_rows(rows)
            full = len(accounts) >= m.MAX_ACCOUNTS_PER_GAME
            lst.add_key.setEnabled(not full)
            lst.add_key.setToolTip(FULL_TOOLTIP if full else "Add account")
            self.counts[game].set_text(count_text(len(accounts)))
        if self._open is not None:
            game, aid = self._open
            if self._draft is None and self._backend.account(aid) is None:
                self._drop_editor()
            else:
                self._attach_editor()
                if self._draft is None:
                    self._fill_toons()
                    self._refresh_foot()
        self._set_sticker(self.current() or "ttr")

    def _draft_row(self, game: str, number: int) -> AccountRow:
        lst = self.lists[game]
        for row in lst.rows:
            if row.account_id() == self._draft.id:
                return row
        info = m.AccountInfo(id=self._draft.id, game=game, username="")
        row = AccountRow(info, {}, number, is_dark=self._dark)
        row.edit_clicked.connect(self._on_gear)
        row.remove_clicked.connect(lambda _aid: self._discard_draft())
        row.pencil.setEnabled(False)
        return row

    # ── the editor ──────────────────────────────────────────────────────
    def _open_editor(self, game: str, account_id: str, mode: str) -> bool:
        if self._open is not None and self._open != (game, account_id):
            if not self.close_editor():
                return False
        if self.current() != game:
            self.show_page(game, animate=False)
        self._open = (game, account_id)
        self._mode = mode
        self._confirm_forget = False
        if mode == self.ADD:
            self.refresh()                     # the draft's row
        self._build_editor()
        self._attach_editor()
        self._fill()
        row = self.row(account_id)
        page = self.page(game)
        if page is not None and self._panel is not None:
            QTimer.singleShot(0, lambda: self._reveal(game))
        focus = self._editor.password if mode in (self.FIX, self.LAUNCH) \
            else self._editor.username
        if row is not None:
            row.set_open(True)
        self._panel.open(focus=focus)          # the field gets the focus once it has landed
        return True

    def _reveal(self, game: str) -> None:
        page = self.page(game)
        if page is not None and self._panel is not None and self._panel.isVisible():
            page.ensure_visible(self._panel, 24)

    def _build_editor(self) -> None:
        self._drop_editor(keep_open=True)
        panel = tk.EditPanel(ACCENT, is_dark=self._dark)
        editor = AccountEditor(is_dark=self._dark)
        panel.set_body(editor)
        self.save_switch = tk.Switch(True, accent=ACCENT, is_dark=self._dark)
        self.save_switch.setAccessibleName(SAVE_PASSWORD)
        self.save_switch.toggled.connect(lambda _on: self._refresh_foot())
        self.save_box = _SwitchBox(SAVE_PASSWORD, self.save_switch, is_dark=self._dark)
        self.forget_key = editor.forget_key
        self.forget_key.clicked.connect(self._ask_forget)
        self.keep_key = tk.SoftKey("Keep it", size="sheet", is_dark=self._dark)
        self.keep_key.clicked.connect(lambda: self._set_confirm_forget(False))
        self.forget_yes = tk.SoftKey("Forget", tone="danger", size="sheet", is_dark=self._dark)
        self.forget_yes.clicked.connect(self._forget)
        self.cancel_key = tk.SoftKey("Cancel", size="sheet", is_dark=self._dark)
        self.cancel_key.clicked.connect(self.cancel_launch_login)
        self.done_key = tk.SoftKey("Done", size="sheet", is_dark=self._dark)
        self.done_key.clicked.connect(lambda: self.close_editor())
        self.launch_key = tk.SoftKey("Launch", tone="play", size="sheet", is_dark=self._dark)
        self.launch_key.clicked.connect(self._launch)
        for widget in (self.save_box, self.keep_key,
                       self.forget_yes, self.cancel_key, self.done_key, self.launch_key):
            panel.add_foot_widget(widget)
        editor.label.textEdited.connect(lambda _t: self._typed())
        editor.username.textEdited.connect(lambda _t: self._typed())
        editor.password.textEdited.connect(lambda _t: editor.set_password_error(""))
        for field in (editor.label, editor.username, editor.password):
            field.returnPressed.connect(self._on_enter)
        self._panel, self._editor = panel, editor

    def _attach_editor(self) -> None:
        if self._open is None or self._panel is None:
            return
        game, aid = self._open
        for g, lst in self.lists.items():
            if g != game and lst.panel is self._panel:
                lst.set_panel(None, None)
        row = self.row(aid)
        old = self.lists[game].panel
        if old is not None and old is not self._panel:
            old.hide()                         # still shrinking away: the new one takes its place
        self.lists[game].set_panel(row, self._panel)
        if row is not None:
            row.set_open(True)

    def _fill(self) -> None:
        """The fields from the account (or empty for a draft)."""
        editor = self._editor
        mode = self._mode
        info = None if self._draft is not None else self._backend.account(self._open[1])
        username = info.username if info is not None else ""
        label = info.label if info is not None else ""
        editor.label.setText(label)
        editor.username.setText(username)
        editor.password.clear()
        for field in (editor.label, editor.username):
            field.setReadOnly(mode == self.LAUNCH)      # the question is the password alone
        saved = info is not None and info.login == m.LOGIN_SAVED
        failed = info is not None and info.login == m.LOGIN_FAILED
        editor.password.setPlaceholderText(SAVED_PLACEHOLDER if saved and mode != self.LAUNCH
                                           else "")
        if mode == self.LAUNCH and info is not None:
            editor.set_failed(LAUNCH_PROMPT.format(name=info.title), tone="ask")
        elif failed:
            reason = (info.failed_reason or "").strip()
            editor.set_failed(f"{FAILED_LINE} {reason}".strip() if reason else
                              m.login_line(info))
        else:
            editor.set_failed("")
        editor.set_username_error("")
        editor.set_password_error("")
        self._loaded = dict(label=label, username=username)
        self.save_switch.setChecked(self._backend.keyring_available(), animate=False)
        self.save_switch.setEnabled(self._backend.keyring_available())
        self._fill_toons()
        self._refresh_foot()

    def _fill_toons(self) -> None:
        editor = self._editor
        if editor is None or self._draft is not None or self._open is None \
                or self._mode == self.LAUNCH:
            if editor is not None:
                editor.set_toons((), None, {}, "", lambda _n: None)
            return
        info = self._backend.account(self._open[1])
        if info is None:
            return
        toons = info.shown_toons
        if len(toons) == 1:
            editor.set_toons((), None, {}, "", lambda _n: None)   # one toon adds nothing
            return
        looks = {t.name: self._backend.look_entry(info.game, t.name) for t in toons}
        primary = info.primary
        note = TOONS_HELP if toons else m.NO_TOONS_NOTE
        editor.set_toons(toons, primary.name if primary is not None else None, looks, note,
                         self._on_pick_toon)

    def _refresh_foot(self) -> None:
        panel, editor = self._panel, self._editor
        if panel is None or editor is None:
            return
        mode = self._mode
        info = None if self._draft is not None else self._backend.account(self._open[1])
        keyring = self._backend.keyring_available()
        launching = mode == self.LAUNCH
        saved = info is not None and info.login == m.LOGIN_SAVED
        asking = self._confirm_forget
        if not keyring:
            text = FOOT_NO_KEYRING
        elif asking:
            text = FORGET_ASK
        elif self.save_switch.isChecked():
            text = FOOT_SAVED
        else:
            text = FOOT_ONCE_LAUNCH if launching else FOOT_ONCE
        if launching and keyring and not asking and self.save_switch.isChecked():
            text = FOOT_SAVED_LAUNCH
        self.save_box.setVisible(not asking)
        editor.set_forget_visible(saved and not launching and keyring)
        self.forget_key.setEnabled(not asking)
        self.keep_key.setVisible(asking)
        self.forget_yes.setVisible(asking)
        self.cancel_key.setVisible(launching and not asking)
        self.launch_key.setVisible(launching and not asking)
        self.done_key.setVisible(not launching and not asking)
        panel.set_foot_text(text)              # after the keys: it lays the foot out again
        lst = self.lists.get(self._open[0]) if self._open else None
        if lst is not None:
            lst.relayout()

    def _typed(self) -> None:
        if self._editor is not None and self._editor.username.text().strip():
            self._editor.set_username_error("")
        self._typing.start()

    def _write_typed(self) -> None:
        """Label and username, saved as you type (a username only when it
        is not empty). A draft is written when it closes."""
        if self._open is None or self._draft is not None or self._editor is None:
            return
        aid = self._open[1]
        editor = self._editor
        label = editor.label.text().strip()
        username = editor.username.text().strip()
        if label != self._loaded.get("label"):
            self._backend.set_label(aid, label)
            self._loaded["label"] = label
        if username and username != self._loaded.get("username"):
            # A blank password with keep on changes the username alone.
            self._backend.save_login(aid, username, "", True)
            self._loaded["username"] = username

    def _commit(self) -> bool:
        """Write what the editor holds. False (and the error shown) when
        the username is empty."""
        editor = self._editor
        if editor is None or self._open is None:
            return True
        username = editor.username.text().strip()
        if not username:
            editor.set_username_error(m.USERNAME_REQUIRED)
            editor.username.setFocus(Qt.OtherFocusReason)
            return False
        self._typing.stop()
        password = editor.password.text()
        keep = self.save_switch.isChecked() and self._backend.keyring_available()
        if self._draft is not None:
            game = self._draft.game
            new_id = self._backend.add_account(game, username, password, keep)
            if new_id is None:
                editor.set_username_error("The account could not be added.")
                return False
            label = editor.label.text().strip()
            if label:
                self._backend.set_label(new_id, label)
            self._draft = None
            return True
        self._write_typed()
        aid = self._open[1]
        info = self._backend.account(aid)
        if password and keep:
            self._backend.save_login(aid, username, password, True)
        elif not keep and info is not None and info.login == m.LOGIN_SAVED \
                and self._backend.keyring_available():
            self._backend.save_login(aid, username, "", False)   # Save password turned off
        return True

    def close_editor(self, force: bool = False) -> bool:
        """Close the open editor, writing it. A username left empty keeps
        it open with the error (False), unless `force`: then a draft is
        dropped with a toast and an existing account keeps its stored
        username."""
        if self._open is None:
            return True
        if self._mode == self.LAUNCH:
            if force:
                self.cancel_launch_login()
            return force
        ok = self._commit()
        if not ok and not force:
            return False
        if not ok and self._draft is not None:
            self._discard_draft(toast=True)
            return True
        self._drop_editor()
        self.refresh()
        return True

    def _drop_editor(self, keep_open: bool = False) -> None:
        """Close the editor: the panel shrinks away (edOut), then leaves
        its list. Nothing in it answers meanwhile."""
        panel = self._panel
        row = self.row(self._open[1]) if self._open is not None else None
        self._typing.stop()
        for lst in self.lists.values():
            for other in lst.rows:
                other.set_open(False)
        self._panel = self._editor = None
        if not keep_open:
            self._open = None
            self._confirm_forget = False
        if panel is None:
            return
        # The focus leaves the panel before the panel goes: back to the
        # row's gear, or nowhere while the sheet itself is being hidden.
        # Deleting a panel that holds the focus while its sheet is swapped
        # out crashed the process later (the window tests' teardown).
        focus = QApplication.focusWidget()
        if focus is not None and panel.isAncestorOf(focus):
            if row is not None and self.isVisible() and row.gear.isVisible():
                row.gear.setFocus(Qt.OtherFocusReason)
            else:
                focus.clearFocus()

        def gone(panel=panel) -> None:
            for lst in self.lists.values():
                if lst.panel is panel:
                    lst.set_panel(None, None)
            try:
                panel.hide()
                panel.deleteLater()
            except RuntimeError:
                pass

        if not panel.close(on_done=gone):
            gone()

    def _discard_draft(self, toast: bool = False) -> None:
        if self._draft is None:
            return
        self._draft = None
        if self._open is not None and self._open[1].startswith("draft:"):
            self._drop_editor()
        self.refresh()
        if toast:
            self._toast(DROPPED_TOAST)

    def _toast(self, text: str) -> None:
        host = self.window()
        central = getattr(host, "centralWidget", None)
        target = central() if callable(central) else None
        try:
            tk.Toast.show_in(target or host, text)
        except Exception:  # noqa: BLE001 (a toast never stops a close)
            print(f"[Accounts] {text}")

    # ── actions ─────────────────────────────────────────────────────────
    def _on_gear(self, account_id: str) -> None:
        if self._open is not None and self._open[1] == account_id:
            self.close_editor()
            return
        if account_id.startswith("draft:"):
            return
        info = self._backend.account(account_id)
        if info is None:
            return
        if info.login == m.LOGIN_FAILED and not info.running:
            self.open_fix_login(account_id)
        else:
            self.open_account(account_id)

    def _on_pencil(self, account_id: str) -> None:
        info = self._backend.account(account_id)
        if info is None or info.primary is None:
            return
        if not self.close_editor():
            return
        self._backend.open_appearance(account_id, info.primary.name)

    def _on_trash(self, account_id: str) -> None:
        info = self._backend.account(account_id)
        if info is None or info.running:
            return

        def remove(aid=account_id) -> None:
            if self._open is not None and self._open[1] == aid:
                self._drop_editor()
            row = self.row(aid)
            if row is None:
                self._backend.remove_account(aid)
                return
            row_out(row, lambda: self._backend.remove_account(aid))

        _confirm(self, REMOVE_TITLE, REMOVE_BODY, "Remove", remove)

    def _on_pick_toon(self, toon_name: str) -> None:
        if self._open is None or self._draft is not None:
            return
        self._backend.set_primary(self._open[1], toon_name)
        self.bop()

    def _ask_forget(self) -> None:
        self._set_confirm_forget(True)

    def _set_confirm_forget(self, on: bool) -> None:
        self._confirm_forget = bool(on)
        self._refresh_foot()
        key = self.keep_key if on else self.forget_key
        if key.isVisible():
            key.setFocus(Qt.OtherFocusReason)

    def _forget(self) -> None:
        if self._open is None or self._draft is not None:
            return
        self._confirm_forget = False
        self._backend.forget_login(self._open[1])
        if self._editor is not None:
            self._editor.password.setPlaceholderText("")
        self._refresh_foot()

    def _launch(self) -> None:
        editor = self._editor
        account_id = self._launch_id
        if editor is None or account_id is None:
            return
        password = editor.password.text()
        if not password:
            editor.set_password_error(m.PASSWORD_REQUIRED)
            editor.password.setFocus(Qt.OtherFocusReason)
            return
        keep = self.save_switch.isChecked() and self._backend.keyring_available()
        if not self._backend.launch_with_password(account_id, password, keep):
            editor.set_password_error("The launch could not start.")
            return
        self._launch_id = None
        self._mode = self.EDIT
        self._drop_editor()
        self.refresh()
        self.launch_login_finished.emit(account_id, True)

    def _on_enter(self) -> None:
        if self._mode == self.LAUNCH:
            self._launch()
        else:
            self.close_editor()

    def _on_reordered(self, game: str, ids: list) -> None:
        stored = [i for i in ids if not i.startswith("draft:")]
        if not self._backend.reorder_accounts(game, stored):
            self.refresh()
            return
        lst = self.lists[game]
        for number, row in enumerate(lst.rows, start=1):
            row.set_number(number, pop=True)

    def _on_move_key(self, account_id: str, step: int) -> None:
        info = self._backend.account(account_id)
        if info is None:
            return
        ids = [a.id for a in self._backend.accounts(info.game)]
        index = ids.index(account_id)
        target = index + step
        if not 0 <= target < len(ids):
            return
        ids.insert(target, ids.pop(index))
        if self._backend.reorder_accounts(info.game, ids):
            row = self.row(account_id)
            lst = self.lists[info.game]
            for number, other in enumerate(sorted(lst.rows, key=lambda r: ids.index(
                    r.account_id()) if r.account_id() in ids else len(ids)), start=1):
                other.set_number(number, pop=other.account_id() == account_id)
            if row is not None:
                row.setFocus(Qt.OtherFocusReason)

    def _on_tab(self, game: str) -> None:
        self._set_sticker(game)

    # ── keys ────────────────────────────────────────────────────────────
    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key_Escape and self._open is not None:
            focus = self.focusWidget()
            inside = self._panel is not None and focus is not None \
                and self._panel.isAncestorOf(focus)
            if inside:
                if self._mode == self.LAUNCH:
                    self.cancel_launch_login()
                    e.accept()
                    return
                if self._confirm_forget:
                    self._set_confirm_forget(False)
                    e.accept()
                    return
                if self.close_editor():
                    e.accept()
                    return
        super().keyPressEvent(e)

    # ── sticker ─────────────────────────────────────────────────────────
    def _set_sticker(self, game: str) -> None:
        """The game's main toon (the launcher's star), else a stock head."""
        image = crop = None
        main = getattr(self._backend, "main_toon", None)
        toon = main(game) if callable(main) else None
        if toon is not None and toon.game == "ttr":
            try:
                from utils.toon_renders import ToonRenders
                hit = ToonRenders.instance().pixmap_for("ttr", toon.name, "head")
                if hit is not None:
                    image = hit[0].toImage()
                    crop = tk.art.trim(image)
            except Exception:  # noqa: BLE001
                image = None
        if image is None or crop is None:
            image, crop = tk.art.stock_head(0 if game == "ttr" else 1)
        self.sticker.set_head(image, crop)

    # ── life ────────────────────────────────────────────────────────────
    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._backend.set_active(True)
        self.refresh()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._backend.set_active(False)
        # The sheet closed or another took its place: what the editor holds
        # is written; a draft with no username is dropped (with a toast); a
        # launch question is that account's Cancel (a close has the window
        # cancel it first; a swap to another sheet sends no close).
        if self._open is None:
            return
        if self._mode == self.LAUNCH:
            self.cancel_launch_login()
        else:
            self.close_editor(force=True)

    def apply_theme(self, is_dark: bool) -> None:
        super().apply_theme(is_dark)
        if self._open is not None:
            self._fill_toons()


class _SwitchBox(QWidget):
    """The editor foot's "Save password": its words, then the switch."""

    GAP = 8

    def __init__(self, text: str, switch, is_dark: bool | None = None):
        super().__init__()
        self.label = _FootLabel(text, parent=self, is_dark=is_dark)
        self.switch = switch
        switch.setParent(self)

    def apply_theme(self, is_dark: bool) -> None:
        for child in (self.label, self.switch):
            child.apply_theme(is_dark)

    def sizeHint(self) -> QSize:                       # noqa: N802
        a, b = self.label.sizeHint(), self.switch.sizeHint()
        return QSize(a.width() + self.GAP + b.width(), max(a.height(), b.height()))

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        a, b = self.label.sizeHint(), self.switch.sizeHint()
        h = self.height()
        self.label.setGeometry(0, (h - a.height()) // 2, a.width(), a.height())
        self.switch.setGeometry(a.width() + self.GAP, (h - b.height()) // 2, b.width(),
                                b.height())


class _FootLabel(tk.ToonWidget):
    """The switch's words in the editor's foot."""

    def __init__(self, text: str, parent=None, is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._text = text
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(round(tk.paint.text_width(self._text, tk.fonts.ui(12, 700))) + 2, 30)

    def paintEvent(self, _e) -> None:
        p = self.painter()
        tk.paint.text_line(p, QRectF(self.rect()), self._text, tk.fonts.ui(12, 700), self.t.tx,
                           Qt.AlignVCenter | Qt.AlignRight, elide=False)
        p.end()
