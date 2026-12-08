"""The toon look's kit: every colour, face, painted piece and widget the
redesigned window is built from.

    from utils import toonkit as tk

    t = tk.tokens(is_dark)                      colours; tk.tokens.R_KEY, tk.T.R_KEY: constants
    tk.fonts.display(26, 700)                   Fredoka; ui() Inter; mono()
    tk.paint.slab(p, rect, 12, t.kbg, edge=t.kbd, border=2, lip=3)
    tk.motion.pop(widget, "key", 340, setter)   instant under reduced motion

Widgets (all custom-painted ToonWidgets; apply_theme(is_dark) themes a
widget and everything inside it):

    SoftKey, IconKey, AddKey     keys
    DropKey, KeyMenu             a key that opens a list of choices
    TagKey                       a small on / off key with a colour dot
    Field                        a one-line text input (sizes, a refused edge, an icon key inside)
    NumKey, EditPanel            a list row's number, and the panel that opens under the row
    Emblem                       a round picture with a ring
    Switch, Slider               pills
    Segmented, OptionPicker      pick one
    Plate, Sticker               a page's title label and its toon
    Row, SubRows, SectionHead, Note, RowStack    what a page holds
    Page                         the paper page
    Tab, TabColumn, SheetFrame, SheetHost        the sheet over the launcher
    Toast
    PopupCard, PopupKey, PopupHost, ask(), confirm()   the popup card (see popup.py)

fx.play(widget, key, ms, ...) moves a widget as one picture (scale, slide,
fade, its children with it); see fx.py.

look.register(name) / look.stamp(is_dark) is the start-up proof line.

a11y: what each painted widget tells a screen reader, pushed onto the widget
as its accessible name and description; see a11y.py, also for what is NOT
said (roles, states, actions) and why no Python accessibility factory exists.
"""
from utils.toonkit import a11y, art, fonts, fx, icons, look, motion, paint, popup, tokens  # noqa: F401
from utils.toonkit import tokens as T  # noqa: F401
from utils.toonkit.base import (  # noqa: F401
    FocusRing,
    ToonWidget,
    focus_chain_step,
    mark_focus_host,
)
from utils.toonkit.drop_key import DropKey, KeyMenu  # noqa: F401
from utils.toonkit.edit_panel import EditPanel  # noqa: F401
from utils.toonkit.emblem import Emblem  # noqa: F401
from utils.toonkit.field import Field, FieldKey  # noqa: F401
from utils.toonkit.key_cap import BindKey, Grip, KeyCap  # noqa: F401
from utils.toonkit.num_key import NumKey  # noqa: F401
from utils.toonkit.page import Page, ScrollBox, ScrollThumb  # noqa: F401
from utils.toonkit.plate import Plate, Sticker  # noqa: F401
from utils.toonkit.popup import PopupCard, PopupHost, PopupKey, ask, confirm  # noqa: F401
from utils.toonkit.row import Note, Row, RowStack, SectionHead, SubRows  # noqa: F401
from utils.toonkit.segmented import OptionPicker, Segmented  # noqa: F401
from utils.toonkit.sheet import SheetFrame, SheetHost, Tab, TabColumn  # noqa: F401
from utils.toonkit.soft_key import AddKey, IconKey, SoftKey, TagKey  # noqa: F401
from utils.toonkit.switch import Meter, Slider, Switch  # noqa: F401
from utils.toonkit.toast import Toast  # noqa: F401
from utils.toonkit.tokens import Tokens  # noqa: F401

