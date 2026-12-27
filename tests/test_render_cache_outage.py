# tests/test_render_cache_outage.py
"""End to end, offline: a stalled origin must not blank a toon we have already
rendered, and a brand-new toon must complete on recovery without a restart."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("TTMT_NO_VENV_REEXEC", "1")

from concurrent.futures import Future

import pytest
from PySide6.QtGui import QColor

from tests._render_fixtures import RetryClock, complete_set, real_png
from utils.widget_text import tooltip_words
from utils.recent_toons import RecentToonsStore
from utils.rendition_poses import DownloadError
from utils.render_prefetcher import RenderPrefetcher
from utils.toon_render_store import AccountToon, ToonRenderStore
from utils.toon_renders import PREVIOUS_LOOK_TOOLTIP, ToonRenders
from utils.widgets.grandstand.model import CARD_POSE, RosterEntry
from utils.widgets.grandstand.roster_card import RosterCard


class _Immediate:
    def submit(self, fn, *a):
        f = Future()
        try:
            f.set_result(fn(*a))
        except Exception as exc:                        # noqa: BLE001
            f.set_exception(exc)
        return f


class _Origin:
    """Scripted rendition server: stalled until `.recover()`."""
    def __init__(self, tmp_path):
        self.stalled = True
        self.tmp = tmp_path
        self.calls = 0
        self.asked = []                      # every (dna, pose) the client requested
    def __call__(self, dna, pose):
        self.calls += 1
        self.asked.append((dna, pose))
        if self.stalled:
            raise DownloadError("server", 524, "origin timeout")
        p = str(self.tmp / f"origin-{dna}-{pose}.png")
        real_png(p, "#00ff00")
        return open(p, "rb").read()
    def recover(self):
        self.stalled = False


class _Settings:
    def __init__(self):
        self.d = {}
    def get(self, k, default=None):
        return self.d.get(k, default)
    def set(self, k, v):
        self.d[k] = v


def _pixel(pixmap):
    return pixmap.toImage().pixelColor(0, 0)


def _entry(name, dna):
    return RosterEntry(account_id=name.lower(), game="ttr", label=name, username=name,
                       toon_name=name, species="dog", dna=dna, accent="#4a8fe7",
                       footer="Primary", portrait_mode="render", state="idle",
                       message="", raw_error="")


@pytest.fixture
def world(qapp, tmp_path):
    store = ToonRenderStore(str(tmp_path / "renders"))
    origin = _Origin(tmp_path)
    # One in flight: with a synchronous executor, N in flight means N extra
    # attempts land before the breaker's third failure is delivered.
    pf = RenderPrefetcher(store, downloader=origin, executor=_Immediate(), max_in_flight=1)
    facade = ToonRenders(store, pf)
    ToonRenders.install_for_tests(facade)
    yield facade, store, pf, origin
    ToonRenders.install_for_tests(None)


def _drain(qapp, pf, rounds=40):
    for _ in range(rounds):
        qapp.processEvents()
        if pf.pending_count == 0 and pf.in_flight_count == 0:
            break


def test_a_known_toon_keeps_its_previous_look_through_an_outage(world, qapp, monkeypatch):
    clock = RetryClock(monkeypatch)
    facade, store, pf, origin = world
    owner = AccountToon("Hiro", "hiro")
    complete_set(store, "ttr", owner, "74000009", "#ff0000")
    facade.discovered("ttr", "Hiro", "7400000a", account_id="hiro")          # 13 downloads, all 524
    _drain(qapp, pf)
    clock.until_open(pf, qapp)
    assert pf.breaker_open is True
    card = RosterCard()
    card.set_entry(_entry("Hiro", "7400000a"))
    assert card.portrait_pixmap() is not None               # NOT a silhouette
    assert card.portrait_tier() == "previous"
    assert tooltip_words(card) == PREVIOUS_LOOK_TOOLTIP
    origin.recover()
    clock.tick(pf)
    _drain(qapp, pf)
    assert pf.breaker_open is False
    assert store.current_dna("ttr", owner) == "7400000a"
    assert card.portrait_tier() == "current"                # swapped in, no restart
    assert card.toolTip() == ""


@pytest.mark.parametrize("alternate", ["crying", "portrait", None])
def test_a_refused_pose_keeps_the_current_outfit_and_frames_the_pose_shown(world, alternate):
    from dataclasses import replace
    from utils.widgets.grandstand.crew_lineup import BUST, STANDING
    from utils.widgets.grandstand.model import lineup_entries
    from utils.widgets.grandstand.roster_card import art_frame
    from utils.widgets.grandstand.toon.hero import ToonCrewLineup

    facade, store, pf, origin = world
    owner = AccountToon("Hiro", "hiro")
    complete_set(store, "ttr", owner, "74000009", "#ff0000")
    dna = "7400000a"
    refused = {"waving"} if alternate == "crying" else {"waving", "crying", "cake-topper"}
    complete_set(store, "ttr", owner, dna, "#00ff00", refused=refused)
    if alternate is None:
        for pose in set(store.poses) - refused:
            os.remove(store.path_for("ttr", owner, dna, pose))
    entry = replace(_entry("Hiro", dna), pose="waving")
    card, crew = RosterCard(), ToonCrewLineup()
    card.set_entry(entry)
    crew.set_entries(lineup_entries([entry], [entry.account_id], saved_pose=True))
    slot = crew.slot_for(entry.account_id)
    assert slot.pose == card.requested_pose() == "waving"
    hint = "This pose isn't available for this outfit."
    if alternate:
        assert card.portrait_tier() == "current"
        assert _pixel(card.portrait_pixmap()) == _pixel(slot.pixmap) == QColor("#00ff00")
        assert card.art_frame() == art_frame(card._layout.art, alternate, entry.species)
        assert slot.size == (BUST if alternate == "portrait" else STANDING)
        hint += f" Showing {alternate.title()}."
    else:
        assert card.portrait_pixmap() is slot.pixmap is None
    assert tooltip_words(card) == hint
    assert pf.pending_count == pf.in_flight_count == origin.calls == 0

    # An exact render returning later takes its place without editing the selection.
    real_png(store.path_for("ttr", owner, dna, "waving"), "#0000ff")
    assert store.mark_landed("ttr", owner, dna, "waving")
    facade.render_landed.emit("ttr", "Hiro", "waving")
    assert _pixel(card.portrait_pixmap()) == _pixel(slot.pixmap) == QColor("#0000ff")
    assert slot.size == STANDING and not tooltip_words(card)


@pytest.mark.parametrize("status", [403, 408, 429, 503])
def test_a_temporary_http_error_keeps_the_pose_selectable_until_repair(
        world, qapp, monkeypatch, status):
    clock = RetryClock(monkeypatch)
    import urllib.error
    from utils.rendition_poses import download_pose
    from utils.widgets.toon_customization_sections import _PoseSection

    facade, store, pf, origin = world
    name, dna = "Flossbud", "74000002"
    complete_set(store, "ttr", name, "74000001", "#ff0000")
    complete_set(store, "ttr", name, dna, "#00ff00")
    os.remove(store.path_for("ttr", name, dna, "portrait"))

    def busy(req, timeout, context):
        raise urllib.error.HTTPError(req.full_url, status, "busy", {}, None)

    monkeypatch.setattr(pf, "_download", lambda d, p: download_pose(d, p, opener=busy))
    pf.sweep([("ttr", name, dna)])
    _drain(qapp, pf)
    clock.until_open(pf, qapp)
    assert pf.breaker_open and pf.pending_count == 1
    assert store.missing_poses("ttr", name, dna) == ["portrait"]
    hit = facade.portrait_for("ttr", name, "portrait")
    assert not hit.refused and hit.hint == PREVIOUS_LOOK_TOOLTIP
    section = _PoseSection("ttr", name, dna, "portrait")
    portrait = next(t for t in section.tiles() if t.pose == "portrait")
    assert portrait.isEnabled() and _pixel(portrait._pixmap) == QColor("#ff0000")

    origin.recover()
    monkeypatch.setattr(pf, "_download", origin)
    clock.tick(pf)
    _drain(qapp, pf)
    assert not pf.breaker_open and origin.asked == [(dna, "portrait")]
    assert _pixel(portrait._pixmap) == QColor("#00ff00")
    assert not facade.portrait_for("ttr", name, "portrait").hint


def test_a_repaired_substitute_replaces_the_silhouette_for_a_refused_pose(world, qapp):
    from dataclasses import replace
    from utils.widgets.grandstand.model import lineup_entries
    from utils.widgets.grandstand.toon.hero import ToonCrewLineup

    _, store, pf, origin = world
    name, dna = "Flossbud", "7400000a"
    owner = AccountToon(name, name.lower())
    complete_set(store, "ttr", owner, "74000009", "#ff0000")
    complete_set(store, "ttr", owner, dna, refused=set(store.poses) - {"head"})
    os.remove(store.path_for("ttr", owner, dna, "head"))
    entry = replace(_entry(name, dna), pose="waving")
    card, crew = RosterCard(), ToonCrewLineup()
    card.set_entry(entry)
    crew.set_entries(lineup_entries([entry], [entry.account_id], saved_pose=True))
    slot = crew.slot_for(entry.account_id)
    assert card.portrait_pixmap() is slot.pixmap is None
    origin.recover()
    pf.sweep([("ttr", owner, dna)])
    _drain(qapp, pf)
    assert origin.asked == [(dna, "head")]
    assert tooltip_words(card) == "This pose isn't available for this outfit. Showing Head."
    assert _pixel(card.portrait_pixmap()) == _pixel(slot.pixmap) == QColor("#00ff00")


def test_a_never_seen_toon_shows_a_silhouette_then_completes_on_recovery(world, qapp, monkeypatch):
    clock = RetryClock(monkeypatch)
    facade, store, pf, origin = world
    facade.discovered("ttr", "Blue Cat", "7400000b", account_id="blue cat")
    _drain(qapp, pf)
    clock.until_open(pf, qapp)
    assert pf.breaker_open is True
    calls_before = origin.calls
    card = RosterCard()
    card.set_entry(_entry("Blue Cat", "7400000b"))
    # Mounting the card prioritises its pose without bypassing the pause.
    _drain(qapp, pf)
    assert origin.calls == calls_before
    assert card.portrait_pixmap() is None                   # nothing ever rendered
    origin.recover()
    clock.tick(pf)
    _drain(qapp, pf)
    assert card.portrait_pixmap() is not None
    assert card.portrait_tier() == "current"


def test_the_breaker_stops_the_hammering(world, qapp):
    facade, store, pf, origin = world
    for name in ("A", "B", "C", "D"):
        facade.discovered("ttr", name, f"7400000{name}")
    _drain(qapp, pf)
    # 4 toons x 13 poses = 52 wanted. Only BREAKER_THRESHOLD attempts were
    # made before the breaker opened, and nothing was dropped: each outfit's
    # canary is queued, the other 48 poses wait on those canaries.
    from utils.render_prefetcher import BREAKER_THRESHOLD
    assert pf.breaker_open is True
    assert origin.calls == BREAKER_THRESHOLD
    assert pf.pending_count == 4
    assert len(pf._canaries) == 4


def test_the_day_of_2026_09_21_a_partial_flat_cache_and_a_cold_origin(world, qapp, tmp_path, monkeypatch):
    """The user's exact first run. The legacy flat cache holds only the poses
    the old surfaces ever asked for -- head and portrait -- for the toon's live
    outfit, and the origin answers nothing. import_once copies the two files;
    the set is a candidate (2 of 13). The card must paint the head that is on
    disk, not a silhouette, keep painting it through the outage, and swap to
    "current" once the origin recovers -- all without a restart."""
    clock = RetryClock(monkeypatch)
    facade, store, pf, origin = world
    flat = tmp_path / "flat"
    for pose in ("head", "portrait"):
        real_png(str(flat / f"7400000c__{pose}__512.png"), "#ff0000")
    sm = _Settings()
    owner = AccountToon("Hiro", "hiro")
    RecentToonsStore(sm).record("hiro", "Hiro", "ttr", "7400000c")
    assert facade.import_once(sm, str(flat)) == 2
    assert store.current_dna("ttr", owner) is None         # 2/13: not promoted
    assert store.candidate_dna("ttr", owner) == "7400000c"
    on_disk = tmp_path / "renders" / "toons" / "ttr" / f"hiro_{owner.key}" / "7400000c" / "head.png"
    assert on_disk.is_file()                                # what the user saw sitting there

    card = RosterCard()
    card.set_entry(_entry("Hiro", "7400000c"))
    assert card.portrait_pixmap() is not None               # head.png is on disk: paint it
    assert _pixel(card.portrait_pixmap()) == QColor("#ff0000")   # the toon's own head
    assert card.portrait_tier() == "candidate"
    assert card.toolTip() == ""                             # no previous look to speak of

    facade.sweep_remembered(sm)                             # the other 11: every one a 524
    _drain(qapp, pf)
    assert pf.breaker_open is True
    assert card.portrait_pixmap() is not None               # still painting through the outage
    assert card.portrait_tier() == "candidate"

    origin.recover()
    clock.tick(pf)
    _drain(qapp, pf)
    assert pf.breaker_open is False
    assert store.current_dna("ttr", owner) == "7400000c"
    assert card.portrait_tier() == "current"
    assert card.toolTip() == ""
    # The origin was asked only for the eleven poses the import could not
    # supply; the imported head is the one still painted.
    assert {p for _, p in origin.asked} == set(store.poses) - {"head", "portrait"}
    assert _pixel(card.portrait_pixmap()) == QColor("#ff0000")


def test_switching_to_a_cached_look_updates_the_card_lineup_and_strip_together(world, qapp):
    from types import SimpleNamespace
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from utils.strips.portraits import PortraitProvider
    from utils.widgets.grandstand.party import LaunchParty
    from utils.widgets.grandstand.view import GrandstandView

    facade, store, pf, origin = world
    name, old, live = "Flossbud", "74000001", "74000002"
    owner = AccountToon(name, name.lower())
    complete_set(store, "ttr", owner, live, "#00ff00")
    complete_set(store, "ttr", owner, old, "#ff0000")
    entry = _entry(name, old)
    view = GrandstandView(LaunchParty(_Settings()), toon=True)
    view.set_accounts("ttr", [entry])
    card = view.shelf.card_for(entry.account_id)
    crew = view.hero.crew_area
    QTest.mouseClick(card, Qt.LeftButton)
    assert _pixel(card.portrait_pixmap()) == QColor("#ff0000")
    assert _pixel(crew.slot_for(entry.account_id).pixmap) == QColor("#ff0000")

    changes = []
    pf.set_promoted.connect(lambda g, n: changes.append((g, n)))
    facade.discovered("ttr", name, live, account_id=entry.account_id)
    qapp.processEvents()
    strip = PortraitProvider(renders=facade)
    toon = SimpleNamespace(game="ttr", name=name, dna=live)

    def colours():
        pictures = strip.pixmap(toon), crew.slot_for(entry.account_id).pixmap, card.portrait_pixmap()
        return [_pixel(pm).name() for pm in pictures]

    before = colours()
    QTest.mouseClick(card, Qt.LeftButton)
    assert crew.slot_for(entry.account_id) is None
    QTest.mouseClick(card, Qt.LeftButton)
    after = colours()
    assert (before, after) == (["#00ff00"] * 3, ["#00ff00"] * 3)
    facade.discovered("ttr", name, live, account_id=entry.account_id)
    assert changes == [("ttr", name)]
    assert origin.calls == 0
    view.deleteLater()
