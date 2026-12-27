"""Check flatpak-builder's build record and the installed KDE 6.12 refs.

Updates on Flathub's stable 6.12 branch may advance the two floors. Check
the signed commit's creation time, never the local installation time.
"""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess

_FLOORS = {
    "org.kde.Platform": ("03b61ebf8fe621defc8368c736a75a8f2690f9b9e251080a9e33a39ff4783dd7", 1798236333),
    "org.kde.Sdk": ("5cf4fed44bfcc5ee8ad6c23b9668011c8fabf072fe49d15fa3293a5d539220d7", 1798237089),
}
_APP = "io.github.flossbud.ToonTownMultiTool"
_RUNTIME = "org.kde.Platform/x86_64/6.12"


def info(scope, ref, *args):
    return subprocess.check_output(["flatpak", "info", scope, *args, ref],
                                   env=dict(os.environ, LC_ALL="C"), text=True).strip()


def _installed(scope, name):
    baseline, timestamp = _FLOORS[name]
    ref = name + "/x86_64/6.12"
    origin = info(scope, ref, "--show-origin")
    actual = info(scope, ref, "--show-commit")
    print(f"{scope} {ref} origin={origin} installed={actual} baseline={baseline}", flush=True)
    if origin != "flathub" or not re.fullmatch("[0-9a-f]{64}", actual):
        raise ValueError(f"Unverified deployment of {ref}")
    if actual != baseline:
        # flatpak info formats the OSTree timestamp in UTC. Fail closed on
        # unknown formats instead of accepting an unverified update.
        dates = re.findall(r"^ *Date: +(.+)$", info(scope, ref), re.MULTILINE)
        if len(dates) != 1 or datetime.strptime(
                dates[0], "%Y-%m-%d %H:%M:%S %z").timestamp() <= timestamp:
            raise ValueError(f"Cannot confirm a newer commit for {ref}")
        print(f"::warning::{ref} moved forward to {actual} ({dates[0]})")
    return actual


def check(record):
    if record["runtime-version"] != "6.12":
        raise ValueError("Expected a KDE 6.12 build")
    for field, name in (("runtime", "org.kde.Platform"), ("sdk", "org.kde.Sdk")):
        actual = _installed("--system", name)
        print(f"Built with {record[field]} {record[field + '-commit']}", flush=True)
        if record[field] != name or record[field + "-commit"] != actual:
            raise ValueError(f"The build record disagrees with the installed {name}")


def check_user():
    _installed("--user", "org.kde.Platform")
    if info("--user", _APP, "--show-runtime") != _RUNTIME:
        raise ValueError("The installed application did not select KDE 6.12")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--build", type=Path)
    mode.add_argument("--user", action="store_true")
    args = parser.parse_args()
    if args.user:
        check_user()
    else:
        check(json.loads(args.build.read_text(encoding="utf-8")))
