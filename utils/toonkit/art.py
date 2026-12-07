"""Whose head a sticker shows: the player's own toons when the app knows
any, the stock heads otherwise.

    heads = art.own_heads(settings_manager)        # [(QImage, crop), ...]
    image, crop = art.head_for(index, heads)       # falls back to stock
    sticker.set_head(image, crop)

Own heads are the Rendition "head" pose of the Toontown Rewritten toons the
app has seen (Corporate Clash has no renders), last played first, cut to
the drawing. Only renders already on disk are used; one that is missing is
asked for and shows on a later open.
"""
from __future__ import annotations

from PySide6.QtCore import QRect
from PySide6.QtGui import QBitmap, QImage, QRegion

from utils.asset_paths import asset_path

HEAD_POSE = "head"
# file under assets/, and the head inside its 512 x 512 canvas (x, y, w, h)
STOCK = (
    ("toons/t1-head.png", (138, 0, 235, 341)),
    ("toons/t2-head.png", (141, 0, 230, 339)),
    ("toons/t3-head.png", (42, 0, 428, 389)),
    ("toons/t4-head.png", (96, 0, 320, 322)),
)
_stock_images: dict = {}


def stock_head(index: int) -> tuple[QImage, tuple[int, int, int, int]]:
    name, crop = STOCK[index % len(STOCK)]
    image = _stock_images.get(name)
    if image is None:
        image = QImage(asset_path(name))
        _stock_images[name] = image
    return image, crop


def trim(image: QImage) -> tuple[int, int, int, int] | None:
    """The box of the drawing inside a transparent canvas, or None when the
    image is empty."""
    if image.isNull() or not image.hasAlphaChannel():
        return None if image.isNull() else (0, 0, image.width(), image.height())
    mask = image.createAlphaMask()
    box: QRect = QRegion(QBitmap.fromImage(mask)).boundingRect()
    if box.isEmpty():
        return None
    return box.x(), box.y(), box.width(), box.height()


def own_heads(settings_manager, limit: int = 8) -> list:
    """[(image, crop)] for the player's own toons, last played first. Empty
    when none is known, none has a render on disk yet, or anything about
    looking fails: the caller then shows stock heads."""
    try:
        from utils.recent_toons import RecentToonsStore
        records = [rec for _aid, rec in RecentToonsStore(settings_manager).all_records()
                   if rec.game == "ttr" and rec.toon_name]
        if not records:
            return []
        records.sort(key=lambda r: getattr(r, "played_at", None) or 0, reverse=True)
        from utils.toon_renders import ToonRenders
        renders = ToonRenders.instance()
        out, seen = [], set()
        for rec in records:
            if rec.toon_name in seen:
                continue
            seen.add(rec.toon_name)
            hit = renders.pixmap_for("ttr", rec.toon_name, HEAD_POSE)
            if hit is None:
                continue
            image = hit[0].toImage()
            crop = trim(image)
            if crop is not None:
                out.append((image, crop))
            if len(out) >= limit:
                break
        return out
    except Exception as e:  # noqa: BLE001 (art must never stop a sheet opening)
        print(f"[Look] own toon heads unavailable: {e!r}")
        return []


def head_for(index: int, own: list | None = None):
    """The head for the `index`-th sticker of a surface."""
    if own:
        return own[index % len(own)]
    return stock_head(index)
