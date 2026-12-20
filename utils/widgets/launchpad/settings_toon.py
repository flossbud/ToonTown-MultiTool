"""The Settings sheet in the toon look: a SheetFrame for the toon SheetHost.

Eight tabs: Features, Float strips, Sites, Games, App, Advanced, then Logs
and About, every one built from the toon kit.

No setting's logic lives here. The rows of Features, Games, App and Advanced
come from the shared Settings rows (utils/widgets/settings_rows.py): the
rows class below hands the shared builders kit widgets with the names they
expect, so every handler (the Keep-Alive consent, the hotkey conflict
prompt, the install pickers, the update check) is the one the classic
window runs. Float strips and Instant action are StripSettingsLogic, Game
windows is GameWindowsLogic, Sites calls the web panels controller through
integrations.py, and Logs is logs_toon.py over the console's own model.

Wiring for the window: `sheet.rows` is the SettingsRows instance, as before.
"""
from __future__ import annotations

import html
import re
import sys

from PySide6.QtCore import QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QSizePolicy, QWidget

from utils.widget_text import qt_text
from utils import settings_keys as sk
from utils import toonkit as tk
from utils.asset_paths import asset_path
from utils.hotkey_capture import ChordCaptureButton
from utils.toonkit import look
from utils.toonkit import tokens as T
from utils.widgets.launchpad import game_windows as gw
from utils.widgets.launchpad import integrations as sites_ui
from utils.widgets.launchpad.strip_settings import StripSettingsLogic
from utils.widgets.settings_rows import SettingsRows

look.register("settings")

