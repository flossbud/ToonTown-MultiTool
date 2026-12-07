"""Which toon the player last played, from the app's own records.

One rule for every place that shows "your toon" before the app has seen a
game this session, so they can never disagree: the updater window
(utils/rollcall/glowup_toon.py, a lean program that reads settings.json
itself) and the extras chooser's host toon (utils/extras/flow.py). Both
hand in the same two raw settings values; nothing here reads or writes a
file, and the standard library is all it needs.

``recent_toons`` is the v2 document utils/recent_toons.py writes:
{"_v": 2, "accounts": {account_id: {"toons": [record, ...], "primary": name}}}.
``recent_launches`` is the account list utils/recent_launches.py writes.

The rules, in order:

- played_at: the record with the newest ``played_at`` across every
  account. ``played_at`` is stamped when the app sees the toon in a game.
- legacy-order: no record anywhere has played_at (a config last written by
  0.8.0-alpha.2, the public release most players update from). alpha.2 kept
  ``recent_launches`` last launched first and each account's toons last
  seen first: the first toon of the most recently launched account that
  has one. Launch order is not play order: with two accounts open, the one
  launched first may have been played last.
- primary: no usable launch order either: the first account in the history
  (first seen), its main toon if it has one, else its newest.
"""
from __future__ import annotations

PLAYED_AT = "played_at"
LEGACY_ORDER = "legacy-order"
PRIMARY = "primary"


def records(account) -> list:
    """An account's well-formed toon records, in the order they are kept."""
    toons = account.get("toons") if isinstance(account, dict) else None
    if not isinstance(toons, list):
        return []
    return [rec for rec in toons
            if isinstance(rec, dict) and isinstance(rec.get("toon_name"), str)
            and rec["toon_name"] and rec.get("game") in ("ttr", "cc")]


def played_at(rec: dict):
    at = rec.get("played_at")
    return at if isinstance(at, (int, float)) and not isinstance(at, bool) else None


def pick(recent_toons, recent_launches) -> tuple[str, dict, str] | None:
    """(account_id, the toon's record, the rule that chose it), or None."""
    if not isinstance(recent_toons, dict) or recent_toons.get("_v") != 2:
        return None
    accounts = recent_toons.get("accounts")
    if not isinstance(accounts, dict):
        return None
    best = None
    for account_id, account in accounts.items():
        for rec in records(account):
            at = played_at(rec)
            if at is not None and (best is None or at > best[0]):
                best = (at, account_id, rec)
    if best is not None:
        return best[1], best[2], PLAYED_AT
    if isinstance(recent_launches, list):
        for account_id in recent_launches:
            if not isinstance(account_id, str):
                continue
            found = records(accounts.get(account_id))
            if found:
                return account_id, found[0], LEGACY_ORDER
    for account_id, account in accounts.items():
        found = records(account)
        if found:
            main = account.get("primary")
            chosen = next((r for r in found if r["toon_name"] == main), found[0])
            return account_id, chosen, PRIMARY
    return None
