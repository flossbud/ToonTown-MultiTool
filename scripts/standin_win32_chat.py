"""Case U of scripts/standin_win32_check.py: chat, against three stand-ins.

A line is typed in the focused stand-in with real keys (SendInput, Shift
pressed around the characters that need it, as a keyboard does) and judged
character for character: what each window's chat line SENT against what
was typed. Beside it, for each window, the WM_CHAR messages it got (what
its own thread's TranslateMessage made of each key) and its key messages
with their source (hardware for the focused window's own keys, none for a
key the app posted), and what the app's chat gate believed (its state and
transitions, on the stand-ins' clock).

Parts (--chat-parts takes the letters):
  a  the four modes, with stand-in 3 on WASD for keyset_dynamic and on
     passthru once in each mode: who gets the text, who does not, and
     nobody walks or jumps from it
  b  what is typed: lower case, capitals with Shift, Caps Lock, digits,
     punctuation, the numpad, BackSpace corrections, a long line, fast
     typing with key rollover, BackSpace held, a letter held until it
     repeats
  c  bound keys as letters: a toon on WASD (w a s d, space its jump), the
     arrows, Home, End and Delete inside an open line, the Default set's
     bound letters (t: tasks, g: gags) with chat on the focused toon only
  d  every way a line opens and closes, then the app's state against every
     window's and whether the next walk key walks every toon
  e  walking and chat together, Keep-Alive, Instant action, Click Sync and
     global hotkeys: Shift+K typed in a line (a letter there) and with the
     app's own window focused (a hotkey), Ctrl+K from a line (a hotkey that
     types nothing)
  f  the focus moving mid-line, a background line left open, the chat
     gate's wrong-capture healers (a bound hold, two bound holds, the TTL)
  g  the same line at 15 and 60 frames a second, and a key held there
  h  global hotkeys whose modifier the focused toon's keyset binds, with no
     line open
A failing check is a finding: the case does not fix it.

The default list runs the parts in SETTLED, whose findings are fixed: they
must pass. The others report findings still open; --chat-parts abcdefgh
runs every part.
"""
from __future__ import annotations

import json
import re
import time

from standin_common import jumped, now, walked

# keysym -> (virtual key, scan code, extended), what a real keyboard sends
VK = {
    "Return": (0x0D, 0x1C, False), "Escape": (0x1B, 0x01, False),
    "BackSpace": (0x08, 0x0E, False), "Caps_Lock": (0x14, 0x3A, False),
    "Home": (0x24, 0x47, True), "End": (0x23, 0x4F, True), "Delete": (0x2E, 0x53, True),
    "Left": (0x25, 0x4B, True), "Right": (0x27, 0x4D, True),
    "Up": (0x26, 0x48, True), "Down": (0x28, 0x50, True),
    "Shift_L": (0xA0, 0x2A, False), "Control_L": (0xA2, 0x1D, False),
    "space": (0x20, 0x39, False),
    "KP_1": (0x61, 0x4F, False), "KP_2": (0x62, 0x50, False), "KP_3": (0x63, 0x51, False),
}
VK_NAMES = {0x0D: "Enter", 0x1B: "Esc", 0x08: "BS", 0x14: "Caps", 0x24: "Home", 0x23: "End",
            0x2E: "Del", 0x25: "Left", 0x27: "Right", 0x26: "Up", 0x28: "Down",
            0x10: "Shift", 0xA0: "LShift", 0xA1: "RShift", 0x11: "Ctrl", 0xA2: "LCtrl",
            0x12: "Alt", 0x20: "Space", 0x61: "KP1", 0x62: "KP2", 0x63: "KP3",
            0xBA: ";", 0xBC: ",", 0xBD: "-", 0xBE: ".", 0xBF: "/", 0xDE: "'"}
TOKEN = re.compile(r"<(\w+)>")
# The parts with no finding open (see the docstring): --chat-parts' default.
SETTLED = "bceg"
WALK_HOLD = 0.5          # s: the walk key after a line
WALK_MIN = 4.0           # a toon walks 8 in 0.5 s; less than this is "did not walk"
CLOSED = "<opened and closed unsent>"   # judge(): the line opens, then closes unsent


def vk_name(vk: int) -> str:
    if 0x30 <= vk <= 0x39 or 0x41 <= vk <= 0x5A:
        return chr(vk)
    return VK_NAMES.get(vk, hex(vk))


