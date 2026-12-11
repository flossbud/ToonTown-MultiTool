"""The chat gate's click prototype (ChatFsmConfig.click_arms / click_burst /
click_unmirror / soft_mods_nowhere): a click in the focused game window as
evidence that a chat line may have opened, for a whisper reply the keyboard
never saw open. Off by default and not wired in the app; these pin what the
prototype decides, for case W's offline replay of the stand-in check's key
streams (scripts/whisper_replay.py).

Run: TTMT_NO_VENV_REEXEC=1 QT_QPA_PLATFORM=offscreen pytest tests/test_chat_fsm_click_prototype.py -v
"""
from __future__ import annotations

from services.chat_fsm import ChatCtx, ChatFsm, ChatFsmConfig, ChatState, KeyClass

WASD = frozenset({"w", "a", "s", "d", "space", "Alt_L", "g", "t", "Delete", "Shift_L"})
ARROWS = frozenset({"Up", "Down", "Left", "Right", "Control_L", "Alt_L", "g", "t",
                    "Shift_L", "Delete"})


def fsm(arms=False, burst=False, unmirror=False, **kw):
    return ChatFsm(ChatFsmConfig(click_arms=arms, click_burst=burst, click_unmirror=unmirror,
                                 **kw))


def ctx(bound=WASD, mode_b=False):
    return ChatCtx(bound_keys=bound, mode_b=mode_b)


def tap(f, key, t, c, dur=0.05):
    d = f.on_keydown(key, t, c)
    f.on_keyup(key, t + dur, c)
    return d


def kinds(f, keys, t, c, gap=0.12):
    out = []
    for k in keys:
        out.append(tap(f, k, t, c).kind)
        t += gap
    return out, t


class TestOffByDefault:
    def test_a_click_changes_nothing_with_both_off(self):
        f, c = ChatFsm(), ctx()
        f.on_click(10.0)
        assert not f.armed(10.1)
        assert tap(f, "h", 10.1, c).kind is KeyClass.TYPING
        assert tap(f, "w", 10.3, c).kind is KeyClass.MOVEMENT
        d = f.on_keydown("Return", 10.5, ctx())
        assert d.kind is KeyClass.CHORD_SEND           # 'h' was typing evidence

    def test_a_bound_only_reply_still_opens_with_both_off(self):
        f, c = ChatFsm(), ctx()
        f.on_click(10.0)
        ks, t = kinds(f, "was", 10.1, c)
        assert ks == [KeyClass.MOVEMENT] * 3
        assert f.on_keydown("Return", t, c).kind is KeyClass.CHORD_OPEN


class TestClickBurst:
    def test_one_unbound_letter_after_a_click_is_a_capture(self):
        f, c = fsm(burst=True), ctx()
        f.on_click(10.0)
        d = tap(f, "h", 10.1, c)
        assert d.kind is KeyClass.SUPPRESS
        assert [(t.new, t.cause) for t in d.transitions] == [
            (ChatState.CAPTURE_SOFT, "click_burst")]
        assert f.state is ChatState.CAPTURE_SOFT

    def test_a_bound_only_reply_is_sent_not_opened(self):
        f, c = fsm(burst=True), ctx()
        f.on_click(10.0)
        ks, t = kinds(f, "was", 10.1, c)
        assert ks == [KeyClass.MOVEMENT] * 3            # burst alone does not hold them back
        assert f.on_keydown("Return", t, c).kind is KeyClass.CHORD_SEND
        assert f.state is ChatState.ROUTE
        assert not f.armed(t + 0.01)                    # the send ends the arm

    def test_chat_by_typing_letter_after_a_click_is_not_mirrored(self):
        f, c = fsm(burst=True), ctx(mode_b=True)
        f.on_click(10.0)
        d = f.on_keydown("h", 10.1, c)
        assert d.kind is KeyClass.SUPPRESS and d.open_key is None
        assert f.state is ChatState.CAPTURE_SOFT

    def test_chat_by_typing_without_a_click_opens_as_before(self):
        f, c = fsm(burst=True), ctx(mode_b=True)
        d = f.on_keydown("h", 10.1, c)
        assert d.kind is KeyClass.CHORD_OPEN and d.open_key == "h"

    def test_backspace_after_a_click_is_a_capture(self):
        f, c = fsm(burst=True), ctx()
        f.on_click(10.0)
        d = f.on_keydown("BackSpace", 10.2, c)
        assert d.kind is KeyClass.SUPPRESS
        assert f.state is ChatState.CAPTURE_SOFT

    def test_the_first_key_after_the_window_is_not_armed(self):
        f, c = fsm(burst=True, click_first=4.0), ctx()
        f.on_click(10.0)
        assert tap(f, "h", 14.2, c).kind is KeyClass.TYPING
        assert f.state is ChatState.ROUTE

    def test_a_click_inside_a_capture_does_nothing(self):
        f, c = fsm(arms=True, burst=True), ctx()
        f.on_keydown("Return", 10.0, c)                 # keyboard open: CAPTURE
        assert f.state is ChatState.CAPTURE
        f.on_click(10.3)
        assert not f.armed(10.4)


