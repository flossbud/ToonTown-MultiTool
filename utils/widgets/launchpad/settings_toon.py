"""The Settings sheet in the toon look: a SheetFrame for the toon SheetHost.

Eight tabs: Features, Float strips, Sites, Games, App, Advanced, then Logs
and About. Features is built from the toon kit and wired to the shared
Settings rows (utils/widgets/settings_rows.py): the rows class below hands
the shared builders kit widgets with the names they expect, so every handler
(the Keep-Alive consent, the hotkey conflict prompt, the chat mode) is the
one the classic window runs.

INTERIM, until each page is converted: the other seven tabs show today's
group cards (utils/widgets/launchpad/settings_sheet.py builds them, as it
always has) inside the new pages. Nothing is left out; they are just not
in the toon look yet.

Wiring for the window: `sheet.rows` is the SettingsRows instance, as before.
"""
from __future__ import annotations

from PySide6.QtCore import QRect, QRectF, QSize, Qt, Signal
from PySide6.QtWidgets import QSizePolicy, QWidget

from utils import settings_keys as sk
from utils import toonkit as tk
from utils.hotkey_capture import ChordCaptureButton
from utils.toonkit import look
from utils.toonkit import tokens as T
from utils.widgets.launchpad.settings_sheet import (
    APP, FEATURE_CARDS, SettingsSheet, SheetSettingsRows,
)

look.register("settings")

TITLE = "Settings"
# key, label, description (the handoff's copy)
TABS = (
    ("features", "Features", "Extras that run while you play. All optional."),
    ("strips", "Float strips", "The controls that sit on each game window."),
    ("sites", "Sites", "Sites that open in a small window under the strip."),
    ("games", "Games", "Where each game lives and how it runs."),
    ("app", "App", "Look, motion and updates."),
    ("advanced", "Advanced", "Lower-level controls. Most players never need these."),
    ("logs", "Logs", "What the app has been doing this session."),
    ("about", "About", "A multitoon controller for Toontown Rewritten and Corporate Clash."),
)
SMALL_TABS = ("logs", "about")
NO_SITES = "Sites need the built-in web view, which this build does not have."

# The shared builders' label -> (title, description, is a sub-option). A
# sub-option shows no description: what the builders give as its helper
# becomes its tooltip.
COPY = {
    "Enable Keep-Alive": (
        "Keep-Alive",
        "Presses a key on idle toons so they stay in the game. Against TTR and CC ToS, "
        "so it is off by default. Use at your own risk.", False),
    "Action": ("Action", None, True),
    "Interval": ("Interval", None, True),
    "Enable Click Sync": (
        "Click Sync",
        "Mirrors your clicks to your other toons. Works when the windows have matching "
        "proportions.", False),
    "Show ghost cursors": (
        "Ghost Cursors",
        "Shows each toon’s glove cursor on its own window while Click Sync mirrors "
        "your mouse there.", False),
    "Ghost cursors can use card controls": ("Ghost cursors can use card controls", None, True),
}
CHAT_COPY = {
    sk.CHAT_HANDLING_FOCUSED_ONLY: ("Focused toon only",
                                    "Chat affects only the toon you are playing"),
    sk.CHAT_HANDLING_ALL_TOONS: ("All toons", "Mirror chat to every active toon"),
    sk.CHAT_HANDLING_KEYSET_DYNAMIC: ("Keyset dynamic",
                                      "Mirror to toons on the default keyset"),
    sk.CHAT_HANDLING_PER_TOON: ("Per-toon", "Pick the toons one by one"),
}
CHAT_TITLE = "Chat handling"
HOTKEYS_TITLE = "Hotkeys"
INSTANT_TITLE = "Instant action"
SWITCH_ACCENT = {"keep_alive": T.CATEGORY["features"], "click_sync": T.FEATURE["click_sync"]}


