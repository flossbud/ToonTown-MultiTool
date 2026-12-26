"""The classic Multitoon tab's shared widgets, toon-data fetches and
keep-alive refresh.

Since c3304373 (pinwheel as the single Multitoon UI) the tab shows one
layout at every size: set_layout_mode is a no-op and the pinwheel
(_compact) owns the shared per-slot widgets. The tests of the compact /
full swap and of the old compact looks went with it.

Run via pytest with QT_QPA_PLATFORM=offscreen (set in fixture if needed)."""

import os
import threading
import time
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


class _FakeSettingsManager:
    """Minimal stand-in for SettingsManager — supports .get() and .on_change()
    enough for MultitoonTab.build_ui to succeed in tests."""

    def __init__(self):
        self._data = {}

    def get(self, key, default=None):
        return self._data.get(key, default)

    def set(self, key, value):
        self._data[key] = value

    def on_change(self, callback):
        # We don't need to actually invoke the callback in tests.
        pass


class _FakeWindowManager(QObject):
    """Minimal stand-in for WindowManager — provides the signals and attributes
    that MultitoonTab.__init__ and visual-state methods access."""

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


@pytest.fixture
def tab(qapp):
    """A fully-built MultitoonTab with fake managers — safe for offscreen."""
    from tabs.multitoon_tab import MultitoonTab
    return MultitoonTab(
        settings_manager=_FakeSettingsManager(),
        window_manager=_FakeWindowManager(),
    )


def _is_descendant_of(widget, ancestor) -> bool:
    """True if ancestor is somewhere in widget's parent chain."""
    cur = widget.parent() if widget is not None else None
    while cur is not None:
        if cur is ancestor:
            return True
        cur = cur.parent()
    return False


def test_compact_owns_shared_widgets_at_startup(tab):
    assert tab._mode == "compact"

    # ServiceStatusBar (Compact's service UI) lives under _compact.
    assert _is_descendant_of(tab.service_status_bar, tab._compact)
    assert not _is_descendant_of(tab.service_status_bar, tab._full)

    # Each per-slot shared widget should also live under _compact
    for i in range(4):
        assert _is_descendant_of(tab.toon_buttons[i], tab._compact), (
            f"slot {i} toon_button should be under _compact"
        )
        assert _is_descendant_of(tab.set_selectors[i], tab._compact)


def test_prewarm_full_layout_restores_compact_ownership(qapp, tab):
    """Hidden Full warmup must not visibly switch modes or steal widgets."""
    tab.prewarm_full_layout()
    qapp.processEvents()

    assert tab._mode == "compact"
    assert tab._stack.currentWidget() is tab._compact
    assert "inactive" in tab._full_layout_prewarmed_states
    # service_status_bar (Compact's service UI) must remain under compact after prewarm
    assert _is_descendant_of(tab.service_status_bar, tab._compact)
    for i in range(4):
        assert _is_descendant_of(tab.toon_buttons[i], tab._compact)
        assert _is_descendant_of(tab.slot_badges[i], tab._compact)


def test_prewarm_full_layout_can_warm_active_cards(qapp, tab):
    """Service-start warmup should cover the active-card path too."""
    tab.window_manager.ttr_window_ids = ["fake-window-id"]
    tab.service_running = True
    tab.enabled_toons[0] = True

    tab.prewarm_full_layout(include_active=True)
    qapp.processEvents()

    assert tab._mode == "compact"
    assert "active" in tab._full_layout_prewarmed_states
    assert _is_descendant_of(tab.toon_buttons[0], tab._compact)
    assert _is_descendant_of(tab.slot_badges[0], tab._compact)


def test_automatic_prewarm_skips_active_cards(qapp, tab):
    """Automatic warmups must not block the first service-start toon click."""
    tab.window_manager.ttr_window_ids = ["fake-window-id"]
    tab.service_running = True
    tab.enabled_toons[0] = True

    tab.prewarm_full_layout()
    qapp.processEvents()

    assert tab._mode == "compact"
    assert not hasattr(tab, "_full_layout_prewarmed_states")
    assert _is_descendant_of(tab.toon_buttons[0], tab._compact)


def test_duplicate_toon_data_fetch_is_deduped(monkeypatch, tab):
    """Service start and window update can ask for the same toon data at once."""
    from PySide6.QtTest import QSignalSpy
    from tabs.multitoon import _tab as multitoon_tab
    from utils.game_registry import GameRegistry

    delivered = QSignalSpy(tab._toon_data_merge_ready)
    calls = []
    release = threading.Event()

    def fake_get_toon_names_by_slot(num_slots, current_window_ids=None, on_partial=None, *, live=True):
        calls.append((num_slots, list(current_window_ids or [])))
        assert release.wait(timeout=2.0)
        return (
            ["Toon A", "Toon B"],
            ["dna-a", "dna-b"],
            *([None, None] for _ in range(6)),  # colors, laff, max, jar, bank, tokens
        )

    monkeypatch.setattr(multitoon_tab, "get_toon_names_by_slot", fake_get_toon_names_by_slot)
    monkeypatch.setattr(
        GameRegistry.instance(),
        "get_game_for_window",
        lambda wid: "ttr",
    )

    tab.window_manager.ttr_window_ids = ["wid-1", "wid-2"]

    tab._fetch_names_if_enabled(2)
    deadline = time.monotonic() + 1.0
    while len(calls) < 1 and time.monotonic() < deadline:
        time.sleep(0.01)
    tab._fetch_names_if_enabled(2)

    assert len(calls) == 1

    def check_delivery(count):
        deadline = time.monotonic() + 2.0
        while tab._toon_fetch_inflight_keys and time.monotonic() < deadline:
            time.sleep(0.01)
        assert not tab._toon_fetch_inflight_keys
        assert delivered.count() == count
        assert delivered.at(count - 1)[:2] == [["wid-1", "wid-2"], ["Toon A", "Toon B"]]

    release.set()
    check_delivery(1)
    tab._fetch_names_if_enabled(2)
    check_delivery(2)
    assert len(calls) == 2


