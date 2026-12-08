"""The backends' per-game stable-ID reorder that the Accounts rows' drag
saves through. The drag itself is the kit's RowStack drag, tested in
tests/test_accounts_toon.py and tests/test_toonkit.py."""
from tests.test_launchpad_accounts import add, isolated, stage  # noqa: F401 (fixtures)
from utils.widgets.launchpad.accounts_backend import FakeAccountsBackend


def test_fake_backend_validates_membership_and_preserves_records():
    backend = FakeAccountsBackend.demo()
    before = backend.accounts('ttr')
    changed = []
    backend.changed.connect(lambda: changed.append(True))
    assert backend.reorder_accounts('ttr', ['t1', 't1']) is False
    assert backend.reorder_accounts('ttr', ['missing']) is False
    ordered = [a.id for a in reversed(before)]
    assert backend.reorder_accounts('ttr', ordered) is True
    assert backend.accounts('ttr') == list(reversed(before))
    assert changed == [True]


def test_real_backend_reorders_launcher_and_store_preserving_slots_and_other_game(stage):
    first = add(stage, 'ttr', 'first')
    other = add(stage, 'cc', 'clash')
    second = add(stage, 'ttr', 'second')
    tab = stage.launch_tab
    original = dict(tab._slots['ttr'])
    assert stage.accounts_backend.reorder_accounts('ttr', [second, first]) is True
    assert [a.id for a in tab._ordered_accounts('ttr')] == [second, first]
    assert [a.id for a in stage.accounts_backend.accounts('ttr')] == [second, first]
    assert [a.id for a in tab._ordered_accounts('cc')] == [other]
    assert all(tab._slots['ttr'][key] is slot for key, slot in original.items())