class TestClickArms:
    def test_bound_letters_after_a_click_are_held_back(self):
        f, c = fsm(arms=True), ctx()
        f.on_click(10.0)
        ks, t = kinds(f, ["w", "a", "space", "s"], 10.1, c)
        assert ks == [KeyClass.SUPPRESS] * 4

    def test_arrows_and_actions_that_cannot_be_typed_still_route(self):
        f, c = fsm(arms=True), ctx(ARROWS)
        f.on_click(10.0)
        assert tap(f, "Up", 10.1, c).kind is KeyClass.MOVEMENT
        assert tap(f, "Delete", 10.3, c).kind is KeyClass.MOVEMENT
        assert tap(f, "g", 10.5, c).kind is KeyClass.SUPPRESS     # gags is a letter

    def test_a_hold_past_t_demote_ends_the_arm_and_unholds_the_key(self):
        f, c = fsm(arms=True), ctx()
        f.on_click(10.0)
        assert f.on_keydown("w", 10.1, c).kind is KeyClass.SUPPRESS
        assert f.on_tick(10.5, c).disarm is None
        r = f.on_tick(10.86, c)
        assert r.disarm == "demote_hold" and r.unheld == ("w",)
        assert not f.armed(10.87)
        assert f.on_keydown("a", 10.9, c).kind is KeyClass.MOVEMENT

    def test_each_typed_key_extends_the_arm_by_the_gap(self):
        f, c = fsm(arms=True, click_first=4.0, click_gap=2.0), ctx()
        f.on_click(10.0)
        assert tap(f, "w", 13.5, c).kind is KeyClass.SUPPRESS      # inside the first 4 s
        assert tap(f, "a", 15.3, c).kind is KeyClass.SUPPRESS      # 1.8 s after w
        assert tap(f, "s", 17.2, c).kind is KeyClass.SUPPRESS      # 1.9 s after a
        assert tap(f, "d", 19.5, c).kind is KeyClass.MOVEMENT      # 2.3 s: the arm ran out

    def test_arms_alone_keeps_the_open_reading_of_a_bound_only_reply(self):
        f, c = fsm(arms=True), ctx()
        f.on_click(10.0)
        ks, t = kinds(f, "was", 10.1, c)
        assert ks == [KeyClass.SUPPRESS] * 3
        assert f.on_keydown("Return", t, c).kind is KeyClass.CHORD_OPEN

    def test_arms_and_burst_together_send_a_bound_only_reply_and_leak_nothing(self):
        f, c = fsm(arms=True, burst=True), ctx()
        f.on_click(10.0)
        ks, t = kinds(f, "was", 10.1, c)
        assert ks == [KeyClass.SUPPRESS] * 3
        assert f.on_keydown("Return", t, c).kind is KeyClass.CHORD_SEND

    def test_escape_ends_the_arm(self):
        f, c = fsm(arms=True), ctx()
        f.on_click(10.0)
        assert f.on_keydown("Escape", 10.1, c).kind is KeyClass.ESCAPE_CLEAR
        assert tap(f, "w", 10.3, c).kind is KeyClass.MOVEMENT

    def test_a_focus_move_ends_the_arm(self):
        f, c = fsm(arms=True), ctx()
        f.on_click(10.0)
        f.on_focus_change_managed(10.1)
        assert tap(f, "w", 10.2, c).kind is KeyClass.MOVEMENT

    def test_a_bound_shift_under_a_letter_is_a_capital_never_routed(self):
        f, c = fsm(arms=True), ctx()
        f.on_click(10.0)
        assert f.on_keydown("Shift_L", 10.1, c).kind is KeyClass.SUPPRESS
        tap(f, "h", 10.13, c)
        assert f.on_keyup("Shift_L", 10.2, c).late_tap is None

    def test_a_bound_shift_alone_is_a_late_map_tap(self):
        f, c = fsm(arms=True), ctx()
        f.on_click(10.0)
        assert f.on_keydown("Shift_L", 10.1, c).kind is KeyClass.SUPPRESS
        assert f.on_keyup("Shift_L", 10.18, c).late_tap == "Shift_L"

    def test_a_bound_shift_routes_at_once_when_not_armed(self):
        f, c = fsm(arms=True), ctx()
        assert f.on_keydown("Shift_L", 10.1, c).kind is KeyClass.MOVEMENT
        assert f.on_keyup("Shift_L", 10.18, c).late_tap is None

    def test_two_bound_holds_end_the_arm(self):
        f, c = fsm(arms=True), ctx()
        f.on_click(10.0)
        f.on_keydown("w", 10.1, c)
        f.on_keydown("a", 10.15, c)
        r = f.on_tick(10.6, c)
        assert r.disarm == "demote_chord" and set(r.unheld) == {"w", "a"}


