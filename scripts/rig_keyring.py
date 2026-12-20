"""Test processes only. An environment override cannot select the store on a Mac or Windows."""


def install_null_keyring():
    from utils.keyring_macos_stub import install_stub
    install_stub()
    # Let the app finish its one-time native selection first.
    from utils.native_keyring import keyring
    from keyring.backends import null
    keyring.set_keyring(null.Keyring())
