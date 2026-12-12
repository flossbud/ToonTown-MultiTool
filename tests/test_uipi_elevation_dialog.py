import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
from utils.widgets.uipi_elevation_dialog import UipiElevationDialog


def _app():
    return QApplication.instance() or QApplication([])


def test_the_popup_says_what_happened_and_offers_the_restart():
    _app()
    dlg = UipiElevationDialog()
    assert dlg.windowTitle() == dlg._title.text() == "This game is running as administrator"
    assert dlg._body.text() == "MultiTool can't send it keys or move its window."
    assert dlg.keys() == ["Not now", "Restart MultiTool as administrator"]
    assert dlg._not_now_btn.isDefault()
    fired = []
    dlg.restart_as_admin.connect(lambda: fired.append(True))
    dlg._restart_btn.click()
    assert fired == [True]


def test_an_account_that_cannot_restart_gets_ok_only():
    _app()
    dlg = UipiElevationDialog(can_restart=False)
    assert dlg.keys() == ["OK"]
    assert dlg._restart_btn is None
