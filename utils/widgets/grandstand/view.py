"""GrandstandView — the roster stack, and the composition root for sub-project A.

Owns layout and intent, never behaviour: it emits what the user asked for and
LaunchTab performs it. Nothing here touches a login worker, a patcher or a
credential.

This is the launcher. TTMT_GRANDSTAND=0 brings the previous one back for as
long as both exist; the cut-over task removes it and the switch together.
"""
from __future__ import annotations

import dataclasses
import os

from PySide6.QtCore import (
    QEasingCurve, QParallelAnimationGroup, QPointF, QPropertyAnimation, QRect,
    Qt, Signal,
)
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QSizePolicy,
    QStackedWidget, QVBoxLayout, QWidget,
)

import utils.motion as motion
from utils.widget_text import plain_label, qt_text
from utils.credential_copy import KEYRING_WARNING_COPY, MACOS_VAULT_COPY
from utils.effects_flags import effects_disabled
from utils.widgets.grandstand import appearance_sheet as appearance
from utils.widgets.grandstand import palette as gp
from utils.widgets.grandstand.account_sheet import (
    CROSS_LINK, note_for, subtitle_for, title_for,
)
from utils.widgets.grandstand.draft import MODE_ADD, AccountDraft

# Band geometry (handoff §4.1). The stack is fixed above the shelf; the shelf
# takes what is left of the 688px content area.
SELECTOR_H = 72
HERO_H = 232
# An account in one of these is on its way in (tabs/launch_tab.py's
# _IN_FLIGHT_STATES): the hero's Play says Launching… in the toon look.
LAUNCHING_STATES = frozenset({"logging_in", "launching", "loading", "queued", "need_2fa"})
STACK_MARGINS = (14, 14, 14, 16)
STACK_GAP = 10
ADVISORY_STACK_GAP = 8

# The toon look (toon redesign handoff, demo-launcher.css .games .hero
# .page): the hero 12 under the game keys, the roster page 18 under the
# hero. Each piece's widget holds its own lip (4 and 6), so the layout gap
# is the design's gap less the lip above it.
TOON_HERO_GAP = 12 - 4
TOON_PAGE_GAP = 18 - 6

# Bumped by each milestone so a live validator can tell which build is running.
MILESTONE = 1
STAMP_PREFIX = "[Grandstand] view active"

# Running-code stamp for sub-project C, printed on every sheet-surface open:
# "[Grandstand] sheet: account <id>" / "... account add" / "... toon-browser <id>".
SHEET_STAMP_PREFIX = "[Grandstand] sheet:"

# The two surfaces of the focus-mode sheet (handoff §4.5). One editing
# session can hold a draft for each; the cross-link moves between them.
SURFACE_ACCOUNT = "account"
SURFACE_APPEARANCE = "appearance"
NO_TOON_STAMP = "(no toon)"

# Body pages and the shelf's slot (spec §2).
PAGE_ROSTER = 0
PAGE_SHEET = 1
SLOT_SHELF = 0
SLOT_BROWSER = 1

# Focus-mode collapse (handoff §5 motion inventory): 320 ms basis, 200 ms
# opacity, --ease-out = cubic-bezier(.22, 1, .36, 1). Reduced motion: a plain
# page switch. Durations are scaled by motion._TEST_DURATION_SCALE.
COLLAPSE_MS = 320
COLLAPSE_FADE_MS = 200


def _ease_out() -> QEasingCurve:
    curve = QEasingCurve(QEasingCurve.BezierSpline)
    curve.addCubicBezierSegment(QPointF(0.22, 1.0), QPointF(0.36, 1.0),
                                QPointF(1.0, 1.0))
    return curve


_FLAG = "TTMT_GRANDSTAND"
# The launchpad window's switch (utils/launchpad_window.NEXT_UI_ENV); read
# here by name so the view does not import the window.
_NEXT_UI_FLAG = "TTMT_NEXT_UI"


# What a build does when TTMT_GRANDSTAND is not set. The test suite predates
# this being True and pins it False for itself (tests/conftest.py), so an unset
# variable still means the previous launcher inside a test.
GRANDSTAND_DEFAULT = True


def grandstand_enabled() -> bool:
    """Whether the Grandstand launcher is the one to mount. "1" and "0" are
    explicit; anything else, including a stale empty export, is the default."""
    value = os.environ.get(_FLAG, "").strip()
    if value == "1":
        return True
    if value == "0":
        return False
    return GRANDSTAND_DEFAULT


# The startup line this process last emitted. The launcher rebuilds its view
# when the keyring probe finishes; the same line again only makes a live
# check noisier, so a view emits it only when it says something new (a
# different shell or launcher). Tests that look for it reset this to None.
_last_stamp: str | None = None


def startup_stamp() -> str:
    """The running-code line. It says how the view came to be mounted, so a
    reader of the log can tell an explicit switch from the shipped default.
    In the launchpad window (the default; TTMT_NEXT_UI=0 selects the classic
    window) the view is the only launcher and TTMT_GRANDSTAND has no say,
    so the line says that instead."""
    if os.environ.get(_NEXT_UI_FLAG, "").strip() != "0":
        how = "launchpad window, the only launcher there"
    elif os.environ.get(_FLAG, "").strip() == "1":
        how = f"{_FLAG}=1"
    else:
        how = f"default, {_FLAG}=0 restores the previous launcher"
    return f"{STAMP_PREFIX} — {how} (milestone {MILESTONE})"


