#!/usr/bin/env python
# coding:utf-8
# Purpose: SMIL timing semantics - reconstruct the time line from the
# generated begin/end expressions and assert the activity state at the
# critical moments, instead of only checking that the XML attributes exist.
#
# The scenario under test combines, on one element:
#   * an event triggered begin ("btn.click") and an offset trigger relative
#     to the end of another animation ("#base.begin+2s");
#   * a repeat constraint expressed both with repeatCount and repeatDur;
#   * fill="freeze".
#
# The helpers below implement the subset of the SMIL timing model needed to
# evaluate the generated expressions: clock values, semicolon separated
# begin-value lists, event/syncbase/repeat values, the repeatCount vs
# repeatDur cutoff conflict and the frozen fill behaviour.

import re
import unittest

from svgwrite.animate import Animate, Set
from svgwrite.container import Group
from svgwrite.data.svgparser import is_valid_animation_timing


# ---------------------------------------------------------------------------
# Timeline reconstruction from the *generated* time expressions
# ---------------------------------------------------------------------------

_CLOCK_RE = re.compile(
    r"(?:(?P<h>\d+):)?(?:(?P<m>\d+):)?(?P<s>\d+(?:\.\d+)?)(?P<unit>h|min|s|ms)?$"
)
_EVENT_NAMES = (
    "focusin", "focusout", "activate", "click", "mousedown", "mouseup",
    "mouseover", "mousemove", "mouseout", "SVGLoad", "beginEvent",
    "endEvent", "repeatEvent",
)
_SYNCBASE_RE = re.compile(
    r"^(?P<id>#?[-_a-zA-Z0-9]+)\.(?P<marker>begin|end|repeat)"
    r"(?:\((?P<index>\d+)\))?(?P<rest>.*)$"
)
_OFFSET_RE = re.compile(r"^(?P<sign>[+-])(?P<clock>.+)$")


def clock_to_seconds(token):
    """Parse one SMIL clock value (timecount / partial / full clock) to s."""
    match = _CLOCK_RE.match(token.strip())
    if not match:
        raise ValueError("not a clock value: %r" % token)
    h, m, s, unit = match.group("h", "m", "s", "unit")
    value = float(s)
    if h is not None:                      # hh:mm:ss(.f) or mm:ss(.f)
        return int(h) * 3600 + int(m) * 60 + value
    if m is not None:                      # mm:ss(.f)
        return int(m) * 60 + value
    if unit == "h":
        return value * 3600
    if unit == "min":
        return value * 60
    if unit == "ms":
        return value / 1000.0
    return value                           # bare number or seconds


def _split_offset(suffix):
    """Return the signed offset in seconds carried by a timing value."""
    if not suffix:
        return 0.0
    match = _OFFSET_RE.match(suffix)
    if not match:
        raise ValueError("bad offset suffix: %r" % suffix)
    seconds = clock_to_seconds(match.group("clock"))
    return seconds if match.group("sign") == "+" else -seconds


class Timeline(object):
    """Resolved state of the document clock.

    External (event / syncbase) occurrences are registered explicitly so the
    generated expressions can be evaluated deterministically.
    """

    def __init__(self):
        self._events = {}      # (element_id, event_name) -> seconds
        self._element_begins = {}
        self._element_ends = {}

    # -- occurrences recorded "on the running document" --------------------
    def event(self, element_id, name, at):
        self._events[(element_id, name)] = float(at)
        return self

    def element_begin(self, element_id, at):
        self._element_begins[element_id] = float(at)
        return self

    def element_end(self, element_id, at):
        self._element_ends[element_id] = float(at)
        return self

    # -- expression resolution ---------------------------------------------
    def resolve_value(self, expression):
        """Resolve one begin/end value to a concrete time in seconds.

        ``indefinite`` resolves to ``None`` (it can never occur on its own in
        the deterministic document clock used here).
        """
        expression = expression.strip()
        if expression == "indefinite":
            return None

        sb = _SYNCBASE_RE.match(expression)
        if sb:
            element_id = sb.group("id").lstrip("#")
            marker, rest = sb.group("marker"), sb.group("rest")
            offset = _split_offset(rest)
            if marker == "begin":
                base = self._element_begins[element_id]
            elif marker == "end":
                base = self._element_ends[element_id]
            else:
                # repeat(n): the nth iteration anchored on the base begin;
                # only the offset arithmetic is needed for these tests
                base = self._element_begins[element_id]
            return base + offset

        for name in _EVENT_NAMES:
            if expression.startswith(name):
                offset = _split_offset(expression[len(name):])
                return self._events[(None, name)] + offset
        # prefixed event value: "<id>.<event>[+-clock]"
        eid, sep, tail = expression.partition(".")
        if sep:
            for name in _EVENT_NAMES:
                if tail.startswith(name):
                    offset = _split_offset(tail[len(name):])
                    # prefer an occurrence recorded for that exact element,
                    # fall back to the unprefixed document-wide event
                    base = self._events.get(
                        (eid, name), self._events[(None, name)]
                    )
                    return base + offset

        return clock_to_seconds(expression)  # plain offset value

    def resolve_list(self, expression):
        """Resolve a semicolon separated begin/end value list."""
        values = [v.strip() for v in expression.split(";") if v.strip()]
        resolved = [self.resolve_value(v) for v in values]
        return sorted(t for t in resolved if t is not None)


