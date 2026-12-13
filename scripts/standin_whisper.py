"""Case W, whispers against three stand-ins: a reply typed into a line the
mouse opened, which the app never sees open. Shared by
scripts/standin_win32_check.py and scripts/standin_x11_check.py, on case
U's platform sides (scripts/standin_win32_chat.py, standin_x11_chat.py).

A whisper is the stand-in's WHISPER command: a plain labelled box at a
seeded random place in the window; a click on it opens the chat line as a
whisper to its sender (scripts/standin_game/game.py, its ASSUMED list says
what the game may do differently). Every cell is judged on four things:
  1  the whisper as sent against what was typed, character for character
     (lost, extra and changed letters)
  2  everything each OTHER window got from the click to the end of the
     reply: key-downs, characters, distance walked, turns, jumps, one-shot
     actions (gags, tasks, map, book, action), and a line opened or sent
     there. A whisper reply said aloud by another toon is the worst
     outcome: the row says SAID ALOUD
  3  what the app's chat gate believed (a line open on the focused toon:
     CAPTURE or CAPTURE_SOFT) against the whisper window's line, sampled
     every 5 ms: "missed" is the time the line was open and the gate
     believed it closed (keys routed as play), "phantom" the time the
     gate believed a line open that was not; and the app's state at the
     end against every window's
  4  afterwards one press of forward (the focused toon's set's: Up or w,
     held 0.5 s) walks every toon it walks in a clean state (a baseline
     taken per layout), each within 300 ms
When the app is still wrong after that, the forward key is held 1 s (what
a player does) and then nothing is pressed until the gate's TTL: how long
the wrong state lasts, and what ended it.

Layouts. With the game's stock keys (the arrows, Ctrl to jump) set 0
("Default") holds them and "WASD" is a remap onto them: arrows,
wasd, arrows+bgwasd, wasd+bgarrows, passthru. With the client's own keys
WASD (forward w, jump space; the stand-ins take CONTROLS, the app imports
them into set 0 as it does a game's settings.json, and the second set
becomes the arrows): wasd0 (every toon on set 0), wasd0+bgarrows (the
focused toon on set 0, the others on the arrows), arrows+bgwasd0 (the
reverse). There a toon on set 0 gets its own letter back, so the focused
toon's text survives a w routed as play while the others walk on it.
Chat by typing is not run with the client's own WASD: the app's parser
takes letter controls to mean it is off (utils/ttr_settings.py), and
whether the game allows both is not known.

Parts (--whisper-parts takes the letters):
  m  the matrix: every reply on every layout (15 x 8 = 120 rows), the
     other factors (chat mode, typing speed, the delay before the first
     key, Click Sync, chat by typing) assigned so every pair of levels of
     any two factors appears in some row (greedy pairwise, seeded);
     --whisper-rows takes a slice (e.g. 0-9)
  f  one family in full: the client's own WASD, focused_only, chat by
     typing off, Click Sync on, nine replies typed fast and slowly, on the
     three WASD-client layouts (54 cells), arrows+bgwasd0 first (f0..):
     there the reply's w a s d and space go to the others as play and the
     focused toon, whose set binds none of them, loses them
  s  sequences, each in five settings (the last two: wasd0+bgarrows and
     arrows+bgwasd0, focused_only, Click Sync on): Escape, nothing typed then a
     walk, half a reply then a click elsewhere, a whisper on a background
     toon's window, two whispers in a row, a whisper never clicked, a
     whisper clicked while a keyboard-opened line is open, a walk at once
     after the send
  k  Click Sync on: the click on the whisper lands in the other toons on
     nothing, on another whisper, and on the chat button. The lines the
     mirrored click opens there are a question for the real game (does
     the box take the click alone; is the chat button meant to open every
     toon's line), so k's checks are INFO, with the reason
A failing check is a finding: the case does not fix it.
"""
from __future__ import annotations

import difflib
import json
import os
import random
import time

from standin_chat import TOKEN, WALK_MIN, ChatCases, open_now, turned
from standin_common import WASD, bare, jumped, now, walked

