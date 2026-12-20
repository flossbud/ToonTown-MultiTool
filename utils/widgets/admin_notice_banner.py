"""Non-blocking banner shown on Windows while a listed game runs as
administrator and MultiTool does not (utils/elevation_offer.py), offering
a one-click elevated restart. Modeled on UpdateBanner.
The banner only emits signals; persistence of the dismissal is handled by the
MultiToonTool wiring. No em-dashes in user-facing text."""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, Signal, QSize
from PySide6.QtGui import QColor, QFontMetrics
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton

from utils.widget_text import plain_label, set_tooltip
from utils.elevation_offer import BANNER_TEXT, RESTART, banner_text
from utils.icon_factory import make_x_icon

_GRADIENT = (
    "qlineargradient(x1:0, y1:0, x2:1, y2:0, "
    "stop:0 #7a4a00, stop:1 #b06a00)"
)


class AdminNoticeBanner(QFrame):
    restart_as_admin = Signal()
    dismissed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("admin_notice_banner")
        self.setFixedHeight(28)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 0, 6, 0)
        layout.setSpacing(8)

        self._label = plain_label("")
        self._text = BANNER_TEXT
        self._label.setObjectName("admin_notice_banner_label")
        self._label.setTextInteractionFlags(Qt.NoTextInteraction)
        set_tooltip(self._label, BANNER_TEXT)
        layout.addWidget(self._label, 1)

        self._restart_btn = QPushButton(RESTART)
        self._restart_btn.setObjectName("admin_notice_banner_restart")
        self._restart_btn.setCursor(Qt.PointingHandCursor)
        self._restart_btn.clicked.connect(self.restart_as_admin.emit)
        layout.addWidget(self._restart_btn, 0)

        self._close_btn = QPushButton()
        self._close_btn.setObjectName("admin_notice_banner_close")
        self._close_btn.setIcon(make_x_icon(14, QColor("#ffffff")))
        self._close_btn.setIconSize(QSize(14, 14))
        self._close_btn.setFixedSize(22, 22)
        self._close_btn.setCursor(Qt.PointingHandCursor)
        self._close_btn.setToolTip("Dismiss")
        self._close_btn.setAccessibleName("Dismiss administrator notice")
        self._close_btn.clicked.connect(self._on_close_clicked)
        layout.addWidget(self._close_btn, 0)

        self.apply_theme()
        self._refresh_label()
        self.hide()

    def set_restart_enabled(self, enabled: bool) -> None:
        """Enable/disable the Restart button (disabled while a relaunch is in
        flight, re-enabled if the user cancels the UAC prompt)."""
        self._restart_btn.setEnabled(enabled)

    def set_restart_shown(self, shown: bool) -> None:
        """No restart key for an account that cannot restart as itself."""
        self._restart_btn.setVisible(bool(shown))

    def set_decision(self, decision):
        # The classic banner has only one line. Keep the action visible
        # even when the explanation only fits in the tooltip.
        self._text = banner_text(decision, advice_first=True)
        set_tooltip(self._label, banner_text(decision))
        self.set_restart_shown(decision.eligible)
        self._refresh_label()

    def _refresh_label(self) -> None:
        # Always elide so the long text can never overflow a narrow window. At a
        # not-yet-laid-out width (<=12px) elidedText returns nothing; resizeEvent
        # repopulates it once the banner has a real width. The full text is always
        # available via the label tooltip.
        fm = QFontMetrics(self._label.font())
        avail = max(0, self._label.width() - 12)
        self._label.setText(fm.elidedText(self._text, Qt.ElideRight, avail))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._refresh_label()

    def apply_theme(self, colors: Optional[dict] = None) -> None:
        """Apply banner styling. `colors` accepted for call symmetry with the
        rest of the theme system; the gradient is theme-independent for now."""
        self.setStyleSheet(
            f"""
            QFrame#admin_notice_banner {{
                background: {_GRADIENT};
                border: none;
            }}
            QLabel#admin_notice_banner_label {{
                background: transparent;
                color: #ffffff;
                font-size: 12px;
                font-weight: 600;
            }}
            QPushButton#admin_notice_banner_restart {{
                background: rgba(255, 255, 255, 0.18);
                color: #ffffff;
                border: none;
                border-radius: 4px;
                padding: 2px 8px;
                font-size: 11px;
                font-weight: 600;
            }}
            QPushButton#admin_notice_banner_restart:hover {{
                background: rgba(255, 255, 255, 0.30);
            }}
            QPushButton#admin_notice_banner_restart:disabled {{
                color: rgba(255, 255, 255, 0.5);
            }}
            QPushButton#admin_notice_banner_close {{
                background: transparent;
                border: none;
                padding: 0;
            }}
            QPushButton#admin_notice_banner_close:hover {{
                background: rgba(255, 255, 255, 0.18);
                border-radius: 4px;
            }}
            """
        )

    def _on_close_clicked(self) -> None:
        self.hide()
        self.dismissed.emit()
