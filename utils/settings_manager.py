import os
import json

from utils import settings_keys as _sk


class SettingsManager:
    def __init__(self):
        from utils.build_flavor import config_dir as _config_dir
        config_dir = _config_dir()
        os.makedirs(config_dir, exist_ok=True)
        os.chmod(config_dir, 0o700)
        self.settings_path = os.path.join(config_dir, "settings.json")
        self.settings = {
            "show_debug_tab":        False,
            "keep_alive_enabled":    False,
            "keep_alive_action":     "jump",
            "keep_alive_delay":      "30 sec",
            "theme":                 "system",
            "use_system_title_bar":  False,
            "enable_companion_app":  True,
            "input_backend":         "xlib",
            "active_profile":        -1,
            "reduce_motion":                 False,
            "reduce_motion_set_explicitly":  False,
            "launch_section_ttr_collapsed":  False,
            "launch_section_cc_collapsed":   False,
            "macos_permissions_onboarding_shown": False,
            "saved_colors":                       [],
            "window_compositing_cache":           {},
            _sk.FLOAT_STRIP_STYLE:            _sk.FLOAT_STRIP_STYLE_DEFAULT,
            _sk.FLOAT_STRIP_SIZE:             _sk.FLOAT_STRIP_SIZE_DEFAULT,
            _sk.FLOAT_STRIP_SIZE_CUSTOM:      None,
            _sk.FLOAT_STRIP_SIZE_CHOSEN:      _sk.FLOAT_STRIP_SIZE_CHOSEN_DEFAULT,
            _sk.FLOAT_STRIP_PLACES:           {},
            _sk.FLOAT_STRIP_BACKDROP:         _sk.FLOAT_STRIP_BACKDROP_DEFAULT,
            _sk.FLOAT_STRIP_BACKDROP_OPACITY: _sk.FLOAT_STRIP_BACKDROP_OPACITY_DEFAULT,
            _sk.HIDE_WINDOW_WHEN_TOONS_UP:    _sk.HIDE_WINDOW_WHEN_TOONS_UP_DEFAULT,
            _sk.TRAY_ICON:                    _sk.TRAY_ICON_DEFAULT,
            _sk.KEYSET_EDITOR_LAYOUT:         _sk.KEYSET_EDITOR_LAYOUT_DEFAULT,
        }
        self._callbacks = []
        # The keys settings.json held when this run read it (empty when there
        # was no file): how a first run is told from an update.
        self.loaded_keys = frozenset()
        self._load()
        # Migration: drop legacy show_advanced key (Settings tab redesign 2026-05-13)
        # If present in settings.json from an older version, remove on next save.
        if "show_advanced" in self.settings:
            del self.settings["show_advanced"]
            self.save()

    def _load(self):
        if os.path.exists(self.settings_path):
            try:
                with open(self.settings_path, "r") as f:
                    data = json.load(f)
                    self.settings.update(data)
                    self.loaded_keys = frozenset(data)
            except Exception as e:
                print(f"[SettingsManager] Failed to load settings: {e}")

    def save(self):
        try:
            with open(self.settings_path, "w") as f:
                json.dump(self.settings, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(self.settings_path, 0o600)
        except Exception as e:
            print(f"[SettingsManager] Failed to save settings: {e}")

    def get(self, key, default=None):
        return self.settings.get(key, default)

    def set(self, key, value):
        self.settings[key] = value
        self.save()
        for cb in self._callbacks:
            try:
                cb(key, value)
            except Exception:
                pass

    def clear_callbacks(self) -> None:
        """Drop every on_change callback: for an owner shutting down, whose
        bound methods would otherwise keep it alive through this manager."""
        self._callbacks.clear()

    def on_change(self, callback):
        """Register callback(key, value) to be called when any setting changes."""
        self._callbacks.append(callback)


def safe_get_theme(settings_manager):
    if settings_manager is None:
        return "dark"
    return settings_manager.get("theme", "system")
