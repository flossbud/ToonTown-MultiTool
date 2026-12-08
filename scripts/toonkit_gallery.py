"""Render every piece of the toon kit in every state, in both themes.

    python scripts/toonkit_gallery.py OUTDIR [--scales 0.8,1,1.25,1.5]

Writes OUTDIR/x<scale>/<board>-<light|dark>.png, one folder per scale factor
(each rendered in its own process with QT_SCALE_FACTOR set, offscreen). Look
at the lips, the dashed rules and the tilted plates at every scale: straight
edges must be whole device pixels, and nothing may blur.

Boards: keys, controls, rows, plates, sheet, motion.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

DEFAULT_SCALES = "0.8,1,1.25,1.5"


def _parent(argv: list[str]) -> int:
    out = os.path.abspath(argv[1])
    scales = DEFAULT_SCALES
    if "--scales" in argv:
        scales = argv[argv.index("--scales") + 1]
    code = 0
    for scale in scales.split(","):
        env = dict(os.environ, QT_SCALE_FACTOR=scale, QT_QPA_PLATFORM="offscreen",
                   TOONKIT_GALLERY_CHILD="1")
        target = os.path.join(out, f"x{scale}")
        os.makedirs(target, exist_ok=True)
        code |= subprocess.call([sys.executable, os.path.abspath(__file__), target], env=env)
    print(f"gallery written to {out}")
    return code


def _child(out: str) -> int:
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QPainter
    from PySide6.QtWidgets import QApplication, QWidget

    import utils.motion as app_motion
    from utils import toonkit as tk
    from utils.asset_paths import asset_path
    from utils.toonkit import tokens as T

    app = QApplication(sys.argv[:1])
    app_motion._TEST_DURATION_SCALE = 0.0          # every animation lands at once
    tk.fonts.ensure_loaded()

    class Board(QWidget):
        """A sheet-blue (or paper) board with labelled pieces at fixed spots."""

        def __init__(self, width: int, height: int, is_dark: bool, paper: bool = False):
            super().__init__()
            self.is_dark = is_dark
            self.t = tk.tokens(is_dark)
            self.paper = paper
            self.labels: list[tuple[int, int, str]] = []
            self.resize(width, height)
            self.x, self.y, self.line_h = 20, 20, 0

        def paintEvent(self, _e) -> None:
            p = QPainter(self)
            if self.paper:
                p.fillRect(self.rect(), self.t.paper)
            else:
                p.fillRect(self.rect(), self.t.sheet)
                tk.paint.dot_grid(p, QRectF(self.rect()), self.t.dot)
            ink = self.t.tx2 if self.paper else QColor("#ffffff")
            p.setFont(tk.fonts.ui(10.5, 700, 0.08 * 10.5))
            p.setPen(ink)
            for x, y, text in self.labels:
                p.drawText(x, y, text.upper())
            p.end()

        def heading(self, text: str) -> None:
            self.newline()
            self.labels.append((20, self.y + 12, f"— {text}"))
            self.y += 24

        def newline(self) -> None:
            if self.line_h:
                self.y += self.line_h + 28
            self.x, self.line_h = 20, 0

        def put(self, label: str, widget: QWidget, width: int | None = None,
                height: int | None = None) -> QWidget:
            widget.setParent(self)
            hint = widget.sizeHint()
            w = width or hint.width()
            h = height or (widget.heightForWidth(w) if widget.hasHeightForWidth() else hint.height())
            if self.x + w > self.width() - 20:
                self.newline()
            widget.setGeometry(self.x, self.y + 16, w, h)
            widget.show()
            self.labels.append((self.x, self.y + 10, label))
            self.x += max(w, 8 * len(label)) + 22
            self.line_h = max(self.line_h, h + 16)
            return widget

    def shoot(widget: QWidget, name: str, is_dark: bool) -> None:
        widget.show()
        for _ in range(3):
            app.processEvents()
        path = os.path.join(out, f"{name}-{'dark' if is_dark else 'light'}.png")
        widget.grab().save(path)
        widget.hide()

    def hover(key):
        key._hover = 1.0
        return key

    def down(key):
        key._down = 1.0
        return key

    def keys_board(is_dark: bool) -> None:
        tk.FocusRing.pointer_used()
        b = Board(1000, 990, is_dark, paper=True)
        b.heading("soft key, sheet size (34): tones at rest, hover, pressed, on, disabled")
        for tone in ("plain", "primary", "warn", "danger"):
            b.put(tone, tk.SoftKey("Rapid Fire", tone, is_dark=is_dark))
            b.put("hover", hover(tk.SoftKey("Rapid Fire", tone, is_dark=is_dark)))
            b.put("pressed", down(tk.SoftKey("Rapid Fire", tone, is_dark=is_dark)))
            if tone == "plain":
                on = tk.SoftKey("Rapid Fire", is_dark=is_dark)
                on.set_on(True)
                b.put("on", on)
            off = tk.SoftKey("Rapid Fire", tone, is_dark=is_dark)
            off.setEnabled(False)
            b.put("disabled", off)
            b.newline()
        b.heading("action keys (Fredoka), icon keys, the close key")
        b.put("display", tk.SoftKey("Browse", display=True, is_dark=is_dark))
        b.put("danger", tk.SoftKey("Clear", "danger", display=True, is_dark=is_dark))
        b.put("with icon", tk.SoftKey("Copy", icon="copy", is_dark=is_dark))
        for name in ("pencil", "eye", "eye_off", "gear"):
            b.put(name, tk.IconKey(name, is_dark=is_dark))
        on = tk.IconKey("pencil", is_dark=is_dark)
        on.set_on(True)
        b.put("on", on)
        b.put("trash", tk.IconKey("trash", danger_hover=True, is_dark=is_dark))
        b.put("hover", hover(tk.IconKey("trash", danger_hover=True, is_dark=is_dark)))
        b.heading("launcher (30), popup (40), play (50)")
        b.put("launcher", tk.SoftKey("Clear selection", size="launcher", is_dark=is_dark))
        b.put("hover", hover(tk.SoftKey("Accounts", size="launcher", is_dark=is_dark)))
        off = tk.SoftKey("Clear main", size="launcher", is_dark=is_dark)
        off.setEnabled(False)
        b.put("disabled", off)
        b.put("popup", tk.SoftKey("Cancel", size="popup", is_dark=is_dark))
        b.put("popup warn", tk.SoftKey("Enable Keep-Alive", "warn", "popup", is_dark=is_dark))
        b.put("popup primary", tk.SoftKey("OK", "primary", "popup", is_dark=is_dark))
        b.put("popup danger", tk.SoftKey("Clear credentials", "danger", "popup", is_dark=is_dark))
        b.newline()
        b.put("play", tk.SoftKey("Play 2 Toons", "play", "play", icon="play", is_dark=is_dark))
        b.put("hover", hover(tk.SoftKey("Play 2 Toons", "play", "play", icon="play", is_dark=is_dark)))
        b.put("pressed", down(tk.SoftKey("Play 2 Toons", "play", "play", icon="play", is_dark=is_dark)))
        busy = tk.SoftKey("Launching…", "play", "play", is_dark=is_dark)
        busy.set_busy(True)
        b.put("busy", busy)
        off = tk.SoftKey("Select a Toon", "play", "play", icon="play", is_dark=is_dark)
        off.setEnabled(False)
        b.put("disabled", off)
        b.heading("the dashed add key")
        b.put("add", tk.AddKey("New keyset", is_dark=is_dark), width=420)
        add = tk.AddKey("Add account", is_dark=is_dark)
        add._hover = 1.0
        b.put("hover", add, width=420)
        b.heading("the drop key (a pick from a list)")
        drop = tk.DropKey(180, is_dark=is_dark)
        for text in ("(none)", "Flossbud (TTR)", "A much longer account name (CC)"):
            drop.addItem(text, text)
        b.put("unset", drop)
        picked = tk.DropKey(180, is_dark=is_dark)
        picked.addItem("A much longer account name (CC)", 1)
        b.put("long text", picked)
        shoot(b, "keys", is_dark)

        s = Board(1000, 200, is_dark)
        s.heading("on the sheet: nav keys, the close key, a hero key, focus")
        for name, label in (("user", "Accounts"), ("keys", "Keysets"), ("gear", "Settings")):
            key = tk.SoftKey(label, "paper", "nav", is_dark=is_dark)
            key.set_icon(name, T.NAV[{"user": "accounts", "keys": "keysets", "gear": "settings"}[name]])
            s.put(label.lower(), key)
        s.put("pressed", down(tk.SoftKey("Settings", "paper", "nav", is_dark=is_dark)))
        s.put("close", tk.IconKey("x", "paper", width=32, height=30, icon_px=14, is_dark=is_dark))
        s.put("hero", tk.SoftKey("Official TTR launcher", "hero", "launcher", icon="external",
                                 is_dark=is_dark))
        focused = s.put("focus ring", tk.SoftKey("Focused", "paper", "nav", is_dark=is_dark))
        s.show()
        s.activateWindow()
        app.processEvents()
        tk.FocusRing.keyboard_used()
        focused.setFocus(Qt.TabFocusReason)
        shoot(s, "keys-on-sheet", is_dark)

    def controls_board(is_dark: bool) -> None:
        tk.FocusRing.pointer_used()
        b = Board(1000, 900, is_dark, paper=True)
        b.heading("switch: off, on in each accent, disabled, mid-slide")
        b.put("off", tk.Switch(False, is_dark=is_dark))
        for name, color in list(T.CATEGORY.items())[:6] + list(T.FEATURE.items()):
            b.put(name, tk.Switch(True, color, is_dark=is_dark))
        b.newline()
        off = tk.Switch(True, T.CATEGORY["features"], is_dark=is_dark)
        off.setEnabled(False)
        b.put("disabled", off)
        pressed = tk.Switch(False, is_dark=is_dark)
        pressed._pressed = True
        b.put("pressed", pressed)
        from utils.toonkit.switch import SW_ON
        for pos in (0.25, 0.45, 0.7):
            sw = tk.Switch(False, T.CATEGORY["features"], is_dark=is_dark)
            sw._knob = SW_ON.at(pos, T.ease_pop())
            sw._track = pos
            b.put(f"slide {int(pos * 100)} %", sw)
        b.heading("slider (strip opacity)")
        for value in (20, 70, 100):
            b.put(f"{value}", tk.Slider(value, 20, 100, is_dark=is_dark))
        off = tk.Slider(55, 20, 100, is_dark=is_dark)
        off.setEnabled(False)
        b.put("disabled", off)
        b.heading("segmented: one line, wrapping")
        b.put("3 options", tk.Segmented(["Jump", "Open / Close Book", "Move Forward"],
                                        is_dark=is_dark))
        b.put("theme", tk.Segmented(["System", "Light", "Dark"], 2, is_dark=is_dark))
        b.newline()
        b.put("8 options at 440 px", tk.Segmented(
            ["Rapid Fire", "1 sec", "5 sec", "10 sec", "30 sec", "1 min", "3 min", "5 min"], 4,
            is_dark=is_dark), width=440)
        b.heading("option picker")
        b.put("chat handling", tk.OptionPicker([
            ("focused", "Focused toon only", "Chat affects only the toon you are playing"),
            ("all", "All toons", "Mirror chat to every active toon"),
            ("keyset", "Keyset dynamic", "Mirror to toons on the default keyset"),
            ("per_toon", "Per-toon", "Pick the toons one by one"),
        ], "focused", is_dark=is_dark), width=460)
        b.heading("icons")
        from utils.toonkit import icons

        class Icons(QWidget):
            def sizeHint(self):
                from PySide6.QtCore import QSize
                return QSize(34 * len(icons.names()), 30)

            def paintEvent(self, _e):
                p = QPainter(self)
                for i, name in enumerate(icons.names()):
                    icons.paint(p, name, QRectF(i * 34 + 4, 4, 22, 22), tk.tokens(is_dark).ktx)
                p.end()

        b.put("icons.names()", Icons())
        shoot(b, "controls", is_dark)

    def rows_board(is_dark: bool) -> None:
        tk.FocusRing.pointer_used()
        page = tk.Page("Features", "Extras that run while you play. All optional.",
                       is_dark=is_dark)
        row = tk.Row("Keep-Alive", "Presses a key on idle toons so they stay in the game. "
                     "Against TTR and CC ToS, so it is off by default. Use at your own risk.",
                     is_dark=is_dark)
        row.set_control(tk.Switch(False, T.CATEGORY["features"], is_dark=is_dark))
        page.add(row)
        sub = tk.SubRows(is_dark=is_dark)
        action = tk.Row("Action", sub=True, is_dark=is_dark)
        action.set_control(tk.Segmented(["Jump", "Open / Close Book", "Move Forward"],
                                        is_dark=is_dark))
        interval = tk.Row("Interval", sub=True, is_dark=is_dark)
        interval.set_control(tk.Segmented(
            ["Rapid Fire", "1 sec", "5 sec", "10 sec", "30 sec", "1 min", "3 min", "5 min"], 4,
            is_dark=is_dark))
        sub.add(action)
        sub.add(interval)
        sub.set_off(True, animate=False)
        page.add(sub)
        row = tk.Row("Click Sync", "Mirrors your clicks to your other toons. Works when the "
                     "windows have matching proportions.", is_dark=is_dark)
        row.set_control(tk.Switch(True, T.FEATURE["click_sync"], is_dark=is_dark))
        page.add(row)
        row = tk.Row("Ghost Cursors", "Shows each toon’s glove cursor on its own window while "
                     "Click Sync mirrors your mouse there.", is_dark=is_dark)
        row.set_control(tk.Switch(True, T.FEATURE["ghost"], is_dark=is_dark))
        page.add(row)
        sub = tk.SubRows(is_dark=is_dark)
        ghost = tk.Row("Ghost cursors can use card controls", sub=True, is_dark=is_dark)
        ghost.set_control(tk.Switch(True, T.FEATURE["ghost"], is_dark=is_dark))
        sub.add(ghost)
        page.add(sub)
        page.add(tk.SectionHead("Toontown Rewritten",
                                __import__("PySide6.QtGui").QtGui.QPixmap(asset_path("ttr.png")),
                                is_dark=is_dark))
        row = tk.Row("Version", is_dark=is_dark)
        row.set_description("v0.8.0-alpha.2 · up to date", mono=True)
        row.set_control(tk.SoftKey("Check now", display=True, is_dark=is_dark))
        page.add(row)
        page.add(tk.Note("The switch on each site shows or hides its button on every strip.",
                         is_dark=is_dark))

        class Holder(Board):
            pass

        b = Holder(560, 860, is_dark)
        page.setParent(b)
        page.setGeometry(24, 30, 504, 800)
        shoot(b, "rows", is_dark)

    def plates_board(is_dark: bool) -> None:
        b = Board(1000, 790, is_dark, paper=True)
        b.heading("plates: page 26, popup 22, roster 20, a keyset colour, danger")
        b.put("page 26", tk.Plate("Features", is_dark=is_dark))
        b.put("popup 22", tk.Plate("Clear stored credentials?", 22, is_dark=is_dark))
        b.put("roster 20", tk.Plate("Choose your toons", 20, pad=(12, 3, 12, 4), is_dark=is_dark))
        b.put("danger", tk.Plate("Enable Keep-Alive?", 22, tone="danger", is_dark=is_dark))
        b.put("colour", tk.Plate("Keyset", 22, color=T.KEYSET[2], is_dark=is_dark))
        from utils.toonkit.plate import HEAD_BOP, HEAD_POP, PLATE_POP
        b.heading("plate pop at 0, 30, 60, 100 %")
        for pos in (0.02, 0.3, 0.6, 1.0):
            pl = tk.Plate("Features", is_dark=is_dark)
            pl._state = PLATE_POP.at(pos, T.ease_plate())
            pl._opacity = max(0.25, pos)
            b.put(f"{int(pos * 100)} %", pl)
        b.heading("stickers: the four stock heads, the warning; pop and bop frames")
        crops = {1: (138, 0, 235, 341), 2: (141, 0, 230, 339), 3: (42, 0, 428, 389),
                 4: (96, 0, 320, 322)}
        for n, crop in crops.items():
            st = tk.Sticker(is_dark=is_dark)
            st.set_head(asset_path(f"toons/t{n}-head.png"), crop)
            b.put(f"t{n}", st)
        warn = tk.Sticker(is_dark=is_dark)
        warn.set_warning()
        b.put("warning", warn)
        for label, frames, pos in (("pop 40 %", HEAD_POP, 0.4), ("pop 64 %", HEAD_POP, 0.64),
                                   ("bop 28 %", HEAD_BOP, 0.28), ("bop 60 %", HEAD_BOP, 0.6)):
            st = tk.Sticker(is_dark=is_dark)
            st.set_head(asset_path("toons/t1-head.png"), crops[1])
            st._state = frames.at(pos)
            b.put(label, st)
        shoot(b, "plates", is_dark)

        h = Board(1000, 130, is_dark)
        h.heading("on the sheet: hero plate, logo-style plate")
        h.put("hero 28", tk.Plate("Flossbud", 28, tone="hero", is_dark=is_dark))
        shoot(h, "plates-on-sheet", is_dark)

    def sheet_board(is_dark: bool) -> None:
        tk.FocusRing.pointer_used()
        class Window(QWidget):
            def paintEvent(self, _e):
                p = QPainter(self)
                t = tk.tokens(is_dark)
                p.fillRect(self.rect(), t.sheet)
                tk.paint.dot_grid(p, QRectF(self.rect()), t.dot)
                p.end()

        win = Window()
        win.resize(852, 830)
        host = tk.SheetHost(win, is_dark=is_dark)
        frame = tk.SheetFrame("Settings", is_dark=is_dark)
        labels = [("features", "Features"), ("strips", "Float strips"), ("sites", "Sites"),
                  ("games", "Games"), ("app", "App"), ("advanced", "Advanced"),
                  ("logs", "Logs"), ("about", "About")]
        frame.set_tabs([tk.Tab(k, label, T.CATEGORY[k], small=k in ("logs", "about"),
                               gap_before=k == "logs") for k, label in labels])
        page = tk.Page("Features", "Extras that run while you play. All optional.",
                       is_dark=is_dark)
        for title, desc, accent, on in (
                ("Keep-Alive", "Presses a key on idle toons so they stay in the game.",
                 T.CATEGORY["features"], False),
                ("Click Sync", "Mirrors your clicks to your other toons. Works when the "
                 "windows have matching proportions.", T.FEATURE["click_sync"], True),
                ("Ghost Cursors", "Shows each toon’s glove cursor on its own window.",
                 T.FEATURE["ghost"], True)):
            row = tk.Row(title, desc, is_dark=is_dark)
            row.set_control(tk.Switch(on, accent, is_dark=is_dark))
            page.add(row)
        frame.add_page("features", page)
        frame.sticker.set_head(asset_path("toons/t1-head.png"), (138, 0, 235, 341))
        win.show()
        host.open(frame)
        tk.Toast.show_in(win, "Hover hints are off.", is_dark=is_dark)
        shoot(win, "sheet", is_dark)

    def logs_board(is_dark: bool) -> None:
        """The pieces the Logs, Sites and Games pages added."""
        from PySide6.QtGui import QPixmap
        tk.FocusRing.pointer_used()
        b = Board(1000, 760, is_dark, paper=True)
        b.heading("tag key (24): off, hover, on, pressed")
        b.put("off", tk.TagKey("[Input]", T.LOG_TAG["[Input]"], label="Input", is_dark=is_dark))
        b.put("hover", hover(tk.TagKey("[Hotkey]", T.LOG_TAG["[Hotkey]"], label="Hotkey",
                                       is_dark=is_dark)))
        on = tk.TagKey("[Launch]", T.LOG_TAG["[Launch]"], label="Launch", is_dark=is_dark)
        on.set_on(True)
        b.put("on", on)
        b.put("pressed", down(tk.TagKey("[Profile]", T.LOG_TAG["[Profile]"], label="Profile",
                                        is_dark=is_dark)))
        b.put("unknown tag", tk.TagKey("[Mystery]", T.LOG_TAG_FALLBACK, label="Mystery",
                                       is_dark=is_dark))
        b.heading("field, the jump key, emblems")
        b.put("empty", tk.Field("Filter…", mono=True, is_dark=is_dark), width=200)
        typed = tk.Field("Filter…", mono=True, is_dark=is_dark)
        typed.setText("login")
        b.put("typed", typed, width=200)
        b.put("jump", tk.SoftKey("3 new lines", "jump", "jump", icon="arrow_down",
                                 is_dark=is_dark))
        b.put("jump, pressed", down(tk.SoftKey("1 new line", "jump", "jump", icon="arrow_down",
                                               is_dark=is_dark)))
        b.put("emblem", tk.Emblem(QPixmap(asset_path("toonhq.png")), is_dark=is_dark))
        grey = tk.Emblem(QPixmap(asset_path("ttrtracker.png")), is_dark=is_dark)
        grey.set_grey(True)
        b.put("not connected", grey)
        b.heading("the list a drop key opens")
        b.put("picked: 2nd", tk.KeyMenu(["(none)", "Flossbud (TTR)", "Hector Pepperoni (TTR)",
                                         "A much longer account name (CC)"], 1, min_width=180,
                                        is_dark=is_dark))
        other = tk.KeyMenu(["(none)", "Flossbud (TTR)", "Hector Pepperoni (TTR)"], 0,
                           min_width=180, is_dark=is_dark)
        other._hot = 2
        b.put("pointer on the 3rd", other)
        b.heading("rows: a site, an install folder, three keys under a title")
        site = tk.Row("ToonHQ", "Connected as flossbud · toonhq.org", is_dark=is_dark)
        site.set_leading(tk.Emblem(QPixmap(asset_path("toonhq.png")), is_dark=is_dark))
        site.add_control(tk.SoftKey("Disconnect", display=True, is_dark=is_dark))
        site.add_control(tk.Switch(True, T.CATEGORY["sites"], is_dark=is_dark))
        b.put("site", site, width=460)
        folder = tk.Row("Install folder", is_dark=is_dark)
        folder.set_description("~/.var/app/com.toontownrewritten.Launcher/data/ToontownRewritten",
                               "path_ink", mono=True, boxed=True)
        folder.add_control(tk.SoftKey("Browse", display=True, is_dark=is_dark))
        folder.add_control(tk.SoftKey("Auto-detect", display=True, is_dark=is_dark))
        b.put("install folder", folder, width=460)
        b.newline()
        missing = tk.Row("Install folder", is_dark=is_dark)
        missing.set_description("Not found. Click Browse or Auto-detect.", "danger_text")
        missing.add_control(tk.SoftKey("Browse", display=True, is_dark=is_dark))
        b.put("not found", missing, width=460)
        three = tk.Row("External CC log directory (advanced)",
                       "Leave blank for auto-detection. Current: (auto)", is_dark=is_dark)
        for text in ("Browse", "Clear", "Detect"):
            three.add_control(tk.SoftKey(text, display=True, is_dark=is_dark))
        b.put("three keys", three, width=460)
        shoot(b, "logs-sites-games", is_dark)

    def popup_board(is_dark: bool) -> None:
        """The popup card, a list row's number and edit panel, an editor's fields."""
        from PySide6.QtCore import QSize
        P = tk.popup
        tk.FocusRing.pointer_used()
        b = Board(1000, 400, is_dark, paper=True)
        b.heading("number key (34): three, the hidden look")
        for n in (1, 2, 3):
            b.put(str(n), tk.NumKey(n, is_dark=is_dark))
        hid = tk.NumKey(4, is_dark=is_dark)
        hid.set_hidden(True)
        b.put("hidden", hid)
        green = tk.NumKey(5, T.KEYSET[3], is_dark=is_dark)
        b.put("another accent", green)
        b.heading("editor field (38): empty, typed, refused, with an icon key")
        b.put("empty", tk.Field("Username", size="editor", is_dark=is_dark), width=200)
        typed = tk.Field("Username", size="editor", is_dark=is_dark)
        typed.setText("flossbud27")
        b.put("typed", typed, width=200)
        bad = tk.Field("Toon name", size="editor", is_dark=is_dark)
        bad.setText("???")
        bad.set_bad(True)
        b.put("refused", bad, width=200)
        pw = tk.Field("Password", size="editor", is_dark=is_dark)
        pw.setText("hunter2")
        pw.setEchoMode(pw.EchoMode.Password)
        pw.set_trailing("eye", "Show password")
        b.put("icon key", pw, width=200)
        b.heading("edit panel: body, dashed rule, foot text and keys")
        panel = tk.EditPanel(is_dark=is_dark)
        form = QWidget()
        one = tk.Field("Label", size="editor", parent=form, is_dark=is_dark)
        one.setText("Hector Pepperoni")
        two = tk.Field("Username", size="editor", parent=form, is_dark=is_dark)
        two.setText("flossbud27")
        one.setGeometry(0, 0, 210, 38)
        two.setGeometry(222, 0, 210, 38)
        form.setMinimumHeight(38)
        form.sizeHint = lambda: QSize(432, 38)
        panel.set_body(form)
        panel.set_foot_text("Passwords are kept in your system keyring, never in the settings file.")
        panel.add_foot_widget(tk.SoftKey("Cancel", display=True, is_dark=is_dark))
        panel.add_foot_widget(tk.SoftKey("Done", "primary", display=True, is_dark=is_dark))
        b.put("open", panel, width=476, height=panel.height_for(476))
        panel.open()
        shoot(b, "number-field-panel", is_dark)
        b = Board(1000, 760, is_dark)
        b.heading("popup card (460): the warning, a failure with its message, a field")
        warn = tk.PopupCard(
            "Enable Keep-Alive?",
            [P.text("Keep-Alive sends key presses to your toon windows while you are not playing."),
             P.risk("Toontown Rewritten and Corporate Clash both prohibit automation tools "
                    "like this."),
             P.fine("ToonTown MultiTool is provided as-is.")],
            [tk.PopupKey("Cancel", "", default=True),
             tk.PopupKey("Enable Keep-Alive", "ok", "warn")], tone="danger", is_dark=is_dark)
        b.put("danger plate", warn, width=460, height=warn.height_for(460))
        fail = tk.PopupCard(
            "Toontown Rewritten login failed",
            [P.text("Account 1 couldn’t sign in."),
             P.message("No password is saved for flossbud27."),
             P.fine("2 more accounts failed the same way.")],
            [tk.PopupKey("Edit sign-in", "edit"),
             tk.PopupKey("OK", "ok", "primary", default=True)], is_dark=is_dark)
        b.put("message box", fail, width=460, height=fail.height_for(460))
        b.newline()
        code = tk.Field("Code", size="editor", is_dark=is_dark)
        guard = tk.PopupCard(
            "Enter your ToonGuard code",
            [P.text("Hector Pepperoni needs the code from your authenticator to sign in."), code],
            [tk.PopupKey("Cancel", ""), tk.PopupKey("Sign in", "ok", "primary", default=True)],
            is_dark=is_dark)
        b.put("a field in the body", guard, width=460, height=guard.height_for(460))
        danger = tk.PopupCard(
            "Clear stored credentials?",
            [P.text("This deletes every saved password from your system keyring."),
             P.fine("It can’t be undone.")],
            [tk.PopupKey("Cancel", "", default=True),
             tk.PopupKey("Clear credentials", "ok", "danger")], is_dark=is_dark)
        b.put("danger key", danger, width=460, height=danger.height_for(460))
        shoot(b, "popup-card", is_dark)

    def binds_board(is_dark: bool) -> None:
        """Key caps, bind keys and the grip, then a keyset's row and editor."""
        from utils.keymap_manager import KeymapManager
        from utils.widgets.launchpad import keysets_model as model
        from utils.widgets.launchpad.keysets_toon import BindBoard, KeysetRow
        tk.FocusRing.pointer_used()
        b = Board(1000, 760, is_dark, paper=True)
        b.heading("key cap (26): plain, wide, in conflict, shared with another set, dimmed")
        b.put("plain", tk.KeyCap("W", is_dark=is_dark))
        b.put("wide", tk.KeyCap("R Shift", is_dark=is_dark))
        bad = tk.KeyCap("W", is_dark=is_dark)
        bad.set_tone("conflict")
        b.put("conflict", bad)
        shared = tk.KeyCap("G", is_dark=is_dark)
        shared.set_tone("warn")
        b.put("shared", shared)
        dim = tk.KeyCap("NP 8", is_dark=is_dark)
        dim.set_dim(T.CAPS_HIDDEN)
        b.put("hidden set", dim)
        b.put("grip", tk.Grip(True, is_dark=is_dark))
        b.put("no grip", tk.Grip(False, is_dark=is_dark))
        b.heading("bind key (40 + label): idle, hover, listening, conflict, shared, locked")
        b.put("idle", tk.BindKey("Forward", "\u2191", is_dark=is_dark))
        hover = tk.BindKey("Jump", "Space", is_dark=is_dark)
        hover._hover = True
        b.put("hover", hover, width=70)
        listening = tk.BindKey("Book", "Alt", is_dark=is_dark)
        listening._listening = True
        b.put("listening", listening, width=70)
        clash = tk.BindKey("Gags", "W", is_dark=is_dark)
        clash.set_tone("conflict")
        b.put("conflict", clash, width=70)
        warn = tk.BindKey("Tasks", "T", is_dark=is_dark)
        warn.set_tone("warn")
        b.put("shared", warn, width=70)
        locked = tk.BindKey("Map", "Shift", is_dark=is_dark)
        locked.set_locked(True, "Locked")
        b.put("locked", locked, width=70)
        b.heading("a keyset: its row (open, in conflict), its editor; a hidden set's row")
        os.environ["TTMT_CONFIG_DIR"] = tempfile.mkdtemp(prefix="toonkit-gallery-")
        km = KeymapManager()
        km.add_set("ttr", keys={"forward": "w", "left": "a", "reverse": "s", "right": "d",
                                "jump": "w", "gags": "g"})
        hid = km.add_set("ttr", keys={"forward": "KP_8", "left": "KP_4", "reverse": "KP_5",
                                      "right": "KP_6", "jump": "KP_0", "gags": "g"})
        km.set_hidden("ttr", hid, True)
        views = model.views(km, "ttr", lambda g: False)
        b.put("row", KeysetRow(views[1], is_open=True, is_dark=is_dark), width=560)
        panel = tk.EditPanel(T.keyset(2), is_dark=is_dark)
        board = BindBoard(views[1], "ttr", is_dark=is_dark)
        panel.set_body(board)
        panel.set_foot_text("Click a key, then press the new one. Esc cancels.")
        panel.add_foot_widget(tk.SoftKey("Done", display=True, is_dark=is_dark))
        b.put("editor", panel, width=560, height=panel.height_for(560))
        panel.open()
        b.put("hidden", KeysetRow(views[2], is_dark=is_dark), width=560)
        shoot(b, "caps-binds-keyset", is_dark)

    def lists_board(is_dark: bool) -> None:
        b = Board(640, 830, is_dark, paper=True)
        b.heading("meter (the slider's track): none, part, full, bad; an icon to swap ends")
        b.put("0 %", tk.Meter("48 MB", "", 0.0, is_dark=is_dark), width=180)
        b.put("64 %", tk.Meter("Downloading \u00b7 31 of 48 MB", "64%", 0.64, is_dark=is_dark),
              width=220)
        bad = tk.Meter("Paused \u00b7 31 of 48 MB", "", 0.64, is_dark=is_dark)
        bad.set_bad(True)
        b.put("bad", bad, width=180)
        b.newline()
        b.put("100 %", tk.Meter("Downloaded \u00b7 48 MB", "", 1.0, is_dark=is_dark), width=180)
        b.put("swap", tk.IconKey("swap", is_dark=is_dark))
        b.heading("option picker as a one-column list: picked, one that cannot be picked")
        items = [("a", "Bottles \u00b7 Corporate-Clash", "~/Games/bottles/Corporate-Clash"),
                 ("b", "Lutris \u00b7 corporate-clash", "No longer on disk"),
                 ("c", "Steam \u00b7 Proton", "~/.steam/steamapps/common/Corporate Clash")]
        pick = tk.OptionPicker(items, "a", columns=1, is_dark=is_dark)
        pick.set_option_enabled("b", False)
        b.put("list", pick, width=400)
        b.heading("scroll box: a list past its most height scrolls inside, with the thumb")
        many = tk.OptionPicker([(str(i), f"Proton {9 - i}.0", "From Steam") for i in range(8)],
                               "1", columns=1, is_dark=is_dark)
        b.put("scrolls", tk.ScrollBox(many, 200, is_dark=is_dark), width=400)
        shoot(b, "meter-list-scrollbox", is_dark)

    for dark in (False, True):
        lists_board(dark)
        keys_board(dark)
        logs_board(dark)
        popup_board(dark)
        binds_board(dark)
        controls_board(dark)
        rows_board(dark)
        plates_board(dark)
        sheet_board(dark)
    print(f"  x{os.environ.get('QT_SCALE_FACTOR', '1')}: {len(os.listdir(out))} renders,"
          f" device ratio {app.devicePixelRatio():g}")
    return 0


if __name__ == "__main__":
    if os.environ.get("TOONKIT_GALLERY_CHILD") == "1":
        sys.exit(_child(sys.argv[1]))
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    sys.exit(_parent(sys.argv))
