"""Case A: stand-ins that serve the game's local API, and what the app makes
of it, with nothing leaving the machine. Shared by the stand-in checks (X11
first; see scripts/standin_x11_check.py).

The stand-in game serves the API itself (scripts/standin_game/game.py,
--api NAME): GET /all.json on the first free port of 1547-1552, on
127.0.0.1, inside the stand-in's own process, so the app's port-to-window
join (utils/ttr_api.py: the process listening on the port, named
TTREngine, then that process's window) runs unchanged. It answers any
token at once and serves made-up names, one made-up DNA string, laff and
beans.

A toon with a name and a DNA goes to the render cache, which downloads its
pictures from the game's rendition server. In the app role the cache is
the check's own (ToonRenders.install_for_tests, its store in the fresh
config folder) and its downloader is RenderStub: it records what was asked
for and answers with a plain grey square, so no picture of the game is
fetched or drawn. The role installs it after the tripwire and before any
app object, whatever the cases, and the case begins by asserting both.

The parts:
  names       two stand-ins named A and B: each window gets its own toon's
              name, laff, beans and species (from the DNA) through the PID
              join, the stand-ins without the API get none, and each port's
              listener is the window's process, as ss shows it
  requests    each stand-in was asked for /all.json with one token (one
              app run) and the app's User-Agent; the render cache asked the
              stub for the DNA, and nothing else left
  reopen      WASD picked on A's window; A closed and opened again (a new
              process; X may give its window the old id): first seen as a
              new toon on Default, once named back on WASD, and B never
              left Default
  rename      a different toon in the same window (NAME on the stand-in's
              stdin) puts that window back on the first keyset; the name
              dropping out (no toon) changes nothing; A's name back brings
              its WASD back
  fifth       a fifth game window that serves the API, beside two game
              windows whose API does not answer: the session reads four
              toons (MAX_TOONS), and every name it shows must be the
              window's own game's. FAILs today: whichever game is past the
              four lends its toon to a window whose API does not answer.
              utils/ttr_api.get_toon_names_by_slot's partial fallback pairs
              the ports the PID join could not place with the windows it
              could not place, in list order, even when both processes are
              known and differ
"""
from __future__ import annotations

import json
import re
import struct
import subprocess
import threading
import time
import zlib

from standin_common import now

NAME_A, NAME_B, NAME_C, NAME_E = "Stand-in A", "Stand-in B", "Stand-in C", "Stand-in E"
LAFF_A, LAFF_B = (37, 42), (15, 20)
BEANS_A, BEANS_B = 120, 7
API_DNA = "74" + "00" * 32              # as scripts/standin_game/game.py serves it
API_PORTS = range(1547, 1553)


# ── the render seam (the app role) ─────────────────────────────────────────

def _png(size: int = 16, grey: int = 200) -> bytes:
    """A plain grey square, as PNG bytes."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))
    raw = b"".join(b"\x00" + bytes([grey, grey, grey]) * size for _ in range(size))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


class RenderStub:
    """The render cache's downloader in the app role: what was asked for, a
    plain square for each."""

    def __init__(self) -> None:
        self.asked: list = []
        self.lock = threading.Lock()
        self.picture = _png()

    def __call__(self, dna: str, pose: str, timeout: float = 10.0, opener=None) -> bytes:
        with self.lock:
            self.asked.append([round(now(), 3), dna, pose])
        return self.picture


RENDERS = RenderStub()


def install_render_stub() -> None:
    """The app's render cache, downloading through RENDERS, in the fresh
    config folder. Before any app object asks for it."""
    import os

    from utils.build_flavor import config_dir
    from utils.render_prefetcher import RenderPrefetcher
    from utils.toon_render_store import ToonRenderStore
    from utils.toon_renders import ToonRenders
    store = ToonRenderStore(os.path.join(config_dir(), "rendition_cache"))
    ToonRenders.install_for_tests(ToonRenders(store, RenderPrefetcher(store, downloader=RENDERS)))


def render_seam_ok() -> bool:
    from utils.toon_renders import ToonRenders
    inst = ToonRenders._instance
    return inst is not None and getattr(inst.prefetcher, "_download", None) is RENDERS


def role_api():
    """status() for the app role's STATUS: the render seam and what the
    cache asked for."""
    def status() -> dict:
        with RENDERS.lock:
            asked = list(RENDERS.asked)
        return {"renders": {"seam": render_seam_ok(), "asked": asked}}
    return status


# ── the case (the check's process) ─────────────────────────────────────────

def listeners() -> dict:
    """port -> [process name, pid] for the API's ports, from ss -tlnp: what
    the app's join reads on Linux."""
    out = subprocess.run(["ss", "-tlnp"], capture_output=True, text=True, timeout=10).stdout
    found = {}
    for line in out.splitlines():
        m = re.search(r":(\d+)\s+\S+\s+users:\(\(\"([^\"]+)\",pid=(\d+)", line)
        if m and int(m.group(1)) in API_PORTS:
            found[int(m.group(1))] = [m.group(2), int(m.group(3))]
    return found


