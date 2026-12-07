"""Makes alpha2_settings.json: settings files written by v0.8.0-alpha.2's own
code, for the updater's toon tests (tests/test_rollcall_glowup.py).

Run by hand from the repository root when the fixture must be made again:

    python tests/fixtures/rollcall/make_alpha2_settings.py

It takes the tag's settings manager and its two history stores out of git
(git archive), and drives them the way alpha.2's launch tab does: on a game
launched, RecentLaunchesStore.record(account) and ToonCaptureBridge
.record_launch(pid, game, account); on a toon seen in the game,
ToonCaptureBridge.capture(pid, name, dna, ...). Each scenario gets its own
config folder (alpha.2's TTMT_CONFIG_DIR), and the fixture keeps every
settings.json exactly as alpha.2 wrote it.
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile

TAG = "v0.8.0-alpha.2"
FILES = ["utils/__init__.py", "utils/build_flavor.py", "utils/settings_manager.py",
         "utils/recent_toons.py", "utils/recent_launches.py",
         "utils/toon_capture_bridge.py", "utils/ttr_dna.py"]
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "alpha2_settings.json")


def dna(head: int, n: int) -> str:
    """A packed ToonDNA hex string: 't', the head byte, then filler."""
    return "74" + f"{head:02x}" + f"{n:02x}" * 20


# Each step: ("launch", game, account, pid) or ("toon", pid, name, dna, laff)
# or ("primary", account, name). Accounts: A and B on Rewritten, C on Clash.
SCENARIOS = {
    # B was launched last; its newest toon is Pickles. A is first in the
    # toon history (seen first), with Flossbud set as its main.
    "last_launched_ttr": [
        ("launch", "ttr", "acct-A", 101), ("toon", 101, "Flossbud", dna(5, 1), 98),
        ("primary", "acct-A", "Flossbud"),
        ("launch", "ttr", "acct-B", 102), ("toon", 102, "Hector", dna(16, 2), 120),
        ("launch", "cc", "acct-C", 103), ("toon", 103, "Clashy", "", 40),
        ("launch", "ttr", "acct-B", 104), ("toon", 104, "Pickles", dna(13, 3), 77),
    ],
    # The Clash account was launched last.
    "last_launched_cc": [
        ("launch", "ttr", "acct-A", 101), ("toon", 101, "Flossbud", dna(5, 1), 98),
        ("launch", "cc", "acct-C", 102), ("toon", 102, "Clashy", "", 40),
    ],
    # B was launched last but no toon of it was ever seen in a game.
    "last_launch_saw_no_toon": [
        ("launch", "ttr", "acct-A", 101), ("toon", 101, "Flossbud", dna(5, 1), 98),
        ("launch", "ttr", "acct-B", 102),
    ],
}

DRIVER = r"""
import json, os, sys
os.environ["TTMT_CONFIG_DIR"] = sys.argv[2]
from utils.settings_manager import SettingsManager
from utils.recent_toons import RecentToonsStore
from utils.recent_launches import RecentLaunchesStore
from utils.toon_capture_bridge import ToonCaptureBridge
from utils.ttr_dna import parse_dna

sm = SettingsManager()
launches = RecentLaunchesStore(sm)
store = RecentToonsStore(sm)
bridge = ToonCaptureBridge(store)
for step in json.loads(sys.argv[1]):
    if step[0] == "launch":
        _, game, account, pid = step
        launches.record(account)
        bridge.record_launch(pid, game, account)
    elif step[0] == "toon":
        _, pid, name, dna, laff = step
        species = parse_dna(dna)[0] if dna else None
        bridge.capture(pid, name, dna, laff=laff, max_laff=laff, species=species,
                       accent="#ff8a3d")
    elif step[0] == "primary":
        store.set_primary(step[1], step[2])
"""


def main() -> int:
    repo = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
    archive = subprocess.run(["git", "archive", "--format=tar", TAG, *FILES],
                             cwd=repo, check=True, capture_output=True).stdout
    out = {"_made_by": "tests/fixtures/rollcall/make_alpha2_settings.py",
           "_tag": TAG}
    with tempfile.TemporaryDirectory() as tmp:
        code = os.path.join(tmp, "code")
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(code, filter="data")
        for name, steps in SCENARIOS.items():
            config = os.path.join(tmp, name)
            subprocess.run([sys.executable, "-I", "-c",
                            f"import sys; sys.path.insert(0, {code!r})\n" + DRIVER,
                            json.dumps(steps), config], check=True)
            with open(os.path.join(config, "settings.json"), encoding="utf-8") as fh:
                out[name] = json.load(fh)
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
        fh.write("\n")
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