class TestClickUnmirror:
    def test_a_click_in_a_keyboard_line_ends_the_mirror(self):
        f, c = fsm(unmirror=True), ctx()
        assert f.on_keydown("Return", 10.0, c).kind is KeyClass.CHORD_OPEN
        assert tap(f, "h", 10.3, c).kind is KeyClass.TYPING        # mirrored
        trs = f.on_click(10.6)
        assert [(t.old, t.new, t.cause) for t in trs] == [
            (ChatState.CAPTURE, ChatState.CAPTURE_SOFT, "click_in_capture")]
        assert tap(f, "t", 10.8, c).kind is KeyClass.SUPPRESS      # no longer mirrored
        assert f.on_keydown("Return", 11.0, c).kind is KeyClass.CHORD_CLOSE

    def test_off_by_default_the_click_changes_nothing_in_a_capture(self):
        f, c = ChatFsm(), ctx()
        f.on_keydown("Return", 10.0, c)
        assert f.on_click(10.3) == ()
        assert f.state is ChatState.CAPTURE
        assert tap(f, "h", 10.5, c).kind is KeyClass.TYPING

    def test_a_click_in_a_soft_capture_changes_nothing(self):
        f = fsm(unmirror=True)
        f.on_click(10.0)
        f.force_capture_soft(10.1)
        assert f.on_click(10.2) == ()
        assert f.state is ChatState.CAPTURE_SOFT


class TestSoftModsNowhere:
    def test_shift_in_a_soft_capture_goes_nowhere(self):
        f, c = ChatFsm(ChatFsmConfig(soft_mods_nowhere=True)), ctx()
        f.force_capture_soft(10.0)
        assert f.on_keydown("Shift_L", 10.1, c).kind is KeyClass.SUPPRESS

    def test_shift_in_a_soft_capture_is_a_modifier_by_default(self):
        f, c = ChatFsm(), ctx()
        f.force_capture_soft(10.0)
        assert f.on_keydown("Shift_L", 10.1, c).kind is KeyClass.MODIFIER

    def test_shift_in_a_mirrored_capture_stays_a_modifier(self):
        f, c = ChatFsm(ChatFsmConfig(soft_mods_nowhere=True)), ctx()
        f.on_keydown("Return", 10.0, c)                 # keyboard open: CAPTURE
        assert f.on_keydown("Shift_L", 10.1, c).kind is KeyClass.MODIFIER