class ApiCases:
    """Case A. `start(n, args, origin)` starts stand-in n with those extra
    arguments and returns it (standin_common.Standin); `keysets` the role's
    keyset ids by name ("Default", "WASD")."""

    ORIGIN_A, ORIGIN_B = (10, 318), (650, 318)

    def __init__(self, c, app, start, keysets: dict) -> None:
        self.c, self.app, self.start, self.keysets = c, app, start, keysets
        self.sds: list = []

    def toon(self, wid, st=None) -> dict:
        st = st or self.app.status()
        return next((t for t in st.get("toons", []) if str(t["wid"]) == str(wid)), {})

    def wait_toon(self, wid, test, limit=25.0) -> dict:
        end = time.monotonic() + limit
        t = {}
        while time.monotonic() < end:
            t = self.toon(wid)
            if t and test(t):
                return t
            time.sleep(0.25)
        return t

    def wait_gone(self, wid, limit=15.0) -> bool:
        end = time.monotonic() + limit
        while time.monotonic() < end:
            if str(wid) not in map(str, self.app.status()["windows"]):
                return True
            time.sleep(0.2)
        return False

    def started(self, n, name, laff, beans, origin):
        sd = self.start(n, ["--api", name, "--laff", f"{laff[0]}/{laff[1]}",
                            "--beans", str(beans)], origin)
        self.sds.append(sd)
        return sd

    def stop_all(self) -> None:
        for sd in self.sds:
            if sd.p.poll() is None:
                sd.stop()

    @staticmethod
    def shows(t: dict, name, laff, beans) -> bool:
        return (t.get("name") == name and t.get("laff") == laff[0]
                and t.get("max_laff") == laff[1] and t.get("beans") == beans
                and t.get("species") == "dog" and t.get("dna") == API_DNA)

    @staticmethod
    def brief(t: dict) -> dict:
        return {k: t.get(k) for k in ("name", "laff", "max_laff", "beans", "species", "keyset")}

    # ── the parts ────────────────────────────────────────────────────────
    def run(self) -> None:
        c, app = self.c, self.app
        st = app.status()
        base = [str(w) for w in st["windows"]]
        self.base = base
        wire, renders = st.get("tripwire", {}), st.get("renders", {})
        if not c.ok("[A] nothing can leave the machine: the app role's tripwire is in place and "
                    "its render cache downloads through the check's stub",
                    bool(wire.get("in_place") and wire.get("selftest") and renders.get("seam")),
                    f"tripwire {json.dumps(wire)[:200]}; render seam {renders.get('seam')}"):
            return
        t0 = now()
        a = self.started(4, NAME_A, LAFF_A, BEANS_A, self.ORIGIN_A)
        b = self.started(5, NAME_B, LAFF_B, BEANS_B, self.ORIGIN_B)
        ports = [a.api_port, b.api_port]
        held = listeners()
        c.ok("[A] each stand-in serves the API on its own port of the game's range, and the "
             "process listening there is the stand-in that owns the window, named TTREngine "
             "(what the app's join reads)",
             None not in ports and ports[0] != ports[1]
             and held.get(a.api_port) == ["TTREngine", a.pid]
             and held.get(b.api_port) == ["TTREngine", b.pid],
             f"A port {a.api_port} pid {a.pid}, B port {b.api_port} pid {b.pid}; ss {held}")
        ta = self.wait_toon(a.hwnd, lambda t: t.get("name") == NAME_A)
        tb = self.wait_toon(b.hwnd, lambda t: t.get("name") == NAME_B)
        named = round(now() - t0)
        st = app.status()
        ta, tb = self.toon(a.hwnd, st), self.toon(b.hwnd, st)
        c.ok("[A] names: each window shows its own toon: name, laff, beans and species (from "
             "the DNA) through the PID join",
             self.shows(ta, NAME_A, LAFF_A, BEANS_A) and self.shows(tb, NAME_B, LAFF_B, BEANS_B),
             f"A {self.brief(ta)}; B {self.brief(tb)}; both named {named} ms after the starts")
        others = [self.toon(w, st) for w in base]
        c.ok("[A] names: the windows without the API show no name",
             all(t.get("name") is None for t in others),
             f"{[(w, t.get('name')) for w, t in zip(base, others)]}")
        each = [[r for r in sd.records() if r["k"] == "api-get"] for sd in (a, b)]
        gets = each[0] + each[1]
        c.ok("[A] requests: each stand-in was asked for /all.json, with one token for both (one "
             "app run) and the app's User-Agent, and answered",
             all(each) and {r["path"] for r in gets} == {"/all.json"}
             and {r["code"] for r in gets} == {200} and len({r["auth"] for r in gets}) == 1
             and None not in {r["auth"] for r in gets}
             and {r["ua"] for r in gets} == {"ToonTown MultiTool"},
             f"A {len(each[0])}, B {len(each[1])} requests; paths {sorted({r['path'] for r in gets})}; codes "
             f"{sorted({r['code'] for r in gets})}; tokens {sorted({str(r['auth']) for r in gets})}; "
             f"agents {sorted({str(r['ua']) for r in gets})}")
        end = time.monotonic() + 10
        while time.monotonic() < end and not app.status()["renders"]["asked"]:
            time.sleep(0.25)
        st = app.status()
        asked = st["renders"]["asked"]
        c.ok("[A] requests: the render cache asked the check's stub for the toons' DNA (no "
             "picture of the game is fetched)",
             bool(asked) and {x[1] for x in asked} == {API_DNA},
             f"{len(asked)} asked: {sorted({x[2] for x in asked})[:6]} for "
             f"{sorted({x[1][:8] + '…' for x in asked})}")
        self.reopen(a, b)

    def reopen(self, a, b) -> None:
        c, app = self.c, self.app
        wasd, default = self.keysets["WASD"], self.keysets["Default"]
        app.ask(f"KEYSET {a.hwnd} WASD", "DONE KEYSET")
        t = self.wait_toon(a.hwnd, lambda t: t.get("keyset") == wasd, limit=5)
        c.ok("[A] reopen: WASD is picked on A's window", t.get("keyset") == wasd,
             f"A {self.brief(t)}")
        a.stop()
        gone = self.wait_gone(a.hwnd)
        t0 = now()
        a2 = self.started(6, NAME_A, LAFF_A, BEANS_A, self.ORIGIN_A)
        first = self.wait_toon(a2.hwnd, lambda t: True, limit=10)
        t = self.wait_toon(a2.hwnd, lambda t: t.get("name") == NAME_A)
        named = round(now() - t0)
        t = self.wait_toon(a2.hwnd, lambda t: t.get("keyset") == wasd, limit=3)
        tb = self.toon(b.hwnd)
        # The X server may give the new window the closed one's id: the app
        # must not carry anything over by id. Unnamed, it is a new toon.
        fresh = first.get("keyset") == default if first.get("name") is None else True
        c.ok("[A] reopen: A closed (its window left the app's list) and opened again in a new "
             "process: first seen as a new toon on Default, once named it is back on WASD, and "
             "B never left Default",
             gone and a2.pid != a.pid and fresh and t.get("name") == NAME_A
             and t.get("keyset") == wasd and tb.get("keyset") == default,
             f"old window {a.hwnd} (pid {a.pid}) gone {gone}; new {a2.hwnd} (pid {a2.pid}) first "
             f"seen {self.brief(first)}, named after {named} ms: {self.brief(t)}; "
             f"B {self.brief(tb)}")
        self.rename(a2, wasd, default)
        self.fifth({**{w: None for w in self.base}, str(a2.hwnd): NAME_A, str(b.hwnd): NAME_B})

    def rename(self, sd, wasd, default) -> None:
        c = self.c
        sd.send(f"NAME {NAME_C}")
        t = self.wait_toon(sd.hwnd, lambda t: t.get("name") == NAME_C)
        t = self.wait_toon(sd.hwnd, lambda t: t.get("keyset") == default, limit=3)
        c.ok("[A] rename: a different toon in the same window puts it back on the first keyset",
             t.get("name") == NAME_C and t.get("keyset") == default, f"{self.brief(t)}")
        sd.send("NAME")
        t = self.wait_toon(sd.hwnd, lambda t: t.get("name") is None)
        out = self.brief(t)
        time.sleep(1.0)
        t = self.toon(sd.hwnd)
        c.ok("[A] rename: the name dropping out (no toon in) shows no name and changes no choice",
             out.get("name") is None and t.get("name") is None and t.get("keyset") == default,
             f"{out}; a second later {self.brief(t)}")
        sd.send(f"NAME {NAME_A}")
        t = self.wait_toon(sd.hwnd, lambda t: t.get("name") == NAME_A)
        t = self.wait_toon(sd.hwnd, lambda t: t.get("keyset") == wasd, limit=3)
        c.ok("[A] rename: A's name back in that window brings its WASD back",
             t.get("name") == NAME_A and t.get("keyset") == wasd, f"{self.brief(t)}")

    def fifth(self, own: dict, watch: float = 40.0) -> None:
        """A fifth game window serving the API: the session reads the toons
        of four (MAX_TOONS; which four follows the window list, here by
        screen cell or launch order). Watched over full scans (every port is
        rescanned when the session's windows change, else at most every
        30 s), every name shown must be the window's own game's. `own`:
        window -> the toon its game serves (None: it serves none)."""
        c, app = self.c, self.app
        t0 = now()
        e = self.started(7, NAME_E, (11, 11), 3, (330, 180))
        own = {**own, str(e.hwnd): NAME_E}
        wrong: dict = {}
        end = time.monotonic() + watch
        while time.monotonic() < end:
            for t in app.status().get("toons", []):
                w, name = str(t["wid"]), t.get("name")
                if name is not None and name != own.get(w):
                    wrong.setdefault((w, name), round(now() - t0))
            time.sleep(0.25)
        st = app.status()
        seated = [str(t["wid"]) for t in st.get("toons", [])]
        out = [w for w in own if w in map(str, st["windows"]) and w not in seated]
        c.info("[A] fifth: the five game windows and the session's four",
               f"windows {st['windows']}; the session's toons "
               f"{[(str(t['wid']), t.get('name')) for t in st.get('toons', [])]}; past the "
               f"four: {[(w, own.get(w)) for w in out]}; E {e.hwnd} (port {e.api_port}) "
               f"asked {len([r for r in e.records() if r['k'] == 'api-get'])} times")
        c.ok("[A] fifth: with five game windows, every name the session shows is the window's "
             "own game's (a game past the four does not lend its toon to a window whose API "
             "does not answer)",
             not wrong, f"watched {watch:.0f} s from E's start; wrong: "
             f"{[f'{w} showed {n!r} from {ms} ms' for (w, n), ms in sorted(wrong.items())]}; "
             f"each window's own: {own}")
