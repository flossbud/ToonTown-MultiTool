"""First-run macOS permissions dialog. Translocation-gated: if the app is not
in a stable location, it asks the user to move it before any TCC request."""
from __future__ import annotations
import time
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QPushButton, QWidget)
from utils.widget_text import plain_label
from utils import macos_clt
from utils import macos_permissions as mp

_LABELS = {"accessibility": "Accessibility", "input_monitoring": "Input Monitoring"}
# clt_state() forks xcode-select, so the 1s refresh timer must not re-probe it
# every tick; cache like the backend's _CLT_TTL. CLT install is a multi-minute
# GUI flow, so a few seconds of staleness is invisible to the user.
_CLT_PROBE_TTL = 5.0

MOVE_WARNING = (
    "Move ToonTown MultiTool into your Applications folder, then "
    "reopen it. Permissions only stick when the app runs from "
    "Applications.")
INTRO = (
    "ToonTown MultiTool needs these permissions to control your "
    "background toons. Beta and stable are separate apps, so each "
    "needs its own grant. After you enable Input Monitoring in System "
    "Settings, restart ToonTown MultiTool for it to take effect.")
CLT_NAME = "Command Line Tools"
CLT_HELPER = "Needed for mouse click sync"


def status_text(state: str) -> str:
    return {"granted": "Granted", "request": "Not granted",
            "open_settings": "Open Settings"}.get(state, state)


def button_text(state: str) -> str:
    return "Granted" if state == "granted" else ("Grant" if state == "request"
                                                 else "Open Settings")


def grant(manager: mp.PermissionManager, perm: str) -> None:
    """What a permission's key does: ask once, then send to System Settings."""
    if manager.next_action(perm) == "request":
        manager.request(perm)
    else:
        mp.open_settings(perm)


class CltProbe:
    """Detection only (xcode-select -p), TTL-cached: never triggers the
    installer. clt_state() forks xcode-select, so a 1 s refresh must not
    re-probe it on every tick."""

    def __init__(self):
        self._cache = None                  # (monotonic_ts, present)

    def present(self) -> bool:
        now = time.monotonic()
        if self._cache is not None and now - self._cache[0] <= _CLT_PROBE_TTL:
            return self._cache[1]
        present = bool(macos_clt.clt_state()[0])
        self._cache = (now, present)
        return present


class MacOSPermissionsDialog(QDialog):
    def __init__(self, manager: mp.PermissionManager, location_ok: bool, parent=None):
        super().__init__(parent)
        self.setWindowTitle("macOS Permissions")
        self._m = manager
        self._location_ok = location_ok
        self._rows = {}
        self._clt_cache = None  # (monotonic_ts, present): TTL-cache the xcode-select fork
        lay = QVBoxLayout(self)
        if not location_ok:
            warn = plain_label(MOVE_WARNING)
            warn.setWordWrap(True)
            lay.addWidget(warn)
        intro = plain_label(INTRO)
        intro.setWordWrap(True)
        lay.addWidget(intro)
        for perm in mp.PermissionManager.PERMS:
            row = QWidget(); h = QHBoxLayout(row)
            name = plain_label(_LABELS[perm]); status = plain_label("…")
            btn = QPushButton("Grant")
            btn.setEnabled(location_ok)
            btn.clicked.connect(lambda _=False, p=perm: self._on_grant(p))
            h.addWidget(name); h.addStretch(1); h.addWidget(status); h.addWidget(btn)
            lay.addWidget(row)
            self._rows[perm] = (status, btn)
        # Command Line Tools row (mouse Click Sync only - NOT a keyboard gate).
        # The platform-binary mouse helper runs the CLT python3; keyboard
        # forwarding is unaffected, so this row never blocks the perms above.
        clt_row = QWidget(); ch = QHBoxLayout(clt_row)
        left = QWidget(); lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0); lv.setSpacing(0)
        clt_name = plain_label(CLT_NAME)
        clt_helper = plain_label(CLT_HELPER)
        clt_helper.setStyleSheet("color: gray; font-size: 11px;")
        lv.addWidget(clt_name); lv.addWidget(clt_helper)
        self._clt_status = plain_label("…")
        self._clt_btn = QPushButton("Install")
        self._clt_btn.clicked.connect(self._on_clt_install)
        ch.addWidget(left); ch.addStretch(1)
        ch.addWidget(self._clt_status); ch.addWidget(self._clt_btn)
        lay.addWidget(clt_row)
        close = QPushButton("Close"); close.clicked.connect(self.accept)
        lay.addWidget(close)
        self._timer = QTimer(self); self._timer.setInterval(1000)
        self._timer.timeout.connect(self.refresh); self._timer.start()
        self.refresh()

    def is_move_required(self) -> bool:
        return not self._location_ok

    def row_state(self, perm) -> str:
        return self._m.next_action(perm)

    def _on_grant(self, perm):
        grant(self._m, perm)
        self.refresh()

    def clt_present(self) -> bool:
        """Detection only (xcode-select -p), TTL-cached - NEVER triggers the installer.
        clt_state() forks xcode-select, so it is not re-probed on every 1s refresh tick
        (matches the backend's _CLT_TTL caching of the same call)."""
        now = time.monotonic()
        if self._clt_cache is not None and now - self._clt_cache[0] <= _CLT_PROBE_TTL:
            return self._clt_cache[1]
        present = bool(macos_clt.clt_state()[0])
        self._clt_cache = (now, present)
        return present

    def _on_clt_install(self):
        macos_clt.open_clt_installer()
        self.refresh()

    def _refresh_clt(self):
        present = self.clt_present()
        self._clt_status.setText("Installed" if present else "Not installed")
        self._clt_btn.setText("Installed" if present else "Install")
        self._clt_btn.setEnabled(not present)

    def refresh(self):
        for perm, (status, btn) in self._rows.items():
            st = self._m.next_action(perm)
            status.setText(status_text(st))
            btn.setText(button_text(st))
            btn.setEnabled(self._location_ok and st != "granted")
        self._refresh_clt()