class ChordKey(ChordCaptureButton):
    """The press-to-record hotkey control as a soft key. The capture is
    ChordCaptureButton's own; only the drawing is new. While it records it
    is pressed in and blue."""

    lip = T.LIP_KEY
    MIN_W = 92
    PAD = 14

    def __init__(self, chord_text, on_chord, parent=None, *, on_capture_end=None,
                 is_dark: bool = True):
        super().__init__(chord_text, on_chord, parent, on_capture_end=on_capture_end)
        self.t = T.tokens(is_dark)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.setFlat(True)

    def apply_theme(self, is_dark: bool) -> None:
        self.t = T.tokens(bool(is_dark))
        self.update()

    def _bound(self) -> bool:
        return self._chord_text is not None and not self.is_capturing()

    def _font(self):
        return tk.fonts.mono(11.5, 500) if self._bound() else tk.fonts.ui(12, 700)

    def sizeHint(self) -> QSize:                       # noqa: N802
        w = round(tk.paint.text_width(self.text(), self._font())) + 2 * self.PAD
        return QSize(max(self.MIN_W, w), T.H_KEY + self.lip)

    minimumSizeHint = sizeHint                         # noqa: N815

    def focus_shape(self):
        return QRectF(0, 0, self.width(), self.height() - self.lip), T.R_KEY

    def focusInEvent(self, e) -> None:
        super().focusInEvent(e)
        tk.FocusRing.focus_in(self, e.reason())

    def focusOutEvent(self, e) -> None:
        tk.FocusRing.focus_out(self)
        super().focusOutEvent(e)

    def mousePressEvent(self, e) -> None:
        tk.FocusRing.pointer_used()
        super().mousePressEvent(e)

    def paintEvent(self, _e) -> None:
        from PySide6.QtGui import QPainter
        t = self.t
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        p.setPen(Qt.NoPen)
        if not self.isEnabled():
            p.setOpacity(T.DIM)
        recording = self.is_capturing()
        if recording:
            face, edge, ink = t.sel, t.seld, t.sel_ink
        else:
            face = t.key_hover if self.underMouse() and self.isEnabled() else t.kbg
            edge = t.kbd
            ink = t.ktx if self._chord_text is not None else t.tx2
        down = recording or self.isDown()
        inner = tk.paint.slab(
            p, QRectF(0, 0, self.width(), self.height() - self.lip), T.R_KEY, face,
            edge=edge, border=T.BORDER, lip=T.LIP_PRESSED if down else self.lip,
            lip_color=edge, drop=T.PRESS_DROP if down else 0)
        tk.paint.text_line(p, inner.adjusted(self.PAD - 2, 0, -(self.PAD - 2), 0), self.text(),
                           self._font(), ink, Qt.AlignCenter)
        p.end()


class _MoreKey(tk.SoftKey):
    """Show N more / Show less, for the hotkeys below the fold."""

    def __init__(self, parent=None, is_dark: bool | None = None):
        super().__init__("", "plain", "launcher", icon="chevron_down", parent=parent,
                         is_dark=is_dark)

    def set_state(self, *, expanded: bool, more_count: int) -> None:
        self.setText("Show less" if expanded else f"Show {more_count} more")
        self.set_icon("chevron_up" if expanded else "chevron_down")


