"""The classic window's popup for a game that runs as administrator
(utils/elevation_offer.py): its title and line, "Not now" and "Restart
MultiTool as administrator"; "OK" only for an account that cannot restart
as itself."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QPushButton, QVBoxLayout,
)

from utils.widget_text import plain_label
from utils import elevation_offer as offer
from utils.theme_manager import is_dark_palette
from utils.widgets.modal_colors import modal_colors, surface_stylesheet


class UipiElevationDialog(QDialog):
    restart_as_admin = Signal()

    def __init__(self, can_restart: bool = True, parent=None, *, line=None):
        super().__init__(parent)
        self.setWindowTitle(offer.TITLE)
        self.setModal(True)
        self.setMinimumWidth(440)
        col = modal_colors(is_dark_palette())
        self.setStyleSheet(surface_stylesheet(col))

        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 16)
        outer.setSpacing(10)

        self._title = plain_label(offer.TITLE)
        self._title.setStyleSheet(
            f"background:transparent; color:{col['title']};"
            " font-weight:700; font-size:14px;")
        outer.addWidget(self._title)

        self._body = plain_label(line or offer.LINE)
        self._body.setWordWrap(True)
        self._body.setStyleSheet(
            f"background:transparent; color:{col['body']}; font-size:12px;")
        outer.addWidget(self._body)

        row = QHBoxLayout()
        row.addStretch()
        self._restart_btn = None
        if can_restart:
            self._not_now_btn = QPushButton(offer.NOT_NOW)
            self._not_now_btn.setDefault(True)
            self._restart_btn = QPushButton(offer.RESTART)
            row.addWidget(self._not_now_btn)
            row.addWidget(self._restart_btn)
            self._restart_btn.clicked.connect(self.restart_as_admin.emit)
            self._restart_btn.clicked.connect(self.accept)
            self._not_now_btn.clicked.connect(self.reject)
        else:
            self._not_now_btn = QPushButton(offer.OK)
            self._not_now_btn.setDefault(True)
            row.addWidget(self._not_now_btn)
            self._not_now_btn.clicked.connect(self.reject)
        outer.addLayout(row)

    def keys(self) -> list:
        """The keys' labels, in order (for tests)."""
        return [b.text() for b in self.findChildren(QPushButton)]
