"""Windows CI only. Configure the two source smoke runs after normal startup policy."""
import os
import sys


if __name__ == "__main__":
    if sys.platform != "win32" or sys.argv[1:] not in (["float"], ["launchpad"]):
        raise SystemExit("Choose the float or launchpad Windows source smoke.")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, root)
    from utils.startup_environment import scrub_startup_environment
    scrub_startup_environment()

    import runpy
    mode = sys.argv[1]
    os.environ.update(
        TTMT_CONFIG_DIR=os.path.join(os.environ["RUNNER_TEMP"], f"ttmt-{mode}-cfg"),
        TTMT_NEXT_UI="0" if mode == "float" else "1",
        TTMT_OVERLAY_TRACE="1",
        TTMT_NO_VENV_REEXEC="1",
    )
    # Select the test store after the app has made its one-time choice.
    from utils.keyring_macos_stub import install_stub
    install_stub()
    from utils.credentials_manager import keyring
    from keyring.backends import null
    keyring.set_keyring(null.Keyring())
    sys.argv = [os.path.join(root, "main.py")]
    runpy.run_path(sys.argv[0], run_name="__main__")
