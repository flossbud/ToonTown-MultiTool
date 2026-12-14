"""What the stand-in checks share: the stand-in and app processes, the result
file, and reading a stand-in's log (scripts/standin_game/game.py writes it).

scripts/standin_win32_check.py (Windows, SendInput) and
scripts/standin_x11_check.py (X11, its own Xvfb, XTEST) import it. A test
fixture: nothing here is part of the app.
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
GAME = os.path.join(HERE, "standin_game", "game.py")
TITLE = "Toontown Rewritten"
SIZE = (620, 440)
ORIGINS = ((10, 10), (650, 10), (330, 300))
# The game's stock walk keys as its settings.json names them (see the
# stand-in's docstring); the app imports them into its Default keyset.
STOCK = {"forward": "arrow_up", "reverse": "arrow_down", "left": "arrow_left",
         "right": "arrow_right", "jump": "control"}
WASD = {"forward": "w", "reverse": "s", "left": "a", "right": "d", "jump": "space"}


def now() -> float:
    """time.perf_counter in ms (QueryPerformanceCounter on Windows,
    CLOCK_MONOTONIC on Linux): the stand-ins log on the same clock."""
    return time.perf_counter_ns() / 1e6


def router_gaps(svc):
    """The key router's longest gap between two finished passes: its
    heartbeat (InputService._loop_turned_at, which the fail-open watch reads)
    sampled every 5 ms while the router runs. Returns a function giving the
    longest so far, when (now()), and whether the router was reported down."""
    state = {"gap_max_ms": 0.0, "at": None, "samples": 0}

    def sample():
        while True:
            turned = getattr(svc, "_loop_turned_at", None)
            thread = getattr(svc, "thread", None)
            if turned and thread is not None and thread.is_alive() and svc.running:
                gap = (time.monotonic() - turned) * 1000
                if gap > state["gap_max_ms"]:
                    state["gap_max_ms"], state["at"] = round(gap, 1), round(now())
                state["samples"] += 1
            time.sleep(0.005)

    threading.Thread(target=sample, name="router-gaps", daemon=True).start()
    return lambda: {**state, "down": getattr(svc, "_router_failure", None)}


# ── processes ──────────────────────────────────────────────────────────────

class Proc:
    def __init__(self, cmd, env, log_path):
        self.lines: queue.Queue = queue.Queue()
        self.all: list[str] = []
        self.log = open(log_path, "w", encoding="utf-8")
        self.p = subprocess.Popen(cmd, env=env, text=True, bufsize=1,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.p.stdout:
            self.log.write(line)
            self.log.flush()
            line = line.rstrip("\n")
            self.all.append(line)
            self.lines.put(line)

    def expect(self, prefix, limit=60.0):
        end = time.monotonic() + limit
        while True:
            left = end - time.monotonic()
            if left <= 0:
                raise RuntimeError(f"timed out waiting for {prefix!r}")
            try:
                line = self.lines.get(timeout=left)
            except queue.Empty:
                continue
            if line.startswith(prefix):
                return line
            if line.startswith("ERROR"):
                raise RuntimeError(line)

    def send(self, text):
        try:
            self.p.stdin.write(text + "\n")
            self.p.stdin.flush()
        except OSError:
            pass

    def ask(self, command, answer, limit=20.0):
        self.send(command)
        return self.expect(answer, limit)

    def stop(self, limit=15):
        self.send("QUIT")
        try:
            self.p.wait(timeout=limit)
        except subprocess.TimeoutExpired:
            self.p.kill()                          # this process only, by its own handle


class App(Proc):
    def status(self) -> dict:
        return json.loads(self.ask("STATUS", "STATUS ")[len("STATUS "):])

    def posts(self) -> list:
        return json.loads(self.ask("POSTS", "POSTS ")[len("POSTS "):])


# A stand-in quits by itself after this long, so a check that died leaves no
# game window behind for good. Case W alone runs about 35 minutes.
STANDIN_SECONDS = 3600


class Standin(Proc):
    def __init__(self, n, logs, fps, display=None, env=None, origin=None, args=None):
        self.n = n
        ox, oy = origin or ORIGINS[n - 1]
        extra = (["--display", display] if display else []) + list(args or [])
        super().__init__([sys.executable, GAME, "--as-engine", "--stdin", "--id", str(n),
                          "--size", f"{SIZE[0]}x{SIZE[1]}", "--origin", f"{ox},{oy}",
                          "--log", logs, "--seconds", str(STANDIN_SECONDS), "--fps", str(fps)] + extra,
                         dict(os.environ if env is None else env),
                         os.path.join(logs, f"standin-{n}.out"))
        line = self.expect("[Standin]", limit=60)
        fields = dict(x.split("=", 1) for x in line.split()[1:] if "=" in x)
        self.hwnd, self.pid = int(fields["hwnd"]), int(fields["pid"])
        api = fields.get("api", "None")
        self.api_port = int(api) if api.isdigit() else None      # --api: its port
        self.path = os.path.join(logs, f"standin-{n}.jsonl")

    def records(self, t0=None, t1=None) -> list:
        out = []
        with open(self.path, encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if (t0 is None or r["t"] >= t0) and (t1 is None or r["t"] <= t1):
                    out.append(r)
        return out

    def first(self, kind):
        for r in self.records():
            if r["k"] == kind:
                return r
        return None


class Check:
    def __init__(self, out_path: str) -> None:
        self.out = open(out_path, "w", encoding="utf-8")
        self.results: list[bool] = []
        self.known: list[str] = []

    def log(self, text: str) -> None:
        print(text, flush=True)
        self.out.write(text + "\n")
        self.out.flush()

    def ok(self, label: str, cond: bool, detail="", lines=(), known: str = "") -> bool:
        """`known` names a known gap the row has reached: a failure is then
        printed as KNOWN with the gap's name and is not counted."""
        if known and not cond:
            self.known.append(label)
            self.log(f"KNOWN  {label}   [{known}; {detail}]")
            return False
        self.results.append(bool(cond))
        self.log(f"{'PASS' if cond else 'FAIL'}  {label}" + (f"   [{detail}]" if detail != "" else ""))
        if not cond:
            for r in lines:
                self.log("        " + json.dumps(r))
        return bool(cond)

    def info(self, label: str, detail="") -> None:
        self.log(f"INFO  {label}" + (f"   [{detail}]" if detail != "" else ""))