def test_scheduled_toon_data_fetch_coalesces(qapp, monkeypatch, tab):
    calls = []
    tab.window_manager.ttr_window_ids = ["wid-1", "wid-2"]

    def fake_fetch(num_slots):
        calls.append(num_slots)

    monkeypatch.setattr(tab, "_fetch_names_if_enabled", fake_fetch)

    tab.schedule_toon_data_fetch(0)
    tab.schedule_toon_data_fetch(0)
    qapp.processEvents()

    assert calls == [2]


def test_set_layout_mode_idempotent(tab):
    """Calling set_layout_mode with the current mode should be a no-op."""
    tab.set_layout_mode("compact")  # already compact
    assert tab._mode == "compact"
    # service_status_bar owns compact's service row
    assert _is_descendant_of(tab.service_status_bar, tab._compact)


def test_toggle_keep_alive_sends_the_keep_alive_state(qapp, tab):
    """Toggling keep-alive on a disabled-but-detected toon must re-run
    apply_visual_state, which tells the window's session indicator the slot
    is now in its keep_alive state.

    Regression: the widget-build refactor dropped apply_visual_state(index)
    from toggle_keep_alive, so the state stayed as it was after the toggle.
    (Before c3304373 the card's own status dot turned orange and pulsed;
    the pinwheel's dot shows only a broadcasting toon, and the keep_alive
    state goes to the window through dot_state_changed.)
    """
    # The master Keep-Alive flag must be on for toggle_keep_alive to take
    # effect (it early-returns when the global setting is off).
    tab.settings_manager.set("keep_alive_enabled", True)
    tab.input_service = object()
    tab.window_manager.ttr_window_ids = ["fake-window-id"]
    tab.enabled_toons[0] = False
    seen = []
    tab.dot_state_changed.connect(lambda i, state: seen.append((i, state)))
    tab.apply_visual_state(0)
    qapp.processEvents()
    assert seen[-1] == (0, "disabled"), seen

    tab.toggle_keep_alive(0)
    qapp.processEvents()
    assert seen[-1] == (0, "keep_alive"), seen

    tab.toggle_keep_alive(0)
    qapp.processEvents()
    assert seen[-1] == (0, "disabled"), seen


def test_revealing_running_classic_page_asks_for_an_immediate_refresh(tab, monkeypatch):
    calls = []
    tab.service_running = True
    monkeypatch.setattr(tab, "schedule_toon_data_fetch", calls.append)
    tab.show()
    assert calls == [0]
    tab.hide()
    tab.service_running = False
    tab.show()
    assert calls == [0]
    tab.hide()


def test_floating_cluster_with_visible_counter_polls_live_while_the_tab_is_hidden(
        qapp, tab, monkeypatch):
    from PySide6.QtWidgets import QWidget, QVBoxLayout
    from tabs.multitoon import _tab as mod

    calls = []
    monkeypatch.setattr(mod.GameRegistry.instance(), "get_game_for_window", lambda wid: "ttr")

    def fetch(*args, live, **kwargs):
        calls.append(live)
        return tuple([None] for _ in range(8))

    monkeypatch.setattr(mod, "get_toon_names_by_slot", fetch)
    tab.window_manager.ttr_window_ids = ["a"]
    tab._last_window_ids = ["a"]
    tab.service_running = True
    tab.toon_names[0] = "A"
    tab.toon_laffs[0], tab.toon_max_laffs[0] = 10, 20
    tab._refresh_toon_stats_labels()
    token = tab._compact.capture_cluster_host()
    floating = QWidget()
    QVBoxLayout(floating).addWidget(token.widget)
    token.widget.show()
    floating.show()
    qapp.processEvents()

    def ask():
        tab._fetch_names_if_enabled(1)
        deadline = time.monotonic() + 2
        while tab._toon_fetch_inflight_keys and time.monotonic() < deadline:
            time.sleep(.005)
        assert not tab._toon_fetch_inflight_keys

    try:
        assert not tab.isVisible() and tab.laff_labels[0].isVisible()
        ask()
        floating.showMinimized()
        ask()
        floating.showNormal()
        tab._hide_stat_labels(0)
        ask()
        assert calls == [True, False, False]
    finally:
        floating.hide()
        tab._compact.restore_cluster_host(token)