class Typist:
    """Keys as a keyboard sends them, through the check's SendInput."""

    def __init__(self, inp):
        self.inp = inp
        u = inp.u
        u.VkKeyScanW.argtypes = [inp.wt.WCHAR]
        u.VkKeyScanW.restype = inp.ctypes.c_short

    def key(self, name: str, up: bool) -> float:
        if name in VK:
            vk, scan, ext = VK[name]
            return self.inp.vk(vk, up, scan, ext, name)
        return self.inp.vk(self.keys_for(name)[0], up, None, False, name)

    def tap(self, name: str, hold: float = 0.045) -> float:
        t = self.key(name, False)
        time.sleep(hold)
        self.key(name, True)
        return t

    def keys_for(self, ch: str) -> tuple:
        r = self.inp.u.VkKeyScanW(ch)
        if r == -1:
            raise ValueError(f"no key types {ch!r}")
        return r & 0xFF, bool((r >> 8) & 1)

    def text(self, seq: str, hold=0.045, gap=0.07, rollover=False) -> None:
        """Type seq; <Name> taps that key. rollover: each key goes down
        before the last one comes up (lower case only)."""
        parts = TOKEN.split(seq)
        for i, part in enumerate(parts):
            if i % 2:
                self.tap(part, hold)
                time.sleep(gap)
                continue
            if rollover:
                prev = None
                for ch in part:
                    vk, _ = self.keys_for(ch)
                    if vk == prev:
                        # one key cannot go down twice: it comes up first
                        self.inp.vk(prev, True)
                        time.sleep(0.02)
                        prev = None
                    self.inp.vk(vk, False)
                    if prev is not None:
                        time.sleep(0.02)
                        self.inp.vk(prev, True)
                    prev = vk
                    time.sleep(gap)
                if prev is not None:
                    self.inp.vk(prev, True)
                continue
            for ch in part:
                vk, shift = self.keys_for(ch)
                if shift:
                    self.key("Shift_L", False)
                    time.sleep(0.02)
                self.inp.vk(vk, False)
                time.sleep(hold)
                self.inp.vk(vk, True)
                if shift:
                    time.sleep(0.02)
                    self.key("Shift_L", True)
                time.sleep(gap)

    def hold_keys(self, names, ms: float, release=True) -> float:
        """Keys pressed in order and held: the last one repeats as Windows
        repeats a held key (every 33 ms after 500 ms); with release, let go
        in reverse order after ms. Returns the first key-down's time."""
        t0 = None
        for name in names:
            t = self.key(name, False)
            t0 = t if t0 is None else t0
        last, nxt = names[-1], now() + 500
        while now() < t0 + ms:
            if now() >= nxt:
                self.key(last, False)
                nxt += 33
            time.sleep(0.004)
        if release:
            for name in reversed(names):
                self.key(name, True)
        return t0

    def hold_char(self, ch: str, ms: float) -> int:
        """Held as Windows sends a held key: down, repeats every 33 ms after
        500 ms, up. ch: a character, or <Name> for a named key. Returns
        how many key-downs went."""
        name = ch[1:-1] if TOKEN.fullmatch(ch) else ch
        t0 = self.key(name, False)
        n, nxt = 1, t0 + 500
        while now() < t0 + ms:
            if now() >= nxt:
                self.key(name, False)
                n += 1
                nxt += 33
            time.sleep(0.004)
        self.key(name, True)
        return n


def chat_of(recs) -> list:
    return [(r["state"], r.get("how"), r["text"]) if r["state"] == "open" else
            (r["state"], r["text"]) for r in recs if r["k"] == "chat"]


def sent_of(recs) -> list:
    return [r["text"] for r in recs if r["k"] == "chat" and r["state"] == "sent"]


def chars_of(recs) -> str:
    return "".join(chr(r["wp"]) if r["wp"] >= 32 else f"\\x{r['wp']:02x}"
                   for r in recs if r["k"] == "msg" and r["m"] == "WM_CHAR")


def keydowns_of(recs) -> str:
    """The window's key-downs, its own (hardware) bare, the app's posted
    ones marked with *."""
    out = []
    for r in recs:
        if r["k"] == "msg" and r["m"] in ("WM_KEYDOWN", "WM_SYSKEYDOWN"):
            out.append(vk_name(r["vk"]) + ("*" if r.get("src") == "none" else ""))
    return " ".join(out)


def turned(sd, t0, t1) -> float:
    hs = [r["h"] for r in sd.records(t0, t1) if r["k"] == "pose"]
    return round(abs(hs[-1] - hs[0]), 2) if len(hs) > 1 else 0.0


def open_now(sd) -> bool:
    state = None
    for r in sd.records():
        if r["k"] == "chat":
            state = r["state"]
    return state == "open"


