"""Keep-Alive's terms-of-service confirmation, asked before it first runs.

One question for every place that can switch Keep-Alive on (Settings, the
first-launch extras chooser), so the wording cannot drift between them. A
window in the toon look asks on its popup card; any other window asks with
the message box below.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox, QWidget

TITLE = "Enable Keep-Alive?"
TEXT = (
    "Keep-Alive sends periodic input to your toon windows even while "
    "you are not actively playing.\n\n"
    "Both Toontown Rewritten and Corporate Clash prohibit automation "
    "tools of this kind in their Terms of Service. Use of Keep-Alive, "
    "particularly in public areas of either game, may result in "
    "warnings, account suspension, or permanent termination at the "
    "discretion of those games' moderation teams.\n\n"
    "ToonTown MultiTool is provided as-is and accepts no responsibility "
    "for any consequences arising from its use."
)


def ask_keep_alive_consent(parent: QWidget | None) -> bool:
    """True when the player pressed Enable; Cancel and Esc are the default."""
    from utils.widgets.launchpad import popups
    if popups.can_ask(parent):
        return popups.ask_keep_alive(parent)
    box = QMessageBox(parent)
    box.setTextFormat(Qt.PlainText)
    box.setIcon(QMessageBox.Warning)
    box.setWindowTitle(TITLE)
    box.setText(TEXT)
    enable_btn = box.addButton("Enable", QMessageBox.DestructiveRole)
    cancel_btn = box.addButton("Cancel", QMessageBox.RejectRole)
    box.setDefaultButton(cancel_btn)
    box.setEscapeButton(cancel_btn)
    box.exec()
    return box.clickedButton() is enable_btn
