#!/usr/bin/env python
#coding:utf-8
"""
Tests for repeated ``TextArea.write()`` composition in the SVG Tiny profile.

A Tiny text box is often filled by several ``write()`` calls (streaming text,
incremental UI updates, styled runs).  The generated TSpan/TBreak sequence
of such a multi-write box must be the same layout as a single ``write()`` of
the concatenated content:

* every ``\\n`` produces exactly one ``<tbreak>``; consecutive, leading and
  trailing breaks preserve the number and position of empty lines;
* the line spacing (``line-increment`` attribute) is kept on the
  ``<textArea>`` and survives the XML round-trip;
* TSpan text stays in order and explicit styles are attached to the correct
  segments;
* a segment without its own style inherits from the ``<textArea>`` instead of
  picking up the explicit style of the preceding segment;
* empty ``write()`` calls do not create empty ``<tspan>`` nodes and consecutive
  style switches keep their own TSpan boundaries.

Every assertion below re-parses the serialized XML with ``xml.etree`` and
inspects the resulting TSpan/TBreak nodes -- the tests never rely on the
concatenated visible text alone.
"""

import random
from collections import namedtuple

import pytest
import xml.etree.ElementTree as ET

from svgwrite.text import TextArea, Text, TSpan, TBreak


LINE_SPACING = "18"

# A parsed XML node: kind is 'tspan' or 'tbreak', text is the TSpan character
# data (None for <tbreak/> and for empty TSpans), attrs is a sorted tuple of
# (name, value) pairs read back from the generated XML.
Node = namedtuple("Node", ["kind", "text", "attrs"])
Layout = namedtuple("Layout", ["root_attrs", "nodes"])


def read_layout(textarea):
    """Serialize *textarea* and re-read its TSpan/TBreak sequence from XML."""
    root = ET.fromstring(textarea.tostring())
    root_attrs = dict(root.attrib)
    nodes = []
    for child in root:
        kind = child.tag.rsplit("}", 1)[-1]
        if kind not in ("tspan", "tbreak"):
            continue
        attrs = tuple(sorted(child.attrib.items()))
        nodes.append(Node(kind=kind, text=child.text, attrs=attrs))
    return Layout(root_attrs, tuple(nodes))


def signature(textarea):
    """Comparable canonical layout: root attributes plus the node sequence."""
    layout = read_layout(textarea)
    return (tuple(sorted(layout.root_attrs.items())), layout.nodes)


def tspan_nodes(layout):
    return [node for node in layout.nodes if node.kind == "tspan"]


def break_count(layout):
    return sum(1 for node in layout.nodes if node.kind == "tbreak")


def line_texts(layout):
    """Project the TSpan/TBreak sequence onto the ordered list of line texts.

    A ``<tbreak>`` ends the current line; several TSpans (e.g. consecutive
    style runs) on the same line are concatenated.  The result follows
    ``content.split('\\n')`` for the authored content.
    """
    lines = []
    current = []
    for node in layout.nodes:
        if node.kind == "tbreak":
            lines.append("".join(current))
            current = []
        else:
            current.append(node.text or "")
    lines.append("".join(current))
    return lines


def resolved_style(layout, node, name):
    """Effective value of presentation property *name* for a TSpan node.

    The TSpan's own XML attribute wins; otherwise the value inherited from the
    ``<textArea>`` root is returned (SVG presentation attributes inherit).
    Returns ``None`` when neither the segment nor the container defines it.
    """
    own = dict(node.attrs)
    if name in own:
        return own[name]
    return layout.root_attrs.get(name)


# Content corpus covers single lines, line breaks, leading/trailing breaks,
# consecutive breaks (blank lines), whitespace-only lines, Unicode and XML
# special characters.
CONTENTS = [
    "one plain line",
    "line1\nline2",
    "line1\nline2\nline3",
    "\nleading newline",
    "trailing newline\n",
    "\nleading and trailing\n",
    "line1\n\nmiddle blank line",
    "line1\n\n\ntwo blank lines",
    "\n\n",
    "\n",
    "",
    "line1\n \nwhitespace-only line",
    "café ✓\n中文段落\nlast line",
    "a < b & c > d\n<xml> &amp; text",
]
CONTENT_IDS = ["content-%02d" % i for i in range(len(CONTENTS))]


def partition_single(text):
    return [text]


def partition_chars(text):
    # One write per character: the most aggressive chunking, every plain run
    # has to be recomposed.
    return list(text)


