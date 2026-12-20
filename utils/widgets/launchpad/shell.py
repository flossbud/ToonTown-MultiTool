"""The launchpad window's shell in the toon look (toon redesign handoff,
"Window shell"): the blue dotted sheet the whole window is, and the warn
notice strip that sits on it.

WindowSheet is the window's central widget. It paints the sheet (`sheet`,
#0077ff; dark #0068e6) with its white dot grid, 2 px dots on a 20 px grid,
inside the window's 16 px corners (square when maximized or under a native
title bar). Everything else sits on it.

NoticeStrip is a paper strip in the warn tint (#fff1dc, ink #4a2c00) with
the sheet's hard lip: a "!" mark, the copy (wrapped, or one elided line with
the full copy as its tooltip), an optional warn key and an optional dismiss
key. AdminNoticeStrip is the Windows administrator notice on it, with the
signals of the classic window's AdminNoticeBanner.
"""
from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QPainterPath
from PySide6.QtWidgets import QSizePolicy, QWidget

from utils.widget_text import set_tooltip
from utils import toonkit as tk
from utils.toonkit import tokens as T

WIN_RADIUS = T.R_WIN

NOTICE_H = T.H_KEY            # one line: as tall as a sheet key
NOTICE_RADIUS = T.R_KEY
NOTICE_LIP = T.LIP_KEY
NOTICE_PAD_X = 14
NOTICE_PAD_Y = 8
NOTICE_MARK = 18
NOTICE_GAP = 10
NOTICE_KEY_GAP = 6
NOTICE_FONT_PX = 12.5