class _KeyLine(tk.ToonWidget):
    """One key on a line of its own, at the sub-options' indent."""

    def __init__(self, key: QWidget, indent: int = 25, parent=None,
                 is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._key, self._indent = key, indent
        key.setParent(self)
        key.show()

    def height_for(self, _width: int) -> int:
        return self._key.sizeHint().height() + 12

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(200, self.height_for(200))

    def _place(self) -> None:
        hint = self._key.sizeHint()
        self._key.setGeometry(QRect(self._indent, 2, hint.width(), hint.height()))

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._place()

    def event(self, e) -> bool:
        if e.type() == e.Type.LayoutRequest:
            self._place()
        return super().event(e)


class ToonSettingsRows(SheetSettingsRows):
    """The shared Settings rows, with toon-kit widgets for the Features
    cards (Keep-Alive, Click Sync, Hotkeys, Chat handling). The other cards
    still get the sheet material, until their pages are converted."""

    def _toon(self) -> bool:
        return self._card_id in FEATURE_CARDS

    def _v2_row(self, label, helper=None):
        if not self._toon():
            return super()._v2_row(label, helper)
        if self._card_id == "hotkeys":
            return tk.Row(label, None, sub=True, is_dark=self._is_dark)
        title, description, sub = COPY.get(label, (label, helper, False))
        row = tk.Row(title, description, sub=sub, is_dark=self._is_dark)
        if sub and helper:
            row.setToolTip(helper)
        return row

    def _v2_switch(self, checked, accent_key):
        if not self._toon():
            return super()._v2_switch(checked, accent_key)
        return tk.Switch(bool(checked), SWITCH_ACCENT.get(self._card_id, T.CATEGORY["features"]),
                         is_dark=self._is_dark)

    def _v2_segment(self, options, accent_key, stretch=False):
        if not self._toon():
            return super()._v2_segment(options, accent_key, stretch)
        return tk.Segmented(list(options), is_dark=self._is_dark)

    def _hotkey_chord_button(self, chord_text, on_chord, on_capture_end):
        return ChordKey(chord_text, on_chord, on_capture_end=on_capture_end,
                        is_dark=self._is_dark)

    def _hotkey_slot_picker(self):
        return tk.DropKey(180, is_dark=self._is_dark)

    def _hotkey_more_parts(self):
        container = tk.SubRows(is_dark=self._is_dark)
        toggle = _MoreKey(is_dark=self._is_dark)
        return container, container.add, toggle, _KeyLine(toggle, is_dark=self._is_dark)

    def _chat_mode_picker(self, items, accent_key):
        return tk.OptionPicker(
            [(value, *CHAT_COPY.get(value, (title, description)))
             for value, title, description in items], is_dark=self._is_dark)


class _Parts(SettingsSheet):
    """Today's Settings sheet as a builder: it makes the rows and the group
    cards, and the toon sheet shows them. It is never shown itself."""

    ROWS_CLASS = ToonSettingsRows
    FEATURES_GROUP = False
    APP_GROUPS = (
        ("app", APP, ("appearance", "updates", "macos")),
        ("advanced", (T.CATEGORY["advanced"], "Advanced"), ("diagnostics", "storage")),
    )


class ToonSettingsSheet(tk.SheetFrame):
    """Settings, for the toon SheetHost: host.open(sheet)."""

    TITLE = TITLE
    tab_changed = Signal(str)

    def __init__(self, settings_manager, keymap_manager=None, credentials_manager=None,
                 logs_widget: QWidget | None = None, is_dark: bool | None = None,
                 parent=None, web_panels=None, arranger=None):
        super().__init__(TITLE, parent, is_dark)
        self._sm = settings_manager
        self._parts = _Parts(settings_manager, keymap_manager, credentials_manager,
                             logs_widget=logs_widget, is_dark=self._dark, parent=self,
                             web_panels=web_panels, arranger=arranger)
        self._parts.hide()
        self.rows = self._parts.rows
        self.rows.set_dialog_parent(self)
        self._own_heads: list = []

        self.set_tabs([tk.Tab(key, label, T.CATEGORY[key], small=key in SMALL_TABS,
                              gap_before=key == SMALL_TABS[0])
                       for key, label, _d in TABS])
        self._tab_pages: dict[str, tk.Page] = {}
        for key, label, description in TABS:
            page = tk.Page(label, description, is_dark=self._dark)
            self._tab_pages[key] = page
            getattr(self, f"_fill_{key}")(page)
            self.add_page(key, page)
        self.features_page = self._tab_pages["features"]
        self.logs_page = self._tab_pages["logs"]
        self.about_page = self._tab_pages["about"]
        self.page_changed.connect(self.tab_changed)
        self._set_art(self.current())

    # ── public API (as the sheet it replaces) ───────────────────────────
    def tab(self) -> str:
        return self.current()

    def set_tab(self, key: str) -> None:
        """Show a tab; silent unless it changes."""
        if key in self._tab_pages and key != self.current():
            self.show_page(key)
            self.tab_changed.emit(key)

    def keep_alive_row(self):
        return self._keep_alive_row

    def highlight_keep_alive(self) -> None:
        """Show Features with the Keep-Alive row in view."""
        self.set_tab("features")
        self.features_page.ensure_visible(self._keep_alive_row)

    def show_page(self, key: str, animate: bool = True) -> None:
        self._set_art(key)
        super().show_page(key, animate)

    # ── Features (toon kit) ─────────────────────────────────────────────
    def _rows_of(self, card_id: str) -> list:
        sink = self._parts._sinks.get(card_id)
        return list(sink.rows) if sink is not None else []

    def _fill_features(self, page: tk.Page) -> None:
        rows = self.rows
        parts = self._parts

        master, *options = self._rows_of("keep_alive")
        self._keep_alive_row = page.add(master)
        self._keep_alive_options = tk.SubRows(is_dark=self._dark)
        for row in options:
            self._keep_alive_options.add(row)
        page.add(self._keep_alive_options)

        click_sync, ghost, ghost_control = self._rows_of("click_sync")
        page.add(click_sync)
        page.add(ghost)
        rows._ghost_switch.set_accent(T.FEATURE["ghost"])
        ghost_control.control_widget.set_accent(T.FEATURE["ghost"])
        ghost_options = tk.SubRows(is_dark=self._dark)
        ghost_options.add(ghost_control)
        page.add(ghost_options)

        # Instant action: the launchpad's own (the classic window has none).
        instant = tk.Row(INSTANT_TITLE, parts.INSTANT_ACTION_HELP, is_dark=self._dark)
        switch = tk.Switch(parts._instant_action_on(), T.FEATURE["instant_action"],
                           is_dark=self._dark)
        parts._wire_instant_toggle(switch)
        instant.set_control(switch)
        self._instant_row = page.add(instant)

        chat = tk.Row(CHAT_TITLE, parts._sinks["chat_handling"].sub, is_dark=self._dark)
        chat.set_full_width_control(rows._chat_handling_tiles)
        self._chat_row = page.add(chat)

        hotkeys_sink = parts._sinks["hotkeys"]
        self._hotkeys_row = page.add(tk.Row(HOTKEYS_TITLE, hotkeys_sink.sub, is_dark=self._dark))
        first = tk.SubRows(is_dark=self._dark)
        more = rows._hotkey_more_container
        for item in hotkeys_sink.rows:
            if item is more:
                continue
            if isinstance(item, tk.Row):
                first.add(item)
        page.add(first)
        key_line = next(w for w in hotkeys_sink.rows if isinstance(w, _KeyLine))
        page.add(key_line)
        page.add(more)
        more.hide()                               # folded until Show more

        # A changed setting makes the sticker bop.
        for sw in page.findChildren(tk.Switch):
            sw.toggled.connect(self._bop)
        for seg in page.findChildren(tk.Segmented):
            seg.index_changed.connect(self._bop)
        rows._chat_handling_tiles.value_changed.connect(self._bop)

    def _bop(self, *_a) -> None:
        self.bop()

    # ── the other tabs (interim: today's cards in the new pages) ────────
    def _add_cards(self, page: tk.Page, *names: str) -> int:
        added = 0
        for name in names:
            card = self._parts._cards.get(name)
            if card is not None:
                page.add(card)
                added += 1
        return added

    def _fill_strips(self, page: tk.Page) -> None:
        self._add_cards(page, "strips")

    def _fill_sites(self, page: tk.Page) -> None:
        if not self._add_cards(page, "integrations"):
            page.add(tk.Note(NO_SITES, rule=False, is_dark=self._dark))

    def _fill_games(self, page: tk.Page) -> None:
        self._add_cards(page, "game_windows", "ttr", "cc")

    def _fill_app(self, page: tk.Page) -> None:
        self._add_cards(page, "app")

    def _fill_advanced(self, page: tk.Page) -> None:
        self._add_cards(page, "advanced")

    def _fill_logs(self, page: tk.Page) -> None:
        logs = self._parts.logs_widget
        if logs is not None:
            # Interim: today's console is narrower here than in the old
            # sheet. Its status line gives way so the Copy / Export / Clear
            # keys keep their words.
            status = getattr(logs, "status", None)
            if isinstance(status, QWidget):
                status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                status.setMinimumWidth(0)
                row = status.parentWidget()
                if row is not None and row.layout() is not None:
                    row.layout().setStretchFactor(status, 1)
            page.set_body(logs)
        elif self._parts._logs_note is not None:
            page.add(self._parts._logs_note)

    def _fill_about(self, page: tk.Page) -> None:
        page.add(self._parts.about_card)

    # ── sticker ─────────────────────────────────────────────────────────
    def _set_art(self, key: str) -> None:
        index = next((i for i, (k, _l, _d) in enumerate(TABS) if k == key), 0)
        image, crop = tk.art.head_for(index, self._own_heads)
        self.sticker.set_head(image, crop)

    def refresh_art(self) -> None:
        """Look again for the player's own toons (called on every open)."""
        self._own_heads = tk.art.own_heads(self._sm)
        self._set_art(self.current())

    # ── theme and events ────────────────────────────────────────────────
    def apply_theme(self, is_dark: bool) -> None:
        super().apply_theme(is_dark)
        self._parts.apply_theme(self._dark)       # the interim cards and the rows

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.refresh_art()
        # Accounts may have changed while the sheet was closed, so the
        # launch-slot pickers repopulate (as SettingsTab.showEvent does).
        if getattr(self.rows, "_hotkey_accounts_provider", None) is not None:
            self.rows._rebuild_hotkey_slot_rows()
