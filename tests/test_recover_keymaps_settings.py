"""Startup migration and the first preference change both preserve damaged input."""

import json
from types import SimpleNamespace

import pytest

from utils.keymap_manager import KeymapManager
from utils.settings_manager import SettingsManager


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    return tmp_path


@pytest.mark.parametrize("raw", [b'{"version": 2, "ttr": [{"name":"My own set"}]',
                                  b'{"version": 99}', b'null', b'\x89'])
def test_keymap_reset_saves_original_before_writing_any_defaults(config, raw):
    path = config / "keymaps.json"
    path.write_bytes(raw)
    manager = KeymapManager()
    assert (config / "keymaps.json.damaged").read_bytes() == raw
    assert json.loads(path.read_bytes())["version"] == 2
    assert "keymaps.json" in manager.recovery.take_notice()


@pytest.mark.parametrize("data", [
    [None, {"name": "WASD", "up": "w"}],
    {"version": 2, "ttr": [0, {"name": "WASD", "forward": "w"}], "cc": "bad"},
])
def test_bad_key_sets_do_not_displace_the_default_or_lose_a_good_set(config, data):
    raw = json.dumps(data).encode()
    (config / "keymaps.json").write_bytes(raw)
    manager = KeymapManager()
    assert manager.get_default("ttr")["forward"] == "Up"
    assert manager.get_sets("ttr")[1]["name"] == "WASD"
    assert (config / "keymaps.json.damaged").read_bytes() == raw


def test_healthy_legacy_keymaps_migrate_without_a_damage_notice(config):
    (config / "keymaps.json").write_bytes(b'[{"name":"Old", "up":"w"}]')
    manager = KeymapManager()
    assert manager.get_default("ttr")["forward"] == "w"
    assert manager.recovery.take_notice() is None
    assert not list(config.glob("*.damaged*"))


@pytest.mark.parametrize("raw", [b'{"theme":"player"', b'[]', b'\x89'])
def test_unreadable_settings_are_copied_once_at_the_first_change(config, raw):
    path = config / "settings.json"
    path.write_bytes(raw)
    settings = SettingsManager()
    assert path.read_bytes() == raw and not list(config.glob("*.damaged*"))
    settings.set("theme", "dark")
    settings.set("reduce_motion", True)
    assert (config / "settings.json.damaged").read_bytes() == raw
    assert len(list(config.glob("*.damaged*"))) == 1
    assert SettingsManager().get("theme") == "dark"


def test_both_files_share_one_startup_notice(config, monkeypatch):
    from utils.widgets.launchpad import popups
    from main import _report_damaged_settings

    (config / "keymaps.json").write_bytes(b"[")
    (config / "settings.json").write_bytes(b"{")
    clean = SimpleNamespace(recovery=SimpleNamespace(take_notice=lambda: None))
    window = SimpleNamespace(launch_tab=SimpleNamespace(cred_manager=clean),
                             profile_manager=clean, session=SimpleNamespace(customizations=clean),
                             keymap_manager=KeymapManager(), settings_manager=SettingsManager())
    messages = []
    monkeypatch.setattr(popups, "can_ask", lambda _: True)
    monkeypatch.setattr(popups, "when_free", lambda _win, cb: cb())
    monkeypatch.setattr(popups, "notice", lambda _win, _title, body: messages.append(str(body)))
    _report_damaged_settings(window)
    _report_damaged_settings(window)
    assert len(messages) == 1
    assert "settings.json" in messages[0] and "keymaps.json" in messages[0]


def test_only_the_damaged_binding_is_replaced(config):
    raw = b'{"version":2,"ttr":[{"name":"Custom","forward":"w","jump":[]}]}'
    (config / "keymaps.json").write_bytes(raw)
    manager = KeymapManager()
    default = manager.get_default("ttr")
    assert default["name"] == "Custom" and default["forward"] == "w"
    assert default["jump"] == "space"
    assert (config / "keymaps.json.damaged").read_bytes() == raw