def partition_lines(text):
    # Chunks are whole lines with their terminators (splitlines keeps them);
    # concatenation is exactly the original content.
    return text.splitlines(keepends=True) or [""]


def make_random_partition(seed):
    def partition(text):
        rng = random.Random(seed)
        cuts = [i for i in range(1, len(text)) if rng.random() < 0.4]
        chunks = []
        start = 0
        for cut in cuts:
            chunks.append(text[start:cut])
            start = cut
        chunks.append(text[start:])
        return chunks
    return partition


def partition_empty_padded(text):
    # Line-oriented chunks with an empty write before/after every chunk.
    padded = []
    for chunk in partition_lines(text):
        padded.append("")
        padded.append(chunk)
    padded.append("")
    return padded


STRATEGIES = {
    "single": partition_single,
    "chars": partition_chars,
    "lines": partition_lines,
    "random-seed-1": make_random_partition(1),
    "random-seed-2": make_random_partition(2),
    "random-seed-3": make_random_partition(3),
    "empty-padded": partition_empty_padded,
}
STRATEGY_NAMES = list(STRATEGIES)


# ---------------------------------------------------------------------------
# XML round-trip reader itself
# ---------------------------------------------------------------------------

def test_reader_reports_exact_tspan_tbreak_sequence():
    textarea = TextArea(profile="tiny")
    textarea.write("a\nb\n")
    layout = read_layout(textarea)

    assert layout.root_attrs == {}
    assert layout.nodes == (
        Node("tspan", "a", ()),
        Node("tbreak", None, ()),
        Node("tspan", "b", ()),
        Node("tbreak", None, ()),
    )
    # The data really comes from serialized XML (not from in-memory objects).
    xml = textarea.tostring()
    assert "<tspan>a</tspan>" in xml
    assert xml.count("<tbreak />") == 2


def test_xml_special_characters_and_text_order_roundtrip():
    textarea = TextArea(profile="tiny")
    textarea.write("x < y & z > w")
    layout = read_layout(textarea)
    assert len(layout.nodes) == 1
    assert layout.nodes[0].kind == "tspan"
    assert layout.nodes[0].text == "x < y & z > w"


# ---------------------------------------------------------------------------
# Core contract: arbitrary multi-write chunkings equal one-shot write
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("content", CONTENTS, ids=CONTENT_IDS)
@pytest.mark.parametrize("strategy", STRATEGY_NAMES)
@pytest.mark.parametrize("spacing", [None, LINE_SPACING], ids=["no-spacing", "line-increment-18"])
def test_multi_write_layout_equals_one_shot_layout(content, strategy, spacing):
    chunks = STRATEGIES[strategy](content)
    # The chunk schedule must reconstruct exactly the authored content.
    assert "".join(chunks) == content

    multi = TextArea(profile="tiny")
    one_shot = TextArea(profile="tiny")
    if spacing is not None:
        multi.line_increment(spacing)
        one_shot.line_increment(spacing)

    for chunk in chunks:
        multi.write(chunk)
    one_shot.write(content)

    # Full node-layout comparison after re-parsing both generated XML strings.
    assert signature(multi) == signature(one_shot)

    layout = read_layout(multi)
    # Every newline survives as exactly one TBreak (empty-line count and
    # positions are covered by the full signature comparison above).
    assert break_count(layout) == content.count("\n")
    # Ordered line text projection matches the authored lines exactly.
    assert line_texts(layout) == content.split("\n")
    if spacing is not None:
        assert layout.root_attrs["line-increment"] == spacing


def test_line_increment_roundtrips_and_stays_parity_after_change():
    multi = TextArea(profile="tiny")
    multi.write("a\nb")
    multi.line_increment("12")
    assert read_layout(multi).root_attrs["line-increment"] == "12"

    # Line spacing may be changed after writes and is read back from XML.
    multi.line_increment("24")
    layout = read_layout(multi)
    assert layout.root_attrs["line-increment"] == "24"
    # line-increment belongs to textArea, never to the child nodes.
    assert all("line-increment" not in node.attrs for node in layout.nodes)

    reference = TextArea(profile="tiny")
    reference.line_increment("24")
    reference.write("a\nb")
    assert signature(multi) == signature(reference)


# ---------------------------------------------------------------------------
# Empty writes
# ---------------------------------------------------------------------------

