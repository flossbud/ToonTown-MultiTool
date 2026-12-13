"""Case U of scripts/standin_win32_check.py, the Windows side: keys through
the check's SendInput, and what a window's own messages show (the WM_CHAR
its thread's TranslateMessage made of each key, its key messages with
their source: hardware for the focused window's own keys, none for a key
the app posted). The parts are scripts/standin_chat.py's.
"""
from __future__ import annotations

import time

from standin_chat import TOKEN, ChatCases
from standin_common import now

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
# The parts with no finding open on Windows: --chat-parts' default.
SETTLED = "bceghi"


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


class WinChat:
    """The Windows side of ChatCases (see scripts/standin_chat.py)."""

    def __init__(self, run, plain_cls, focus_title):
        self.run, self.inp = run, run.inp
        self.kb = Typist(run.inp)
        self.plain_cls = plain_cls
        self.focus_title = focus_title

    def plain(self, x, y, w, h):
        return self.plain_cls(x, y, w, h)

    @staticmethod
    def plain_wid(plain) -> int:
        return plain.hwnd

    @staticmethod
    def plain_typed(plain, t0) -> str:
        return "".join(chr(m["vk"]) for m in plain.since(t0) if m["m"] == "WM_CHAR")

    @staticmethod
    def screen_point(sd, x, y) -> tuple:
        import win32gui
        return win32gui.ClientToScreen(sd.hwnd, (x, y))

    @staticmethod
    def title_point(wid) -> tuple:
        import win32gui
        left, top, _r, _b = win32gui.GetWindowRect(wid)
        return left + 90, top + 12

    def has_focus(self, wid) -> bool:
        return self.inp.foreground() == wid

    def focus_name(self) -> str:
        return str(self.inp.foreground())

    @staticmethod
    def typed(sd, recs) -> str:
        return f"WM_CHAR {chars_of(recs)!r}"

    @staticmethod
    def keydowns(sd, t0, t1) -> str:
        return keydowns_of(sd.records(t0, t1))

    @staticmethod
    def num_lock(on) -> None:
        """Nothing: the check's numpad keys are VK_NUMPAD1.., digits
        whatever Num Lock's state."""

    @staticmethod
    def post_escape(sd) -> None:
        import win32gui
        win32gui.PostMessage(sd.hwnd, 0x0100, 0x1B, (0x01 << 16) | 1)
        win32gui.PostMessage(sd.hwnd, 0x0101, 0x1B, (0x01 << 16) | 1 | (3 << 30))

    def first_keydown(self, sd, t0, t1, keys):
        """When the first key-down of one of keys reached sd's window."""
        vks = {VK[k][0] if k in VK else self.kb.keys_for(k)[0] for k in keys}
        kd = [r["t"] for r in sd.records(t0, t1) if r["k"] == "msg"
              and r["m"] == "WM_KEYDOWN" and r["vk"] in vks]
        return kd[0] if kd else None

    def key_events(self, sd, t0, t1, key) -> list:
        """sd's key-downs and key-ups of key in order, "down"/"up"; the
        app's (posted) marked with *."""
        vk = VK[key][0] if key in VK else self.kb.keys_for(key)[0]
        return [("up" if r["m"] in ("WM_KEYUP", "WM_SYSKEYUP") else "down")
                + ("*" if r.get("src") == "none" else "")
                for r in sd.records(t0, t1)
                if r["k"] == "msg" and r.get("via") == "queued" and r.get("vk") == vk
                and r.get("m") in ("WM_KEYDOWN", "WM_SYSKEYDOWN", "WM_KEYUP", "WM_SYSKEYUP")]

    def focused_downs(self, sd, t0, t1, key) -> tuple:
        """sd's key-down messages for key, and their repeat counts: Windows
        merges a key-down that comes while the last one is unread."""
        vk = VK[key][0] if key in VK else self.kb.keys_for(key)[0]
        counts = [r.get("rep") for r in sd.records(t0, t1)
                  if r["k"] == "msg" and r.get("via") == "queued"
                  and r.get("m") == "WM_KEYDOWN" and r.get("vk") == vk]
        return len(counts), counts


def chat_cases(run, sds, plain_cls, focus_title) -> ChatCases:
    return ChatCases(run, sds, WinChat(run, plain_cls, focus_title))
