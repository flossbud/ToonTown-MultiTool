"""Rendition poses in chooser order, shared with the Qt-free updater reader."""
from typing import Final

POSE_LABELS = {
    "portrait": "Portrait",
    "portrait-delighted": "Delighted",
    "portrait-grin": "Grin",
    "portrait-thinking": "Thinking",
    "portrait-surprise": "Surprised",
    "portrait-sleep": "Sleepy",
    "portrait-fall": "Falling",
    "portrait-birthday": "Birthday",
    "head": "Head",
    "waving": "Waving",
    "crying": "Crying",
    "cake-topper": "Cake topper",
    "laffmeter": "Laff meter",
}

POSE_NAMES: Final = tuple(POSE_LABELS)
FULL_BODY_POSES = frozenset({"waving", "crying", "cake-topper"})
