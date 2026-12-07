"""LogsLogic: what a Logs surface does, apart from how it looks.

Two surfaces share it: LogsCard (the classic window's card) and the toon
Settings sheet's Logs page. The surface supplies the widgets:

    self.model      LogLineModel
    self.proxy      LogFilterProxy over it
    self.pane       LogConsolePane (show_toast, set_empty_text, is_following)
    self.segment    the source picker: currentIndex(), setCurrentIndex() (silent)
    self.search     the filter field: text()
    chips()         the tag keys shown: text(), isChecked()
    _show_chips(tags, active)   rebuild the tag keys; each key's toggled
                                goes to _on_chips_changed
    _refresh_status()           redraw the status line

and may reword what the user is told (the *_text methods).
"""
from __future__ import annotations

from utils.widgets.logs_console.model import LINE_ROLE
from utils.widgets.logs_console.records import format_line, make_line

SCOPES = [("All", "all"), ("Terminal", "raw"), ("Input", "input"), ("TTR API", "api")]


def plural(n: int, noun: str = "line") -> str:
    return f"{n} {noun}{'s' if n != 1 else ''}"


class LogsLogic:
    SCOPES = SCOPES

    # ── wording ─────────────────────────────────────────────────────────
    NOTHING_TO_COPY = "Nothing to copy"
    NOTHING_TO_EXPORT = "Nothing to export"

    def copied_text(self, n: int) -> str:
        return f"Copied {plural(n)} to clipboard"

    def exported_text(self, n: int) -> str:
        return f"Exported {plural(n)} to .log"

    def export_failed_text(self, reason) -> str:
        return f"Export failed: {reason}"

    def cleared_text(self, label: str, scope: str) -> str:
        return "Logs cleared" if scope == "all" else f"{label} cleared"

    def empty_text(self, query: str) -> str:
        return f'No matching lines for "{query}".' if query else "No matching lines."

    # ── the feed ────────────────────────────────────────────────────────
    def append(self, message: str, level: str | None = None) -> None:
        self.model.append(make_line(message, level=level))

    # ── actions ─────────────────────────────────────────────────────────
    def _visible_lines(self) -> list:
        return [self.proxy.index(i, 0).data(LINE_ROLE)
                for i in range(self.proxy.rowCount())]

    def _on_copy(self) -> None:
        from PySide6.QtWidgets import QApplication
        lines = self._visible_lines()
        if not lines:
            self.pane.show_toast(self.NOTHING_TO_COPY)
            return
        QApplication.clipboard().setText(
            "\n".join(format_line(ln) for ln in lines))
        self.pane.show_toast(self.copied_text(len(lines)))

    def _on_export(self) -> None:
        from datetime import date
        from PySide6.QtWidgets import QFileDialog
        lines = self._visible_lines()
        if not lines:
            self.pane.show_toast(self.NOTHING_TO_EXPORT)
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Export logs", f"ttmt-logs-{date.today().isoformat()}.log",
            "Log files (*.log)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("\n".join(format_line(ln) for ln in lines) + "\n")
        except OSError as e:
            # An unhandled exception in a Qt slot is fatal in PySide6 — a
            # read-only dir or full disk must toast, never crash the app.
            self.pane.show_toast(self.export_failed_text(e.strerror or e))
            return
        self.pane.show_toast(self.exported_text(len(lines)))

    def _on_clear(self) -> None:
        idx = self.segment.currentIndex()
        label, scope = self.SCOPES[idx]
        self.model.clear_scope(None if scope == "all" else scope)
        self.pane.show_toast(self.cleared_text(label, scope))
        self._rebuild_chips()
        self._refresh_status()
        self._refresh_empty_state()

    # ── filters ─────────────────────────────────────────────────────────
    def _on_scope_changed(self, idx: int) -> None:
        # setCurrentIndex is silent by contract (no index_changed re-emit),
        # so this sync is safe: it keeps segment.currentIndex() truthful for
        # programmatic scope changes (e.g. tests, _on_clear) that don't go
        # through the real mousePressEvent path.
        self.segment.setCurrentIndex(idx)
        self.proxy.set_scope(self.SCOPES[idx][1])
        self._rebuild_chips()
        self._refresh_status()
        self._refresh_empty_state()

    def _on_query_changed(self, text: str) -> None:
        self.proxy.set_query(text)
        self._refresh_status()
        self._refresh_empty_state()

    def _refresh_empty_state(self) -> None:
        self.pane.set_empty_text(self.empty_text(self.search.text().strip()))
        self.pane.refresh_empty_state()

    def _narrowed(self) -> bool:
        return bool(self.search.text().strip()) or any(
            c.isChecked() for c in self.chips())

    def _scoped_tags(self) -> list[str]:
        scope = self.proxy.scope()
        seen: list[str] = []
        for line in self.model.lines():
            if scope != "all" and line.source != scope:
                continue
            if line.tag and line.tag not in seen:
                seen.append(line.tag)
        return seen

    def _rebuild_chips(self, *_args) -> None:
        scoped = self._scoped_tags()
        if set(scoped) == set(self._chip_tags):
            return
        # Survivors keep their positions; genuinely new tags append at the
        # end. First-seen order of the SESSION, not of the rotating ring
        # buffer — buffer rotation must never reshuffle or rebuild the row.
        alive = set(scoped)
        tags = [t for t in self._chip_tags if t in alive]
        tags += [t for t in scoped if t not in tags]
        active = {c.text() for c in self.chips() if c.isChecked()}
        self._show_chips(tags, active)
        self._chip_tags = tags
        self._on_chips_changed()

    def _on_chips_changed(self, *_args) -> None:
        active = {c.text() for c in self.chips() if c.isChecked()}
        self.proxy.set_active_tags(active)
        self._refresh_status()
        self._refresh_empty_state()

    def _toggle_follow(self) -> None:
        self.pane.set_following(not self.pane.is_following())
