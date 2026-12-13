"""Case W's cells replayed through the chat gate offline, with and without
the click prototype (services/chat_fsm.py, ChatFsmConfig.click_arms and
click_burst), to say what each option would change in the table.

    python scripts/whisper_replay.py --log APP_LOG --table whisper-table.jsonl [--out FILE]

APP_LOG is the stand-in check's app role output (scripts/standin_chat.py
prints every key the gate saw as FSMIN, with the gate's own time, the
context it classified with as FSMCTX, and its verdicts as FSMKEY);
whisper-table.jsonl is case W's table (scripts/standin_whisper.py), with
each cell's times and clicks.

Each cell's key stream, from its first click to the end of the walk after
it, goes through a fresh gate under each configuration: the shipped one
(base), click_arms (A), click_burst (B), both (AB), ABU, ABUS, BUS and its
variants, the click handed to
on_click when the button came up, the gate ticked every 5 ms; ABU adds
click_unmirror (a click inside a keyboard-opened line ends the mirror),
ABUS soft_mods_nowhere (no modifier to the others inside a soft capture),
BUS is ABUS without click_arms (no bound key held back after a click),
and BUS+i / BUS+ii / BUS+i+ii add click_lapse (2 s) and click_caret_demote;
those ran with the first key's arm at 4 s. "switch" is what TTMT_CHAT_CLICK=1
runs (chat_fsm.click_config): BUS+i+ii with the arm at 5 s and
click_updown_demote (a held Up or Down ends any capture when the focused
toon walks with it: a cell whose layout puts the focused toon on the
arrows, "arrows..."). The replay of the option the app
ran with (--app; base by default) is checked against the verdicts the app
logged (a mismatch means the replay is not the app, and that row says so).
When the app ran with the switch on, its log has the clicks it handed the
gate (FSMIN ... click), and every option replays with those times. Per cell and
configuration:
  others   the keys of the reply the gate sends toward the other toons
           (MOVEMENT, TYPING, MODIFIER, EDIT, ACTION; what each toon then
           does depends on its set and the chat mode) and each open it
           mirrors (CHORD_OPEN, "OPEN")
  held     the keys the gate holds back from the other toons (SUPPRESS)
  end      the gate's state when the reply is over (CAPTURE or
           CAPTURE_SOFT there, with no line open, is a stuck block)
  left     when the gate ended a capture it was in at the reply's end:
           ms after the end, and why (how long the toons were stuck)
  late     each bound key the arm held back, and for how long, in ms: until
           the arm ended and the key went to the others ("routed"), or
           until it came up first ("never routed"); the arm's cost in play
What reaches the focused window is the dispatcher's, not the gate's: the
replay says nothing about the whisper's own text.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from dataclasses import replace  # noqa: E402

from services.chat_fsm import (ChatCtx, ChatFsm, ChatFsmConfig, KeyClass,  # noqa: E402
                               click_config)

TO_OTHERS = {KeyClass.MOVEMENT, KeyClass.TYPING, KeyClass.MODIFIER, KeyClass.EDIT,
             KeyClass.ACTION}
CONFIGS = {
    "base": {},
    "A": {"click_arms": True},
    "B": {"click_burst": True},
    "AB": {"click_arms": True, "click_burst": True},
    "ABU": {"click_arms": True, "click_burst": True, "click_unmirror": True},
    "ABUS": {"click_arms": True, "click_burst": True, "click_unmirror": True,
             "soft_mods_nowhere": True},
    "BUS": {"click_burst": True, "click_unmirror": True, "soft_mods_nowhere": True},
    "BUS+i": {"click_burst": True, "click_unmirror": True, "soft_mods_nowhere": True,
              "click_lapse": 2.0},
    "BUS+ii": {"click_burst": True, "click_unmirror": True, "soft_mods_nowhere": True,
               "click_caret_demote": True},
    "BUS+i+ii": {"click_burst": True, "click_unmirror": True, "soft_mods_nowhere": True,
                 "click_lapse": 2.0, "click_caret_demote": True},
}
# The options as compared before the arm went to 5 s (ruling P1): pinned.
for _name, _cfg in CONFIGS.items():
    if _name != "base":
        _cfg["click_first"] = 4.0
CONFIGS["switch"] = click_config("1")[0]
CLICK_UP_MS = 70.0         # the check's clicks: the button comes up ~60 ms after the press


def read_log(path):
    ins, ctxs, verdicts = [], [], []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if line.startswith("FSMIN "):
                _, ms, ev, key, t = line.split(" ", 4)
                ins.append((float(ms), ev, key, float(t)))
            elif line.startswith("FSMCTX "):
                parts = line.split(" ")
                ctxs.append((float(parts[1]), parts[2] == "1", frozenset(parts[3:])))
            elif line.startswith("FSMKEY "):
                _, ms, key, kind, state = line.split(" ", 4)
                verdicts.append((float(ms), key, kind, state))
    return ins, ctxs, verdicts


def ctx_at(ctxs, ms):
    cur = None
    for c in ctxs:
        if c[0] > ms:
            break
        cur = c
    if cur is None:
        return ChatCtx(bound_keys=frozenset())
    return ChatCtx(bound_keys=cur[2], mode_b=cur[1])


def replay(row, ins, ctxs, off, cfg, horizon_ms=None):
    """horizon_ms: how far past the walk after the reply the keys go on
    through the gate (the check's heal and the TTL), to say when a capture
    left at the reply's end would have ended ("left"); the verdicts compared
    with the app's stop at the walk's end."""
    t0_ms = row["t_click"] - 100
    t1_ms = row["t_walk_end"] + 50
    t2_ms = max(t1_ms, horizon_ms or t1_ms)
    events = [(t, "key", ev, key, ms) for ms, ev, key, t in ins
              if ev != "click" and t0_ms <= ms <= t2_ms]
    if any(ev == "click" for _ms, ev, _k, _t in ins):
        # The app handed its gate the clicks (TTMT_CHAT_CLICK): their times.
        events += [(t, "click", None, None, ms) for ms, ev, _k, t in ins
                   if ev == "click" and t0_ms <= ms <= t1_ms]
    else:
        for press, _n in row.get("clicks", []):
            ms = press + CLICK_UP_MS
            events.append((ms / 1000.0 - off, "click", None, None, ms))
    events.sort(key=lambda e: e[0])
    f = ChatFsm(ChatFsmConfig(**cfg))
    # The focused toon's Up and Down walk it when its layout says arrows.
    moves = frozenset({"Up", "Down"}) if row.get("layout", "").startswith("arrows") \
        else frozenset()
    out = {"others": [], "held": [], "opens": 0, "decisions": [], "late": [],
           "end": None}
    if not events:
        return out
    t = events[0][0] - 0.01
    end_gate = row["t_end"] / 1000.0 - off
    end_noted = False
    held_at: dict = {}              # key -> when the arm held it back
    caps = ("CAPTURE", "CAPTURE_SOFT")

    def left(trs, when):
        # The first time the gate leaves the capture it ended the reply in.
        if out["end"] in caps and "left" not in out:
            for tr in trs:
                if tr.old.name in caps and tr.new.name not in caps:
                    out["left"] = (round((when - end_gate) * 1000), tr.cause)
                    return
    for g, kind, ev, key, ms in events:
        c = replace(ctx_at(ctxs, ms), focused_moves=moves)
        while t + 0.005 < g:
            t += 0.005
            r = f.on_tick(t, c)
            left(r.transitions, t)
            if r.disarm:
                for k in r.unheld:
                    if k in held_at:
                        out["late"].append((k, round((t - held_at.pop(k)) * 1000), "routed"))
            if not end_noted and t >= end_gate:
                out["end"] = f.state.name
                end_noted = True
        if kind == "click":
            f.on_click(g)
            continue
        if ev == "up":
            u = f.on_keyup(key, g, c)
            left(u.transitions, g)
            if u.late_tap:
                out.setdefault("timed", []).append((ms, key, "LATE_TAP", f.state.name))
                if ms <= row["t_end"]:
                    out["others"].append(key + "(late)")
            if key in held_at:
                out["late"].append((key, round((g - held_at.pop(key)) * 1000), "never routed"))
            continue
        d = f.on_keydown(key, g, c)
        left(d.transitions, g)
        if ms > t1_ms:
            continue
        out["decisions"].append((key, d.kind.name))
        out.setdefault("timed", []).append((ms, key, d.kind.name, f.state.name))
        in_reply = ms <= row["t_end"]
        if in_reply:
            if d.kind in TO_OTHERS:
                out["others"].append(key)
            elif d.kind is KeyClass.CHORD_OPEN:
                out["opens"] += 1
                out["others"].append("OPEN")
        if d.kind is KeyClass.SUPPRESS and not f.in_capture:
            if in_reply:
                out["held"].append(key)
            held_at.setdefault(key, g)
    if out["end"] is None:
        out["end"] = f.state.name
    stop = t2_ms / 1000.0 - off
    while out["end"] in caps and "left" not in out and t + 0.005 < stop:
        t += 0.005
        left(f.on_tick(t, c).transitions, t)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--log", required=True)
    ap.add_argument("--table", required=True)
    ap.add_argument("--out", default=None)
    ap.add_argument("--app", default="base", choices=sorted(CONFIGS),
                    help="the option the app ran with, whose replay is checked against "
                         "the app's own verdicts (base: TTMT_CHAT_CLICK off; BUS+i+ii: on)")
    args = ap.parse_args()
    ins, ctxs, verdicts = read_log(args.log)
    if not ins:
        print("no FSMIN lines in the log (an app role older than the replay)")
        return 2
    off = statistics.median(ms / 1000.0 - t for ms, _ev, _k, t in ins)
    rows = [json.loads(x) for x in open(args.table, encoding="utf-8") if x.strip()]
    lines, summary = [], {k: {"others": 0, "opens": 0, "stuck": 0, "cells_clean": 0}
                          for k in CONFIGS}
    cost = []
    starts = sorted(r["t_click"] for r in rows if "t_click" in r)
    for row in rows:
        if "t_click" not in row or "t_walk_end" not in row:
            continue
        later = [t for t in starts if t > row["t_click"]]
        horizon = min(later[0] - 200 if later else row["t_walk_end"] + 20000,
                      row["t_walk_end"] + 20000)
        res = {name: replay(row, ins, ctxs, off, cfg, horizon)
               for name, cfg in CONFIGS.items()}
        logged = [(k, kind) for ms, k, kind, _s in verdicts
                  if row["t_click"] - 100 <= ms <= row["t_walk_end"] + 50]
        mine = res[args.app]["decisions"]
        mismatch = sum(1 for a, b in zip(mine, logged) if a != b) + abs(len(mine) - len(logged))
        cols = []
        for name, r in res.items():
            stuck = (r["end"] in ("CAPTURE", "CAPTURE_SOFT")
                     and row.get("wsd") not in row.get("open_end", []))
            s = summary[name]
            s["others"] += len(r["others"])
            s["opens"] += r["opens"]
            s["stuck"] += int(stuck)
            s["cells_clean"] += int(not r["others"] and not stuck)
            late = [x for x in r["late"] if x[1] >= 100]
            cols.append(f"{name}: others [{' '.join(r['others'])}] held [{' '.join(r['held'])}]"
                        f" end {r['end']}"
                        + (f" left {r['left'][0]} ms {r['left'][1]}" if "left" in r else "")
                        + (f" late {late}" if late else ""))
            if name in ("A", "AB") and late:
                cost.append((row["id"], name, late))
        lines.append(f"{row['id']} | {row.get('label', '')} | replay "
                     f"{args.app} {'= app' if not mismatch else f'DIFFERS from the app by {mismatch}'} | "
                     + " | ".join(cols))
    lines.append("")
    lines.append(f"clock offset (check ms / 1000 - gate s): {off:.4f}")
    for name, s in summary.items():
        lines.append(f"{name}: keys toward the others {s['others']}, mirrored opens "
                     f"{s['opens']}, cells ending in a capture {s['stuck']}, cells with "
                     f"nothing toward the others and no capture left {s['cells_clean']} "
                     f"of {sum(1 for r in rows if 't_click' in r)}")
    lines.append("the arm's cost, bound keys held back 100 ms or more (key, ms, how it "
                 f"ended): {cost}")
    text = "\n".join(lines)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text + "\n")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