class WindowSheet(tk.ToonWidget):
    """The blue dotted sheet behind the whole window."""

    def __init__(self, parent: QWidget | None = None, is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self.setObjectName("app_card")
        self._radius = WIN_RADIUS

    def corner_radius(self) -> int:
        return self._radius

    def set_corner_radius(self, radius: int) -> None:
        radius = max(0, int(radius))
        if radius != self._radius:
            self._radius = radius
            self.update()

    def paintEvent(self, _e) -> None:
        p = self.painter()
        rect = QRectF(self.rect())
        shape = QPainterPath()
        shape.addRoundedRect(rect, self._radius, self._radius)
        p.fillPath(shape, self.t.sheet)
        p.setClipPath(shape)
        tk.paint.dot_grid(p, rect, self.t.dot)
        p.end()


class NoticeStrip(tk.ToonWidget):
    """A warn-tinted paper strip on the sheet. `wrap=True` grows to fit the
    copy; `wrap=False` keeps one line, elided, with the copy as tooltip."""

    action_clicked = Signal()
    dismissed = Signal()

    lip = NOTICE_LIP

    def __init__(self, text: str = "", action: str = "", dismissable: bool = False,
                 wrap: bool = True, parent: QWidget | None = None,
                 is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._text = text
        self._tooltip = ""
        self._wrap = bool(wrap)
        self._font = tk.fonts.ui(NOTICE_FONT_PX, 600)
        self._wrapped = tk.paint.Wrapped(text, self._font, line_height=1.4)
        self.action_key = tk.SoftKey(action, tone="warn", size="launcher", parent=self)
        self.action_key.clicked.connect(self.action_clicked.emit)
        self.action_key.setVisible(bool(action))
        self.close_key = tk.IconKey("x", size="launcher", tooltip="Dismiss", parent=self)
        self.close_key.clicked.connect(self._on_dismiss)
        self.close_key.setVisible(bool(dismissable))
        policy = QSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    # ── content ─────────────────────────────────────────────────────────
    def text(self) -> str:
        """The copy as shown: elided when one line does not hold it."""
        if self._wrap:
            return self._text
        width = self._text_width(self.width())
        fm = QFontMetricsF(self._font)
        if width > 0 and fm.horizontalAdvance(self._text) > width:
            return fm.elidedText(self._text, Qt.ElideRight, width)
        return self._text

    def full_text(self) -> str:
        return self._text

    def set_text(self, text: str, tooltip: str = "") -> None:
        self._text = text
        self._tooltip = tooltip
        self._wrapped.set_text(text)
        self._refresh_tooltip()
        self.updateGeometry()
        self.update()

    def set_copy(self, text: str, tooltip: str) -> None:
        """The launcher's advisory strip speaks this (as _AdvisoryLabel)."""
        self.set_text(text, tooltip)

    def set_action(self, label: str) -> None:
        self.action_key.setText(label)
        self.action_key.setVisible(bool(label))
        self._place_keys()
        self.updateGeometry()

    def set_action_enabled(self, enabled: bool) -> None:
        self.action_key.setEnabled(bool(enabled))

    def _on_dismiss(self) -> None:
        self.hide()
        self.dismissed.emit()

    def _refresh_tooltip(self) -> None:
        shown = self.text()
        if self._tooltip:
            set_tooltip(self, self._tooltip)
        elif shown != self._text:
            set_tooltip(self, self._text)
        else:
            set_tooltip(self, "")

    # ── geometry ────────────────────────────────────────────────────────
    def _keys_width(self) -> int:
        width = 0
        for key in (self.action_key, self.close_key):
            if not key.isHidden():
                width += key.sizeHint().width() + NOTICE_KEY_GAP
        return width

    def _text_left(self) -> float:
        return NOTICE_PAD_X + NOTICE_MARK + NOTICE_GAP

    def _text_width(self, width: int) -> float:
        keys = self._keys_width()
        return max(0.0, width - self._text_left() - NOTICE_PAD_X - keys
                   - (NOTICE_GAP - NOTICE_KEY_GAP if keys else 0))

    def face_height_for(self, width: int) -> int:
        if not self._wrap:
            return NOTICE_H
        text_h = self._wrapped.layout(self._text_width(width))
        return max(NOTICE_H, text_h + 2 * NOTICE_PAD_Y)

    def hasHeightForWidth(self) -> bool:                # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:        # noqa: N802
        return self.face_height_for(width) + NOTICE_LIP

    def sizeHint(self) -> QSize:                        # noqa: N802
        width = max(320, self.width())
        return QSize(width, self.heightForWidth(width))

    def minimumSizeHint(self) -> QSize:                 # noqa: N802
        return QSize(200, NOTICE_H + NOTICE_LIP)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        want = self.heightForWidth(self.width())
        if self.height() != want:
            self.setFixedHeight(want)
        self._place_keys()
        self._refresh_tooltip()

    def _place_keys(self) -> None:
        face_h = self.height() - NOTICE_LIP
        x = self.width() - NOTICE_PAD_X
        for key in (self.close_key, self.action_key):
            if key.isHidden():
                continue
            hint = key.sizeHint()
            key.setFixedSize(hint)
            x -= hint.width()
            face = hint.height() - key.lip
            key.move(x, round((face_h - face) / 2))
            x -= NOTICE_KEY_GAP

    def paintEvent(self, _e) -> None:
        p = self.painter()
        box = self.box()
        piece = QRectF(box.x(), box.y(), box.width(), box.height() - NOTICE_LIP)
        tk.paint.slab(p, piece, NOTICE_RADIUS, self.t.paper,
                      lip=NOTICE_LIP, lip_color=self.t.lip)
        tk.paint.fill(p, piece, NOTICE_RADIUS, self.t.warn_tint)
        # The mark: an orange disc with a white "!".
        cx = piece.x() + NOTICE_PAD_X + NOTICE_MARK / 2
        if self._wrap and piece.height() > NOTICE_H:       # beside the first line
            cy = piece.y() + NOTICE_PAD_Y + self._wrapped.line_px / 2
        else:
            cy = piece.y() + piece.height() / 2
        p.setBrush(self.t.warn)
        p.drawEllipse(QRectF(cx - NOTICE_MARK / 2, cy - NOTICE_MARK / 2,
                             NOTICE_MARK, NOTICE_MARK))
        p.setBrush(Qt.NoBrush)
        tk.paint.text_line(p, QRectF(cx - NOTICE_MARK / 2, cy - NOTICE_MARK / 2,
                                     NOTICE_MARK, NOTICE_MARK), "!",
                           tk.fonts.ui(12, 800), QColor("#ffffff"),
                           align=Qt.AlignCenter, elide=False)
        left = piece.x() + self._text_left()
        width = self._text_width(int(box.width()))
        if self._wrap:
            height = self._wrapped.layout(width)
            top = piece.y() + (piece.height() - height) / 2
            self._wrapped.draw(p, left, top, self.t.warn_tint_ink)
        else:
            tk.paint.text_line(p, QRectF(left, piece.y(), width, piece.height()),
                               self.text(), self._font, self.t.warn_tint_ink, elide=False)
        p.end()


from utils.elevation_offer import BANNER_TEXT as ADMIN_TEXT, RESTART, banner_text  # noqa: E402


class AdminNoticeStrip(NoticeStrip):
    """Windows, a listed game runs as administrator and MultiTool does not
    (utils/elevation_offer.py): the notice, with the classic
    AdminNoticeBanner's signals (restart_as_admin, dismissed)."""

    restart_as_admin = Signal()

    def __init__(self, parent: QWidget | None = None, is_dark: bool | None = None):
        super().__init__(ADMIN_TEXT, action=RESTART,
                         dismissable=True, wrap=True, parent=parent, is_dark=is_dark)
        self.setObjectName("admin_notice_banner")
        self.action_clicked.connect(self.restart_as_admin.emit)
        self.hide()

    def set_restart_enabled(self, enabled: bool) -> None:
        self.set_action_enabled(enabled)

    def set_decision(self, decision):
        words = banner_text(decision)
        self.set_text(words, words)
        self.set_restart_shown(decision.eligible)

    def set_restart_shown(self, shown: bool) -> None:
        """No restart key for an account that cannot restart as itself."""
        self.set_action(RESTART if shown else "")