# The layouts: each stand-in's keyset, or "pass" for passthru. Stand-in 1
# is the focused one. With the stock client "Default" (set 0) is the arrows
# and "WASD" a remap; in the wasd0 layouts the client's own keys are WASD,
# "Default" (set 0) holds them and "Arrows" is the remap (see the docstring).
LAYOUTS = {
    "arrows": ("Default", "Default", "Default"),
    "wasd": ("WASD", "WASD", "WASD"),
    "arrows+bgwasd": ("Default", "WASD", "Default"),
    "wasd+bgarrows": ("WASD", "Default", "WASD"),
    "passthru": ("Default", "Default", "pass"),
    "wasd0": ("Default", "Default", "Default"),
    "wasd0+bgarrows": ("Default", "Arrows", "Arrows"),
    "arrows+bgwasd0": ("Arrows", "Default", "Default"),
}
OWN_WASD = frozenset({"wasd0", "wasd0+bgarrows", "arrows+bgwasd0"})
FORWARD = {"Default": "Up", "WASD": "w"}
FORWARD_OWN_WASD = {"Default": "w", "Arrows": "Up"}
MODES = ("focused_only", "all_toons", "keyset_dynamic", "per_toon")
# (typed, what the line must send)
REPLIES = (
    ("hello", "hello"),                 # no key either set binds
    ("sad", "sad"), ("was", "was"), ("dad", "dad"), ("add", "add"),   # WASD's keys only
    ("ask", "ask"), ("wait", "wait"),   # bound first, then unbound
    ("k", "k"),                         # one letter
    ("ok", "ok"), ("ty", "ty"), ("gg", "gg"), ("ya", "ya"),          # two
    ("see you", "see you"),             # a space (WASD's jump)
    ("Hi 2U", "Hi 2U"),                 # capitals (Shift: the map) and a digit
    ("sd<BackSpace>ad", "sad"),         # a BackSpace among bound keys
)
# Part f's replies (the client's own WASD, focused_only, Click Sync on).
FAMILY = ("ok", "sure", "what", "wait", "sad", "was", "see you", "Hi", "k")
SPEEDS = {"normal": (0.045, 0.07), "fast": (0.03, 0.03), "slow": (0.06, 1.24)}
DELAYS = (0.08, 3.0)
# The one-shot actions of both sets, by the engine's button name.
ACTIONS = {"g": "gags", "t": "tasks", "shift": "map", "lshift": "map", "rshift": "map",
           "alt": "book", "lalt": "book", "ralt": "book", "delete": "action"}
STEP = 5.0                 # ms: the belief-against-truth sampling step
AT_ONCE = 300.0            # ms: a walk that starts later than this is late
SEVERITY = (("SAID ALOUD", 100), ("LINE OPENED", 40), ("STUCK", 30), ("TEXT", 20),
            ("WALK", 15), ("MOVED", 10), ("ACTION", 8), ("KEYS", 5))


def expected_text(seq: str) -> str:
    out = ""
    for i, part in enumerate(TOKEN.split(seq)):
        if i % 2:
            if part == "BackSpace":
                out = out[:-1]
        else:
            out += part
    return out


def diff(want: str, got: str) -> str:
    """Lost, extra and changed characters of got against want."""
    if got == want:
        return "exact"
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, want, got).get_opcodes():
        if op == "delete":
            out.append(f"lost {want[i1:i2]!r}@{i1}")
        elif op == "insert":
            extra = got[j1:j2]
            doubled = (j1 > 0 and got[j1 - 1] == extra[0]) or (i1 < len(want) and want[i1] == extra[-1])
            out.append(f"{'doubled' if doubled else 'extra'} {extra!r}@{i1}")
        elif op == "replace":
            out.append(f"{want[i1:i2]!r}->{got[j1:j2]!r}@{i1}")
    return ", ".join(out)


def pairwise_rows(seed: int = 7) -> list:
    """The matrix: every reply x layout, the other factors assigned
    greedily so each pair of levels of any two factors is in some row."""
    factors = (("layout", tuple(LAYOUTS)), ("reply", tuple(range(len(REPLIES)))),
               ("mode", MODES), ("speed", tuple(SPEEDS)), ("delay", DELAYS),
               ("sync", (0, 1)), ("typing", (0, 1)))
    names = [f for f, _ in factors]
    sizes = {f: len(v) for f, v in factors}
    order = {f: i for i, f in enumerate(names)}

    def key(fa, a, fb, b):
        return (fa, a, fb, b) if order[fa] < order[fb] else (fb, b, fa, a)

    vals = dict(factors)
    own = {i for i, lay in enumerate(vals["layout"]) if lay in OWN_WASD}

    def allowed(fa, a, fb, b):
        # Chat by typing is not run with the client's own WASD (docstring).
        pair = {fa: a, fb: b}
        return not (pair.get("layout") in own and pair.get("typing") == 1)

    uncovered = {key(fa, a, fb, b) for i, fa in enumerate(names) for fb in names[i + 1:]
                 for a in range(sizes[fa]) for b in range(sizes[fb]) if allowed(fa, a, fb, b)}
    use = {f: [0] * sizes[f] for f in names}
    rng = random.Random(seed)
    rows: list = []

    def fill(row):
        for f in names:
            if f in row:
                continue
            row[f] = max((v for v in range(sizes[f])
                          if all(allowed(g, row[g], f, v) for g in row)), key=lambda v: (
                sum(key(g, row[g], f, v) in uncovered for g in row), -use[f][v], rng.random()))
        for i, fa in enumerate(names):
            for fb in names[i + 1:]:
                uncovered.discard(key(fa, row[fa], fb, row[fb]))
        for f in names:
            use[f][row[f]] += 1
        rows.append(row)

    base = [(lay, r) for r in range(sizes["reply"]) for lay in range(sizes["layout"])]
    rng.shuffle(base)
    for lay, r in base:
        fill({"layout": lay, "reply": r})
    while uncovered:
        fa, a, fb, b = min(uncovered)
        fill({fa: a, fb: b})
    out = [{f: vals[f][row[f]] for f in names} for row in rows]
    out.sort(key=lambda r: (r["layout"] in OWN_WASD, r["typing"], r["sync"]))
    for i, r in enumerate(out):
        r["id"] = f"m{i:02d}"
    return out