def test_empty_write_is_a_noop_and_emits_no_tspan():
    textarea = TextArea(profile="tiny")
    textarea.write("")
    assert read_layout(textarea).nodes == ()
    assert textarea.tostring() == "<textArea />"

    textarea.write("line")
    textarea.write("")
    # An empty write carrying style arguments must not create an empty styled
    # TSpan either: it contributes no text and no layout node.
    textarea.write("", fill="red")

    layout = read_layout(textarea)
    assert layout.nodes == (Node("tspan", "line", ()),)
    assert textarea.tostring() == "<textArea><tspan>line</tspan></textArea>"


def test_empty_writes_inserted_everywhere_match_one_shot():
    content = "first\n\nlast"
    schedules = [
        ["", "first\n", "\n", "last", ""],
        ["first\n", "", "\n", "", "last"],
        ["", "", "first\n", "", "\n", "", "last", "", ""],
    ]
    for chunks in schedules:
        assert "".join(chunks) == content
        multi = TextArea(profile="tiny")
        for chunk in chunks:
            multi.write(chunk)
        one_shot = TextArea(profile="tiny")
        one_shot.write(content)
        assert signature(multi) == signature(one_shot)

    # A box fed only empty writes stays identical to a one-shot empty write.
    only_empty = TextArea(profile="tiny")
    for _ in range(3):
        only_empty.write("")
    empty_ref = TextArea(profile="tiny")
    empty_ref.write("")
    assert signature(only_empty) == signature(empty_ref)
    assert read_layout(only_empty).nodes == ()


# ---------------------------------------------------------------------------
# Consecutive style switches and style inheritance across breaks
# ---------------------------------------------------------------------------

def test_consecutive_style_switches_keep_segment_order_and_boundaries():
    textarea = TextArea(profile="tiny")
    textarea.write("红", fill="red")
    textarea.write("蓝", fill="blue")
    textarea.write("红", fill="red")

    layout = read_layout(textarea)
    assert layout.nodes == (
        Node("tspan", "红", (("fill", "red"),)),
        Node("tspan", "蓝", (("fill", "blue"),)),
        Node("tspan", "红", (("fill", "red"),)),
    )
    assert [node.text for node in tspan_nodes(layout)] == ["红", "蓝", "红"]
    # Not just the visible concatenation: each run keeps its own style.
    assert [dict(node.attrs).get("fill") for node in tspan_nodes(layout)] == [
        "red", "blue", "red",
    ]


def test_style_switch_across_line_break_and_inheritance_from_textarea():
    textarea = TextArea(
        profile="tiny", fill="green", font_family="serif", line_increment="16"
    )
    textarea.write("styled", fill="red", font_size="12")
    textarea.write("\n")
    textarea.write("next segment")

    layout = read_layout(textarea)
    assert layout.root_attrs == {
        "fill": "green",
        "font-family": "serif",
        "line-increment": "16",
    }

    spans = tspan_nodes(layout)
    assert len(spans) == 2
    assert spans[0] == Node(
        "tspan", "styled", (("fill", "red"), ("font-size", "12"))
    )
    # The segment after the break has no explicit style ...
    assert spans[1] == Node("tspan", "next segment", ())
    assert dict(spans[1].attrs) == {}
    # ... so the previous segment's red/font-size must not leak into it.
    assert "fill" not in dict(spans[1].attrs)
    assert "font-size" not in dict(spans[1].attrs)
    # Effective style resolves through SVG inheritance from <textArea>.
    assert resolved_style(layout, spans[0], "fill") == "red"
    assert resolved_style(layout, spans[0], "font-size") == "12"
    assert resolved_style(layout, spans[1], "fill") == "green"
    assert resolved_style(layout, spans[1], "font-family") == "serif"
    assert resolved_style(layout, spans[1], "font-size") is None


def test_uniform_style_on_every_chunk_matches_styled_one_shot():
    style = {"fill": "red", "font_size": "14"}
    schedules = [
        ["Hello", " ", "World"],
        ["Hel", "lo\n", "world"],
        ["line1\n", "line2\n", "line3"],
        ["a\n", "\n", "b"],
        ["x", "", "y\n", "", "z"],
    ]
    for chunks in schedules:
        content = "".join(chunks)
        multi = TextArea(profile="tiny")
        multi.line_increment("20")
        for chunk in chunks:
            multi.write(chunk, **style)

        one_shot = TextArea(profile="tiny")
        one_shot.line_increment("20")
        one_shot.write(content, **style)

        assert signature(multi) == signature(one_shot), chunks


# ---------------------------------------------------------------------------
# End-to-end scripted scenario: the exact situation described in the task
# ---------------------------------------------------------------------------

