"""First Python startup policy, shared by both source and frozen entries.

Keep imports before the decision independent of Qt, TLS and settings. The
first custom PyInstaller hook precedes its Qt hook. Never run the scrub
again in main after the bundler has set paths for its own libraries.
"""
import os
import sys


_started = False
_BLOCKED_PREFIXES = ("QT_", "QTWEBENGINE", "QML", "OPENSSL_", "SSL_CERT_", "DYLD_")
_BLOCKED_NAMES = {"REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "SSLKEYLOGFILE",
                  "PYTHON_KEYRING_BACKEND", "KEYCHAIN_PATH"}
_APPLE_TOOL_PATHS = {"DEVELOPER_DIR", "SDKROOT", "TOOLCHAINS"}
_MAC_OPTIONS = {
    # A separate profile and a non-destructive migration protect the
    # player's saved passwords when checking a copy of the app.
    "TTMT_CONFIG_DIR", "TTMT_VAULT_KEEP_LEGACY",
    # Still subject to explicit consent and the trace file policy.
    "TTMT_INPUT_TRACE", "TTMT_INPUT_TRACE_FILE",
    "TTMT_UI_SCALE", "TTMT_UI_SCALE_ACTIVE", "TTMT_NEXT_UI", "TTMT_GRANDSTAND",
    "TTMT_DEMO_LAUNCH_TAB", "TTMT_DIAG_NO_PULSE", "TTMT_NO_EFFECTS",
    "TTMT_NO_OVERLAY_SCALE_ANIM", "TTMT_NO_PINCH_ZOOM", "TTMT_NO_RADIAL_ANIM",
    "TTMT_OPAQUE_MASK_CHROME", "TTMT_NO_VENV_REEXEC", "TTMT_WEB_PANELS",
}


def scrub_startup_environment():
    global _started
    if _started:
        return
    if sys.platform == "win32":
        # Token facts only. An unreadable token also counts as elevated.
        from utils.game_start import running_elevated
        if not running_elevated():
            return
        # Only a checked restart may restore three explicit UI preferences.
        allowed = ()
    elif sys.platform == "darwin":
        allowed = _MAC_OPTIONS
    else:
        return

    removed = []
    for name in tuple(os.environ):
        tool_override = sys.platform == "darwin" and (
            name in _APPLE_TOOL_PATHS or name.lower().startswith("xcrun_"))
        # KeyringBackend.set_properties_from_env uses partition, so even a
        # name with something before KEYRING_PROPERTY_ sets a property.
        if (tool_override or name.startswith(_BLOCKED_PREFIXES) or name in _BLOCKED_NAMES
                or "KEYRING_PROPERTY_" in name
                or (name.startswith("TTMT_") and name not in allowed)):
            del os.environ[name]
            removed.append(ascii(name))
    _started = True
    # Escape control characters in names and never log a value.
    print("[Startup] environment scrub complete, removed "
          + (", ".join(sorted(removed)) or "nothing"), flush=True)