def ticks(f, c, t0, t1, step=0.05):
    out, t = [], t0
    while t <= t1 + 1e-9:
        out.extend(f.on_tick(t, c).transitions)
        t += step
    return out


class TestProvisionalCapture:
    """A capture click_burst made of one letter: click_lapse and
    click_caret_demote (ruling 3: a stray letter after a click must not
    leave an arrows player's other toons standing until the TTL)."""

    def lapse(self):
        return fsm(burst=True, click_lapse=2.0)

    def test_one_letter_then_nothing_lapses_to_route(self):
        f, c = self.lapse(), ctx(ARROWS)
        f.on_click(10.0)
        assert f.on_keydown("x", 10.5, c).kind is KeyClass.SUPPRESS
        f.on_keyup("x", 10.6, c)
        assert ticks(f, c, 10.6, 12.45) == []
        trs = ticks(f, c, 12.5, 12.6)
        assert [(t.old, t.new, t.cause) for t in trs] == [
            (ChatState.CAPTURE_SOFT, ChatState.ROUTE, "click_lapse")]

    def test_an_enter_within_the_ttl_after_the_lapse_is_a_send(self):
        f, c = self.lapse(), ctx(ARROWS)
        f.on_click(10.0)
        tap(f, "x", 10.5, c)
        ticks(f, c, 10.6, 12.6)
        assert f.state is ChatState.ROUTE
        assert f.on_keydown("Return", 20.0, c).kind is KeyClass.CHORD_SEND
        assert f.on_keydown("Return", 20.5, c).kind is KeyClass.CHORD_OPEN

    def test_an_enter_past_the_ttl_after_the_lapse_opens(self):
        f, c = self.lapse(), ctx(ARROWS)
        f.on_click(10.0)
        tap(f, "x", 10.5, c)
        ticks(f, c, 10.6, 12.6)
        assert f.on_keydown("Return", 12.6 + 15.5, c).kind is KeyClass.CHORD_OPEN

    def test_escape_after_the_lapse_ends_the_send_reading(self):
        f, c = self.lapse(), ctx(ARROWS)
        f.on_click(10.0)
        tap(f, "x", 10.5, c)
        ticks(f, c, 10.6, 12.6)
        tap(f, "Escape", 13.0, c)
        assert f.on_keydown("Return", 14.0, c).kind is KeyClass.CHORD_OPEN

    def test_a_second_letter_makes_the_capture_stay(self):
        f, c = self.lapse(), ctx(ARROWS)
        f.on_click(10.0)
        tap(f, "o", 10.5, c)
        tap(f, "k", 11.8, c)                      # a slow typist, 1.3 s a key
        assert ticks(f, c, 11.9, 20.0) == []
        assert f.state is ChatState.CAPTURE_SOFT

    def test_a_backspace_makes_the_capture_stay(self):
        f, c = self.lapse(), ctx(ARROWS)
        f.on_click(10.0)
        tap(f, "x", 10.5, c)
        tap(f, "BackSpace", 11.0, c)
        assert ticks(f, c, 11.1, 14.0) == []

    def test_a_burst_capture_never_lapses(self):
        f, c = self.lapse(), ctx(ARROWS)
        tap(f, "h", 10.0, c)
        tap(f, "i", 10.1, c)                      # the burst, no click
        assert f.state is ChatState.CAPTURE_SOFT
        assert ticks(f, c, 10.2, 14.0) == []

    def test_held_up_waits_for_the_lapse(self):
        f, c = self.lapse(), ctx(ARROWS)
        f.on_click(10.0)
        tap(f, "x", 10.5, c)
        assert f.on_keydown("Up", 11.0, c).kind is KeyClass.SUPPRESS
        trs = ticks(f, c, 11.0, 12.6)
        assert [t.cause for t in trs] == ["click_lapse"]

    def caret(self):
        return fsm(burst=True, click_caret_demote=True)

    def test_a_caret_key_held_demotes_a_one_letter_capture(self):
        f, c = self.caret(), ctx(ARROWS)
        f.on_click(10.0)
        tap(f, "x", 10.5, c)
        f.on_keydown("Up", 11.0, c)
        assert ticks(f, c, 11.0, 11.7) == []
        trs = ticks(f, c, 11.75, 11.8)
        assert [(t.new, t.cause) for t in trs] == [(ChatState.GRACE, "demote_caret")]

    def test_a_caret_key_held_after_two_letters_edits(self):
        f, c = self.caret(), ctx(ARROWS)
        f.on_click(10.0)
        tap(f, "o", 10.5, c)
        tap(f, "k", 10.7, c)
        f.on_keydown("Left", 11.0, c)
        assert ticks(f, c, 11.0, 13.0) == []
        assert f.state is ChatState.CAPTURE_SOFT

    def test_off_by_default_held_up_never_demotes(self):
        f, c = fsm(burst=True), ctx(ARROWS)
        f.on_click(10.0)
        tap(f, "x", 10.5, c)
        f.on_keydown("Up", 11.0, c)
        assert ticks(f, c, 11.0, 20.0) == []
        assert f.state is ChatState.CAPTURE_SOFT


