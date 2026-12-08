"""Pin the pinwheel card's name font: 23 px bold, owned by the layout and
kept through a name refresh.

The rest of this file pinned the pre-pinwheel header restack (top_row /
meta_col / sub_row) and the 14 px / 20 px counters; c3304373 (pinwheel as
the single Multitoon UI) and 62ed5d3 (the counters' wallet tray, tested
in test_toon_counters.py) replaced both."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("TTMT_NO_VENV_REEXEC", "1")

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


class _FakeWindowManager(QObject):
    window_ids_updated = Signal(list)

    def __init__(self):
        super().__init__()
        self.ttr_window_ids = []

    def get_window_ids(self):
        return []

    def clear_window_ids(self):
        pass

    def assign_windows(self):
        pass

    def enable_detection(self):
        pass

    def disable_detection(self):
        pass


def _build_tab(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    from tabs.multitoon._tab import MultitoonTab
    from utils.settings_manager import SettingsManager

    tab = MultitoonTab(
        settings_manager=SettingsManager(),
        window_manager=_FakeWindowManager(),
    )
    for _ in range(3):
        qapp.processEvents()
    return tab


def test_name_label_is_23_px(qapp, tmp_path, monkeypatch):
    # Pinwheel compact name size: _CompactLayout._populate_cell sets
    # setFont(pixelSize 23, Bold). (Pre-pinwheel this was 21 px.)
    tab = _build_tab(qapp, tmp_path, monkeypatch)
    name_label, _ = tab.toon_labels[0]
    assert name_label.font().pixelSize() == 23


def test_name_size_survives_refresh(qapp, tmp_path, monkeypatch):
    """Regression (pinwheel judder): _refresh_toon_name_labels runs on every
    name discovery / 5 s auto-refresh. It must NOT impose its own font size —
    the name font is owned by the layout (compact setFont(23)). Previously this
    method re-applied a stale `font-size: 21px` stylesheet that fought the
    layout's 23 px, so the name flipped 23<->21 each refresh (visible judder)
    and the sizeHint delta shifted the bottom-row portraits. After a refresh the
    rendered size must stay the layout-owned 23 px (and the text must update)."""
    tab = _build_tab(qapp, tmp_path, monkeypatch)
    name_label, _ = tab.toon_labels[0]
    before = name_label.font().pixelSize()
    tab.toon_names[0] = "Floss"
    tab._refresh_toon_name_labels()
    assert name_label.text() == "Floss", "refresh must still update the label text"
    assert name_label.font().pixelSize() == before == 23, (
        f"refresh changed the name font size from {before} to "
        f"{name_label.font().pixelSize()}; it must stay layout-owned 23 px"
    )