def repeated_active_duration(dur, repeat_count=None, repeat_dur=None):
    """SMIL active duration with conflicting repeat constraints.

    Both repeatCount and repeatDur cap the active duration; the binding
    constraint is the *shorter* resulting duration (SMIL animation chapter,
    "Evaluation of begin and end time lists").
    """
    simple = clock_to_seconds(dur)
    candidates = []
    if repeat_count is not None:
        if repeat_count == "indefinite":
            candidates.append(float("inf"))
        else:
            candidates.append(simple * float(repeat_count))
    if repeat_dur is not None:
        if repeat_dur == "indefinite":
            candidates.append(float("inf"))
        else:
            candidates.append(clock_to_seconds(repeat_dur))
    return min(candidates) if candidates else simple


def active_intervals(animation, timeline):
    """Rebuild the closed-open active intervals [begin, end) of *animation*.

    Every value of the semicolon separated begin list creates an instance
    time. With the SMIL default ``restart="always"`` an instance that occurs
    while the element is active truncates the running interval and starts a
    new one; an explicit ``end`` value cuts each interval independently.
    """
    begins = timeline.resolve_list(animation["begin"])
    active = repeated_active_duration(
        animation["dur"],
        repeat_count=animation.attribs.get("repeatCount"),
        repeat_dur=animation.attribs.get("repeatDur"),
    )
    ends = []
    if "end" in animation.attribs:
        ends.extend(timeline.resolve_list(animation["end"]))
    intervals = []
    for index, begin in enumerate(begins):
        natural_end = begin + active
        # an explicit end before the natural end cuts the interval short;
        # later end values do not extend a repeat-capped active duration
        cutting = [e for e in ends if begin < e < natural_end]
        end = min(cutting) if cutting else natural_end
        # a later begin instance restarts (truncates) this interval
        if index + 1 < len(begins) and begins[index + 1] < end:
            end = begins[index + 1]
        intervals.append((begin, end))
    return intervals


