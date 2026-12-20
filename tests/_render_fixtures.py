"""Helpers for tests that need a toon's renders on disk without any network."""
import os
from base64 import b64decode

from PySide6.QtGui import QColor, QImage

# A 1x1 blue PNG, ready to return from a fake HTTP worker without using Qt there.
PNG = b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAACXBIWXMAAA9hAAAP"
    "YQGoP6dpAAAADUlEQVQImWPw6n/+HwAFpwLAbuo73AAAAABJRU5ErkJggg=="
)


def real_png(path: str, colour: str = "#4a8fe7") -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    img = QImage(8, 8, QImage.Format_ARGB32)
    img.fill(QColor(colour))
    assert img.save(path, "PNG"), path


def complete_set(store, game: str, name: str, dna: str, colour: str = "#4a8fe7",
                 poses=None, *, refused=()) -> None:
    """Land every pose for `dna` and promote it to the toon's current set."""
    store.note_dna(game, name, dna)
    for pose in (poses or store.poses):
        if pose in refused:
            store.mark_failed(game, name, dna, pose)
            continue
        real_png(store.path_for(game, name, dna, pose), colour)
        assert store.mark_landed(game, name, dna, pose)
    assert store.promote_if_complete(game, name)