class Tail:
    """A stand-in's log read once: each call reads only what was added."""

    def __init__(self, path):
        self.path, self.pos, self.recs = path, 0, []

    def records(self, t0=None, t1=None) -> list:
        with open(self.path, encoding="utf-8") as f:
            f.seek(self.pos)
            while True:
                line = f.readline()
                if not line or not line.endswith("\n"):
                    break
                self.pos += len(line.encode("utf-8"))
                try:
                    self.recs.append(json.loads(line))
                except ValueError:
                    pass
        return [r for r in self.recs
                if (t0 is None or r["t"] >= t0) and (t1 is None or r["t"] <= t1)]


class WhisperCases(ChatCases):
    def __init__(self, run, sds, plat):
        super().__init__(run, sds, plat)
        for sd in self.sds:
            if getattr(sd, "_tail", None) is None:
                sd._tail = Tail(sd.path)
                sd.records = sd._tail.records
        self.cur = {"layout": None, "mode": None, "sync": None, "typing": None, "own": False}
        self.baseline: dict = {}
        self.table: list = []
        self.clicks: list = []      # (press time, stand-in) of the cell's clicks

    # ── settings ─────────────────────────────────────────────────────────
    def client_keys(self, own: bool):
        """The game's own keys: WASD (own) or the stock arrows, in every
        stand-in (CONTROLS) and in the app (set 0 imported, the second set
        the other remap, its settings.json rewritten)."""
        t0 = now()
        for sd in self.sds:
            sd.send("CONTROLS " + (json.dumps(WASD) if own else "stock"))
        sets = self.ask(f"CLIENTKEYS {'wasd' if own else 'stock'}", "DONE CLIENTKEYS")
        end = time.monotonic() + 3
        while time.monotonic() < end and not all(
                any(r["k"] == "controls" for r in sd.records(t0)) for sd in self.sds):
            time.sleep(0.05)
        got = {sd.n: [r for r in sd.records(t0) if r["k"] == "controls"][-1:] for sd in self.sds}
        self.c.info(f"[W] the client's own keys: {'WASD' if own else 'the stock arrows'}",
                    f"stand-ins {got}; app {sets}")
        self.cur["own"] = own
        self.cur["layout"] = None                       # the keysets are set again

    def setup(self, layout, mode, sync, typing):
        if self.cur["own"] != (layout in OWN_WASD):
            self.client_keys(layout in OWN_WASD)
        if self.cur["layout"] != layout:
            for sd, ks in zip(self.sds, LAYOUTS[layout]):     # a keyset choice ends passthru
                self.keyset(sd, "Default" if ks == "pass" else ks)
                self.passthru(sd, ks == "pass")
            self.cur["layout"] = layout
            time.sleep(0.4)
        if self.cur["mode"] != mode:
            self.mode(mode)
            self.cur["mode"] = mode
        if self.cur["sync"] != sync:
            for sd in self.sds:
                self.ask(f"CLICKSYNC {sd.hwnd} {sync}", "DONE CLICKSYNC")
            self.cur["sync"] = sync
        if self.cur["typing"] != typing:
            self.by_typing(bool(typing))
            self.cur["typing"] = typing

    def forward_of(self, sd) -> str:
        layout = self.cur["layout"]
        ks = LAYOUTS[layout][sd.n - 1]
        return (FORWARD_OWN_WASD if layout in OWN_WASD else FORWARD).get(ks, "Up")

    def clean(self, focus=None) -> dict:
        """Every line closed, the focus on stand-in 1 (or focus), the gate
        routing (GRACE ends 1.5 s after a close)."""
        self.reset_lines()
        if focus is not None and focus is not self.a:
            self.run.focus(focus)
        end = time.monotonic() + 3
        st = self.state()
        while time.monotonic() < end and st["fsm"] != "ROUTE":
            time.sleep(0.2)
            st = self.state()
        return st

    # ── the whisper ──────────────────────────────────────────────────────
    def whisper(self, sd, name="Pat", seconds=20, at=None) -> dict:
        t0 = now()
        sd.send(f"WHISPER {name} {seconds}" + (f" {at[0]},{at[1]}" if at else ""))
        end = time.monotonic() + 3
        while time.monotonic() < end:
            for r in sd.records(t0):
                if r["k"] == "whisper" and r["state"] == "shown" and r["name"] == name:
                    return r
            time.sleep(0.03)
        raise RuntimeError(f"stand-in {sd.n} showed no whisper from {name}")

    def click_whisper(self, sd, w) -> float:
        t = self.inp.click(*self.plat.screen_point(sd, w["x"] + w["w"] // 2,
                                                   w["y"] + w["h"] // 2))
        self.clicks.append((round(t, 1), sd.n))
        return t

    def click_scene(self, sd):
        t = super().click_scene(sd)
        self.clicks.append((round(t, 1), sd.n))
        return t

    # ── the walk ─────────────────────────────────────────────────────────
    def walk(self, focused, ms=500) -> dict:
        """forward of the focused toon's set held ms: who walked, and when
        each toon's walk began (ms after the press)."""
        key = self.forward_of(focused)
        t0 = self.kb.hold_keys([key], ms)
        time.sleep(0.6)
        t1 = now()
        out = {}
        for sd in self.sds:
            on = [r["t"] for r in sd.records(t0, t1) if r["k"] == "input"
                  and r.get("name") == "forward" and r["on"]]
            out[sd.n] = {"walked": walked(sd, t0, t1), "start": round(on[0] - t0) if on else None}
        return {"key": key, "t0": t0, "t1": t1, "toons": out}

    def base_walk(self, focused) -> dict:
        k = (self.cur["layout"], focused.n)
        if k not in self.baseline:
            self.clean(focused)
            w = self.walk(focused)
            self.baseline[k] = {n: v["walked"] >= WALK_MIN for n, v in w["toons"].items()}
            self.c.info(f"[W] baseline: {k[0]}, stand-in {focused.n} focused, {w['key']} held "
                        f"0.5 s", json.dumps(w["toons"]))
            time.sleep(0.3)
        return self.baseline[k]

    # ── reading a cell ───────────────────────────────────────────────────
    def belief_changes(self, mark) -> list:
        out = []
        for line in list(self.app.all[mark:]):
            if line.startswith("FSM "):
                _, t, change, _cause = line.split(" ", 3)
                new = change.split("->")[1]
                out.append((float(t), new in ("CAPTURE", "CAPTURE_SOFT")))
        return out

    @staticmethod
    def truth_changes(sd, t0, t1) -> list:
        out = []
        for r in sd.records(t0 - 1, t1):
            if r["k"] == "chat":
                out.append((r["t"], r["state"] in ("open", "retarget")))
        return out

    @staticmethod
    def sampled(changes, t0, t1, initial) -> list:
        """on/off every STEP ms over [t0, t1]."""
        changes = sorted(changes)
        on, i, out, t = initial, 0, [], t0
        while i < len(changes) and changes[i][0] <= t0:
            on = changes[i][1]
            i += 1
        while t <= t1:
            while i < len(changes) and changes[i][0] <= t:
                on = changes[i][1]
                i += 1
            out.append(on)
            t += STEP
        return out

    def others_got(self, sd, t0, t1) -> dict:
        recs = sd.records(t0 - 1, t1)
        downs = [bare(r["b"]) for r in recs if r["k"] == "down"
                 and not r["b"].startswith(("mouse", "wheel"))]
        chars = "".join(r["c"] for r in recs if r["k"] == "char")
        # An action key counts only while the window's line is closed (in
        # an open line it is a letter); the generic modifier is counted, not
        # its side's twin as well.
        acts: dict = {}
        line_open = False
        for r in recs:
            if r["k"] == "chat":
                line_open = r["state"] in ("open", "retarget")
            elif r["k"] == "down" and not line_open:
                b = bare(r["b"])
                if b in ACTIONS and b not in ("lshift", "rshift", "lalt", "ralt"):
                    acts[ACTIONS[b]] = acts.get(ACTIONS[b], 0) + 1
        chat = [(r["state"], r.get("how"), r["text"]) if r["state"] == "open"
                else (r["state"], r["text"]) for r in recs if r["k"] == "chat"]
        aloud = [r["text"] for r in recs if r["k"] == "chat" and r["state"] == "sent"
                 and r["text"] and not r.get("to")]
        whispered = [(r.get("to"), r["text"]) for r in recs if r["k"] == "chat"
                     and r["state"] == "sent" and r.get("to")]
        clicks = [(r.get("button"), r.get("px"), r.get("py")) for r in recs if r["k"] == "gui"]
        wclicks = [r["name"] for r in recs if r["k"] == "whisper" and r["state"] == "clicked"]
        return {"downs": downs, "chars": chars, "walked": walked(sd, t0, t1),
                "turned": turned(sd, t0, t1), "jumped": jumped(recs), "actions": acts,
                "chat": chat, "aloud": aloud, "whispered": whispered, "gui": clicks,
                "whisper_clicks": wclicks}

    # ── a cell ───────────────────────────────────────────────────────────
    def cell(self, row, act, wsd=None, others_walk=False, walk_gap=0.0, walk_ms=500):
        """row: the cell's settings (and id, label). act() does the cell's
        click and typing and returns (t_click, t_end, wants): wants the
        whisper window's sends, [(to, text)]. wsd: the whisper window
        (stand-in 1). others_walk: the cell itself walks the toons."""
        c = self.c
        wsd = wsd or self.a
        self.setup(row["layout"], row["mode"], row["sync"], row["typing"])
        self.base_walk(wsd)
        st0 = self.clean()
        mark = len(self.app.all)
        initial = st0["fsm"] in ("CAPTURE", "CAPTURE_SOFT")
        self.clicks = []
        t_click, t_end, wants = act()
        if walk_gap:
            time.sleep(walk_gap)
        st_end = self.state()
        windows_end = {sd.n: open_now(sd) for sd in self.sds}
        focused = wsd if self.plat.has_focus(wsd.hwnd) else self.a
        w = self.walk(focused, walk_ms)
        base = self.base_walk_known(focused)
        # 1: the whisper
        recs = wsd.records(t_click - 1, t_end)
        sent = [(r.get("to"), r["text"]) for r in recs if r["k"] == "chat" and r["state"] == "sent"]
        text_ok = sent == wants
        if len(sent) == len(wants) and all(s[0] == w_[0] for s, w_ in zip(sent, wants)):
            how = "; ".join(diff(w_[1], s[1]) for s, w_ in zip(sent, wants))
        else:
            how = f"sent {sent}"
        # 2: the others
        others = {sd.n: self.others_got(sd, t_click, t_end) for sd in self.sds if sd is not wsd}
        flags = []
        o_bad = False
        for n, g in others.items():
            if g["aloud"]:
                flags.append("SAID ALOUD")
            if any(x[0] == "open" for x in g["chat"]):
                flags.append("LINE OPENED")
            moved = g["walked"] >= 0.5 or g["turned"] >= 1.0 or g["jumped"] > 0
            if moved and not others_walk:
                flags.append("MOVED")
            if g["actions"]:
                flags.append("ACTION")
            if (g["downs"] or g["chars"]) and not others_walk:
                flags.append("KEYS")
            if g["aloud"] or g["whispered"] or (not others_walk and (moved or g["downs"]
                                                                   or g["chars"])) \
                    or (g["chat"] and not row.get("bg_lines_ok")) or g["actions"]:
                o_bad = True
        # 3: the belief
        t3 = w["t0"]
        truth = self.sampled(self.truth_changes(wsd, t_click, t3), t_click, t3, False)
        belief = self.sampled(self.belief_changes(mark), t_click, t3, initial)
        missed = sum(1 for a, b in zip(truth, belief) if a and not b) * STEP
        phantom = sum(1 for a, b in zip(truth, belief) if b and not a) * STEP
        app_closed = not (st_end["chat"] or st_end["soft"] or st_end["bg_open"])
        end_ok = app_closed == (not any(windows_end.values()))
        stuck = not app_closed and not any(windows_end.values())
        if stuck:
            flags.append("STUCK")
        # 4: the walk
        walk_ok = all((v["walked"] >= WALK_MIN) == base[n]
                      and (not base[n] or (v["start"] is not None and v["start"] <= AT_ONCE))
                      for n, v in w["toons"].items())
        if not walk_ok:
            flags.append("WALK")
        if not text_ok:
            flags.append("TEXT")
        heal = ""
        if not end_ok or stuck or self.state()["fsm"] in ("CAPTURE", "CAPTURE_SOFT"):
            heal = self.heal(focused)
        label = row["label"]
        tag = f"[W{row['id']}] {label}"
        def as_info(name, cond, detail=""):
            c.info(f"{name} ({'yes' if cond else 'NO'}; INFO: {row['info']})", detail)
        ok = as_info if row.get("info") else c.ok
        ok(f"{tag}: (1) the whisper sends {wants}", text_ok, f"{how}; whisper window "
             f"stand-in {wsd.n}; its chat {[(r['state'], r.get('how'), r.get('to'), r['text']) for r in recs if r['k'] == 'chat']}")
        ok(f"{tag}: (2) the other windows get nothing"
             + (" but the walk" if others_walk else ""), not o_bad,
             "; ".join(f"stand-in {n}: {self.brief(g)}" for n, g in others.items()))
        ok(f"{tag}: (3) afterwards the app's chat state matches every window's", end_ok,
             f"missed {missed:.0f} ms, phantom {phantom:.0f} ms; app at the end {st_end}; "
             f"windows open {windows_end}; chat gate {self.gate(t_click - 50, t3)}"
             + (f"; then {heal}" if heal else ""))
        ok(f"{tag}: (4) then {w['key']} held 0.5 s walks every toon it walks in a clean "
             f"state, at once", walk_ok, f"{json.dumps(w['toons'])}; baseline {base}")
        c.info(f"{tag}: the gate's verdicts", self.verdicts(t_click - 50, t_end))
        sev = max([s for f, s in SEVERITY if f in flags] or [0])
        self.table.append({
            "id": row["id"], "label": label, "layout": row["layout"], "mode": row["mode"],
            "sync": row["sync"], "typing": row["typing"], "speed": row.get("speed", ""),
            "delay": row.get("delay", ""), "whisper": how if not text_ok else "exact",
            "others": "; ".join(f"{n}: {self.brief(g)}" for n, g in others.items()
                                if self.brief(g) != "nothing"),
            "moves": {n: [g["walked"], g["turned"], g["jumped"]] for n, g in others.items()},
            "fsm_end": st_end["fsm"],
            "missed_ms": round(missed), "phantom_ms": round(phantom),
            "end": "ok" if end_ok else f"app {self.short_state(st_end)} vs open {windows_end}",
            "walk": "ok" if walk_ok else json.dumps({n: (v["walked"], v["start"])
                                                     for n, v in w["toons"].items()}),
            "heal": heal, "flags": sorted(set(flags)), "severity": sev,
            "t_click": round(t_click, 1), "t_end": round(t_end, 1),
            "t_walk": round(w["t0"], 1), "t_walk_end": round(w["t1"], 1),
            "walk_key": w["key"], "wsd": wsd.n, "clicks": list(self.clicks),
            "open_end": [n for n, o in windows_end.items() if o]})
        self.clean()

    def base_walk_known(self, focused) -> dict:
        return self.baseline.get((self.cur["layout"], focused.n)) or self.base_walk(focused)

    @staticmethod
    def short_state(st) -> str:
        return f"{st['fsm']}" + (f" bg_open {st['bg_open']}" if st["bg_open"] else "")

    @staticmethod
    def brief(g) -> str:
        parts = []
        if g["aloud"]:
            parts.append(f"SAID ALOUD {g['aloud']}")
        if g["whispered"]:
            parts.append(f"whispered {g['whispered']}")
        if g["chat"]:
            parts.append(f"chat {g['chat']}")
        if g["chars"]:
            parts.append(f"chars {g['chars']!r}")
        if g["downs"]:
            parts.append(f"downs {' '.join(g['downs'][:24])}")
        if g["actions"]:
            parts.append(f"actions {g['actions']}")
        if g["walked"] >= 0.5:
            parts.append(f"walked {g['walked']}")
        if g["turned"] >= 1.0:
            parts.append(f"turned {g['turned']}")
        if g["jumped"]:
            parts.append(f"jumped {g['jumped']}")
        if g["gui"]:
            parts.append(f"gui {g['gui']}")
        if g["whisper_clicks"]:
            parts.append(f"whisper clicked {g['whisper_clicks']}")
        return ", ".join(parts) or "nothing"

    def heal(self, focused) -> str:
        """The app still wrong after the walk. A capture with no line open:
        forward held 1 s, then nothing pressed until the TTL; what ended
        it, and when. A line open that the app does not know of: nothing
        the app does closes it (the player has to)."""
        st = self.state()
        if st["fsm"] not in ("CAPTURE", "CAPTURE_SOFT"):
            left = [sd.n for sd in self.sds if open_now(sd)]
            return (f"the app routes ({self.short_state(st)}) with the line of stand-in "
                    f"{left} open: nothing the app does closes it")
        t0 = now()
        self.kb.hold_keys([self.forward_of(focused)], 1000)
        time.sleep(0.3)
        st = self.state()
        if st["fsm"] not in ("CAPTURE", "CAPTURE_SOFT"):
            return f"healed by forward held 1 s ({self.gate(t0, now())})"
        end = time.monotonic() + 17
        while time.monotonic() < end and st["fsm"] in ("CAPTURE", "CAPTURE_SOFT"):
            time.sleep(0.5)
            st = self.state()
        return (f"forward held 1 s did not heal it; {self.gate(t0, now())} after "
                f"{round((now() - t0) / 1000, 1)} s; now {self.short_state(st)}")

    # ── m: the matrix ────────────────────────────────────────────────────
    def reply_act(self, sd, seq, speed="normal", delay=0.08, name="Pat"):
        hold, gap = SPEEDS[speed]

        def act():
            w = self.whisper(sd, name)
            t_click = self.click_whisper(sd, w)
            time.sleep(0.06 + delay)
            self.kb.text(seq, hold=hold, gap=gap)
            time.sleep(0.15)
            self.kb.tap("Return")
            time.sleep(0.8)
            return t_click, now(), [(name, expected_text(seq))]
        return act

    def part_m(self, rows=None):
        allrows = pairwise_rows()
        if rows:
            a, _, b = rows.partition("-")
            allrows = allrows[int(a):int(b or a) + 1]
        self.c.info("[Wm] the matrix", f"{len(allrows)} rows; first {allrows[:1]}")
        for row in allrows:
            seq, _want = REPLIES[row["reply"]]
            row = dict(row, label=(f"{row['layout']}, {row['mode']}, {seq!r} {row['speed']}, "
                                   f"first key {int(row['delay'] * 1000)} ms after the click, "
                                   f"Click Sync {'on' if row['sync'] else 'off'}, chat by typing "
                                   f"{'on' if row['typing'] else 'off'}"))
            self.safe(row, self.reply_act(self.a, seq, row["speed"], row["delay"]))

    # ── f: the client's own WASD, one family in full ─────────────────────
    def part_f(self):
        # The focused toon on the arrows with the others on the client's own
        # WASD first: there the reply's bound letters never reach the
        # focused game, and the Enter after them can leave a capture behind.
        for li, layout in enumerate(("arrows+bgwasd0", "wasd0+bgarrows", "wasd0")):
            for speed in ("fast", "slow"):
                for ri, seq in enumerate(FAMILY):
                    row = {"id": f"f{li}{speed[0]}{ri}", "layout": layout,
                           "mode": "focused_only", "sync": 1, "typing": 0, "speed": speed,
                           "delay": 0.08,
                           "label": (f"{layout}, focused_only, {seq!r} {speed}, first key 80 ms "
                                     f"after the click, Click Sync on, chat by typing off")}
                    self.safe(row, self.reply_act(self.a, seq, speed, 0.08))

    def safe(self, row, act, **kw):
        try:
            self.cell(row, act, **kw)
        except Exception as e:  # noqa: BLE001
            self.c.ok(f"[W{row['id']}] {row['label']}: the cell ran to its end", False,
                      f"{type(e).__name__}: {e}")
            self.table.append({"id": row["id"], "label": row["label"], "flags": ["ERROR"],
                               "severity": 0, "error": f"{type(e).__name__}: {e}"})
            for k in ("Up", "Left", "Shift_L", "Control_L", "w", "a", "s", "d", "space"):
                try:
                    if self.inp.os_down(k):
                        self.kb.key(k, True)
                except Exception:  # noqa: BLE001
                    pass
            self.clean()

    # ── s: sequences ─────────────────────────────────────────────────────
    def part_s(self):
        settings = (("arrows+bgwasd", "focused_only", 0, 0), ("wasd", "all_toons", 0, 0),
                    ("arrows", "per_toon", 1, 0), ("wasd0+bgarrows", "focused_only", 0, 1),
                    ("arrows+bgwasd0", "focused_only", 0, 1))
        for i, (layout, mode, typing, sync) in enumerate(settings):
            base = {"layout": layout, "mode": mode, "sync": sync, "typing": typing,
                    "speed": "normal", "delay": 0.08}
            where = (f"{layout}, {mode}, chat by typing {'on' if typing else 'off'}"
                     + (", Click Sync on" if sync else ""))

            def r(k, text):
                return dict(base, id=f"s{i}{k}", label=f"{text} ({where})")

            self.safe(r("a", "click, hel, Escape"), self.seq_escape())
            self.safe(r("b", "click, nothing typed, forward held 1 s"), self.seq_walk_open(),
                      others_walk=True)
            self.safe(r("c", "click, hel, a click elsewhere in the window, lo, Enter"),
                      self.seq_click_away())
            self.safe(r("d", "a whisper on a background toon's window clicked (the focus and "
                             "the line in one click), ok, Enter"),
                      self.reply_act(self.b, "ok"), wsd=self.b)
            self.run.focus(self.a)
            self.safe(r("e", "two whispers answered in a row (ok, hello)"), self.seq_two())
            self.safe(r("f", "a whisper that is never clicked"), self.seq_ignored())
            self.safe(dict(r("g", "Enter (a keyboard line), hi, a click on a whisper, there, "
                                  "Enter"), bg_lines_ok=True), self.seq_over_line())
            self.safe(r("h", "click, ok, Enter, then forward at once (held 1 s)"),
                      self.reply_act(self.a, "ok"), walk_ms=1000)

    def seq_escape(self):
        def act():
            w = self.whisper(self.a)
            t = self.click_whisper(self.a, w)
            time.sleep(0.14)
            self.kb.text("hel")
            time.sleep(0.15)
            self.kb.tap("Escape")
            time.sleep(0.8)
            return t, now(), []
        return act

    def seq_walk_open(self):
        def act():
            w = self.whisper(self.a)
            t = self.click_whisper(self.a, w)
            time.sleep(0.3)
            self.kb.hold_keys([self.forward_of(self.a)], 1000)
            time.sleep(0.5)
            open_after = open_now(self.a)
            self.c.info("[Ws] nothing typed, then a walk: stand-in 1's line afterwards",
                        f"{'open' if open_after else 'closed'}; its text "
                        f"{[r['text'] for r in self.a.records(t) if r['k'] == 'chat-text'][-1:]}")
            return t, now(), []
        return act

    def seq_click_away(self):
        def act():
            w = self.whisper(self.a)
            t = self.click_whisper(self.a, w)
            time.sleep(0.14)
            self.kb.text("hel")
            time.sleep(0.1)
            self.click_scene(self.a)
            time.sleep(0.3)
            self.kb.text("lo")
            time.sleep(0.15)
            self.kb.tap("Return")
            time.sleep(0.8)
            return t, now(), [("Pat", "hello")]
        return act

    def seq_two(self):
        def act():
            w1 = self.whisper(self.a, "Pat", at=(30, 120))      # apart: one must not cover the other
            w2 = self.whisper(self.a, "Max", at=(330, 250))
            t = self.click_whisper(self.a, w1)
            time.sleep(0.14)
            self.kb.text("ok")
            time.sleep(0.15)
            self.kb.tap("Return")
            time.sleep(0.3)
            self.click_whisper(self.a, w2)
            time.sleep(0.14)
            self.kb.text("hello")
            time.sleep(0.15)
            self.kb.tap("Return")
            time.sleep(0.8)
            return t, now(), [("Pat", "ok"), ("Max", "hello")]
        return act

    def seq_ignored(self):
        def act():
            t = now()
            self.whisper(self.a, "Pat", seconds=3)
            time.sleep(3.6)
            gone = [r for r in self.a.records(t) if r["k"] == "whisper" and r["state"] == "gone"]
            self.c.info("[Ws] a whisper never clicked", f"gone after "
                        f"{round((gone[0]['t'] - t) / 1000, 1) if gone else None} s")
            return t, now(), []
        return act

    def seq_over_line(self):
        def act():
            w = self.whisper(self.a)
            t = now()
            self.kb.tap("Return")
            time.sleep(0.25)
            self.kb.text("hi ")
            time.sleep(0.1)
            self.click_whisper(self.a, w)
            time.sleep(0.14)
            self.kb.text("there")
            time.sleep(0.15)
            self.kb.tap("Return")
            time.sleep(0.8)
            return t, now(), [("Pat", "hi there")]
        return act

    # ── k: Click Sync ────────────────────────────────────────────────────
    def part_k(self):
        r3 = self.cc.first("ready")
        at = (60, 200)
        chat_at = (r3["cx"] - 100, r3["cy"] - 22)
        for i, mode in enumerate(("focused_only", "all_toons")):
            base = {"layout": "arrows", "mode": mode, "sync": 1, "typing": 0,
                    "speed": "normal", "delay": 0.08, "bg_lines_ok": False,
                    "info": "the lines a mirrored click opens are a question for the real "
                            "game (does the box take the click alone; should the chat button "
                            "open every toon's line), not a finding"}

            def r(k, text):
                return dict(base, id=f"k{i}{k}", label=f"Click Sync on, {text} ({mode})")

            self.safe(r("a", "the click lands on nothing in the others, hello"),
                      self.sync_act(at, under=None))
            self.safe(r("b", "another whisper under it in stand-in 2, hello"),
                      self.sync_act(at, under="whisper"))
            self.safe(r("c", "the chat button under it in the others (stand-in 1's own moved "
                             "away), hello"), self.sync_act(chat_at, under="chat"))
        for sd in self.sds:
            self.ask(f"CLICKSYNC {sd.hwnd} 0", "DONE CLICKSYNC")
        self.cur["sync"] = 0

    def sync_act(self, at, under):
        def act():
            if under == "whisper":
                self.whisper(self.b, "Max", at=at)
            if under == "chat":
                self.a.send("CHATBUTTON 100,400")          # stand-in 1's own out of the way
                time.sleep(0.3)
            try:
                w = self.whisper(self.a, "Pat", at=at)
                t = self.click_whisper(self.a, w)
                time.sleep(0.14)
                self.kb.text("hello")
                time.sleep(0.15)
                self.kb.tap("Return")
                time.sleep(0.8)
            finally:
                if under == "chat":
                    self.a.send("CHATBUTTON")
            return t, now(), [("Pat", "hello")]
        return act

    # ── the run ──────────────────────────────────────────────────────────
    def run_whisper(self, parts: str, rows=None):
        c = self.c
        for p in "mfsk":
            if p not in parts:
                continue
            c.log(f"-- W{p}")
            t0 = time.monotonic()
            try:
                if p == "m":
                    self.part_m(rows)
                else:
                    getattr(self, f"part_{p}")()
            except Exception as e:  # noqa: BLE001
                c.ok(f"[W{p}] the part ran to its end", False, f"{type(e).__name__}: {e}")
            c.info(f"[W{p}] took", f"{round(time.monotonic() - t0)} s")
        try:
            self.setup("arrows", "focused_only", 0, 0)
            self.clean()
        except Exception as e:  # noqa: BLE001
            c.ok("[W] the windows were left clean", False, f"{type(e).__name__}: {e}")
        finally:
            self.write_table()      # what ran, whatever broke after it

    def write_table(self):
        c = self.c
        c.log("== W: the table (one row a cell; flags, worst first in the report)")
        cols = ("id", "flags", "whisper", "others", "missed_ms", "phantom_ms", "end", "walk",
                "heal", "label")
        c.log(" | ".join(cols))
        for row in self.table:
            c.log(" | ".join(str(row.get(k, "")) for k in cols))
        c.log("== W: the worst rows")
        for row in sorted(self.table, key=lambda r: -r.get("severity", 0))[:15]:
            c.log(json.dumps(row))
        try:
            path = os.path.join(os.path.dirname(os.path.abspath(c.out.name)), "whisper-table.jsonl")
            with open(path, "w", encoding="utf-8") as f:
                for row in self.table:
                    f.write(json.dumps(row) + "\n")
            c.info("[W] the table as JSON lines", path)
        except (OSError, AttributeError) as e:
            c.info("[W] the table file", f"not written: {e}")