class TestUpDownDemote:
    """click_updown_demote (ruling P2): in ANY capture, Up or Down held
    t_demote ends it when the focused toon walks with it (ChatCtx.
    focused_moves). An arrows toon in a game whose own keys are WASD cannot
    move in a capture at all, so a capture left behind by a reply stood
    until the TTL. Left and Right stay caret keys."""

    MOVES = frozenset({"Up", "Down"})

    def c(self, moves=MOVES):
        return ChatCtx(bound_keys=ARROWS | WASD, focused_moves=moves)

    def opened(self, f, c):
        assert f.on_keydown("Return", 10.0, c).kind is KeyClass.CHORD_OPEN
        f.on_keyup("Return", 10.05, c)
        for i, k in enumerate("sad"):
            tap(f, k, 10.2 + 0.1 * i, c)
        assert f.state is ChatState.CAPTURE

    def test_a_held_up_ends_a_keyboard_opened_capture(self):
        f, c = fsm(click_updown_demote=True), self.c()
        self.opened(f, c)
        f.on_keydown("Up", 11.0, c)
        assert ticks(f, c, 11.0, 11.7) == []
        trs = ticks(f, c, 11.75, 11.8)
        assert [(t.old, t.new, t.cause) for t in trs] == [
            (ChatState.CAPTURE, ChatState.GRACE, "demote_updown")]

    def test_a_held_down_ends_a_soft_capture(self):
        f, c = fsm(burst=True, click_updown_demote=True), self.c()
        f.on_click(10.0)
        tap(f, "o", 10.5, c)
        tap(f, "k", 10.6, c)                      # two letters: not provisional
        assert f.state is ChatState.CAPTURE_SOFT
        f.on_keydown("Down", 11.0, c)
        trs = ticks(f, c, 11.0, 11.8)
        assert [(t.new, t.cause) for t in trs] == [(ChatState.GRACE, "demote_updown")]

    def test_a_short_up_is_the_line_s_own(self):
        f, c = fsm(click_updown_demote=True), self.c()
        self.opened(f, c)
        f.on_keydown("Up", 11.0, c)
        f.on_keyup("Up", 11.5, c)
        assert ticks(f, c, 11.0, 13.0) == []
        assert f.state is ChatState.CAPTURE

    def test_left_and_right_stay_caret_keys(self):
        f, c = fsm(click_updown_demote=True), self.c(frozenset({"Up", "Down", "Left"}))
        self.opened(f, c)
        f.on_keydown("Left", 11.0, c)
        assert ticks(f, c, 11.0, 14.0) == []
        assert f.state is ChatState.CAPTURE

    def test_not_when_the_focused_toon_does_not_walk_with_it(self):
        f, c = fsm(click_updown_demote=True), self.c(frozenset())
        self.opened(f, c)
        f.on_keydown("Up", 11.0, c)
        assert ticks(f, c, 11.0, 14.0) == []

    def test_off_without_the_flag(self):
        f, c = fsm(), self.c()
        self.opened(f, c)
        f.on_keydown("Up", 11.0, c)
        assert ticks(f, c, 11.0, 14.0) == []
        assert f.state is ChatState.CAPTURE