TITLE = "Settings"
# key, label, description (the handoff's copy)
TABS = (
    ("features", "Features", "Extras that run with TTMT. All optional."),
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
# becomes its tooltip. KEEP: the builders' own helper text.
KEEP = object()
COPY = {
    "Enable Keep-Alive": (
        "Keep-Alive",
        "Presses a key on idle toons so they don't automatically log off. Against TTR and "
        "CC ToS, so it is off by default. Use at your own risk.", False),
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
    # Games
    "Strict keyset separation (TTR)": (
        "Strict keyset separation",
        "Keep each toon on its own assigned keys no matter which window is in front. "
        "Turn off to control the front window with the default keys.", False),
    "Hide CC launch console": (
        "Hide CC launch console", "Turn off to see TTCCLauncher output when debugging.",
        False),
    # App
    "Theme": ("Appearance", "Follow the system, or pick a theme.", False),
    "Reduce motion": (
        "Reduce motion",
        "System follows your desktop’s reduce-motion setting. Choose On or Off to "
        "override.", False),
    # Advanced. The switch records what the app does (with it off the logger
    # keeps nothing but credential diagnostics), which is what the design's
    # words say.
    "Enable Logging": ("Enable logging", "Records what the app does. Read it under Logs.",
                       False),
    "Input Backend": ("Input backend", KEEP, False),
    "Clear Stored Credentials": ("Clear stored credentials", KEEP, False),
}
VERSION_LABEL = "Check for updates now"        # the shared builders' label for it
VERSION_TITLE = "Version"
VERSION_PREFIX = "Current build: "
UP_TO_DATE = "You're on the latest version."
INSTALL_TITLE = "Install folder"
NO_FOLDER = "Not set yet. Click Browse or Auto-detect."   # until the rows report one
ERROR_COLOR = "#e05252"                        # what the shared rows colour a problem
GAME_WINDOWS_TITLE = "Game windows"
SITES_NOTE = "The switch on each site shows or hides its button on every strip."
PRELOAD_HELP = ("Sites load in the background, so sign-in and in-game prompts happen "
                "once, up front.")
REPO_URL = "https://github.com/flossbud/ToonTown-MultiTool"
BUG_URL = "https://github.com/flossbud/ToonTown-MultiTool/issues/new"
PRIVACY_URL = "https://github.com/flossbud/ToonTown-MultiTool/blob/main/PRIVACY.md"
DROPPED_CONTROLS = ("start_in_float_ui_switch",)     # shared rows the sheet leaves out
ABOUT_TEXT = ("A multitoon controller for Toontown Rewritten and Corporate Clash. "
              "Made by Flossbud.")
ABOUT_LINKS = (("github.com/flossbud/ToonTown-MultiTool", REPO_URL),
               ("Report a bug", BUG_URL), ("Privacy Policy", PRIVACY_URL))
# Which shared card's rows go on which page, in order.
PAGE_CARDS = {"app": ("appearance", "updates", "macos"),
              "advanced": ("diagnostics", "storage")}
GAMES = (("ttr", "ttr.png"), ("cc", "cc.png"))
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
# A card's switches take its page's colour, but for Click Sync's pink.
CARD_ACCENT = {
    "keep_alive": T.CATEGORY["features"], "click_sync": T.FEATURE["click_sync"],
    "hotkeys": T.CATEGORY["features"], "chat_handling": T.CATEGORY["features"],
    "ttr": T.CATEGORY["games"], "cc": T.CATEGORY["games"],
    "appearance": T.CATEGORY["app"], "updates": T.CATEGORY["app"], "macos": T.CATEGORY["app"],
    "diagnostics": T.CATEGORY["advanced"], "storage": T.CATEGORY["advanced"],
}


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
        self.setAccessibleDescription(self.text())

    def setText(self, text: str) -> None:              # noqa: N802
        """The chord (or the recording prompt) is the description: the row
        it sits on names the key."""
        super().setText(text)
        self.setAccessibleDescription(text)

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
        row = self.parentWidget()
        if isinstance(row, tk.ToonWidget):
            p.setOpacity(row.fade())               # it fades in with its row
        if not self.isEnabled():
            p.setOpacity(p.opacity() * T.DIM)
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


class _CardSink:
    """Stands in for a CardSurface while the shared builders run: keeps the
    card's rows, and passes header buttons and the sub line to the sheet."""

    def __init__(self, sheet: "ToonSettingsSheet", card_id: str, title: str,
                 sub: str | None):
        self.card_id = card_id
        self.title = title
        self.sub = sub if sub and sub.strip() else None
        self.rows: list = []
        self._sheet = sheet

    def add_row(self, widget, stretch: int = 0) -> None:
        self.rows.append(widget)

    def add_header_button(self, button) -> None:
        self._sheet._card_header_button(self.card_id, button)

    def set_sub(self, text: str, *, color_override: str | None = None,
                rich_text: bool = False, mono: bool = False) -> None:
        self._sheet._card_sub(self.card_id, text, color_override, rich_text, mono)

    def set_sub_widget(self, widget) -> None:
        self.rows.insert(0, widget)

    def apply_theme(self, is_dark: bool, animate: bool = False) -> None:
        pass

    def pulse_highlight(self) -> None:
        pass


class _PageStub:
    """What the builders take as `page`: they insert each card before the
    last layout item. The sheet lays out the cards itself, so this is inert."""

    class _Layout:
        def count(self) -> int:
            return 1

        def insertWidget(self, *_a, **_k) -> None:   # noqa: N802 (Qt name)
            pass

    def __init__(self):
        self._panel_layout = self._Layout()


class ToonSettingsRows(SettingsRows):
    """The shared Settings rows, built from toon-kit widgets and handed to
    the sheet card by card."""

    def __init__(self, sheet: "ToonSettingsSheet", *args, is_dark: bool = True, **kwargs):
        super().__init__(*args, **kwargs)
        self._sheet = sheet
        self._is_dark = is_dark
        self._card_id = None

    # Cards -> sinks. A builder makes a card, then its rows, so the rows that
    # follow belong to that card.
    def _new_card(self, card_id, *args, **kwargs):
        self._card_id = card_id
        return self._sheet._new_sink(card_id, kwargs.get("title", ""), kwargs.get("sub"))

    def _hotkey_actions(self):
        # The launchpad's list: no cluster scaling, the cards toggle is the
        # strips' hide / show (utils/widgets/launchpad/hotkeys.py).
        from utils.widgets.launchpad import hotkeys
        return hotkeys.actions()

    def _apply_rows_theme(self, is_dark):
        self._is_dark = is_dark
        super()._apply_rows_theme(is_dark)

    def _v2_row(self, label, helper=None):
        dark = self._is_dark
        if self._card_id == "hotkeys":
            return tk.Row(label, None, sub=True, is_dark=dark)
        if label == VERSION_LABEL:
            row = tk.Row(VERSION_TITLE, None, is_dark=dark)
            row.set_helper_filter(version_line)
            row.helper_widget.setText(helper or "")
            return row
        title, description, sub = COPY.get(label, (label, KEEP, False))
        if description is KEEP:
            description = (helper or "").strip() or None
        row = tk.Row(title, description, sub=sub, is_dark=dark)
        if sub and helper:
            row.setToolTip(qt_text(helper))
        return row

    def _v2_switch(self, checked, accent_key):
        return tk.Switch(bool(checked), CARD_ACCENT.get(self._card_id, T.CATEGORY["features"]),
                         is_dark=self._is_dark)

    def _v2_segment(self, options, accent_key, stretch=False):
        return tk.Segmented(list(options), is_dark=self._is_dark)

    def _v2_button(self, text, tone="neutral"):
        return tk.SoftKey(text, "danger" if tone == "danger" else "plain", display=True,
                          is_dark=self._is_dark)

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


def version_line(text: str) -> tuple[str, str, bool]:
    """The Version row's line, from what the update check reports: the
    build in the mono face; a problem in plain words."""
    from utils import build_info
    text = (text or "").strip()
    if text.startswith(VERSION_PREFIX):
        return text[len(VERSION_PREFIX):], "tx2", True
    if text == UP_TO_DATE:
        return f"{build_info.version_string()} · up to date", "tx2", True
    return text, "tx2", False


def plain_text(rich: str) -> str:
    """Rich text without its tags, its runs of spaces closed up."""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", rich))).strip()


class _Link(tk.ToonWidget):
    """A line of text that opens a page: underlined, in the link ink,
    brighter under the pointer."""

    clicked = Signal()
    a11y_role = tk.a11y.Role.Link

    def __init__(self, text: str, px: float = 13, parent=None, is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._text = text
        self._font = tk.fonts.ui(px, 500)
        self._font.setUnderline(True)
        self._hot = False
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_Hover, True)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setAccessibleName(text)

    def text(self) -> str:
        return self._text

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(round(tk.paint.text_width(self._text, self._font)) + 4,
                     self._font.pixelSize() + 8)

    minimumSizeHint = sizeHint                         # noqa: N815

    def focus_shape(self):
        return QRectF(self.rect()), 6

    def focusInEvent(self, e) -> None:
        super().focusInEvent(e)
        tk.FocusRing.focus_in(self, e.reason())

    def focusOutEvent(self, e) -> None:
        tk.FocusRing.focus_out(self)
        super().focusOutEvent(e)

    def enterEvent(self, e) -> None:
        self._hot = True
        self.update()

    def leaveEvent(self, e) -> None:
        self._hot = False
        self.update()

    def mousePressEvent(self, e) -> None:
        tk.FocusRing.pointer_used()
        e.accept()

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()

    def click(self) -> None:
        self.clicked.emit()

    def keyPressEvent(self, e) -> None:
        if e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space) and not e.isAutoRepeat():
            tk.FocusRing.keyboard_used()
            self.clicked.emit()
            e.accept()
        else:
            e.ignore()

    def paintEvent(self, _e) -> None:
        t = self.t
        p = self.painter()
        tk.paint.text_line(p, QRectF(self.rect()), self._text, self._font,
                           t.link_hover if self._hot else t.link, Qt.AlignCenter, elide=False)
        p.end()


