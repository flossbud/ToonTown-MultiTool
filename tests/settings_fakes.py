"""Stand-ins the Settings tests share: a settings store, a quiet fixture
(no game installs found, reduced motion), web panels with no engine, and an
arranger with screens."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QObject, Signal

from utils.arrange.layout import Screen
from utils.webpanels.panels import FakeWebPanels

DP4 = Screen("DP-4", (0, 1109, 2560, 1411), True)
DP5 = Screen("DP-5", (1771, 0, 1920, 1080), False)


class FakeSettings:
    """A settings store: `data` holds what was written, `order` the writes in
    order, and on_change callbacks are told of each."""

    def __init__(self, data=None):
        self.data = dict(data or {})
        self.order = []
        self._cbs = []

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value
        self.order.append((key, value))
        for cb in list(self._cbs):
            cb(key, value)

    def on_change(self, cb):
        self._cbs.append(cb)


@pytest.fixture
def quiet(monkeypatch):
    """No game install is found, and motion is reduced."""
    import utils.widgets.settings_rows as sr
    monkeypatch.setattr(sr, "find_engine_path", lambda: None)
    monkeypatch.setattr(sr, "find_cc_engine_path", lambda: None)
    monkeypatch.setattr(sr, "discover_cc_installs", lambda: [])
    monkeypatch.setattr("services.cc_login_service.discover_cc_installs", lambda: [])
    import utils.motion as motion
    monkeypatch.setattr(motion, "is_reduced", lambda: True)


@pytest.fixture
def panels(qapp):
    """Makes FakeWebPanels (sites in the given states); shut down after."""
    made = []

    def _panels(sm=None, **pins):
        p = FakeWebPanels(sm or FakeSettings(), pins=pins, load_ms=10_000)
        made.append(p)
        return p

    yield _panels
    for p in made:
        p.shutdown()


class Arranger(QObject):
    """An arranging backend with these screens; counts Arrange now."""

    screens_changed = Signal(list)

    def __init__(self, screens=(), available=True):
        super().__init__()
        self._screens = list(screens)
        self._available = available
        self.now = 0

    def available(self):
        return self._available

    def screens(self):
        return list(self._screens)

    def arrange_now(self):
        self.now += 1


class NamedArranger(Arranger):
    """One that names screens for people (Windows: the monitors' names)."""

    def __init__(self, screens, labels):
        super().__init__(screens)
        self.labels = labels

    def screen_label(self, screen_id):
        return self.labels.get(screen_id, screen_id)
