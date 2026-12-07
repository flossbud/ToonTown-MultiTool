"""The last toon rule (utils/last_toon.py), shared by the updater window and
the extras chooser's host toon.

The alpha.2 settings are files 0.8.0-alpha.2 wrote itself
(tests/fixtures/rollcall/make_alpha2_settings.py)."""
import copy
import json
from pathlib import Path

import pytest

from utils import last_toon as L

ALPHA2 = json.loads((Path(__file__).parent / "fixtures" / "rollcall" /
                     "alpha2_settings.json").read_text(encoding="utf-8"))
SCENARIOS = [k for k in ALPHA2 if not k.startswith("_")]


def _pick(settings):
    found = L.pick(settings.get("recent_toons"), settings.get("recent_launches"))
    return None if found is None else (found[0], found[1]["toon_name"], found[2])


def _played(settings, account, index, at):
    settings = copy.deepcopy(settings)
    settings["recent_toons"]["accounts"][account]["toons"][index]["played_at"] = at
    return settings


# ── the rules ───────────────────────────────────────────────────────────────

def test_the_newest_played_at_wins_across_accounts():
    settings = _played(_played(ALPHA2["last_launched_ttr"], "acct-A", 0, 100),
                       "acct-B", 1, 300)
    assert _pick(settings) == ("acct-B", "Hector", L.PLAYED_AT)


def test_one_played_at_anywhere_beats_the_launch_order():
    settings = _played(ALPHA2["last_launched_ttr"], "acct-C", 0, 1)
    assert _pick(settings) == ("acct-C", "Clashy", L.PLAYED_AT)


@pytest.mark.parametrize("scenario,expected", [
    # B was launched last; Pickles is its newest. A is first in the history
    # and has a main toon, and does not win.
    ("last_launched_ttr", ("acct-B", "Pickles", L.LEGACY_ORDER)),
    ("last_launched_cc", ("acct-C", "Clashy", L.LEGACY_ORDER)),
    # B's game never showed a toon: the next account in launch order.
    ("last_launch_saw_no_toon", ("acct-A", "Flossbud", L.LEGACY_ORDER)),
])
def test_alpha2_configs_follow_the_orders_it_kept(scenario, expected):
    assert _pick(ALPHA2[scenario]) == expected


@pytest.mark.parametrize("launches", [None, "acct-B", [7, None], [], {"acct-B": 1},
                                      ["acct-gone"]])
def test_no_usable_launch_order_takes_the_first_accounts_main(launches):
    settings = dict(ALPHA2["last_launched_ttr"])
    if launches is None:
        settings.pop("recent_launches")
    else:
        settings["recent_launches"] = launches
    assert _pick(settings) == ("acct-A", "Flossbud", L.PRIMARY)


def test_without_a_main_the_first_accounts_newest():
    settings = copy.deepcopy(ALPHA2["last_launched_ttr"])
    settings.pop("recent_launches")
    del settings["recent_toons"]["accounts"]["acct-A"]
    assert _pick(settings) == ("acct-B", "Pickles", L.PRIMARY)


@pytest.mark.parametrize("recent", [
    None, [], "x", {"_v": 1, "accounts": {}}, {"_v": 2, "accounts": []},
    {"_v": 2, "accounts": {}}, {"_v": 2, "accounts": {"a": {"toons": "x"}}},
    {"_v": 2, "accounts": {"a": {"toons": [
        {"toon_name": "", "game": "ttr", "played_at": 1},
        {"toon_name": "X", "game": "zz", "played_at": 1}, 7]}}},
    # The v1 flat shape (before 0.8): neither program migrates it.
    {"acct-A": {"toon_name": "Flossbud", "game": "ttr", "dna": "74"}},
])
def test_nothing_usable_is_none(recent):
    assert L.pick(recent, ["a", "acct-A"]) is None


def test_a_played_at_that_is_not_a_number_counts_as_none():
    recent = {"_v": 2, "accounts": {"a": {"toons": [
        {"toon_name": "Y", "game": "ttr", "played_at": True},
        {"toon_name": "Z", "game": "ttr", "played_at": "yesterday"}]}}}
    assert L.pick(recent, None)[1]["toon_name"] == "Y"
    assert L.pick(recent, None)[2] == L.PRIMARY


# ── the updater and the chooser agree ───────────────────────────────────────

class _Settings:
    """The app's settings manager, as the chooser sees it."""

    def __init__(self, data):
        self.data = data
        self.writes = []

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.writes.append(key)
        self.data[key] = value


def _variants():
    out = []
    for name in SCENARIOS:
        base = ALPHA2[name]
        out.append((name, base))
        out.append((f"{name}/no-launches",
                    {k: v for k, v in base.items() if k != "recent_launches"}))
    out.append(("played_at", _played(ALPHA2["last_launched_ttr"], "acct-A", 0, 5)))
    out.append(("played_at-cc", _played(ALPHA2["last_launched_ttr"], "acct-C", 0, 9)))
    out.append(("empty", {}))
    return out


@pytest.mark.parametrize("name,settings", _variants(), ids=[v[0] for v in _variants()])
def test_the_updater_and_the_chooser_pick_the_same_toon(name, settings):
    from utils.extras.flow import host_toon
    from utils.rollcall import glowup_toon

    updater_toon, updater_rule = glowup_toon.choose(copy.deepcopy(settings))
    manager = _Settings(copy.deepcopy(settings))
    chooser = host_toon(manager)
    if updater_toon is None:
        assert chooser is None
        return
    record, rule = chooser
    assert (record.toon_name, record.game, record.dna, rule) == \
        (updater_toon.name, updater_toon.game, updater_toon.dna, updater_rule)
    assert manager.writes == []          # reading never writes the settings