def activity_state(animation, timeline, at):
    """Return ``'active'``, ``'frozen'`` or ``'inactive'`` at time *at*."""
    intervals = active_intervals(animation, timeline)
    if not intervals:
        return "inactive"
    for begin, end in intervals:
        if begin <= at < end:
            return "active"
        if at < begin:
            # reached a future interval without matching an earlier one
            break
    if at < intervals[0][0]:
        return "inactive"
    # every interval covering *at* has ended; freeze keeps the last effect
    return "frozen" if animation.attribs.get("fill") == "freeze" else "inactive"


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestSmilTimelineSemantics(unittest.TestCase):
    def _build_pair(self):
        """Two animations: a repeating base animation and a follower.

        The follower combines an event begin, a syncbase-offset begin,
        repeatCount/repeatDur repetition and fill="freeze".
        """
        base = Animate(
            attributeName="cx", values="0;100", id="base", debug=False
        )
        base.set_timing(begin="0s", dur="2s", repeatCount="4")

        follower = Animate(
            attributeName="opacity", values="0;1", id="follower", debug=False
        )
        # event trigger OR begin 2s after the *base* animation began
        follower.set_timing(
            begin="#base.begin+2s;btn.click",
            end="base.end-1s",
            dur="1s",
            repeatCount="5",
            repeatDur="3s",
        )
        follower.freeze()
        return base, follower

    def test_generated_expressions_are_smil_timing_lists(self):
        # the strings written into the XML must remain parseable SMIL timing
        # values (semicolon separated lists, syncbase and event syntax)
        _, follower = self._build_pair()
        for attr in ("begin", "end"):
            self.assertTrue(
                is_valid_animation_timing(follower[attr]),
                "%s expression is not valid SMIL timing: %r"
                % (attr, follower[attr]),
            )
        # and both trigger kinds must really be present in the begin list
        begin_values = follower["begin"].split(";")
        self.assertTrue(any(v.endswith(".begin+2s") for v in begin_values))
        self.assertTrue(any(v.endswith(".click") for v in begin_values))

    def test_activity_states_at_three_critical_moments(self):
        base, follower = self._build_pair()
        # document clock: base starts at 0 (its own repeatCount=4 / dur=2s
        # therefore ends at 8s); the click only arrives at 9s, i.e. AFTER the
        # syncbase-derived begin already started the follower.
        tl = Timeline()
        tl.element_begin("base", 0).element_end("base", 8)
        tl.event(None, "click", 9)

        # repeatCount 5 * dur 1s = 5s, repeatDur 3s -> 3s wins the conflict,
        # so begin(2s) + active(3s) = 5s; explicit end base.end-1s = 7s does
        # NOT cut it, and 5s < 7s anyway. The click at 9s starts a second
        # instance that runs [9, 12) because the first interval has ended.
        self.assertEqual(active_intervals(follower, tl),
                         [(2.0, 5.0), (9.0, 12.0)])

        # -- critical moment 1: before any begin value can trigger ----------
        # at t=1s neither "#base.begin+2s" (==2s) nor "btn.click" (==9s) has
        # occurred, so the follower is inactive (and not merely not frozen)
        self.assertEqual(activity_state(follower, tl, 1.0), "inactive")

        # -- critical moment 2: inside the repeat-capped active duration ----
        # at t=4s the follower is mid repetition; the 3s repeatDur cap is not
        # reached yet and the click at 9s is irrelevant because the element is
        # already active
        self.assertEqual(activity_state(follower, tl, 4.0), "active")

        # -- critical moment 3: after the active duration, frozen -----------
        # at t=6s the first active duration ended at 5s; fill="freeze" keeps
        # the last animation effect applied during the gap before the click
        self.assertEqual(activity_state(follower, tl, 6.0), "frozen")
        # the second instance re-activates the element when the click fires
        self.assertEqual(activity_state(follower, tl, 10.0), "active")

    def test_event_begin_drives_the_interval_when_it_occurs_first(self):
        base, follower = self._build_pair()
        # now the click happens at 0.5s: it must become the earliest begin,
        # proving the timeline is reconstructed from the expressions rather
        # than from a hard coded offset
        tl = Timeline()
        tl.element_begin("base", 0).element_end("base", 8)
        tl.event(None, "click", 0.5)

        # two begin instances exist: click at 0.5 and syncbase at 2.0.
        # With restart="always" the 2.0 instance truncates the first active
        # duration and restarts the element, giving [0.5, 2.0) + [2.0, 5.0)
        self.assertEqual(active_intervals(follower, tl),
                         [(0.5, 2.0), (2.0, 5.0)])
        self.assertEqual(activity_state(follower, tl, 1.0), "active")
        self.assertEqual(activity_state(follower, tl, 4.0), "active")
        self.assertEqual(activity_state(follower, tl, 6.0), "frozen")


class TestRepeatCountRepeatDurConflict(unittest.TestCase):
    def test_repeat_dur_caps_long_repeat_count(self):
        a = Animate(debug=False)
        a.set_timing(begin="0s", dur="2s", repeatCount="10", repeatDur="6s")
        tl = Timeline()
        # 10*2s = 20s vs repeatDur 6s -> 6s is binding
        self.assertEqual(repeated_active_duration("2s", "10", "6s"), 6.0)
        self.assertEqual(active_intervals(a, tl), [(0.0, 6.0)])
        self.assertEqual(activity_state(a, tl, 5.999), "active")
        self.assertEqual(activity_state(a, tl, 6.0), "inactive")

    def test_repeat_count_caps_when_shorter_than_repeat_dur(self):
        a = Animate(debug=False)
        a.set_timing(begin="1s", dur="1s", repeatCount="2", repeatDur="10s")
        tl = Timeline()
        # 2*1s = 2s vs repeatDur 10s -> repeatCount is binding now
        self.assertEqual(repeated_active_duration("1s", "2", "10s"), 2.0)
        self.assertEqual(active_intervals(a, tl), [(1.0, 3.0)])

    def test_indefinite_repeat_dur_with_finite_count(self):
        a = Animate(debug=False)
        a.set_timing(begin="0s", dur="3s", repeatCount="2",
                     repeatDur="indefinite")
        tl = Timeline()
        # finite count must still terminate despite indefinite repeatDur
        self.assertEqual(active_intervals(a, tl), [(0.0, 6.0)])


