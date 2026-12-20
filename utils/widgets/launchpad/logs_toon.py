"""The Logs page of the toon Settings sheet.

The console's behaviour is LogsLogic and its follow contract LogConsolePane,
both shared with the classic window's LogsCard; this module is only their
toon look: the status line with its pulsing dot, the Copy / Export / Clear
keys, the source picker, the filter field, the tag keys and the dark pane.

It shows the model it is given (the one the app's logger fills), through a
filter of its own.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QRect, QRectF, QSize, Qt, Signal
from PySide6.QtWidgets import QSizePolicy

from utils.widget_text import qt_text
from utils import toonkit as tk
from utils.toonkit import fonts, look, motion, paint
from utils.toonkit import tokens as T
from utils.widgets.logs_console.delegate import LogLineDelegate
from utils.widgets.logs_console.logic import LogsLogic, plural
from utils.widgets.logs_console.pane import LogConsolePane
from utils.widgets.logs_console.proxy import LogFilterProxy

look.register("logs")

GAP = 10                        # between the page's lines
TOP_PAD = 12                    # under the dashed rule
KEY_GAP = 6
BAR_GAP = 8
TAG_GAP = 5
DOT = 9
PULSE_MS = 2800
PULSE_LOW = 0.35
PANE_PAD = (4, 8)               # inside the pane's edge
EMPTY_PAD = (10, 14)

LOGGING_ON = "Logging on"
LOGGING_OFF = "Logging is off"
EMPTY_OFF = "Logging is off, so nothing is being recorded."
EMPTY_NEW = "Nothing logged yet."
TIPS = {"copy": "Copy the lines shown", "export": "Save the lines shown as a .log file",
        "clear": "Clear this view", "pause": "Pause auto-scroll",
        "resume": "Resume auto-scroll", "line": "Click to copy line"}


class ToonLogLines(LogLineDelegate):
    """One line of the pane: 11 px mono on a 17 px line."""

    LINE_H = 17
    PAD_V = 2
    PAD_H = 8
    GAP = 8
    RADIUS = T.R_LOG_LINE

    def _tokens(self, is_dark: bool) -> dict:
        t = T.tokens(is_dark)
        return {
            "ts": T.css(t.log_ts), "hover_row": _rgba(t.log_hover),
            "copy_glyph": T.css(t.log_ts), "copied": T.LOG_COPIED,
            "levels": dict(T.LOG_LEVEL), "tags": dict(T.LOG_TAG),
            "tag_fallback": T.LOG_TAG_FALLBACK,
        }

    def _fonts(self):
        return fonts.mono(11, 400), fonts.mono(11, 700)


def _rgba(color) -> str:
    """The app's stylesheet form, alpha 0-255, which the line painter reads."""
    return f"rgba({color.red()}, {color.green()}, {color.blue()}, {color.alpha()})"


class ToonLogPane(LogConsolePane):
    """The dark pane. It is dark in both themes; only its edge changes."""

    PADDING = (PANE_PAD[0] + T.BORDER, PANE_PAD[1] + T.BORDER,
               PANE_PAD[0] + T.BORDER, PANE_PAD[1] + T.BORDER)
    EMPTY_AT = (PADDING[0] + EMPTY_PAD[0], PADDING[1] + EMPTY_PAD[1])
    JUMP_BOTTOM = 12

    def __init__(self, proxy, parent=None, is_dark: bool = False):
        self._dark = bool(is_dark)
        super().__init__(proxy, parent)
        self.view.setToolTip(qt_text(TIPS["line"]))
        self.view.setAccessibleName("Log lines")
        self.view.verticalScrollBar().set_theme(True)
        self.toast.hide()                           # the window's toast speaks instead

    def _make_delegate(self, view):
        return ToonLogLines(view)

    def _make_jump_pill(self):
        return tk.SoftKey("", "jump", "jump", icon="arrow_down", parent=self,
                          is_dark=self._dark)

    def _style_overlays(self) -> None:
        self.empty_label.setFont(fonts.mono(11, 400))
        self.empty_label.setStyleSheet(
            f"background: transparent; color: {T.LOG_EMPTY};")

    def _refresh_jump_pill(self) -> None:
        was = self.jump_pill.isVisible()
        super()._refresh_jump_pill()
        if self.jump_pill.isVisible() and not was:
            self.jump_pill.pop()

    def show_toast(self, text: str) -> None:
        host = self.window()
        tk.Toast.show_in(host, text, is_dark=self._dark)

    def refresh_empty_state(self) -> None:
        super().refresh_empty_state()
        if self.empty_label.isVisible():
            self.empty_label.setFixedWidth(max(40, self.width() - 2 * self.EMPTY_AT[0]))
            self.empty_label.adjustSize()

    def apply_theme(self, is_dark: bool) -> None:
        self._dark = bool(is_dark)
        self.delegate.apply_theme(is_dark)
        self.jump_pill.apply_theme(is_dark)
        self._style_overlays()
        self.update()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.refresh_empty_state()

    def paintEvent(self, _event) -> None:
        from PySide6.QtGui import QPainter
        t = T.tokens(self._dark)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        box = QRectF(self.rect())
        paint.fill(p, box, T.R_LOG_PANE, t.log_edge)
        b = T.BORDER
        paint.fill(p, box.adjusted(b, b, -b, -b), T.R_LOG_PANE - b, t.log_bg)
        p.end()


