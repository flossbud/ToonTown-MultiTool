"""Pin: the service bar's idle label is drawn in the theme's text_secondary
colour, not italic. (The audit flagged the old idle label as washed-out;
since 21e7ee63 / c7577f95 the ServiceStatusBar draws idle text in
text_secondary and white on its coloured states.)"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def test_service_idle_label_uses_status_idle_text(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    from tabs.multitoon._tab import MultitoonTab
    from utils.settings_manager import SettingsManager
    from utils.theme_manager import get_theme_colors, resolve_theme

    from PySide6.QtCore import QObject, Signal

    class _FakeWindowManager(QObject):
        window_ids_updated = Signal(list)
        def __init__(self):
            super().__init__()
            self.ttr_window_ids = []
        def get_window_ids(self): return []
        def clear_window_ids(self): pass
        def assign_windows(self): pass
        def enable_detection(self): pass
        def disable_detection(self): pass

    tab = MultitoonTab(
        settings_manager=SettingsManager(),
        window_manager=_FakeWindowManager(),
    )
    # The idle colour is set on the inner QLabel's own stylesheet (not the
    # QFrame's), from the theme the tab resolved.
    assert tab.status_bar.state == "idle"
    c = get_theme_colors(resolve_theme(tab.settings_manager) == "dark")
    label_ss = tab.status_bar.label.styleSheet()
    assert f"color: {c['text_secondary'].lower()};" in label_ss.lower(), (
        f"idle label should use text_secondary ({c['text_secondary']}); "
        f"got: {label_ss!r}"
    )
    # Italic font-style should not appear in the status bar label's QSS.
    assert "font-style: italic" not in label_ss.lower(), (
        f"Service idle label should not use italic; got: {label_ss!r}"
    )