# ── reading a stand-in's log ───────────────────────────────────────────────

def bare(name: str) -> str:
    while "-" in name and name.split("-", 1)[0] in ("shift", "control", "alt", "meta"):
        name = name.split("-", 1)[1]
    return name


def buttons(recs, kind=None) -> list:
    return [r["b"] for r in recs if r["k"] in ("down", "up") and (kind is None or r["k"] == kind)]


def count(recs, kind, name) -> int:
    return sum(1 for r in recs if r["k"] == kind and bare(r["b"]) == name)


def inputs(recs, name) -> list:
    return [r["on"] for r in recs if r["k"] == "input" and r["name"] == name]


def speeds(recs) -> list:
    return [r["speed"] for r in recs if r["k"] == "speeds"]


def jumped(recs) -> int:
    return sum(1 for r in recs if r["k"] == "air" and r["on"])


def last_pose(all_recs, before):
    p = None
    for r in all_recs:
        if r["t"] > before:
            break
        if r["k"] == "pose":
            p = r
    return p


def walked(sd: Standin, t0, t1) -> float:
    recs = sd.records()
    a, b = last_pose(recs, t0), last_pose(recs, t1)
    if a is None or b is None:
        return 0.0
    return round(((b["x"] - a["x"]) ** 2 + (b["y"] - a["y"]) ** 2) ** 0.5, 3)


def held_now(sd: Standin) -> list:
    """Buttons the engine's poll still reports down, from the whole log."""
    state: dict = {}
    for r in sd.records():
        if r["k"] == "polled":
            state[r["b"]] = r["down"]
    return sorted(b for b, d in state.items() if d)


def fps(recs) -> float:
    ps = [r for r in recs if r["k"] == "pose"]
    if len(ps) < 3 or ps[-1]["ft"] == ps[0]["ft"]:
        return 0.0
    return round((ps[-1]["f"] - ps[0]["f"]) / ((ps[-1]["ft"] - ps[0]["ft"]) / 1000), 1)


def short(recs, kinds=("down", "up", "input", "speeds", "air", "fg", "osfg", "chat", "gui",
                       "mouse", "msg")) -> list:
    keep = []
    for r in recs:
        if r["k"] in kinds:
            keep.append({k: v for k, v in r.items() if k not in ("lp", "via")})
    return keep[:60]
