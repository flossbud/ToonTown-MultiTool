"""What one strip shows. A plain value: the widget paints it and nothing else."""
from __future__ import annotations

from dataclasses import dataclass, field, replace

from PySide6.QtGui import QPixmap


@dataclass(frozen=True)
class WebEmblem:
    """One web panel button: a site id (utils/webpanels/sites.py), its look
    on this strip (utils/webpanels/state.py B_*), the Open ring while the
    docked window hangs under it, and grey while the site is not connected."""
    site: str
    state: str = "ready"
    open: bool = False
    grey: bool = False


@dataclass(frozen=True)
class StripModel:
    name: str = ""
    accent: str = "#4a8fe7"
    game: str = "ttr"
    species: str | None = None          # silhouette fallback for the portrait
    portrait: QPixmap | None = field(default=None, compare=False)
    # The saved framing of that portrait: zoom, offset x, offset y (fractions
    # of the circle), rotation in degrees.
    portrait_frame: tuple = (1.0, 0.0, 0.0, 0.0)
    enabled: bool = True
    running: bool = True                # broadcast service; stopped dims like disabled
    keep_alive: bool | None = True      # None: feature off app-wide, block omitted
    click_sync: bool | None = True      # None: feature off or unsupported, block omitted
    click_sync_state: str = ""          # session's off | armed | active | error
    click_sync_error: str = ""          # why, when the state is "error"
    # Instant action (TTR only): the toon's Perform Action key goes out as a
    # tap. None: block omitted (a Corporate Clash toon, or a strip built
    # without it). The note is the focused-window caveat for its tooltip,
    # empty where the focused toon taps too.
    instant_action: bool | None = None
    instant_action_note: str = ""
    keysets: tuple[int, ...] = (1, 2, 3)   # visible keyset numbers, ascending
    active: int = 1                     # the toon's keyset (kept under passthru)
    # Passthru: no keyset lit. The toon moves only on its own keys, in its
    # own window; clicking a keyset puts it back on one.
    passthru: bool = False
    show_add: bool = True               # False at the maximum with none hidden
    hidden_sets: bool = False           # dot on the + when sets are hidden
    home: bool = False                  # toon 1's strip carries the home block
    home_open: bool = False
    # The web panel group, in strip order; empty: no group, no separator.
    # App-level, like the home block: it never dims with the toon.
    web: tuple[WebEmblem, ...] = ()

    @property
    def click_sync_lit(self) -> bool:
        """Lit while on and working. On but in error is drawn unlit with a
        warning dot."""
        return bool(self.click_sync) and self.click_sync_state != "error"

    @property
    def click_sync_failed(self) -> bool:
        return bool(self.click_sync) and self.click_sync_state == "error"

    @property
    def lit_keyset(self) -> int:
        """The keyset drawn lit: the active one, none (0) on passthru."""
        return 0 if self.passthru else self.active

    @property
    def dimmed(self) -> bool:
        """Identity, tools and keysets dim; Enable never does."""
        return not (self.enabled and self.running)

    def with_(self, **changes) -> "StripModel":
        return replace(self, **changes)
