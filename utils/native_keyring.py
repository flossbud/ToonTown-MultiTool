"""Choose the system password store before the first keyring operation."""

import sys

import keyring


NATIVE_STORE = sys.platform in ("darwin", "win32")


def _system_store():
    try:
        if sys.platform == "win32":
            from keyring.backends.Windows import WinVaultKeyring as Store
        else:
            from keyring.backends.macOS import Keyring as Store
        # Both native backends can import successfully with missing native
        # dependencies. The priority check is how they report that failure.
        if Store.priority > 0:
            return Store()
    except Exception:
        pass
    # Leave the usual unavailable-store handling in charge. Never fall
    # through to discovery, even on a machine missing a native dependency.
    from keyring.backends.fail import Keyring
    return Keyring()


if NATIVE_STORE:
    # Importing keyring is lazy. Its first get_keyring() would otherwise
    # select and import code named by the player's keyringrc.cfg.
    keyring.set_keyring(_system_store())