def test_scripted_multi_write_sequence_matches_oneshot_node_layout():
    # (chunk text, per-chunk style).  Includes a leading styled run, a line
    # break, a styled line, a blank line (two consecutive TBreaks), two
    # consecutive same-style chunks that must recompose into one TSpan, a
    # style switch back to an unstyled run, an empty write and a final line.
    script = [
        ("标题", {"font_size": "20", "font_weight": "bold"}),
        ("\n", {}),
        ("红色行\n", {"fill": "red"}),
        ("\n", {}),
        ("蓝色片段", {"fill": "blue"}),
        ("继续蓝色", {"fill": "blue"}),
        ("而我无样式", {}),
        ("", {}),
        ("\n", {}),
        ("末行", {"font_style": "italic"}),
    ]

    multi = TextArea(profile="tiny")
    multi.line_increment(LINE_SPACING)
    for text, style in script:
        multi.write(text, **style)
    multi_layout = read_layout(multi)

    full_content = "".join(text for text, _ in script)
    one_shot = TextArea(profile="tiny")
    one_shot.line_increment(LINE_SPACING)
    one_shot.write(full_content)
    one_layout = read_layout(one_shot)

    # Line spacing is identical and readable from the regenerated XML.
    assert multi_layout.root_attrs["line-increment"] == LINE_SPACING
    assert one_layout.root_attrs["line-increment"] == LINE_SPACING

    # Same number of TBreak nodes (== number of newlines) and same ordered
    # line texts / empty-line pattern as the one-shot reference.
    assert break_count(multi_layout) == break_count(one_layout) == full_content.count("\n")
    assert line_texts(multi_layout) == line_texts(one_layout) == full_content.split("\n")
    assert line_texts(multi_layout) == [
        "标题",
        "红色行",
        "",  # blank line produced by the standalone '\n'
        "蓝色片段继续蓝色而我无样式",
        "末行",
    ]

    # Exact TSpan/TBreak sequence with styles read back from XML.
    assert multi_layout.nodes == (
        Node("tspan", "标题", (("font-size", "20"), ("font-weight", "bold"))),
        Node("tbreak", None, ()),
        Node("tspan", "红色行", (("fill", "red"),)),
        Node("tbreak", None, ()),
        Node("tbreak", None, ()),
        Node("tspan", "蓝色片段继续蓝色", (("fill", "blue"),)),
        Node("tspan", "而我无样式", ()),
        Node("tbreak", None, ()),
        Node("tspan", "末行", (("font-style", "italic"),)),
    )

    # The one-shot plain reference has the same break skeleton; its single
    # long line TSpan carries no per-run styles.
    assert one_layout.nodes == (
        Node("tspan", "标题", ()),
        Node("tbreak", None, ()),
        Node("tspan", "红色行", ()),
        Node("tbreak", None, ()),
        Node("tbreak", None, ()),
        Node("tspan", "蓝色片段继续蓝色而我无样式", ()),
        Node("tbreak", None, ()),
        Node("tspan", "末行", ()),
    )


def test_blank_line_counts_are_explicit():
    # Direct checks for the empty-line / consecutive-TBreak semantics that
    # visible-text-only assertions would miss.
    cases = {
        "a\n": (1, ["a", ""]),
        "a\n\nb": (2, ["a", "", "b"]),
        "\n\n\n": (3, ["", "", "", ""]),
        "x": (0, ["x"]),
        "": (0, [""]),
    }
    for content, (expected_breaks, expected_lines) in cases.items():
        textarea = TextArea(profile="tiny")
        textarea.write(content)
        layout = read_layout(textarea)
        assert break_count(layout) == expected_breaks
        assert line_texts(layout) == expected_lines

        # Multi-write decomposition of the same content must agree.
        multi = TextArea(profile="tiny")
        for char in content:
            multi.write(char)
        assert signature(multi) == signature(textarea)


# ---------------------------------------------------------------------------
# Other text APIs keep their established behaviour
# ---------------------------------------------------------------------------

def test_other_text_api_behavior_unchanged():
    assert TSpan("t").tostring() == "<tspan>t</tspan>"
    assert Text("x").tostring() == "<text>x</text>"
    assert TBreak(profile="tiny").tostring() == "<tbreak />"

    textarea = TextArea(
        "line1\nline2", insert=(1, 2), size=(10, 20), profile="tiny"
    )
    assert textarea.tostring() == (
        '<textArea height="20" width="10" x="1" y="2">'
        "<tspan>line1</tspan><tbreak /><tspan>line2</tspan>"
        "</textArea>"
    )
