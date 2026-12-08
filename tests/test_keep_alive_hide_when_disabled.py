"""Tests for the keep-alive hide-when-disabled feature."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


class _FakeSettingsManager:
    def __init__(self, initial=None):
        self._data = dict(initial or {})

    def get(self, key, default=None):
        return self._data.get(key, default)

    def set(self, key, value):
        self._data[key] = value

    def on_change(self, callback):
        pass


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


# The pinwheel (tabs/multitoon/_compact_layout.py, the Multitoon tab's only
# layout since c3304373) holds each toon's keep-alive button and bar in one
# pill under the toggle row. Master OFF hides the pill, master ON shows it,
# at once: the old compact card's width animation and its ctrl_row / middle
# layout went with that card.

def _pills(tab):
    return [cell["ka_pill"] for cell in tab._compact._card_slots]


def _ka_hidden(tab):
    return ([b.isHidden() for b in tab.keep_alive_buttons[:4]],
            [b.isHidden() for b in tab.ka_progress_bars[:4]],
            [p.isHidden() for p in _pills(tab)])


def test_init_visibility_master_off_hides_ka_widgets(qapp):
    """Master OFF: every toon's keep-alive button and bar are hidden after
    build_ui, and so is the pill that holds them."""
    from tabs.multitoon_tab import MultitoonTab
    sm = _FakeSettingsManager({"keep_alive_enabled": False})
    tab = MultitoonTab(settings_manager=sm, window_manager=_FakeWindowManager())
    assert len(_pills(tab)) == 4
    assert _ka_hidden(tab) == ([True] * 4, [True] * 4, [True] * 4)


def test_init_visibility_master_on_shows_ka_widgets(qapp):
    from tabs.multitoon_tab import MultitoonTab
    sm = _FakeSettingsManager({"keep_alive_enabled": True})
    tab = MultitoonTab(settings_manager=sm, window_manager=_FakeWindowManager())
    assert _ka_hidden(tab) == ([False] * 4, [False] * 4, [False] * 4)


def test_the_pinwheel_snaps_keep_alive_in_and_out_in_step(qapp):
    """No animation (a QGraphicsOpacityEffect offscreen is a known crash
    path): each change lands at once. Off -> on -> off -> on keeps buttons,
    bars and pills in step; a live finding once lost the controls on the
    second "on" when only the pill was written."""
    from tabs.multitoon_tab import MultitoonTab
    sm = _FakeSettingsManager({"keep_alive_enabled": False})
    tab = MultitoonTab(settings_manager=sm, window_manager=_FakeWindowManager())
    for shown in (True, False, True):
        tab._animate_keep_alive_visibility(shown)
        hidden = not shown
        assert _ka_hidden(tab) == ([hidden] * 4, [hidden] * 4, [hidden] * 4), shown
    assert not getattr(tab._compact, "_ka_anims", None)


def test_the_window_layout_switch_leaves_keep_alive_as_it_is(qapp):
    """The window's compact / full switch does nothing to the Multitoon tab
    (the pinwheel is its layout at every size), keep-alive included."""
    from tabs.multitoon_tab import MultitoonTab
    sm = _FakeSettingsManager({"keep_alive_enabled": True})
    tab = MultitoonTab(settings_manager=sm, window_manager=_FakeWindowManager())
    tab.set_layout_mode("full")
    qapp.processEvents()
    assert tab._mode == "compact"
    assert _ka_hidden(tab) == ([False] * 4, [False] * 4, [False] * 4)


def test_setting_change_does_not_alter_visibility_when_tab_hidden(qapp, monkeypatch):
    """Toggling master while MultitoonTab is hidden must NOT change widget
    visibility (deferred until showEvent). Thread state still changes."""
    from tabs.multitoon_tab import MultitoonTab
    sm = _FakeSettingsManager({"keep_alive_enabled": False})
    tab = MultitoonTab(settings_manager=sm, window_manager=_FakeWindowManager())

    # Confirm baseline: master OFF, widgets hidden.
    assert tab.keep_alive_buttons[0].isHidden() is True

    # Force MultitoonTab.isVisible() to return False (simulating user on Settings).
    monkeypatch.setattr(tab, "isVisible", lambda: False)
    sm.set("keep_alive_enabled", True)
    tab._on_setting_changed("keep_alive_enabled", True)

    # Visibility should NOT have changed yet.
    assert tab.keep_alive_buttons[0].isHidden() is True, (
        "ka_btn should still be hidden — visibility update is deferred"
    )


def test_show_event_reconciles_visibility_to_match_setting(qapp, monkeypatch):
    """When the multitoon tab becomes visible and widget hidden state doesn't
    match the master setting, showEvent should reconcile (instant setVisible
    in this task; animation comes in later tasks)."""
    from tabs.multitoon_tab import MultitoonTab
    from PySide6.QtGui import QShowEvent
    sm = _FakeSettingsManager({"keep_alive_enabled": False})
    tab = MultitoonTab(settings_manager=sm, window_manager=_FakeWindowManager())

    # Defer: master flips to True while tab "hidden".
    monkeypatch.setattr(tab, "isVisible", lambda: False)
    sm.set("keep_alive_enabled", True)
    tab._on_setting_changed("keep_alive_enabled", True)
    assert tab.keep_alive_buttons[0].isHidden() is True  # not yet reconciled

    # Now fire showEvent — reconciliation happens.
    tab.showEvent(QShowEvent())

    assert tab.keep_alive_buttons[0].isHidden() is False
    assert tab.ka_progress_bars[0].isHidden() is False


def test_setting_change_while_visible_reconciles_immediately(qapp, monkeypatch):
    """If the user toggles master while already on multitoon (isVisible True),
    reconciliation happens in _on_setting_changed without waiting for showEvent."""
    from tabs.multitoon_tab import MultitoonTab
    sm = _FakeSettingsManager({"keep_alive_enabled": False})
    tab = MultitoonTab(settings_manager=sm, window_manager=_FakeWindowManager())

    monkeypatch.setattr(tab, "isVisible", lambda: True)
    sm.set("keep_alive_enabled", True)
    tab._on_setting_changed("keep_alive_enabled", True)

    assert tab.keep_alive_buttons[0].isHidden() is False
    assert tab.ka_progress_bars[0].isHidden() is False


def test_show_event_no_op_when_state_matches(qapp):
    """When KA widget visibility already matches the master setting, showEvent
    must NOT touch the widgets — _maybe_animate_keep_alive_visibility short-
    circuits."""
    from tabs.multitoon_tab import MultitoonTab
    from PySide6.QtGui import QShowEvent
    sm = _FakeSettingsManager({"keep_alive_enabled": True})
    tab = MultitoonTab(settings_manager=sm, window_manager=_FakeWindowManager())

    # Master ON, widgets already visible (init paint set them visible).
    assert tab.keep_alive_buttons[0].isHidden() is False

    # Track setVisible calls on ka_btn[0] via a simple flag override.
    set_visible_calls = []
    original_setVisible = tab.keep_alive_buttons[0].setVisible
    def tracking_setVisible(v):
        set_visible_calls.append(v)
        original_setVisible(v)
    tab.keep_alive_buttons[0].setVisible = tracking_setVisible

    # Fire showEvent — no-op expected.
    tab.showEvent(QShowEvent())

    assert set_visible_calls == [], (
        f"showEvent should be no-op when state matches; setVisible called with {set_visible_calls}"
    )


def test_apply_visual_state_does_not_touch_ka_widget_visibility(qapp):
    """Architectural invariant: apply_visual_state must NOT change KA widget
    visibility. Visibility is owned only by _init_keep_alive_visibility and
    the animation completion handlers."""
    from tabs.multitoon_tab import MultitoonTab

    # Test both master states.
    for master_state in (False, True):
        sm = _FakeSettingsManager({"keep_alive_enabled": master_state})
        tab = MultitoonTab(settings_manager=sm, window_manager=_FakeWindowManager())

        # Capture initial visibility (set by _init_keep_alive_visibility).
        initial_btn_hidden = tab.keep_alive_buttons[0].isHidden()
        initial_bar_hidden = tab.ka_progress_bars[0].isHidden()

        # Run apply_visual_state for various per-toon states.
        for window_available in (False, True):
            tab.window_manager.ttr_window_ids = ["fake_wid"] if window_available else []
            tab.service_running = window_available
            tab.enabled_toons[0] = window_available
            tab.apply_visual_state(0)

            assert tab.keep_alive_buttons[0].isHidden() is initial_btn_hidden, (
                f"apply_visual_state changed ka_btn visibility (master={master_state}, "
                f"window_available={window_available})"
            )
            assert tab.ka_progress_bars[0].isHidden() is initial_bar_hidden, (
                f"apply_visual_state changed ka_bar visibility (master={master_state}, "
                f"window_available={window_available})"
            )


def test_full_ui_animation_fades_opacity(qapp):
    """Full UI's animation method should drive opacity, not position."""
    from PySide6.QtCore import QPropertyAnimation
    from tabs.multitoon_tab import MultitoonTab

    sm = _FakeSettingsManager({"keep_alive_enabled": False})
    tab = MultitoonTab(settings_manager=sm, window_manager=_FakeWindowManager())

    # Switch to Full UI so its animation method is the active one.
    tab.set_layout_mode("full")
    qapp.processEvents()

    # Selector x position before — capture for comparison.
    selector = tab.set_selectors[0]
    pos_before = selector.x()

    # Trigger expand animation via Full UI's method.
    tab._full._animate_keep_alive_visibility(True)
    qapp.processEvents()

    # The animation should have started with widgets visible but starting
    # at opacity 0 (effect in place, animating up).
    ka_btn = tab.keep_alive_buttons[0]
    assert ka_btn.isHidden() is False, "ka_btn should be visible during expand animation"

    # Selector x must NOT have moved (no position changes in Full UI).
    assert selector.x() == pos_before, (
        f"selector x should be unchanged in Full UI animation; was {pos_before}, now {selector.x()}"
    )


def test_prewarm_calls_cancel_animations_and_reconcile(qapp, monkeypatch):
    """prewarm_full_layout's finally block must call _cancel_keep_alive_animations
    and _reconcile_keep_alive_visibility_instant — symmetric with set_layout_mode."""
    from tabs.multitoon_tab import MultitoonTab
    from PySide6.QtCore import QSize

    sm = _FakeSettingsManager({"keep_alive_enabled": False})
    tab = MultitoonTab(settings_manager=sm, window_manager=_FakeWindowManager())

    cancel_called = []
    reconcile_called = []
    monkeypatch.setattr(
        tab, "_cancel_keep_alive_animations",
        lambda: cancel_called.append(True),
    )
    monkeypatch.setattr(
        tab, "_reconcile_keep_alive_visibility_instant",
        lambda: reconcile_called.append(True),
    )

    # prewarm_full_layout requires self._mode == "compact"
    tab._mode = "compact"
    tab.prewarm_full_layout(size=QSize(1280, 744), include_active=True)

    assert cancel_called == [True], (
        "prewarm should call _cancel_keep_alive_animations"
    )
    assert reconcile_called == [True], (
        "prewarm should call _reconcile_keep_alive_visibility_instant"
    )