class _AdvisoryLabel(QLabel):
    """Single-line strip copy that never dictates the view's width."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setTextFormat(Qt.PlainText)
        self._full_text = ""
        self.setWordWrap(False)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

    def set_copy(self, text: str, tooltip: str) -> None:
        self._full_text = text
        self.setToolTip(qt_text(tooltip))
        super().setText(text)
        if self.isVisible():
            self._elide()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._elide()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._elide()

    def _elide(self) -> None:
        super().setText(self.fontMetrics().elidedText(
            self._full_text, Qt.ElideRight, self.contentsRect().width()))


class GrandstandView(QWidget):
    """The roster: game selector, hero stage, card shelf."""

    game_changed = Signal(str)                    # game
    party_changed = Signal(str)                   # game
    star_changed = Signal(str, object)            # game, account_id | None
    launch_requested = Signal(str, str)           # game, account_id
    party_launch_requested = Signal(str, list)    # game, ordered account ids
    order_changed = Signal(str, list)             # game, every account id, card order
    edit_requested = Signal(str, str, str)        # game, account_id, surface
    cancel_requested = Signal(str, str)
    quit_requested = Signal(str, str)
    enter_2fa_requested = Signal(str, str)
    retry_requested = Signal(str, str)
    add_account_requested = Signal(str)
    manage_requested = Signal(str)
    fix_login_requested = Signal(str, str)        # game, account_id
    official_launcher_requested = Signal(str)

    # Sub-project C: the view emits intents; LaunchTab owns every write.
    account_save_requested = Signal(str, object)      # game, AccountDraft
    account_remove_requested = Signal(str, str)       # game, account_id
    toon_chosen = Signal(str, str, str)               # game, account_id, toon

    # Sub-project B: the appearance editor's intents, on the same terms.
    appearance_save_requested = Signal(str, object)   # game, AppearanceDraft
    appearance_closed = Signal(str, str, str, bool)   # game, account id, toon, saved
    subject_toon_chosen = Signal(str, str, str)       # game, account_id, toon

    def __init__(self, party, log=None, parent: QWidget | None = None,
                 toon: bool = False) -> None:
        super().__init__(parent)
        self._log = log or (lambda _msg: None)
        # The toon look (the launchpad window) builds the classes in
        # grandstand/toon; the classic window keeps these.
        self._toon = bool(toon)
        # First statement with any observable effect: the running-code stamp.
        # LaunchTab.log routes to the Debug tab, which drops everything that
        # is not [Credentials] unless logging is switched on, so print it
        # plainly too — the way the sheet stamps and utils/toon_renders.py do.
        global _last_stamp
        stamp = startup_stamp()
        if stamp != _last_stamp:
            _last_stamp = stamp
            self._log(stamp)
            print(stamp)

        self._party = party
        self._accounts_elsewhere = False
        self._is_dark = True
        self._credential_kind = "ok"
        self._entries: dict[str, list] = {"ttr": [], "cc": []}
        self._main_names: dict[str, dict] = {"ttr": {}, "cc": {}}
        # Focus-mode state (spec §2): the sheet's game and the account's raw
        # toon records, kept so the browser can reopen the same sheet.
        self._sheet_game: str | None = None
        self._sheet_toons: list = []
        self._sheet_primary: str | None = None
        self._surface = SURFACE_ACCOUNT
        self._saving_appearance = None
        self._browser_account: str | None = None
        self._browser_game: str | None = None
        self._browser_return_to = "settings"
        # The last live launch state per (game, account): a RosterEntry only
        # carries the state at render time, and the sheet's preview must open
        # showing what the card shows now.
        self._live_states: dict[tuple[str, str], tuple] = {}
        # (game, account) -> a fact for the running card's footer.
        self._notices: dict[tuple[str, str], str] = {}
        self._staged: set[str] = set()
        # The in-flight page collapse: (group, proxy label) or None.
        self._transition = None

        self.setObjectName("grandstand_view")

        root = QVBoxLayout(self)
        root.setContentsMargins(*((0, 0, 0, 0) if self._toon else STACK_MARGINS))
        root.setSpacing(STACK_GAP)

        if self._toon:
            # The kit's warn strip, one elided line with the copy as its
            # tooltip: the strip is its own label.
            from utils.widgets.launchpad.shell import NoticeStrip
            self.advisory = NoticeStrip(wrap=False, parent=self)
            self.advisory.setObjectName("gs_advisory")
            self.advisory_label = self.advisory
        else:
            self.advisory = QFrame(self)
            self.advisory.setObjectName("gs_advisory")
            self.advisory.setFixedHeight(26)
            adv = QHBoxLayout(self.advisory)
            adv.setContentsMargins(12, 0, 12, 0)
            self.advisory_label = _AdvisoryLabel(self.advisory)
            adv.addWidget(self.advisory_label)
        self.advisory.setVisible(False)
        root.addWidget(self.advisory)

        # Page 0 is the roster stack, page 1 the focus-mode sheet (spec §2).
        # Both are plain containers under the app's global QWidget rule, so
        # each opts out of painting the page colour over its children.
        self.pages = QStackedWidget(self)
        self.pages.setObjectName("gs_pages")
        self.pages.setStyleSheet("#gs_pages { background: transparent; }")
        root.addWidget(self.pages, 1)

        self.roster_page = QWidget(self.pages)
        self.roster_page.setObjectName("gs_roster_page")
        self.roster_page.setStyleSheet("#gs_roster_page { background: transparent; }")
        stack = QVBoxLayout(self.roster_page)
        stack.setContentsMargins(0, 0, 0, 0)
        stack.setSpacing(0 if self._toon else STACK_GAP)
        self._stack = stack

        if self._toon:
            from utils.widgets.grandstand.toon.game_keys import ToonGameKeys
            self.selector = ToonGameKeys(self.roster_page)
        else:
            from utils.widgets.grandstand.game_selector import GameSelector
            self.selector = GameSelector(self.roster_page)
            self.selector.setFixedHeight(SELECTOR_H)
        self.selector.set_active(self._party.active_game())
        self.selector.game_clicked.connect(self._on_game_clicked)
        stack.addWidget(self.selector)
        if self._toon:
            stack.addSpacing(TOON_HERO_GAP)

        if self._toon:
            from utils.widgets.grandstand.toon import hero as toon_hero
            self.hero = toon_hero.ToonHeroStage(self.roster_page)
            self.hero.setFixedHeight(toon_hero.HEIGHT + toon_hero.LIP)
        else:
            from utils.widgets.grandstand.hero_stage import HeroStage
            self.hero = HeroStage(self.roster_page)
            self.hero.setFixedHeight(HERO_H)
        self.hero.set_game(self._party.active_game())
        self.hero.play_clicked.connect(self._on_play)
        self.hero.official_clicked.connect(self._emit_official_launcher_intent)
        stack.addWidget(self.hero)
        if self._toon:
            stack.addSpacing(TOON_PAGE_GAP)

        # The shelf's slot: the shelf now, the toon browser beside it from
        # Task 6 (handoff §4.7 — the shelf swaps in place, the stage stays put).
        self.shelf_stack = QStackedWidget(self.roster_page)
        self.shelf_stack.setObjectName("gs_shelf_stack")
        self.shelf_stack.setStyleSheet("#gs_shelf_stack { background: transparent; }")
        from utils.widgets.grandstand.toon_browser import ToonBrowser
        if self._toon:
            from utils.widgets.grandstand.toon.roster import ToonCardShelf
            self.shelf = ToonCardShelf(self.shelf_stack)
        else:
            from utils.widgets.grandstand.card_shelf import CardShelf
            self.shelf = CardShelf(self.shelf_stack)
        self.shelf_stack.addWidget(self.shelf)
        self.browser = ToonBrowser(self.shelf_stack)
        self.shelf_stack.addWidget(self.browser)
        self.shelf_stack.setCurrentIndex(SLOT_SHELF)
        stack.addWidget(self.shelf_stack, 1)          # the only stretching band
        self.pages.addWidget(self.roster_page)

        from utils.widgets.grandstand.sheet import SheetShell
        from utils.widgets.grandstand.account_sheet import AccountSheet
        self.sheet = SheetShell(self.pages)
        self.account_sheet = AccountSheet(self.sheet)
        self.sheet.set_body(self.account_sheet)
        # The appearance editor is the sheet's other body (sub-project B).
        # It waits hidden, owned by the sheet, until a surface switch.
        self.appearance_sheet = appearance.AppearanceSheet(self.sheet)
        self.appearance_sheet.hide()
        self.pages.addWidget(self.sheet)
        self.pages.setCurrentIndex(PAGE_ROSTER)

        self.shelf.card_clicked.connect(self._on_card_clicked)
        self.shelf.star_clicked.connect(self._on_star_clicked)
        self.shelf.edit_clicked.connect(
            lambda aid: self.edit_requested.emit(
                self._party.active_game(), aid, "appearance"))
        self.shelf.gear_clicked.connect(
            lambda aid: self.edit_requested.emit(
                self._party.active_game(), aid, "account"))
        self.shelf.launch_clicked.connect(
            lambda aid: self._emit_card_launch_intent(self.launch_requested, aid))
        for shelf_sig, view_sig in (
                (self.shelf.cancel_clicked, self.cancel_requested),
                (self.shelf.quit_clicked, self.quit_requested),
                (self.shelf.enter_2fa_clicked, self.enter_2fa_requested)):
            shelf_sig.connect(
                lambda aid, s=view_sig: s.emit(self._party.active_game(), aid))
        self.shelf.retry_clicked.connect(
            lambda aid: self._emit_card_launch_intent(self.retry_requested, aid))
        self.shelf.add_account_clicked.connect(
            lambda: self.add_account_requested.emit(self._party.active_game()))
        self.shelf.manage_clicked.connect(
            lambda: self.manage_requested.emit(self._party.active_game()))
        self.shelf.fix_login_clicked.connect(
            lambda aid: self.fix_login_requested.emit(self._party.active_game(), aid))
        self.shelf.clear_selection_clicked.connect(self._on_clear_selection)
        self.shelf.clear_main_clicked.connect(self._on_clear_main)
        self.shelf.order_changed.connect(self._on_card_order)

        self.sheet.back_requested.connect(self.close_sheet)
        self.sheet.cancel_requested.connect(self.close_sheet)
        self.sheet.save_requested.connect(self._on_sheet_save)
        self.sheet.cross_link_requested.connect(self._on_sheet_cross_link)
        self.account_sheet.remove_requested.connect(self._on_sheet_remove)
        self.account_sheet.choose_toon_requested.connect(self._on_choose_toon)
        self.appearance_sheet.toon_switch_requested.connect(
            self._on_subject_toon_picked)
        self.browser.back_requested.connect(self.close_toon_browser)
        self.browser.toon_picked.connect(self._on_toon_picked)

        self.apply_theme(self._is_dark)

    def _make_band(self, name: str, height: int) -> QFrame:
        f = QFrame(self)
        f.setObjectName(name)
        f.setFixedHeight(height)
        return f

    # ── inbound ────────────────────────────────────────────────────────────

    def active_game(self) -> str:
        return self._party.active_game()

    def set_accounts_elsewhere(self, elsewhere: bool) -> None:
        """Account pages live in an Accounts sheet outside this view: the
        appearance editor loses its "Account settings" link, and its toon
        switcher only re-targets the editor (the primary toon is set with
        the star in Accounts)."""
        self._accounts_elsewhere = bool(elsewhere)
        self.appearance_sheet.set_retarget_only(self._accounts_elsewhere)

    def party(self):
        return self._party

    def is_credential_blocked(self) -> bool:
        """Whether credential state forbids starting any new process."""
        return self._credential_kind == "blocked"

    def set_main_toon_names(self, game: str, mapping: dict) -> None:
        """account_id -> toon name for ONE game, used for the greeting and the
        party list. Per game because the greeting belongs to the active game;
        a single shared dict lets one game's render erase the other's."""
        self._main_names[game] = dict(mapping)
        self.refresh(game)

    def entry_for(self, game: str, account_id: str):
        """The RosterEntry the view currently holds for one account, or None.
        Lets the owner decide whether a fresh entry would change anything
        before it pays for a rebuild."""
        return next((e for e in self._entries[game]
                     if e.account_id == account_id), None)

    def set_accounts(self, game: str, entries: list) -> None:
        self._entries[game] = list(entries)
        # Fresh entries carry LaunchTab's effective state; anything remembered
        # from before this render is older than they are.
        self._live_states = {k: v for k, v in self._live_states.items()
                             if k[0] != game}
        self.selector.set_counts(len(self._entries["ttr"]), len(self._entries["cc"]))
        if game == self._party.active_game():
            self.shelf.set_entries(self._entries[game])
            self._apply_notices(game)
            self.refresh(game)
            self._reconcile_focus(game)

    def _reconcile_focus(self, game: str) -> None:
        """An open sheet or browser follows its account (spec §4): one removed
        underneath (Manage, another tab) closes the surface; one that
        survives feeds the preview its fresh state and accent."""
        ids = {e.account_id for e in self._entries[game]}
        if self._browser_account is not None and self._browser_account not in ids:
            self.close_sheet()
            return
        aid = self._focus_account()
        if not aid:
            return                                   # closed, or add mode
        if aid not in ids:
            self.close_sheet()
            return
        if self.account_sheet.is_open():
            self.account_sheet.set_base_entry(self._account_base_entry(game, aid))

    def set_account_state(self, game: str, account_id: str, state: str,
                          message: str = "", raw: str = "") -> None:
        """Route one account's live launch state to its card — and to the
        sheet's preview while that account is open (spec §4). Unknown ids
        are ignored: a state can arrive for an account already deleted."""
        self._live_states[(game, account_id)] = (state, message, raw)
        if game == self._party.active_game():
            self.hero.set_launching(self.party_launching(game))
            self.hero.set_roster_counts(len(self._entries[game]), self._playing(game))
            self.shelf.set_state(account_id, state, message, raw)
            if self.account_sheet.account_id() == account_id:
                self.account_sheet.set_account_state(state, message, raw)

    def set_account_notice(self, game: str, account_id: str, text: str) -> None:
        """A fact about an account's running game for its card's footer
        ("Runs as administrator"); "" clears it. Kept across rebuilds."""
        if text:
            self._notices[(game, account_id)] = text
        else:
            self._notices.pop((game, account_id), None)
        if game == self._party.active_game():
            self.shelf.set_notice(account_id, text or "")

    def _apply_notices(self, game: str) -> None:
        for (g, aid), text in self._notices.items():
            if g == game:
                self.shelf.set_notice(aid, text)

    def set_credential_state(self, kind: str, reason: str = "",
                             action_text: str = "", on_action=None) -> None:
        """Route a credential condition to the surface it deserves (spec Q6).

        'blocked' means launching is impossible, so the hero — which otherwise
        promises a greeting and a Play button — carries the reason instead.
        'advisory' means degraded but launchable, so it gets the slim strip and
        the launcher keeps working.
        """
        self._credential_kind = kind
        if kind == "blocked":
            self.advisory.setVisible(False)
            self._set_stack_gap(STACK_GAP)
            fallback = MACOS_VAULT_COPY["denied"].hero_reason()
            self.hero.set_blocked(reason or fallback, action_text, on_action)
            return
        self.hero.set_blocked(None)
        if kind == "advisory":
            strip = reason or KEYRING_WARNING_COPY.advisory_reason()
            tooltip = reason or KEYRING_WARNING_COPY.body
            self.advisory.setVisible(True)
            self.advisory_label.set_copy(strip, tooltip)
            # The strip creates a fourth band. Tighten all three gaps by 2px
            # so the natural stack remains inside the fixed 688px content area.
            self._set_stack_gap(ADVISORY_STACK_GAP)
        else:
            self.advisory.setVisible(False)
            self._set_stack_gap(STACK_GAP)

    def _set_stack_gap(self, gap: int) -> None:
        """The advisory strip's tighter gap applies between every band: the
        root gap (strip -> pages) and the roster page's own gaps."""
        self.layout().setSpacing(gap)
        if not self._toon:            # the toon bands keep the design's gaps
            self.roster_page.layout().setSpacing(gap)

    def apply_theme(self, is_dark: bool) -> None:
        self._is_dark = is_dark
        if self._toon:
            self.advisory.apply_theme(is_dark)
        else:
            a = gp.advisory_strip(is_dark)
            self.advisory.setStyleSheet(
                f"QFrame#gs_advisory {{ background: {a['bg'].name(QColor.HexArgb)};"
                f" border: 1px solid {a['border'].name(QColor.HexArgb)};"
                " border-radius: 8px; }")
            self.advisory_label.setStyleSheet(
                f"color: {a['ink'].name()}; font-size: 11px; background: transparent;")
        self.selector.apply_theme(is_dark)
        self.hero.apply_theme(is_dark)
        self.hero.crew_area.apply_theme(is_dark)
        self.shelf.apply_theme(is_dark)
        self.sheet.apply_theme(is_dark)               # forwards to the body
        for body in (self.account_sheet, self.appearance_sheet):
            if body is not self.sheet.body():        # the surface in waiting
                body.apply_theme(is_dark)
        self.browser.apply_theme(is_dark)

    def _on_game_clicked(self, game: str) -> None:
        if game == self._party.active_game():
            return
        # The selector lives on page 0, so this cannot happen from the UI
        # while a sheet is open; a programmatic switch drops the draft first.
        if self.in_focus_mode():
            self.close_sheet()
        # The browser sits on page 0 alongside the selector, so it can be
        # open here even though the sheet cannot; close it explicitly rather
        # than leaving it for `_reconcile_focus`'s id-mismatch branch to
        # catch by accident once the new game's entries land.
        if self.browser_open():
            self.shelf_stack.setCurrentIndex(SLOT_SHELF)
            self._browser_account = None
            self._browser_game = None
        self._party.set_active_game(game)
        self.selector.set_active(game)
        self.hero.set_game(game)
        self.shelf.set_entries(self._entries[game])
        self._apply_notices(game)
        self.refresh(game)
        self.game_changed.emit(game)

    def _on_card_clicked(self, account_id: str) -> None:
        game = self._party.active_game()
        entry = self.entry_for(game, account_id)
        if entry is not None and getattr(entry, "login_failed", False) \
                and entry.state in ("idle", "failed"):
            # A rejected sign-in is not staged for launch: its card opens
            # the fix.
            self.fix_login_requested.emit(game, account_id)
            return
        if not self._party.toggle(game, account_id):
            self.shelf.shake(account_id)      # a refused fifth (spec §7)
            return
        self.refresh(game)
        self.party_changed.emit(game)

    def _emit_card_launch_intent(self, signal, account_id: str) -> None:
        """Forward Launch/Retry only while credentials permit new launches."""
        if not self.is_credential_blocked():
            signal.emit(self._party.active_game(), account_id)

    def _emit_official_launcher_intent(self) -> None:
        if not self.is_credential_blocked():
            self.official_launcher_requested.emit(self._party.active_game())

    def _on_star_clicked(self, account_id: str) -> None:
        game = self._party.active_game()
        new = None if self._party.star(game) == account_id else account_id
        self._party.set_star(game, new)
        self.refresh(game)
        self.star_changed.emit(game, new)

    def _on_clear_selection(self) -> None:
        game = self._party.active_game()
        self._party.clear(game)
        self.refresh(game)
        self.party_changed.emit(game)

    def _on_clear_main(self) -> None:
        game = self._party.active_game()
        self._party.set_star(game, None)
        self.refresh(game)
        self.star_changed.emit(game, None)

    def refresh(self, game: str) -> None:
        """Repaint every surface from current state. Cheap: the shelf only
        restyles, and the lineup diffs (Task 8), so a selection change animates
        rather than rebuilds."""
        if game != self._party.active_game():
            return
        from utils.widgets.grandstand.model import lineup_entries

        entries = self._entries[game]
        selected = self._party.selected(game)
        star = self._party.star(game)
        # One stage order everywhere: card order is launch order (toon
        # redesign handoff), so the ribbons, the names line and the lineup
        # all read launch_order, never the order the cards were picked in.
        order = self._party.launch_order(game, self.card_order(game))

        if self._toon:
            self.shelf.set_game(game)
        self.shelf.set_selection(order, star)
        self.shelf.set_links_enabled(
            clear_selection=bool(selected), clear_main=star is not None)

        by_id = {e.account_id: e for e in entries}
        self.hero.set_roster_counts(len(entries), self._playing(game))
        self.hero.set_party([
            (by_id[aid].display_name if aid in by_id else aid) for aid in order])
        names = self._main_names.get(game, {})
        self.hero.set_main(names.get(star) if star else None)
        self.hero.set_lineup(lineup_entries(entries, order, saved_pose=self._toon))
        self.hero.set_launching(self.party_launching(game))

    def set_staged_launches(self, account_ids) -> None:
        """Accounts a party launch has reserved and not started yet: their
        own state stays idle until their turn. With the live states they
        tell the hero a launch is under way."""
        self._staged = set(account_ids)
        game = self._party.active_game()
        self.hero.set_launching(self.party_launching(game))

    def _playing(self, game: str) -> int:
        """How many of the game's accounts are playing now."""
        count = 0
        for e in self._entries.get(game, []):
            live = self._live_states.get((game, e.account_id))
            if str(live[0] if live is not None else e.state) == "running":
                count += 1
        return count

    def party_launching(self, game: str) -> bool:
        """Some of the picked toons are waiting their turn or signing in."""
        for aid in self._party.selected(game):
            if aid in self._staged:
                return True
            live = self._live_states.get((game, aid))
            if live is not None and str(live[0]) in LAUNCHING_STATES:
                return True
        return False

    def _on_play(self) -> None:
        if self.is_credential_blocked():
            return
        game = self._party.active_game()
        order = self._party.launch_order(game, self.card_order(game))
        if order:
            self.party_launch_requested.emit(game, order)

    def card_order(self, game: str) -> list[str]:
        """Every account of one game in the order its cards stand."""
        return [e.account_id for e in self._entries[game]]

    def _on_card_order(self, ordered_ids: list) -> None:
        """A card was dragged or moved with Alt + arrow. The view follows
        at once (ribbons, names line, crew); the owner stores the order and
        renders it back."""
        game = self._party.active_game()
        by_id = {e.account_id: e for e in self._entries[game]}
        if sorted(ordered_ids) != sorted(by_id):
            return
        self._entries[game] = [by_id[aid] for aid in ordered_ids]
        self.refresh(game)
        self.order_changed.emit(game, list(ordered_ids))

    # ── focus mode: the account sheet (spec §2, §3) ────────────────────────

    def in_focus_mode(self) -> bool:
        return self.pages.currentIndex() == PAGE_SHEET

    def browser_open(self) -> bool:
        return self.shelf_stack.currentIndex() == SLOT_BROWSER

    def _stamp(self, message: str) -> None:
        """A running-code stamp reaches the journal as well as the log.

        LaunchTab.log routes to the Debug tab, which drops everything that is
        not [Credentials] unless logging is switched on, so on a default
        install the stamp never reaches journalctl — and every live-validation
        instruction begins by confirming one. Printed plainly, the way
        utils/toon_renders.py prints its [ToonRenders] lines."""
        self._log(message)
        print(message)

    def _focus_account(self) -> str:
        """The account the open sheet is about, whichever surface holds a
        draft for it; "" when the sheet is closed or in add mode."""
        return self.account_sheet.account_id() or self.appearance_sheet.account_id()

    def _same_session(self, game: str, account_id: str) -> bool:
        """Whether opening a surface for this account continues the editing
        session already in focus, so the other surface's draft is kept
        (handoff §4.5: switching surfaces keeps the draft)."""
        return (bool(account_id) and self.in_focus_mode()
                and self._sheet_game == game
                and self._focus_account() == account_id)

    def _account_base_entry(self, game: str, account_id: str):
        """The roster entry the account preview inherits. While a look is
        being edited for the same toon the card takes the draft's accent, so
        an accent change is judged where it will be seen (handoff §4.4)."""
        entry = self.entry_for(game, account_id) if account_id else None
        look = self.appearance_sheet.draft()
        if (entry is not None and look is not None and look.has_toon
                and look.account_id == account_id
                and look.toon_name == entry.toon_name):
            entry = dataclasses.replace(entry, accent=look.resolved_accent())
        return entry

    def surface(self) -> str:
        return self._surface

    def _show_surface(self, surface: str) -> None:
        """Put one surface's body, header, cross-link and note in the shell,
        and stamp it. The other body stays owned by the sheet, hidden, with
        its draft intact."""
        to_look = surface == SURFACE_APPEARANCE
        body = self.appearance_sheet if to_look else self.account_sheet
        other = self.account_sheet if to_look else self.appearance_sheet
        if self.sheet.body() is not body:
            self.sheet.set_body(body)            # un-parents the outgoing body
            other.setParent(self.sheet)          # owned and hidden, not a stray window
            other.hide()
            body.show()
        self._surface = surface
        if to_look:
            look = self.appearance_sheet.draft()
            self._stamp(f"{SHEET_STAMP_PREFIX} appearance "
                        f"{look.game}::{look.toon_name or NO_TOON_STAMP}")
            self.sheet.set_header(appearance.title_for(look),
                                  appearance.subtitle_for(look))
            # With an Accounts sheet there is no account page in here to
            # cross to.
            self.sheet.set_cross_link(
                "" if self._accounts_elsewhere else appearance.CROSS_LINK)
            self.sheet.set_note(appearance.note_for(look))
            return
        draft = self.account_sheet.draft()
        self._stamp(f"{SHEET_STAMP_PREFIX} account {draft.id or 'add'}")
        self.sheet.set_header(title_for(draft), subtitle_for(draft))
        # The cross-link opens the look of the toon this account shows; with
        # no toon discovered there is no look to open, so it is not offered.
        self.sheet.set_cross_link(
            CROSS_LINK if draft.mode != MODE_ADD and self._sheet_toons else "")
        self.sheet.set_note(note_for(self.account_sheet.toon_count()))

    def open_account_sheet(self, game: str, draft: AccountDraft, toons: list,
                           primary_name) -> None:
        """Enter focus mode on the account surface. `toons` is the account's
        raw record list, newest first; the sheet collapses rename ghosts."""
        if self.browser_open():
            self.shelf_stack.setCurrentIndex(SLOT_SHELF)
        self._browser_account = None
        self._browser_game = None
        self._browser_return_to = "settings"
        if not self._same_session(game, draft.id):
            self.appearance_sheet.clear()
        self._sheet_game = game
        self._sheet_toons = list(toons)
        self._sheet_primary = primary_name
        base = self._account_base_entry(game, draft.id)
        self.account_sheet.open(draft, self._sheet_toons, primary_name, base)
        live = self._live_states.get((game, draft.id)) if draft.id else None
        if live is not None:
            self.account_sheet.set_account_state(*live)
        self._show_surface(SURFACE_ACCOUNT)
        self._go_to_page(PAGE_SHEET)
        self.account_sheet.focus_first()

    def open_appearance_sheet(self, game: str, draft, toons: list,
                              primary_name, identity_changed: bool = False) -> None:
        """Enter focus mode on the appearance surface (sub-project B).
        `draft` is the AppearanceDraft LaunchTab built from the stores.
        `identity_changed` says the account has just adopted this toon from
        the subject row: the hero is rebuilt for the new identity rather
        than diffed into place (handoff §6.3)."""
        if self.browser_open():
            self.shelf_stack.setCurrentIndex(SLOT_SHELF)
        self._browser_account = None
        self._browser_game = None
        self._browser_return_to = "settings"
        if not self._same_session(game, draft.account_id):
            self.account_sheet.clear()
        self._sheet_game = game
        self._sheet_toons = list(toons)
        self._sheet_primary = primary_name
        self.appearance_sheet.open(draft, self._sheet_toons, primary_name)
        if self.account_sheet.is_open():
            # The account half of the session follows a toon switch.
            self.account_sheet.set_toons(self._sheet_toons, primary_name)
        if identity_changed:
            self._rebuild_lineup(game)
        self._show_surface(SURFACE_APPEARANCE)
        self._go_to_page(PAGE_SHEET)
        self.appearance_sheet.focus_first()

    def sheet_draft(self) -> AccountDraft | None:
        """A snapshot of the open draft, or None. For an owner that must
        carry what the user typed somewhere else — the cross-link hands it to
        the legacy dialog before close_sheet() drops it. A copy, like the one
        Save emits: what leaves the view never changes underneath a consumer."""
        draft = self.account_sheet.draft()
        return None if draft is None else dataclasses.replace(draft)

    def close_sheet(self) -> None:
        """Leave focus mode. The draft is dropped; nothing is written."""
        game, look = self._sheet_game, self.appearance_sheet.draft()
        saved = look is not None and look is self._saving_appearance
        if self.browser_open():
            self.shelf_stack.setCurrentIndex(SLOT_SHELF)
        self._browser_account = None
        self._browser_game = None
        if self.in_focus_mode():
            self._go_to_page(PAGE_ROSTER)
        self.account_sheet.clear()
        self.appearance_sheet.clear()
        self._sheet_game = None
        self._sheet_toons = []
        self._sheet_primary = None
        if game is not None and look is not None:
            # Cleared first: the receiver may immediately open another page.
            self.appearance_closed.emit(game, look.account_id, look.toon_name or "", saved)

    def _go_to_page(self, index: int) -> None:
        """Focus-mode collapse (handoff §5): the outgoing page's snapshot
        shrinks to nothing over COLLAPSE_MS and fades over COLLAPSE_FADE_MS
        on --ease-out, while the incoming page is already in place beneath
        it — end state first, so an interrupted animation loses nothing.
        Reduced motion, or a view that is not on screen, just switches."""
        if self.pages.currentIndex() == index:
            return
        self._finish_transition()
        if motion.is_reduced() or not self.isVisible():
            self.pages.setCurrentIndex(index)
            return
        outgoing = self.pages.currentWidget()
        snapshot = outgoing.grab()
        self.pages.setCurrentIndex(index)
        proxy = plain_label(parent=self.pages)
        proxy.setObjectName("gs_page_proxy")
        proxy.setPixmap(snapshot)
        proxy.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        proxy.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        proxy.setGeometry(self.pages.rect())
        proxy.show()
        proxy.raise_()
        scale = motion._TEST_DURATION_SCALE
        group = QParallelAnimationGroup(self)
        collapse = QPropertyAnimation(proxy, b"geometry", group)
        collapse.setDuration(int(COLLAPSE_MS * scale))
        collapse.setEasingCurve(_ease_out())
        start = proxy.geometry()
        collapse.setStartValue(start)
        collapse.setEndValue(QRect(start.x(), start.y(), start.width(), 0))
        group.addAnimation(collapse)
        if not effects_disabled():
            effect = QGraphicsOpacityEffect(proxy)
            proxy.setGraphicsEffect(effect)
            fade = QPropertyAnimation(effect, b"opacity", group)
            fade.setDuration(int(COLLAPSE_FADE_MS * scale))
            fade.setEasingCurve(_ease_out())
            fade.setStartValue(1.0)
            fade.setEndValue(0.0)
            group.addAnimation(fade)
        self._transition = (group, proxy)
        group.finished.connect(self._finish_transition)
        group.start()

    def _finish_transition(self) -> None:
        """Snap to the end state: drop the proxy (reparented out first, so
        findChildren no longer sees it — deleteLater alone is deferred)."""
        if self._transition is None:
            return
        group, proxy = self._transition
        self._transition = None
        group.stop()
        proxy.hide()
        proxy.setParent(None)
        proxy.deleteLater()
        group.deleteLater()

    def _on_sheet_save(self) -> None:
        """Validate, then hand each draft the session holds to the owner
        (handoff §4.5: Save commits both halves). Errors repaint inline and
        the sheet stays open; the view never writes — LaunchTab performs
        each write and calls close_sheet() (spec §3)."""
        if self._sheet_game is None:
            return
        game = self._sheet_game
        account = self.account_sheet.draft()
        look = self.appearance_sheet.draft()
        if account is None and look is None:
            return
        if account is not None:
            errors = account.validate()
            if errors:
                # The messages live on the account surface: bring it forward.
                if self._surface != SURFACE_ACCOUNT:
                    self._show_surface(SURFACE_ACCOUNT)
                self.account_sheet.show_errors(errors)
                return
            self.account_sheet.clear_errors()
        # Snapshots, never the live drafts, and both taken before either
        # intent: the owner closes the sheet from the first handler it runs,
        # and a consumer must not observe edits made after the emit.
        account_snapshot = (dataclasses.replace(account)
                            if account is not None else None)
        look_snapshot = (look.copy()
                         if look is not None and look.has_toon else None)
        self._saving_appearance = look if look_snapshot is not None else None
        try:
            if look_snapshot is not None:
                self.appearance_save_requested.emit(game, look_snapshot)
            if account_snapshot is not None:
                self.account_save_requested.emit(game, account_snapshot)
        finally:
            self._saving_appearance = None
        if look_snapshot is None and account_snapshot is None:
            # An account with no toon has no look to store: nothing for the
            # owner to write, so Save is Back.
            self.close_sheet()

    def _on_sheet_cross_link(self) -> None:
        """One cross-link, pointing at the surface you are not on (handoff
        §4.5). A surface this session has already visited comes back as it
        was left; one it has not is opened by the owner from the stores,
        through the same intent the card's pencil and gear emit."""
        game, account_id = self._sheet_game, self._focus_account()
        if game is None or not account_id:
            return
        if self._surface == SURFACE_APPEARANCE:
            if self.account_sheet.is_open():
                self.account_sheet.set_base_entry(
                    self._account_base_entry(game, account_id))
                self._show_surface(SURFACE_ACCOUNT)
                self.account_sheet.focus_first()
            else:
                self.edit_requested.emit(game, account_id, SURFACE_ACCOUNT)
            return
        if self.appearance_sheet.is_open():
            self._show_surface(SURFACE_APPEARANCE)
            self.appearance_sheet.focus_first()
        else:
            self.edit_requested.emit(game, account_id, SURFACE_APPEARANCE)

    def _on_subject_toon_picked(self, toon_name: str) -> None:
        """The subject row's switcher (handoff §4.3). The primary-toon write
        and the editor's re-entry on the new toon belong to the owner."""
        account_id = self.appearance_sheet.account_id()
        if self._sheet_game is None or not account_id:
            return
        self.subject_toon_chosen.emit(self._sheet_game, account_id, toon_name)

    def _on_sheet_remove(self) -> None:
        """The danger button. Confirmation and the delete belong to the owner
        (spec §3 "Remove"); the sheet stays until the owner closes it."""
        draft = self.account_sheet.draft()
        if draft is None or self._sheet_game is None or not draft.id:
            return
        self.account_remove_requested.emit(self._sheet_game, draft.id)

    # ── the choose-a-toon browser (spec §3 "Choose toon") ──────────────────

    def _on_choose_toon(self) -> None:
        draft = self.account_sheet.draft()
        if draft is None or self._sheet_game is None or not draft.id:
            return
        self.open_toon_browser(self._sheet_game, draft.id, self._sheet_toons,
                               self._sheet_primary, return_to="settings")

    def open_toon_browser(self, game: str, account_id: str, toons: list,
                          primary_name, return_to: str = "settings") -> None:
        """A shelf-level surface (handoff §4.7): the browser takes the shelf's
        slot on page 0 so the selector and hero stay put. An open sheet keeps
        its draft in memory; `return_to` says where Back / a pick lands."""
        self._browser_account = account_id
        self._browser_game = game
        self._browser_return_to = return_to
        self._stamp(f"{SHEET_STAMP_PREFIX} toon-browser {account_id}")
        draft = self.account_sheet.draft()
        if draft is not None and draft.id == account_id:
            display = draft.display_name
        else:
            entry = self.entry_for(game, account_id)
            display = (entry.label or entry.username) if entry is not None else account_id
        self.browser.open(game, account_id, display, toons, primary_name)
        self.shelf_stack.setCurrentIndex(SLOT_BROWSER)
        if self.in_focus_mode():
            self._go_to_page(PAGE_ROSTER)
        self.browser.focus_current()

    def close_toon_browser(self, primary_name=None) -> None:
        """Back to wherever the browser was opened from. With `primary_name`
        (a pick the owner just committed) the sheet's row follows and the
        hero is rebuilt for the new identity (handoff §6.3)."""
        self.shelf_stack.setCurrentIndex(SLOT_SHELF)
        self._browser_account = None
        self._browser_game = None
        game = self._sheet_game or self._party.active_game()
        if primary_name is not None:
            self._sheet_primary = primary_name
            if self.account_sheet.is_open():
                self.account_sheet.set_toons(self._sheet_toons, primary_name)
            look = self.appearance_sheet.draft()
            if look is not None and not look.is_dirty():
                # The session's look was for the toon the account no longer
                # shows. Untouched, it is dropped so the cross-link opens the
                # new toon's; with edits it stays, and still saves to the
                # toon they were made for.
                self.appearance_sheet.clear()
            self._rebuild_lineup(game)
        if self._browser_return_to == "settings" and self.account_sheet.is_open():
            self._go_to_page(PAGE_SHEET)
            self.account_sheet.choose_button.setFocus()

    def _rebuild_lineup(self, game: str) -> None:
        """Handoff §6.3: a primary-toon change is a new identity, not an
        animation between two, so the lineup is emptied and rebuilt rather
        than diffed into place."""
        self.hero.set_lineup([])
        self.refresh(game)

    def _on_toon_picked(self, toon_name: str) -> None:
        if self._browser_account is None:
            return
        self.toon_chosen.emit(self._browser_game, self._browser_account, toon_name)