class StatusLine(tk.ToonWidget):
    """A dot, then "<bold> · rest". The dot breathes while logging is on
    and the line is on screen; it is grey and still when logging is off."""

    def __init__(self, parent=None, is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._on = True
        self._bold = ""
        self._rest = ""
        self._glow = 1.0
        self._shorter: tuple = ()
        self._bold_font = fonts.ui(12, 700)
        self._font = fonts.ui(12, 600)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def text(self) -> str:
        return self._bold + self._rest

    def shown_text(self) -> str:
        """What fits at this width."""
        room = self.width() - (DOT + 7.0) - paint.text_width(self._bold, self._bold_font)
        for rest in (self._rest, *self._shorter):
            if paint.text_width(rest, self._font) <= room:
                return self._bold + rest
        return self._bold

    def is_on(self) -> bool:
        return self._on

    def pulsing(self) -> bool:
        return motion.running(self, "pulse")

    def set_state(self, on: bool, bold: str, rest: str, shorter: tuple = ()) -> None:
        """`shorter`: what to say after the bold words when `rest` does not
        fit, longest first. Nothing is ever cut off mid-word."""
        self._on, self._bold, self._rest = bool(on), bold, rest
        self._shorter = tuple(shorter)
        self.setAccessibleName(bold + rest)
        self._sync_pulse()
        self.update()

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(200, T.H_KEY)

    def minimumSizeHint(self) -> QSize:                # noqa: N802
        return QSize(40, T.H_KEY)

    # ── the pulse ───────────────────────────────────────────────────────
    def _sync_pulse(self) -> None:
        want = self._on and self.isVisible() and not motion.reduced()
        if not want:
            motion.stop(self, "pulse")
            self._glow = 1.0
        elif not motion.running(self, "pulse"):
            self._beat()

    def _beat(self) -> None:
        def frame(v: float) -> None:
            # 1 -> PULSE_LOW -> 1, eased in and out like the CSS keyframe.
            self._glow = PULSE_LOW + (1.0 - PULSE_LOW) * (0.5 + 0.5 * math.cos(2 * math.pi * v))
            self.update()

        def again() -> None:
            # A run that ended inside the call that started it took no time
            # (motion is off): beating again from here would never return.
            if not starting and self._on and self.isVisible() and not motion.reduced():
                self._beat()

        starting = True
        motion.linear(self, "pulse", PULSE_MS, frame, on_done=again)
        starting = False

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self._sync_pulse()

    def hideEvent(self, e) -> None:
        super().hideEvent(e)
        motion.stop(self, "pulse")
        self._glow = 1.0

    def paintEvent(self, _e) -> None:
        t = self.t
        p = self.painter()
        mid = self.height() / 2.0
        p.setOpacity(p.opacity() * (self._glow if self._on else 1.0))
        p.setBrush(t.ok if self._on else t.offd)
        p.drawEllipse(QRectF(0, mid - DOT / 2.0, DOT, DOT))
        p.setOpacity(self.fade())
        p.setBrush(Qt.NoBrush)
        x = DOT + 7.0
        bold_w = min(paint.text_width(self._bold, self._bold_font), self.width() - x)
        paint.text_line(p, QRectF(x, 0, bold_w + 1, self.height()), self._bold,
                        self._bold_font, t.tx)
        x += bold_w
        rest = self.shown_text()[len(self._bold):]
        if rest:
            paint.text_line(p, QRectF(x, 0, self.width() - x + 1, self.height()), rest,
                            self._font, t.tx2, elide=False)
        p.end()


class ToonLogs(LogsLogic, tk.ToonWidget):
    """The page body. `turn_on_requested` asks for logging to be switched on
    (the sheet owns the setting); set_logging() tells the page its state."""

    turn_on_requested = Signal()

    def __init__(self, model, logging_on: bool = True, parent=None,
                 is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self.model = model
        self.proxy = LogFilterProxy(self)
        self.proxy.setSourceModel(model)
        self._logging = bool(logging_on)
        self._chip_tags: list[str] = []
        self._chips: list[tk.TagKey] = []

        self.status = StatusLine(self, self._dark)
        self.turn_on_btn = tk.SoftKey("Turn on", "plain", display=True, parent=self,
                                      is_dark=self._dark)
        self.turn_on_btn.clicked.connect(self.turn_on_requested)
        self.copy_btn = self._key("Copy", "plain", TIPS["copy"], self._on_copy)
        self.export_btn = self._key("Export", "plain", TIPS["export"], self._on_export)
        self.clear_btn = self._key("Clear", "danger", TIPS["clear"], self._on_clear)

        self.segment = tk.Segmented([label for label, _ in self.SCOPES], 0, parent=self,
                                    is_dark=self._dark)
        self.segment.setAccessibleName("Source")
        self.segment.index_changed.connect(self._on_scope_changed)
        self.search = tk.Field("Filter…", mono=True, parent=self, is_dark=self._dark)
        self.search.textChanged.connect(self._on_query_changed)
        self.follow_btn = tk.IconKey("pause", tooltip=TIPS["pause"], parent=self,
                                     is_dark=self._dark)
        self.follow_btn.clicked.connect(self._toggle_follow)

        self.pane = ToonLogPane(self.proxy, self, self._dark)

        self.proxy.rowsInserted.connect(self._refresh_status)
        self.proxy.rowsRemoved.connect(self._refresh_status)
        self.proxy.modelReset.connect(self._refresh_status)
        self.pane.follow_changed.connect(self._refresh_status)
        self.pane.follow_changed.connect(self._refresh_follow_icon)
        model.rowsInserted.connect(self._rebuild_chips)
        model.modelReset.connect(self._rebuild_chips)

        self._rebuild_chips()
        self._refresh_follow_icon()
        self._refresh_status()
        self._refresh_empty_state()

    def _key(self, text: str, tone: str, tip: str, slot) -> tk.SoftKey:
        key = tk.SoftKey(text, tone, display=True, parent=self, is_dark=self._dark)
        key.setToolTip(qt_text(tip))
        key.clicked.connect(slot)
        return key

    # ── wording (the design's) ──────────────────────────────────────────
    def copied_text(self, n: int) -> str:
        return f"Copied {plural(n)}."

    def exported_text(self, n: int) -> str:
        return f"Exported {plural(n)} to a .log file."

    def cleared_text(self, label: str, scope: str) -> str:
        return "Logs cleared." if scope == "all" else f"{label} lines cleared."

    def empty_text(self, query: str) -> str:
        if self.model.rowCount() and (self._narrowed() or self.proxy.scope() != "all"):
            return super().empty_text(query)
        return EMPTY_NEW if self._logging else EMPTY_OFF

    # ── logging on / off ────────────────────────────────────────────────
    def logging(self) -> bool:
        return self._logging

    def set_logging(self, on: bool) -> None:
        if bool(on) == self._logging:
            return
        self._logging = bool(on)
        self._refresh_status()
        self._refresh_empty_state()
        self._place()

    # ── the hooks LogsLogic calls ───────────────────────────────────────
    def chips(self) -> list:
        return list(self._chips)

    def _show_chips(self, tags: list[str], active: set[str]) -> None:
        for chip in self._chips:
            chip.hide()
            chip.deleteLater()
        self._chips = []
        for tag in tags:
            chip = tk.TagKey(tag, T.LOG_TAG.get(tag, T.LOG_TAG_FALLBACK),
                             label=tag.strip("[]"), parent=self, is_dark=self._dark)
            chip.set_on(tag in active)
            chip.toggled.connect(self._on_chips_changed)
            chip.show()
            self._chips.append(chip)
        self._place()

    def _refresh_follow_icon(self, *_args) -> None:
        following = self.pane.is_following()
        self.follow_btn.set_icon("pause" if following else "play")
        tip = TIPS["pause"] if following else TIPS["resume"]
        self.follow_btn.setToolTip(qt_text(tip))
        self.follow_btn.setAccessibleName(tip)

    def _refresh_status(self, *_args) -> None:
        n = self.proxy.rowCount()
        if self._logging:
            matching = " matching" if self._narrowed() else ""
            state = "following" if self.pane.is_following() else "paused"
            self.status.set_state(True, LOGGING_ON, f" · {plural(n)}{matching} · {state}",
                                  (f" · {plural(n)} · {state}", f" · {state}"))
        else:
            self.status.set_state(False, LOGGING_OFF, f" · {plural(n)} kept",
                                  (f" · {n} kept",))
        self.turn_on_btn.setVisible(not self._logging)

    # ── layout ──────────────────────────────────────────────────────────
    def _tag_lines(self, width: int) -> list[list[tk.TagKey]]:
        lines: list[list[tk.TagKey]] = []
        x = 0
        for chip in self._chips:
            w = chip.sizeHint().width()
            if not lines or x + w > width:
                lines.append([])
                x = 0
            lines[-1].append(chip)
            x += w + TAG_GAP
        return lines

    def _place(self) -> None:
        width, height = self.width(), self.height()
        if width <= 0:
            return
        key_h = T.H_KEY + T.LIP_KEY
        y = T.BORDER + TOP_PAD
        # status line, then the keys from the right
        x = width
        for key in (self.clear_btn, self.export_btn, self.copy_btn):
            w = key.sizeHint().width()
            x -= w
            key.setGeometry(QRect(x, y, w, key_h))
            x -= KEY_GAP
        x -= BAR_GAP - KEY_GAP
        if not self._logging:
            w = self.turn_on_btn.sizeHint().width()
            x -= w
            self.turn_on_btn.setGeometry(QRect(x, y, w, key_h))
            x -= BAR_GAP
        self.status.setGeometry(QRect(0, y, max(0, x), T.H_KEY))
        y += key_h + GAP
        # source picker, filter field, follow key
        seg_w = self.segment.sizeHint().width()
        follow = self.follow_btn.sizeHint()
        self.segment.setGeometry(QRect(0, y, seg_w, key_h))
        self.follow_btn.setGeometry(QRect(width - follow.width(), y, follow.width(),
                                          follow.height()))
        field_x = seg_w + BAR_GAP
        self.search.setGeometry(QRect(field_x, y, max(40, width - follow.width() - BAR_GAP
                                                      - field_x), T.H_KEY))
        y += key_h + GAP
        # tag keys, wrapping
        lines = self._tag_lines(width)
        for line in lines:
            x = 0
            for chip in line:
                hint = chip.sizeHint()
                chip.setGeometry(QRect(x, y, hint.width(), hint.height()))
                x += hint.width() + TAG_GAP
            y += line[0].sizeHint().height() + TAG_GAP
        if lines:
            y += GAP - TAG_GAP + 2
        self.pane.setGeometry(QRect(0, y, width, max(60, height - y)))

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._place()

    def minimumSizeHint(self) -> QSize:                # noqa: N802
        return QSize(320, 240)

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(460, 420)

    # ── theme / paint ───────────────────────────────────────────────────
    def apply_theme(self, is_dark: bool) -> None:
        super().apply_theme(is_dark)
        self.search.apply_theme(is_dark)
        self.pane.apply_theme(is_dark)

    def paintEvent(self, _e) -> None:
        p = self.painter()
        paint.dashed_rule(p, 0, self.width(), 0, self.t.ln)
        p.end()