class ChatCases:
    def __init__(self, run, sds, plain_cls, focus_title):
        self.run, self.c, self.app, self.inp = run, run.c, run.app, run.inp
        self.a, self.b, self.cc = sds
        self.sds = list(sds)
        self.kb = Typist(run.inp)
        self.plain_cls = plain_cls
        self.focus_title = focus_title
        self.names = {self.a.hwnd: "1", self.b.hwnd: "2", self.cc.hwnd: "3"}

    # ── the app ──────────────────────────────────────────────────────────
    def ask(self, cmd, answer):
        return self.app.ask(cmd, answer)

    def mode(self, m):
        self.ask(f"SETTING chat_handling_mode {json.dumps(m)}", "DONE SETTING")

    def keyset(self, sd, name):
        self.ask(f"KEYSET {sd.hwnd} {name}", "DONE KEYSET")

    def passthru(self, sd, on):
        self.ask(f"PASSTHRU {sd.hwnd} {1 if on else 0}", "DONE PASSTHRU")

    def by_typing(self, on):
        self.ask(f"CHATBYTYPING {1 if on else 0}", "DONE CHATBYTYPING")
        for sd in self.sds:
            sd.send(f"CHATBYTYPING {1 if on else 0}")
        time.sleep(0.2)

    def gate(self, t0, t1) -> str:
        """The chat gate's transitions between t0 and t1, ms after t0."""
        out = []
        for line in list(self.app.all):
            if line.startswith("FSM "):
                _, t, change, cause = line.split(" ", 3)
                if t0 <= float(t) <= t1:
                    out.append(f"{change}({cause})@{round(float(t) - t0)}")
        return " ".join(out) or "no change"

    def verdicts(self, t0, t1) -> str:
        out = []
        for line in list(self.app.all):
            if line.startswith("FSMKEY "):
                _, t, key, kind, state = line.split(" ", 4)
                if t0 <= float(t) <= t1:
                    out.append(f"{key}:{kind}/{state}")
        return " ".join(out[:40])

    def state(self) -> dict:
        st = self.app.status()
        return {"fsm": st["fsm"], "chat": st["chat_active"], "soft": st["soft"],
                "bg_open": [self.names.get(int(w), w) for w in st["bg_chat_open"]],
                "chat_enabled": st["chat_enabled"], "mode_b": st["mode_b"],
                "strict": st["strict"]}

    # ── a line ───────────────────────────────────────────────────────────
    def line(self, seq, opener="enter", closer="enter", **typing) -> tuple:
        t0 = now()
        if opener == "enter":
            self.kb.tap("Return")
            time.sleep(0.25)
        elif opener == "button":
            self.click_chat_button(self.a)
            time.sleep(0.3)
        self.kb.text(seq, **typing)
        time.sleep(0.2)
        if closer == "enter":
            self.kb.tap("Return")
        elif closer == "escape":
            self.kb.tap("Escape")
        time.sleep(0.8)
        return t0, now()

    def click_chat_button(self, sd):
        import win32gui
        r = sd.first("ready")
        x, y = win32gui.ClientToScreen(sd.hwnd, (r["cx"], r["cy"]))
        return self.inp.click(x, y)

    def click_scene(self, sd):
        import win32gui
        r = sd.first("ready")
        x, y = win32gui.ClientToScreen(sd.hwnd, (r["w"] // 2, r["h"] // 2 + 60))
        return self.inp.click(x, y)

    def evidence(self, sd, t0, t1) -> str:
        recs = sd.records(t0 - 1, t1)
        return (f"chat {chat_of(recs)}; WM_CHAR {chars_of(recs)!r}; key-downs "
                f"[{keydowns_of(recs)}]; walked {walked(sd, t0, t1)} turned "
                f"{turned(sd, t0, t1)} jumped {jumped(recs)}")

    def judge(self, tag, label, sd, t0, t1, want, still=True) -> bool:
        """want: the text the window's line must send (one line), None for
        a line left untouched, or a list of the sent texts."""
        recs = sd.records(t0 - 1, t1)
        chat = chat_of(recs)
        sent = sent_of(recs)
        if want is None:
            ok_text = chat == []
            what = "its line untouched"
        elif want is CLOSED:
            ok_text = sent == [] and [r[0] for r in chat] == ["open", "closed"]
            what = "opens its line and closes it unsent"
        elif isinstance(want, list):
            ok_text = sent == want
            what = f"sends {want}"
        else:
            ok_text = sent == [want]
            what = f"sends {want!r}"
        moved = walked(sd, t0, t1) >= 0.5 or turned(sd, t0, t1) >= 1.0 or jumped(recs) > 0
        cond = ok_text and (not still or not moved) and not open_now(sd)
        return self.c.ok(f"[U{tag}] {label}: stand-in {sd.n} {what}"
                         + (", does not move" if still else "") + ", line closed at the end",
                         cond, self.evidence(sd, t0, t1)
                         + ("" if not open_now(sd) else "; ITS LINE IS STILL OPEN"))

    def judge_all(self, tag, label, t0, t1, wants: dict, still=True):
        for sd in self.sds:
            self.judge(tag, label, sd, t0, t1, wants.get(sd.n), still)
        self.c.info(f"[U{tag}] {label}: the chat gate",
                    f"{self.gate(t0, t1)}; verdicts {self.verdicts(t0, t1)}; now {self.state()}")

    def settled(self, tag, label) -> bool:
        """After a line: the app's chat state against every window's, then
        the next walk key (Up, 0.5 s) walks every toon on a keyset. When the
        app is wrong, how long it stays wrong."""
        st = self.state()
        windows = {sd.n: open_now(sd) for sd in self.sds}
        app_closed = not st["chat"] and not st["soft"] and not st["bg_open"]
        agree = app_closed and not any(windows.values())
        self.c.ok(f"[U{tag}] {label}: afterwards the app believes every line closed, and "
                  f"every line is", agree, f"app {st}; windows open {windows}")
        time.sleep(0.3)
        t0, t1 = self.inp.hold("Up", WALK_HOLD * 1000, repeat=False)
        time.sleep(0.7)
        dist = {sd.n: walked(sd, t0, t1 + 400) for sd in self.sds}
        ok = all(d >= WALK_MIN for d in dist.values())
        self.c.ok(f"[U{tag}] {label}: then Up held 0.5 s walks every toon", ok,
                  f"walked {dist}; chat gate {self.gate(t0 - 1, t1 + 400)}")
        if not agree or not ok:
            self.recover(tag, label)
        return agree and ok

    def stays_open(self, tag, label, sd, wait=10.0):
        """A window whose line the app does not know is open: does anything
        close it with nothing pressed, and does an Escape in the focused
        toon (the key a player would try) close it?"""
        t0 = now()
        end = time.monotonic() + wait
        while time.monotonic() < end and open_now(sd):
            time.sleep(0.5)
        still = open_now(sd)
        self.c.info(f"[U{tag}] {label}: stand-in {sd.n}'s line with nothing pressed",
                    f"{'still open' if still else 'closed'} after "
                    f"{round((now() - t0) / 1000, 1)} s; app {self.state()}")
        if not still:
            return
        t0 = now()
        self.kb.tap("Escape")
        time.sleep(0.6)
        self.c.info(f"[U{tag}] {label}: then Escape in the focused toon",
                    f"stand-in {sd.n}'s line {'still open' if open_now(sd) else 'closed'}; "
                    f"its key-downs [{keydowns_of(sd.records(t0 - 1, now()))}]; chat gate "
                    f"{self.gate(t0, now())}")

    def recover(self, tag, label):
        """How long the app's wrong state lasts with nothing pressed, then
        every line closed and the app back to ROUTE for the next case."""
        t0 = time.monotonic()
        st = self.state()
        while time.monotonic() - t0 < 17 and (st["chat"] or st["soft"]):
            time.sleep(0.5)
            st = self.state()
        self.c.info(f"[U{tag}] {label}: the app's chat state with nothing pressed",
                    f"{st} after {round(time.monotonic() - t0, 1)} s")
        self.reset_lines()

    def reset_lines(self):
        """Close any line still open (the check posts Escape to that window
        itself, so the focus does not move), and come back to stand-in 1
        with the app routing."""
        import win32gui
        for sd in self.sds:
            if open_now(sd):
                win32gui.PostMessage(sd.hwnd, 0x0100, 0x1B, (0x01 << 16) | 1)
                win32gui.PostMessage(sd.hwnd, 0x0101, 0x1B, (0x01 << 16) | 1 | (3 << 30))
                time.sleep(0.3)
        self.run.focus(self.a)
        time.sleep(0.3)

    def walk_ok(self) -> bool:
        return self.run.focus(self.a)

    # ── a: the modes ─────────────────────────────────────────────────────
    def part_a(self):
        c = self.c
        api = json.loads(self.ask("API", "API ")[len("API "):])
        c.ok("[Ua] per_toon: the toon session offers a per-toon chat switch (the Settings "
             "choice reads \"Pick the toons one by one\")",
             any(n.startswith("set_") for n in api),
             f"its chat names: {api}; the per_toon flag of each toon is 'not on passthru' "
             f"(ToonSession._rebuild_slot_views)")
        modes = (("focused_only", {1}), ("all_toons", {1, 2, 3}),
                 ("keyset_dynamic", {1, 2}), ("per_toon", {1, 2, 3}))
        for m, gets in modes:
            self.mode(m)
            if m == "keyset_dynamic":
                self.keyset(self.cc, "WASD")
            time.sleep(0.4)
            word = f"hello from {m.split('_')[0]}"
            t0, t1 = self.line(word)
            self.judge_all("a", f"{m}{' (stand-in 3 on WASD)' if m == 'keyset_dynamic' else ''}",
                           t0, t1, {n: (word if n in gets else None) for n in (1, 2, 3)})
            self.passthru(self.cc, True)
            time.sleep(0.4)
            word = "on passthru"
            t0, t1 = self.line(word)
            self.judge_all("a", f"{m}, stand-in 3 on passthru", t0, t1,
                           {n: (word if n in gets else None) for n in (1, 2)})
            self.passthru(self.cc, False)
            if m == "keyset_dynamic":
                self.keyset(self.cc, "Default")
            time.sleep(0.4)
        self.mode("all_toons")

    # ── b: what is typed ─────────────────────────────────────────────────
    def part_b(self):
        self.mode("all_toons")
        time.sleep(0.3)
        lines = (
            ("lower case and a space", "hello there", "hello there", {}),
            ("capitals with Shift", "Hello World", "Hello World", {}),
            ("digits", "12345 67890", "12345 67890", {}),
            ("punctuation with and without Shift", "hi! ok? it's a,b.c: x-y",
             "hi! ok? it's a,b.c: x-y", {}),
            ("the numpad", "n<KP_1><KP_2><KP_3>", "n123", {}),
            ("BackSpace corrections", "helo<BackSpace>lo wrld<BackSpace><BackSpace><BackSpace>orld",
             "hello world", {}),
            ("a long line (64 characters)",
             "the quick brown fox jumps over the lazy dog again and again 0123",
             "the quick brown fox jumps over the lazy dog again and again 0123", {}),
            ("fast typing with key rollover", "rollover typing", "rollover typing",
             {"rollover": True, "gap": 0.035}),
        )
        for label, seq, want, typing in lines:
            t0, t1 = self.line(seq, **typing)
            self.judge_all("b", label, t0, t1, {1: want, 2: want, 3: want})
        # Caps Lock on, typed, off again (an even number of presses: the
        # machine's Caps Lock ends as it was)
        t0 = now()
        self.kb.tap("Return")
        time.sleep(0.25)
        self.kb.tap("Caps_Lock")
        try:
            time.sleep(0.1)
            self.kb.text("abc Def")
        finally:
            self.kb.tap("Caps_Lock")
        time.sleep(0.2)
        self.kb.tap("Return")
        time.sleep(0.8)
        self.judge_all("b", "Caps Lock on: abc Def", t0, now(),
                       {1: "ABC dEF", 2: "ABC dEF", 3: "ABC dEF"})
        self.held_lines("b")

    def held_lines(self, tag, at=""):
        """BackSpace held to clear a word, then a letter held until it
        repeats. The app posts each key-down of the held key once to every
        background line, so those lines take all n the keyboard sent. The
        focused window takes them as Windows queues them: a key-down that
        comes while the last one is still unread is merged into it (its
        repeat count grows), and a Panda window types one character per
        message whatever the count. So below the repeat rate the focused
        line keeps fewer, as the game would; it is judged by the messages
        it took, and the merge is reported."""
        word = "keep this words"
        t0 = now()
        self.kb.tap("Return")
        time.sleep(0.25)
        self.kb.text(word)
        n = self.kb.hold_char("<BackSpace>", 800)
        time.sleep(0.2)
        self.kb.text("x")
        self.kb.tap("Return")
        time.sleep(0.8)
        t1 = now()
        took, counts = self.focused_downs(t0, t1, 0x08)
        self.c.info(f"[U{tag}] BackSpace held 0.8 s{at}: key-downs sent, and the messages "
                    "stand-in 1 took for them (their repeat counts)",
                    f"{n} key-downs; {took} messages {counts}")
        self.judge_all(tag, f"BackSpace held 0.8 s{at}: each background line deletes all {n}, "
                       "the focused one one a message", t0, t1,
                       {1: word[:len(word) - took] + "x", 2: word[:len(word) - n] + "x",
                        3: word[:len(word) - n] + "x"})
        t0 = now()
        self.kb.tap("Return")
        time.sleep(0.25)
        self.kb.text("ok ")
        n = self.kb.hold_char("x", 1000)
        time.sleep(0.2)
        self.kb.tap("Return")
        time.sleep(0.8)
        t1 = now()
        took, counts = self.focused_downs(t0, t1, 0x58)
        self.c.info(f"[U{tag}] x held 1 s{at}: key-downs sent, and the messages stand-in 1 "
                    "took for them (their repeat counts)", f"{n} key-downs; {took} messages "
                    f"{counts}")
        self.judge_all(tag, f"x held 1 s{at}: each background line types all {n}, the focused "
                       "one one a message", t0, t1,
                       {1: "ok " + "x" * took, 2: "ok " + "x" * n, 3: "ok " + "x" * n})

    def focused_downs(self, t0, t1, vk) -> tuple:
        """Stand-in 1's key-down messages for vk, and their repeat counts."""
        counts = [r.get("rep") for r in self.a.records(t0, t1)
                  if r["k"] == "msg" and r.get("via") == "queued"
                  and r.get("m") == "WM_KEYDOWN" and r.get("vk") == vk]
        return len(counts), counts

    # ── c: bound keys as letters ─────────────────────────────────────────
    def part_c(self):
        self.mode("all_toons")
        for who in (self.b, self.a):
            self.keyset(who, "WASD")
            time.sleep(0.5)
            if who is self.a:
                self.run.focus(self.a)
            t0, t1 = self.line("was it sad, said a dad")
            self.judge_all("c", f"stand-in {who.n} on WASD (w a s d typed, space its jump)",
                           t0, t1, {n: "was it sad, said a dad" for n in (1, 2, 3)})
            self.keyset(who, "Default")
            time.sleep(0.5)
        self.run.focus(self.a)
        # the caret keys inside an open line
        t0, t1 = self.line("abcdef<Left><Left><Home><Delete><End>!<Up><Down>")
        for sd in self.sds:
            self.judge("c", "inside an open line: abcdef, Left, Left, Home, Delete, End, !, "
                       "Up, Down", sd, t0, t1, "bcdef!", still=sd is not self.a)
        self.c.info("[Uc] the focused window's own walking with the line open (its engine "
                    "reads the arrows natively; the game's choice is not known)",
                    f"walked {walked(self.a, t0, t1)} turned {turned(self.a, t0, t1)}")
        # the Default set's bound letters, chat on the focused toon only
        self.mode("focused_only")
        time.sleep(0.3)
        t0, t1 = self.line("get the gift")
        self.judge_all("c", "focused_only, a line with the bound t (tasks) and g (gags)",
                       t0, t1, {1: "get the gift"})
        for sd in (self.b, self.cc):
            got = keydowns_of(sd.records(t0 - 1, t1))
            self.c.ok(f"[Uc] focused_only: stand-in {sd.n} gets no key of that line at all",
                      got == "", f"key-downs [{got}]")
        self.mode("all_toons")

    # ── d: opening and closing ───────────────────────────────────────────
    def part_d(self):
        self.mode("all_toons")
        time.sleep(0.3)
        t0, t1 = self.line("hi")
        self.judge_all("d", "Enter, hi, Enter", t0, t1, {n: "hi" for n in (1, 2, 3)})
        self.settled("d", "Enter, hi, Enter")
        t0, t1 = self.line("hi", closer="escape")
        self.judge_all("d", "Enter, hi, Escape", t0, t1, {n: CLOSED for n in (1, 2, 3)})
        self.settled("d", "Enter, hi, Escape")
        t0, t1 = self.line("")
        self.judge_all("d", "Enter, Enter on an empty line", t0, t1, {n: "" for n in (1, 2, 3)})
        self.settled("d", "Enter, Enter on an empty line")
        # chat by typing: a letter opens the line
        self.by_typing(True)
        t0, t1 = self.line("hey there", opener=None)
        self.judge_all("d", "chat by typing: hey there, Enter", t0, t1,
                       {n: "hey there" for n in (1, 2, 3)})
        self.by_typing(False)
        self.settled("d", "chat by typing")
        # the mouse on the chat button: the app sees no open
        for label, seq, want in (("hi there", "hi there", "hi there"),
                                 ("one letter (k)", "k", "k"),
                                 ("hi, BackSpace, o", "hi<BackSpace>o", "ho"),
                                 ("a word starting with a bound letter (test)", "test", "test")):
            t0, t1 = self.line(seq, opener="button")
            self.judge_all("d", f"the chat button, then {label}, Enter", t0, t1,
                           {1: want, 2: None, 3: None})
            self.settled("d", f"the chat button, then {label}")
        # a click away mid-line
        t0 = now()
        self.kb.tap("Return")
        time.sleep(0.25)
        self.kb.text("hel")
        self.click_scene(self.a)
        time.sleep(0.3)
        self.kb.text("lo")
        time.sleep(0.2)
        self.kb.tap("Return")
        time.sleep(0.8)
        t1 = now()
        self.judge_all("d", "Enter, hel, a click in the window's scene, lo, Enter", t0, t1,
                       {n: "hello" for n in (1, 2, 3)})
        self.c.info("[Ud] the click away: stand-in 1's line focus",
                    [(r["on"], round(r["t"] - t0)) for r in self.a.records(t0, t1)
                     if r["k"] == "chat-focus"])
        self.settled("d", "a click away mid-line")
        # a reply: the next Enter right after a send
        t0 = now()
        self.kb.tap("Return")
        time.sleep(0.25)
        self.kb.text("hi")
        self.kb.tap("Return")
        time.sleep(0.15)
        self.kb.tap("Return")
        time.sleep(0.25)
        self.kb.text("yo")
        self.kb.tap("Return")
        time.sleep(0.8)
        t1 = now()
        self.judge_all("d", "a reply: Enter hi Enter, 150 ms, Enter yo Enter", t0, t1,
                       {n: ["hi", "yo"] for n in (1, 2, 3)})
        self.settled("d", "a reply")

    # ── e: walking and chat together ─────────────────────────────────────
    def part_e(self):
        c = self.c
        self.mode("all_toons")
        time.sleep(0.3)
        # Up held across a whole line (it repeats until Enter goes down, and
        # not again: a keyboard repeats the last key pressed)
        t0 = self.kb.hold_keys(["Up"], 900, release=False)
        t_open = self.kb.tap("Return")
        time.sleep(0.25)
        self.kb.text("go")
        t_send = self.kb.tap("Return")
        time.sleep(0.8)
        t1 = self.inp.key("Up", True)
        time.sleep(0.8)
        for sd in self.sds:
            c.info(f"[Ue] Up held, Enter go Enter, Up still held: stand-in {sd.n}",
                   f"walked {walked(sd, t0, t_open)} before the open, "
                   f"{walked(sd, t_open, t_send)} with the line open, "
                   f"{walked(sd, t_send, t1)} after the send; "
                   f"{self.evidence(sd, t0, t1 + 700)}")
            self.c.ok(f"[Ue] Up held across a line: stand-in {sd.n} sends 'go' and ends "
                      f"stopped with nothing held",
                      sent_of(sd.records(t0, t1 + 700)) == ["go"]
                      and walked(sd, t1 + 200, t1 + 700) < 0.3,
                      self.evidence(sd, t0, t1 + 700))
        c.info("[Ue] Up held across a line: the chat gate", self.gate(t0, t1 + 700))
        self.settled("e", "Up held across a line")
        # a walk key right after a send (the grace after a close)
        t0, _ = self.line("ok", closer=None)
        t_send = self.kb.tap("Return")
        time.sleep(0.1)
        u0, u1 = self.inp.hold("Up", 600, repeat=False)
        time.sleep(0.6)
        dist = {sd.n: walked(sd, u0, u1 + 400) for sd in self.sds}
        c.ok("[Ue] Up 100 ms after a send, held 0.6 s: every toon walks",
             all(d >= 6.0 for d in dist.values()),
             f"walked {dist}; chat gate {self.gate(t_send - 1, u1 + 400)}")
        self.reset_lines()
        # Keep-Alive while a line is open
        for m, open_in in (("all_toons", {1, 2, 3}), ("focused_only", {1})):
            self.mode(m)
            time.sleep(0.3)
            t0 = now()
            self.kb.tap("Return")
            time.sleep(0.25)
            self.kb.text("abc")
            fired = []
            for action in ("up", "jump"):
                line = self.ask(f"KEEPALIVE {action}", "KEEPALIVE ")
                fired.append((action, dict(x.split("=", 1) for x in line.split()[1:])["fired"]))
                time.sleep(0.5)
            self.kb.text("def")
            self.kb.tap("Return")
            time.sleep(0.8)
            t1 = now()
            for sd in self.sds:
                recs = sd.records(t0 - 1, t1)
                if sd.n in open_in:
                    self.judge("e", f"{m}: Keep-Alive (up, then jump) fires while the line is "
                               f"open", sd, t0, t1, "abcdef")
                else:
                    c.ok(f"[Ue] {m}: Keep-Alive while stand-in 1's line is open: stand-in "
                         f"{sd.n} (no line open) takes it and jumps",
                         jumped(recs) >= 1 and chat_of(recs) == [], self.evidence(sd, t0, t1))
            c.info(f"[Ue] {m}: Keep-Alive fired", fired)
        self.mode("all_toons")
        self.settled("e", "Keep-Alive while a line is open")
        # Instant action while a line is open
        self.ask("SETTING instant_action_enabled true", "DONE SETTING")
        for sd in self.sds:
            self.ask(f"INSTANT {sd.hwnd} 1", "DONE INSTANT")
        time.sleep(0.4)
        t0, t1 = self.line("abcd<Home><Delete>")
        self.judge_all("e", "Instant action on: abcd, Home, Delete (its Perform Action key)",
                       t0, t1, {n: "bcd" for n in (1, 2, 3)})
        for sd in self.sds:
            self.ask(f"INSTANT {sd.hwnd} 0", "DONE INSTANT")
        self.settled("e", "Instant action while a line is open")
        # Click Sync while a line is open
        for sd in self.sds:
            self.ask(f"CLICKSYNC {sd.hwnd} 1", "DONE CLICKSYNC")
        time.sleep(0.8)
        import win32gui
        t0 = now()
        self.kb.tap("Return")
        time.sleep(0.25)
        self.kb.text("ab")
        r = self.a.first("ready")
        self.inp.click(*win32gui.ClientToScreen(self.a.hwnd, (r["gx"], r["gy"])))
        time.sleep(0.4)
        self.kb.text("cd")
        self.kb.tap("Return")
        time.sleep(0.8)
        t1 = now()
        self.judge_all("e", "Click Sync on: Enter, ab, a click on the GUI button, cd, Enter",
                       t0, t1, {n: "abcd" for n in (1, 2, 3)})
        c.info("[Ue] Click Sync: the GUI button's clicks",
               {sd.n: len([x for x in sd.records(t0, t1) if x["k"] == "gui"]) for sd in self.sds})
        for sd in self.sds:
            self.ask(f"CLICKSYNC {sd.hwnd} 0", "DONE CLICKSYNC")
        self.settled("e", "Click Sync while a line is open")
        # a hotkey on a typeable chord (Shift+K): a letter inside a line
        self.ask('SETTING hotkey_bindings {"keepalive.toggle_all": "shift+k"}', "DONE SETTING")
        time.sleep(0.8)
        mark = len(self.app.all)
        t0, t1 = self.line("OK Kid")
        fired = [x for x in self.app.all[mark:] if x.startswith("HOTKEY ")]
        self.judge_all("e", "a hotkey bound to Shift+K, OK Kid typed", t0, t1,
                       {n: "OK Kid" for n in (1, 2, 3)})
        c.ok("[Ue] the Shift+K hotkey does not fire from a chat line", not fired, fired)
        # ... and a hotkey with no line open, fired by the router. With a game
        # focused the Default set's Shift (map) is withheld before the hotkey
        # matcher sees it (part h), so the app's own window has the focus.
        self.hotkey_from_own_window("e", "Shift_L", "keepalive.toggle_all")
        self.settled("e", "back from the app's own window")
        # a chord with Ctrl fires from a line as before, and types nothing.
        # Ctrl is the stand-ins' jump key, and they jump with a line open
        # (whether the game's chat box lets a toon jump is not known here):
        # the lines are judged, not the jumps.
        self.ask('SETTING hotkey_bindings {"app.refresh": "ctrl+k"}', "DONE SETTING")
        time.sleep(0.8)
        mark = len(self.app.all)
        t0 = now()
        self.kb.tap("Return")
        time.sleep(0.25)
        self.kb.text("ab")
        self.kb.key("Control_L", False)
        time.sleep(0.03)
        self.kb.tap("k")
        time.sleep(0.03)
        self.kb.key("Control_L", True)
        time.sleep(0.1)
        self.kb.text("c")
        time.sleep(0.2)
        self.kb.tap("Return")
        time.sleep(0.8)
        t1 = now()
        fired = [x.split()[-1] for x in self.app.all[mark:] if x.startswith("HOTKEY ")]
        c.ok("[Ue] a Ctrl+K hotkey fires once from a chat line", fired == ["app.refresh"], fired)
        self.judge_all("e", "a hotkey bound to Ctrl+K, pressed between ab and c", t0, t1,
                       {n: "abc" for n in (1, 2, 3)}, still=False)
        c.info("[Ue] Ctrl+K in a line: jumps (Ctrl is the stand-ins' jump key)",
               {sd.n: jumped(sd.records(t0, t1)) for sd in self.sds})
        self.ask('SETTING hotkey_bindings {}', "DONE SETTING")
        self.settled("e", "a hotkey while typing")

    def hotkey_from_own_window(self, tag, mod, action):
        import win32gui
        c = self.c
        hwnd = int(self.ask("SELFWIN show", "DONE SELFWIN").split()[-1])
        try:
            left, top, _r, _b = win32gui.GetWindowRect(hwnd)
            self.inp.click(left + 90, top + 12)                 # its title bar
            end = time.monotonic() + 5
            while time.monotonic() < end and not self.app.status()["self"]:
                time.sleep(0.2)
            st = self.app.status()
            if not c.ok(f"[U{tag}] the app's own window has the focus, and the app knows",
                        self.inp.foreground() == hwnd and st["self"],
                        f"foreground {self.inp.foreground()}, the window {hwnd}, "
                        f"the app in front {st['self']}"):
                return
            mark = len(self.app.all)
            self.kb.key(mod, False)
            time.sleep(0.03)
            self.kb.tap("k")
            time.sleep(0.03)
            self.kb.key(mod, True)
            time.sleep(0.6)
            fired = [x.split()[-1] for x in self.app.all[mark:] if x.startswith("HOTKEY ")]
            c.ok(f"[U{tag}] the app's own window focused, no line: {mod.split('_')[0]}+K fires "
                 "its hotkey once", fired == [action], fired)
        finally:
            self.ask("SELFWIN hide", "DONE SELFWIN")
            self.run.focus(self.a)

    # ── h: hotkeys on a modifier the keyset binds ────────────────────────
    def part_h(self):
        """With no line open the focused toon's keyset is routed, and the
        Default set binds Shift (map), Ctrl (jump) and Alt (book)."""
        c = self.c
        self.ask('SETTING hotkey_bindings {"keepalive.toggle_all": "shift+k", '
                 '"app.refresh": "ctrl+k"}', "DONE SETTING")
        time.sleep(0.8)
        for mod, action in (("Shift_L", "keepalive.toggle_all"), ("Control_L", "app.refresh")):
            mark = len(self.app.all)
            self.kb.key(mod, False)
            time.sleep(0.03)
            self.kb.tap("k")
            time.sleep(0.03)
            self.kb.key(mod, True)
            time.sleep(0.6)
            fired = [x.split()[-1] for x in self.app.all[mark:] if x.startswith("HOTKEY ")]
            c.ok(f"[Uh] with no line open, {mod.split('_')[0]}+K (a modifier the keyset "
                 f"binds) fires its hotkey once", fired == [action], fired)
        self.ask('SETTING hotkey_bindings {}', "DONE SETTING")
        self.settled("h", "hotkeys on a bound modifier")

    # ── f: focus ─────────────────────────────────────────────────────────
    def part_f(self):
        c = self.c
        self.mode("all_toons")
        time.sleep(0.3)
        # to the other game mid-line
        t0 = now()
        self.kb.tap("Return")
        time.sleep(0.25)
        self.kb.text("hel")
        t_move = now()
        moved = self.focus_title(self.b.hwnd)
        time.sleep(0.4)
        self.kb.text("lo")
        self.kb.tap("Return")
        time.sleep(0.8)
        t1 = now()
        c.info("[Uf] Enter, hel in stand-in 1, the focus to stand-in 2, lo, Enter",
               f"moved {moved} at {round(t_move - t0)} ms; chat gate {self.gate(t0, t1)}")
        for sd in self.sds:
            c.info(f"[Uf] (to the other game) stand-in {sd.n}", self.evidence(sd, t0, t1))
        st = self.state()
        windows = {sd.n: open_now(sd) for sd in self.sds}
        c.ok("[Uf] (to the other game) afterwards the app's chat state matches every window's",
             (st["chat"] or st["soft"] or bool(st["bg_open"])) == any(windows.values())
             and not any(windows.values()), f"app {st}; windows open {windows}")
        for sd in self.sds:
            if open_now(sd):
                self.stays_open("f", "to the other game", sd)
        self.reset_lines()
        # to a plain window and back mid-line
        plain = self.plain_cls(975, 560, 290, 150)
        try:
            t0 = now()
            self.kb.tap("Return")
            time.sleep(0.25)
            self.kb.text("hel")
            self.focus_title(plain.hwnd)
            time.sleep(0.3)
            self.kb.text("xy")
            back = self.focus_title(self.a.hwnd)
            time.sleep(0.5)
            self.kb.text("lo")
            self.kb.tap("Return")
            time.sleep(0.8)
            t1 = now()
            got = "".join(chr(m["vk"]) for m in plain.since(t0) if m["m"] == "WM_CHAR")
            c.info("[Uf] Enter, hel, the focus to a plain window, xy, back, lo, Enter",
                   f"back {back}; the plain window's characters {got!r}; chat gate "
                   f"{self.gate(t0, t1)}")
            self.judge_all("f", "to a plain window and back mid-line", t0, t1,
                           {n: "hello" for n in (1, 2, 3)})
        finally:
            plain.close()
        self.reset_lines()
        # a background line left open: opened in stand-in 2 by its chat
        # button (the app sees nothing), then the focus back to stand-in 1
        self.focus_title(self.b.hwnd)
        time.sleep(0.4)
        self.click_chat_button(self.b)
        time.sleep(0.4)
        self.run.focus(self.a)
        time.sleep(0.4)
        left_open = open_now(self.b)
        t0, t1 = self.line("hi")
        c.info("[Uf] stand-in 2's line left open (its chat button), then Enter hi Enter in "
               "stand-in 1", f"stand-in 2 open before {left_open}; {self.evidence(self.b, t0, t1)}")
        self.judge("f", "a background line left open, then a mirrored line", self.b, t0, t1,
                   "hi")
        t0, t1 = self.line("yo")
        self.judge("f", "a background line left open, then a second mirrored line", self.b,
                   t0, t1, "yo")
        self.stays_open("f", "a background line left open", self.b)
        self.settled("f", "a background line left open")
        # the wrong-capture healers: two unbound letters with no line open
        # make the gate believe a mouse-opened line (CAPTURE_SOFT)
        for label, keys, keyset in (
                ("Up held past 0.75 s (an arrow is also a chat-edit key)", ("Up",), None),
                ("w held past 0.75 s, every toon on WASD", ("w",), "WASD"),
                ("two bound keys (Up, Left) held together", ("Up", "Left"), None)):
            if keyset:
                for sd in self.sds:
                    self.keyset(sd, keyset)
                self.run.focus(self.a)
            t0 = now()
            self.kb.text("zq")
            time.sleep(0.15)
            st = self.state()
            h0 = now()
            keys = tuple(keys)
            self.kb.hold_keys(list(keys), 1600)
            time.sleep(0.8)
            t1 = now()
            starts, reach, downs = {}, {}, {}
            vks = {VK[k][0] if k in VK else self.kb.keys_for(k)[0] for k in keys}
            for sd in self.sds:
                recs = sd.records(h0, t1)
                on = [r["t"] for r in recs if r["k"] == "input" and r["on"]]
                kd = [r["t"] for r in recs if r["k"] == "msg" and r["m"] == "WM_KEYDOWN"
                      and r["vk"] in vks]
                starts[sd.n] = round(on[0] - h0) if on else None
                reach[sd.n] = round(kd[0] - h0) if kd else None
                downs[sd.n] = keydowns_of(recs)[:120]
            c.info(f"[Uf] the gate after zq with no line open, then {label}",
                   f"before the hold {st}; chat gate {self.gate(t0, t1)}; each toon's first "
                   f"walk input, ms after the press: {starts}; first key-down of a held key: "
                   f"{reach}; key-downs {downs}")
            # the stand-ins walk with the arrows: on WASD a toon is judged by
            # the w reaching its window
            moving = reach if keyset else starts
            c.ok(f"[Uf] healer: {label} ends the wrong capture and every toon "
                 f"{'gets the held key' if keyset else 'walks'} within 1 s of the press",
                 all(s is not None and s < 1000 for s in moving.values())
                 and self.state()["fsm"] in ("ROUTE", "GRACE"),
                 f"walk starts {starts}; key reaches {reach}; now {self.state()}")
            if keyset:
                for sd in self.sds:
                    self.keyset(sd, "Default")
            self.recover("f", label)
        t0 = now()
        self.kb.text("zq")
        time.sleep(0.2)
        st = self.state()
        end = time.monotonic() + 18
        while time.monotonic() < end and self.state()["fsm"] not in ("ROUTE", "GRACE"):
            time.sleep(0.5)
        t1 = now()
        c.ok("[Uf] healer: the capture's TTL ends a wrong capture with nothing pressed "
             "(about 15 s)", self.state()["fsm"] in ("ROUTE", "GRACE"),
             f"before {st}; chat gate {self.gate(t0, t1)}; {round((t1 - t0) / 1000, 1)} s")
        self.reset_lines()

    # ── g: speed ─────────────────────────────────────────────────────────
    def part_g(self):
        self.mode("all_toons")
        line = "the quick brown fox 123"
        for fps_ in (15, 60):
            for sd in self.sds:
                sd.send(f"FPS {fps_}")
            time.sleep(0.8)
            t0, t1 = self.line(line, gap=0.04, hold=0.03)
            self.judge_all("g", f"{fps_} frames a second, typed fast (70 ms a key)", t0, t1,
                           {n: line for n in (1, 2, 3)})
            self.held_lines("g", f" at {fps_} frames a second")

    def run_parts(self, parts: str):
        self.mode("all_toons")
        self.by_typing(False)
        for p in "abcdefgh":
            if p not in parts:
                continue
            self.c.log(f"-- U{p}")
            try:
                getattr(self, f"part_{p}")()
            except Exception as e:  # noqa: BLE001
                self.c.ok(f"[U{p}] the part ran to its end", False, f"{type(e).__name__}: {e}")
            finally:
                for k in ("Up", "Left", "Shift_L", "Control_L", "w"):
                    if self.inp.os_down(k):
                        self.kb.key(k, True)
                if p == "d":
                    self.by_typing(False)
                if p == "g":
                    for sd in self.sds:
                        sd.send(f"FPS {self.run.args.fps}")
                self.reset_lines()
        self.mode("focused_only")