class AboutPanel(tk.ToonWidget):
    """About: the wordmark, the version, one line, the links; centred."""

    LOGO_H = 56
    GAP = 10
    PAD = (20, 28)
    TEXT_W = 380
    LINK_GAP = 16

    def __init__(self, parent=None, is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        from utils import build_info
        self._logos: dict[bool, QPixmap] = {}
        self._version = build_info.version_string()
        self._version_font = tk.fonts.mono(12, 400)
        self._text = tk.paint.Wrapped(ABOUT_TEXT, tk.fonts.ui(13, 400), 1.5, center=True)
        self.links: list[_Link] = []
        for i, (text, url) in enumerate(ABOUT_LINKS):
            link = _Link(text, 13 if i == 0 else 12, parent=self, is_dark=self._dark)
            link.clicked.connect(lambda url=url: self._open(url))
            self.links.append(link)
        policy = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def version(self) -> str:
        return self._version

    def _open(self, url: str) -> None:
        # Through utils.open_url (Qt's own opener fails inside an AppImage).
        from utils import open_url as opener
        opener.open_url(url)

    def _logo(self) -> QPixmap:
        dark = self._dark
        if dark not in self._logos:
            name = "ttmt_logo_textonly.png" if dark else "ttmt_logo_textonly_shadow.png"
            self._logos[dark] = QPixmap(asset_path(f"logos/{name}"))
        return self._logos[dark]

    def _text_w(self, width: int) -> int:
        return max(120, min(self.TEXT_W, width - 2 * self.PAD[0]))

    def _lines(self, width: int) -> dict:
        """y of each piece."""
        y = self.PAD[1]
        out = {"logo": y}
        y += self.LOGO_H + self.GAP
        out["version"] = y
        y += 16 + self.GAP
        out["text"] = y
        y += self._text.layout(self._text_w(width)) + self.GAP
        out["link"] = y
        y += self.links[0].sizeHint().height() + 2
        out["more"] = y
        y += self.links[1].sizeHint().height()
        out["end"] = y + self.PAD[1]
        return out

    def height_for(self, width: int) -> int:
        return self._lines(width)["end"]

    def hasHeightForWidth(self) -> bool:               # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:       # noqa: N802
        return self.height_for(width)

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(420, self.height_for(420))

    def _place(self) -> None:
        width = self.width()
        if width <= 0:
            return
        at = self._lines(width)
        first, *rest = self.links
        hint = first.sizeHint()
        first.setGeometry(QRect((width - hint.width()) // 2, at["link"], hint.width(),
                                hint.height()))
        total = sum(k.sizeHint().width() for k in rest) + self.LINK_GAP * (len(rest) - 1)
        x = (width - total) // 2
        for link in rest:
            hint = link.sizeHint()
            link.setGeometry(QRect(x, at["more"], hint.width(), hint.height()))
            x += hint.width() + self.LINK_GAP

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._place()

    def paintEvent(self, _e) -> None:
        t = self.t
        p = self.painter()
        width = self.width()
        at = self._lines(width)
        logo = self._logo()
        if not logo.isNull():
            p.setRenderHint(p.RenderHint.SmoothPixmapTransform, True)
            w = logo.width() * self.LOGO_H / max(1, logo.height())
            p.drawPixmap(QRectF((width - w) / 2.0, at["logo"], w, self.LOGO_H), logo,
                         QRectF(logo.rect()))
        tk.paint.text_line(p, QRectF(0, at["version"], width, 16), self._version,
                           self._version_font, t.tx2, Qt.AlignCenter)
        tw = self._text_w(width)
        self._text.layout(tw)
        self._text.draw(p, (width - tw) / 2.0, at["text"], t.tx2)
        p.end()


class ToonSettingsSheet(StripSettingsLogic, gw.GameWindowsLogic, tk.SheetFrame):
    """Settings, for the toon SheetHost: host.open(sheet)."""

    TITLE = TITLE
    tab_changed = Signal(str)
    _strip_setting = Signal(str)
    _logging_setting = Signal(bool)

    def __init__(self, settings_manager, keymap_manager=None, credentials_manager=None,
                 logs_widget: QWidget | None = None, is_dark: bool | None = None,
                 parent=None, web_panels=None, arranger=None):
        super().__init__(TITLE, parent, is_dark)
        self._sm = settings_manager
        self._web_panels = web_panels
        self._arranger = arranger
        self._sinks: dict[str, _CardSink] = {}
        self._path_rows: dict[str, tk.Row] = {}
        self._own_heads: list = []
        self._dropped = QWidget(self)            # keeps dropped rows alive, hidden
        self._dropped.hide()

        # The shared rows: built once, into sinks, then laid out on pages.
        self.rows = ToonSettingsRows(self, settings_manager, keymap_manager,
                                     credentials_manager, dialog_parent=self,
                                     is_dark=self._dark)
        stub = _PageStub()
        self.rows._build_general_page(stub)
        self.rows._build_games_page(stub)
        self.rows._build_features_page(stub)
        self.rows._build_advanced_page(stub)

        self.set_tabs([tk.Tab(key, label, T.CATEGORY[key], small=key in SMALL_TABS,
                              gap_before=key == SMALL_TABS[0])
                       for key, label, _d in TABS])
        self._tab_pages: dict[str, tk.Page] = {}
        for key, label, description in TABS:
            page = tk.Page(label, description, is_dark=self._dark)
            self._tab_pages[key] = page
            getattr(self, f"_fill_{key}")(page, logs_widget) if key == "logs" \
                else getattr(self, f"_fill_{key}")(page)
            self.add_page(key, page)
            self._bop_on_change(page)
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

    # ── sinks (called by the shared builders) ───────────────────────────
    def _new_sink(self, card_id: str, title: str, sub) -> _CardSink:
        sink = _CardSink(self, card_id, title, sub)
        self._sinks[card_id] = sink
        if card_id in dict(GAMES):
            # A game card's sub line is its install folder and its header
            # buttons are Browse and Auto-detect: here they are one row.
            self._path_rows[card_id] = tk.Row(INSTALL_TITLE, NO_FOLDER, is_dark=self._dark)
        return sink

    def _card_header_button(self, card_id: str, button) -> None:
        row = self._path_rows.get(card_id)
        if row is not None:
            row.add_control(button)

    def _card_sub(self, card_id, text, color_override, rich_text, mono) -> None:
        row = self._path_rows.get(card_id)
        if row is None:
            return
        text = plain_text(text) if rich_text else (text or "").strip()
        if (color_override or "").lower() == ERROR_COLOR:
            row.set_description(text, "danger_text")
        else:
            row.set_description(text, "path_ink", mono=True, boxed=True)

    def _rows_of(self, card_id: str) -> list:
        """A card's rows, without the ones this sheet drops."""
        sink = self._sinks.get(card_id)
        rows = []
        for row in (sink.rows if sink is not None else []):
            control = getattr(row, "control_widget", None)
            if control is not None and control.objectName() in DROPPED_CONTROLS:
                row.setParent(self._dropped)
                continue
            rows.append(row)
        return rows

    def _bop_on_change(self, page: tk.Page) -> None:
        """A changed setting makes the sticker bop."""
        for sw in page.findChildren(tk.Switch):
            sw.toggled.connect(self._bop)
        for seg in page.findChildren(tk.Segmented):
            seg.index_changed.connect(self._bop)
        for picker in page.findChildren(tk.OptionPicker):
            picker.value_changed.connect(self._bop)

    def _bop(self, *_a) -> None:
        self.bop()

    def _row(self, title: str, description: str | None, control: QWidget | None = None,
             sub: bool = False) -> tk.Row:
        row = tk.Row(title, None if sub else description, sub=sub, is_dark=self._dark)
        if sub and description:
            row.setToolTip(qt_text(description))
        if control is not None:
            control.setAccessibleName(title)
            row.set_control(control)
        return row

    def _switch(self, on: bool, accent: str, slot) -> tk.Switch:
        sw = tk.Switch(bool(on), accent, is_dark=self._dark)
        sw.toggled.connect(slot)
        return sw

    # ── Features ────────────────────────────────────────────────────────
    def _fill_features(self, page: tk.Page) -> None:
        rows = self.rows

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
        switch = tk.Switch(self._instant_action_on(), T.FEATURE["instant_action"],
                           is_dark=self._dark)
        self._wire_instant_toggle(switch)
        self._instant_row = page.add(self._row(INSTANT_TITLE, self.INSTANT_ACTION_HELP, switch))

        chat = tk.Row(CHAT_TITLE, self._sinks["chat_handling"].sub, is_dark=self._dark)
        chat.set_full_width_control(rows._chat_handling_tiles)
        self._chat_row = page.add(chat)

        hotkeys_sink = self._sinks["hotkeys"]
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

    # ── Float strips ────────────────────────────────────────────────────
    def _fill_strips(self, page: tk.Page) -> None:
        accent = T.CATEGORY["strips"]
        dark = self._dark
        self._strip_style = tk.Segmented(list(self.STYLE_LABELS), self._strip_style_index(),
                                         is_dark=dark)
        self._strip_style.index_changed.connect(self._pick_strip_style)
        page.add(self._row(self.STYLE_TITLE, self.STYLE_HELP, self._strip_style))

        self._strip_size = tk.Segmented(list(self.SIZE_LABELS), is_dark=dark)
        self._strip_size.index_changed.connect(self._pick_size)
        self._size_row = page.add(self._row(self.SIZE_TITLE, self.SIZE_HELP, self._strip_size))
        self._sync_size_row()

        labels, index, opacity = self._backdrop_state()
        self._strip_backdrop = tk.Segmented(labels, index, is_dark=dark)
        self._strip_backdrop.index_changed.connect(self._pick_backdrop)
        page.add(self._row(self.BACKDROP_TITLE, self.BACKDROP_HELP, self._strip_backdrop))
        self._backdrop_opacity = tk.Slider(
            opacity, sk.FLOAT_STRIP_BACKDROP_OPACITY_MIN, sk.FLOAT_STRIP_BACKDROP_OPACITY_MAX,
            step=5, accent=accent, is_dark=dark)
        self._backdrop_opacity.value_changed.connect(self._preview_backdrop_opacity)
        self._backdrop_opacity.value_committed.connect(self._commit_backdrop_opacity)
        # Shown only while Solid is picked.
        self._backdrop_opacity_row = tk.SubRows(is_dark=dark)
        self._backdrop_opacity_row.add(self._row(self.OPACITY_TITLE, self.OPACITY_HELP,
                                                 self._backdrop_opacity, sub=True))
        page.add(self._backdrop_opacity_row)

        self._reset_strips = tk.SoftKey("Reset", display=True, is_dark=dark)
        self._reset_strips.clicked.connect(self._reset_strips_clicked)
        self._reset_strips.clicked.connect(self._reset_strips.pop)
        page.add(self._row(self.RESET_TITLE, self.RESET_HELP, self._reset_strips))

        self._hide_toggle = self._switch(self._hide_window_on(), accent, self._set_hide_window)
        page.add(self._row(self.HIDE_TITLE, self.HIDE_HELP, self._hide_toggle))
        self._tray_toggle = self._switch(self._tray_on(), accent, self._set_tray)
        page.add(self._row(self.TRAY_TITLE, self.TRAY_HELP, self._tray_toggle))

        self._sync_backdrop_rows()
        self._watch_strip_settings()

    # ── Sites ───────────────────────────────────────────────────────────
    def _fill_sites(self, page: tk.Page) -> None:
        panels = self._web_panels
        self.site_rows: dict[str, tk.Row] = {}
        if panels is None or not panels.available():
            page.add(tk.Note(NO_SITES, rule=False, is_dark=self._dark))
            return
        accent, dark = T.CATEGORY["sites"], self._dark
        self._site_parts: dict[str, tuple] = {}
        for site in sites_ui.SITES:
            row = tk.Row(site.name, None, is_dark=dark)
            emblem = tk.Emblem(QPixmap(asset_path(site.emblem)), is_dark=dark)
            row.set_leading(emblem)
            key = None
            if sites_ui.has_connect(site):
                key = tk.SoftKey("Connect", display=True, is_dark=dark)
                key.clicked.connect(lambda sid=site.id: sites_ui.toggle_connection(panels, sid))
            switch = self._switch(panels.site_state(site.id).show_on_strips, accent,
                                  lambda on, sid=site.id: panels.set_show_on_strips(sid, bool(on)))
            switch.setToolTip(qt_text(f"Show {site.name} on strips"))
            switch.setAccessibleName(f"Show {site.name} on strips")
            if key is not None:
                row.add_control(key)
            row.add_control(switch)
            self.site_rows[site.id] = page.add(row)
            self._site_parts[site.id] = (site, emblem, key, switch)
            self._refresh_site(site.id)
        self._preload_toggle = self._switch(panels.preload(), accent,
                                            lambda on: panels.set_preload(bool(on)))
        page.add(self._row(sites_ui.PRELOAD_TITLE, PRELOAD_HELP, self._preload_toggle))
        self._click_away_toggle = self._switch(
            panels.close_on_click_away(), accent,
            lambda on: panels.set_close_on_click_away(bool(on)))
        page.add(self._row(sites_ui.CLICK_AWAY_TITLE, sites_ui.CLICK_AWAY_HELP,
                           self._click_away_toggle))
        page.add(tk.Note(SITES_NOTE, is_dark=dark))
        panels.site_changed.connect(self._refresh_site)
        panels.options_changed.connect(self._refresh_site_options)

    def _refresh_site(self, site_id: str) -> None:
        parts = getattr(self, "_site_parts", {}).get(site_id)
        if parts is None:
            return
        site, emblem, key, switch = parts
        state = self._web_panels.site_state(site_id)
        emblem.set_grey(not state.connected)
        self.site_rows[site_id].set_description(sites_ui.status_text(site, state))
        if key is not None:
            key.setText("Disconnect" if state.connected else "Connect")
        _set_silently(switch, state.show_on_strips)

    def _refresh_site_options(self) -> None:
        _set_silently(self._preload_toggle, self._web_panels.preload())
        _set_silently(self._click_away_toggle, self._web_panels.close_on_click_away())

    # ── Games ───────────────────────────────────────────────────────────
    def _fill_games(self, page: tk.Page) -> None:
        first = True
        if self._arranger is not None and self._arranger.available():
            page.add(tk.SectionHead(GAME_WINDOWS_TITLE, first=True, is_dark=self._dark))
            first = False
            self._fill_game_windows(page)
        for game, logo in GAMES:
            sink = self._sinks.get(game)
            if sink is None:
                continue
            page.add(tk.SectionHead(sink.title, QPixmap(asset_path(logo)), first=first,
                                    is_dark=self._dark))
            first = False
            page.add(self._path_rows[game])
            for row in self._rows_of(game):
                page.add(row)
        # Adding a row shows it: the Compatibility runtime row is hidden
        # again where there is no install for it.
        if sys.platform != "win32":
            self.rows._refresh_compat_runtime_row()

    def _fill_game_windows(self, page: tk.Page) -> None:
        """Arranging the game windows (GameWindowsLogic). Main screen and
        Arrange now need arranging on, so they are its sub-options."""
        dark = self._dark
        self._screens: list = []
        self.main_picker = None
        self.arrange_toggle = self._switch(self._enabled(), T.CATEGORY["games"],
                                           self._set_enabled)
        self.arrange_row = page.add(
            self._row(gw.ARRANGE_TITLE, gw.ARRANGE_HELP, self.arrange_toggle))
        self._arrange_options = tk.SubRows(is_dark=dark)
        self.main_row = self._row(gw.MAIN_TITLE, gw.MAIN_HELP, sub=True)
        self.now_button = tk.SoftKey(gw.NOW_BUTTON, display=True, is_dark=dark)
        self.now_button.clicked.connect(self._arranger.arrange_now)
        self.now_row = self._row(gw.NOW_TITLE, gw.NOW_HELP, self.now_button, sub=True)
        self._arrange_options.add(self.main_row)
        self._arrange_options.add(self.now_row)
        page.add(self._arrange_options)
        self._watch_game_windows()

    def _show_picker(self, labels, index: int) -> None:
        old = self.main_picker
        picker = tk.Segmented(list(labels), index, is_dark=self._dark)
        picker.setAccessibleName(gw.MAIN_TITLE)
        picker.index_changed.connect(self._pick)
        picker.index_changed.connect(self._bop)
        self.main_row.set_control(picker)       # long screen names take a line of their own
        self.main_picker = picker
        if old is not None:
            old.deleteLater()

    def _set_rows_off(self, off: bool) -> None:
        self._arrange_options.set_off(off)

    # ── App, Advanced ───────────────────────────────────────────────────
    def _fill_cards(self, page: tk.Page, card_ids) -> None:
        for card_id in card_ids:
            for row in self._rows_of(card_id):
                page.add(row)

    def _fill_app(self, page: tk.Page) -> None:
        self._fill_cards(page, PAGE_CARDS["app"])

    def _fill_advanced(self, page: tk.Page) -> None:
        self._fill_cards(page, PAGE_CARDS["advanced"])
        diagnostics = self._rows_of("diagnostics")
        self._logging_switch = diagnostics[0].control_widget if diagnostics else None

    # ── Logs ────────────────────────────────────────────────────────────
    def _logging_on(self) -> bool:
        return bool(self._sm.get("show_debug_tab", False))

    def _fill_logs(self, page: tk.Page, logs_widget) -> None:
        """The console over the model the app's logger fills (`logs_widget`
        is the logger's own card: its model is what is shown)."""
        from utils.widgets.launchpad.logs_toon import ToonLogs
        from utils.widgets.logs_console.model import LogLineModel
        model = getattr(logs_widget, "model", None)
        if model is None:
            model = LogLineModel(self)
        self.logs = ToonLogs(model, self._logging_on(), is_dark=self._dark)
        self.logs.turn_on_requested.connect(self._turn_logging_on)
        page.set_body(self.logs)
        self._logging_setting.connect(self.logs.set_logging)
        self._logging_setting.connect(self._sync_logging_switch)
        self._sm.on_change(self._on_logging_setting)

    def _on_logging_setting(self, key, value) -> None:
        if key == "show_debug_tab":
            self._logging_setting.emit(bool(value))   # to this thread before touching widgets

    def _sync_logging_switch(self, on: bool) -> None:
        if self._logging_switch is not None:
            _set_silently(self._logging_switch, on)

    def _turn_logging_on(self) -> None:
        """The Logs page's Turn on key: the Advanced switch's own handler."""
        self.rows._on_logging_toggled(True)

    # ── About ───────────────────────────────────────────────────────────
    def _fill_about(self, page: tk.Page) -> None:
        self.about = AboutPanel(is_dark=self._dark)
        page.add(self.about)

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
        # The rows built later (the launch-slot pickers) take this theme,
        # and the hotkey keys, which are not kit widgets, are told.
        self.rows._apply_rows_theme(self._dark)
        self.logs.apply_theme(self._dark)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.refresh_art()
        # Accounts may have changed while the sheet was closed, so the
        # launch-slot pickers repopulate (as SettingsTab.showEvent does).
        if getattr(self.rows, "_hotkey_accounts_provider", None) is not None:
            self.rows._rebuild_hotkey_slot_rows()


def _set_silently(switch, on: bool) -> None:
    if switch.isChecked() != bool(on):
        switch.blockSignals(True)
        switch.setChecked(bool(on))
        switch.blockSignals(False)