class TestFreezeBeforeEventAndEndOffset(unittest.TestCase):
    def test_frozen_state_before_late_event_trigger(self):
        # animation starts at a fixed offset with freeze; the event trigger
        # is a second, later begin value that must not retro-activate it
        a = Set(debug=False)
        a.set_timing(begin="1s;btn.click", dur="2s")
        a.freeze()
        tl = Timeline().event(None, "click", 10)

        self.assertEqual(activity_state(a, tl, 0.5), "inactive")
        self.assertEqual(activity_state(a, tl, 2.0), "active")
        # active window [1, 3); afterwards freeze holds even before click
        self.assertEqual(activity_state(a, tl, 3.0), "frozen")
        self.assertEqual(activity_state(a, tl, 9.0), "frozen")

    def test_without_freeze_the_effect_is_removed(self):
        a = Set(debug=False)
        a.set_timing(begin="1s", dur="2s")
        tl = Timeline()
        self.assertEqual(activity_state(a, tl, 3.0), "inactive")

    def test_end_syncbase_offset_cuts_active_duration(self):
        # begin on click, explicit end 1s before another animation's end
        a = Animate(debug=False)
        a.set_timing(begin="btn.click", end="other.end-1s", dur="5s",
                     repeatCount="indefinite")
        a.freeze()
        tl = Timeline()
        tl.event(None, "click", 2)
        tl.element_end("other", 6)

        # natural end would be infinite; "other.end-1s" == 5s cuts it to the
        # 3s window [2, 5)
        self.assertEqual(active_intervals(a, tl), [(2.0, 5.0)])
        self.assertEqual(activity_state(a, tl, 4.999), "active")
        self.assertEqual(activity_state(a, tl, 5.0), "frozen")

    def test_negative_end_offset_expression_semantics(self):
        # guard the arithmetic of the negative offset itself
        tl = Timeline().element_end("other", 6)
        self.assertEqual(tl.resolve_value("other.end-1.5s"), 4.5)
        self.assertEqual(tl.resolve_value("other.end+0.5s"), 6.5)

    def test_repeat_syncbase_resolves_against_base_begin(self):
        # "base.repeat(2)+1s" anchors on the referenced animation's timeline
        a = Animate(debug=False)
        a.set_timing(begin="base.repeat(2)+1s", dur="2s")
        tl = Timeline().element_begin("base", 4)
        self.assertEqual(tl.resolve_list(a["begin"]), [5.0])

    def test_explicit_end_cuts_interval_before_repeat_cap(self):
        # repeat constraints would give 6s, but an explicit end at 4s wins
        a = Animate(debug=False)
        a.set_timing(begin="0s", dur="2s", repeatCount="3",
                     end="stopper.end")
        a.freeze()
        tl = Timeline().element_end("stopper", 4)
        self.assertEqual(active_intervals(a, tl), [(0.0, 4.0)])
        self.assertEqual(activity_state(a, tl, 4.0), "frozen")


class TestAnimationReferencesPointToRightObject(unittest.TestCase):
    def test_object_href_and_syncbase_refer_to_same_target(self):
        target = Group(id="moving_rect")
        base = Animate(attributeName="cx", id="base", debug=False)
        follower = Animate(attributeName="opacity", debug=False)
        follower.set_href(target)
        follower.set_timing(begin="#base.begin+2s", dur="1s")

        # the animation reference must resolve to the actual target object
        self.assertIs(follower.href, target)
        self.assertEqual(follower["xlink:href"], target.get_iri())

        # the syncbase id embedded in the begin expression must be the same
        # element the base animation actually is
        sync_id = follower["begin"].split(".", 1)[0].lstrip("#")
        self.assertEqual(sync_id, base.get_id())

        # rendering keeps both references coherent after get_xml() updates ids
        xml = follower.tostring()
        self.assertIn('xlink:href="#moving_rect"', xml)
        self.assertIn('begin="#base.begin+2s"', xml)

    def test_href_tracks_id_change_of_target(self):
        target = Group()
        a = Animate(debug=False)
        a.set_href(target)
        target_iri = target.get_iri()
        # get_xml() refreshes the href from the live object, not a stale copy
        a.get_xml()
        self.assertEqual(a["xlink:href"], target_iri)
        self.assertTrue(a["xlink:href"].startswith("#"))

    def test_multiple_animations_keep_distinct_references(self):
        rect_a = Group(id="rect_a")
        rect_b = Group(id="rect_b")
        anim_a = Animate(debug=False)
        anim_b = Animate(debug=False)
        anim_a.set_href(rect_a)
        anim_b.set_href(rect_b)

        self.assertIsNot(anim_a.href, anim_b.href)
        self.assertEqual(anim_a["xlink:href"], "#rect_a")
        self.assertEqual(anim_b["xlink:href"], "#rect_b")


if __name__ == "__main__":
    unittest.main()
