# Copyright (c) 2026 Manfred Moitzi
# License: MIT License

"""Cross-document contract for nested Inkscape/Sodipodi layers.

A design tool edits nested layers inside a single SVG document and has to
support, at the same time:

* several nested layers that share the same ``inkscape:label`` (same-name
  layers are resolved by their position in the element hierarchy, not by the
  label text);
* ordinary ``<g>`` groups which never carry ``inkscape:groupmode="layer"``
  and must keep working exactly as before;
* locked layers marked with the qualified Sodipodi attribute
  ``sodipodi:insensitive``.

After saving and reopening, the editor is only allowed to reconstruct the
layer editing state from the correct, namespace-bound Inkscape and Sodipodi
qualified attributes and from the XML hierarchy.  The tests in this module
express that contract end to end:

1. lock toggling and same-name resolution keep qualified names and hierarchy
   correspondence in the serialized XML;
2. consecutively created documents do not share the validation state of the
   previous drawing (the Inkscape contract is installed per document);
3. ordinary groups remain editable through the original ``Group`` API;
4. layer editing state can be rebuilt from each saved document independently
   and repeatedly.

The :func:`rebuild_layer_state` reader below is the test-side stand-in for
the editor's reopen path: it parses the serialized XML with
``xml.etree.ElementTree`` and looks up the qualified attributes through their
bound namespace URIs (Clark notation), so attributes in a look-alike but
wrong namespace are ignored.
"""

import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

import pytest

import svgwrite
from svgwrite.data import full11
from svgwrite.extensions import Inkscape
# The qualified-name constants are the stable public spelling of the
# Inkscape/Sodipodi contract; they exist in the released extension module.
from svgwrite.extensions.inkscape import (
    GROUP_MODE,
    LABEL,
    INSENSITIVE,
    INKSCAPE_NAMESPACE,
    SODIPODI_NAMESPACE,
)


# Namespace URIs of the Inkscape/Sodipodi contract (the normative part of the
# qualified attributes; the ``inkscape:`` / ``sodipodi:`` prefixes are the
# conventional spelling emitted by svgwrite).
INK_NS = "{%s}" % INKSCAPE_NAMESPACE
SOD_NS = "{%s}" % SODIPODI_NAMESPACE
SVG_NS = "{http://www.w3.org/2000/svg}"

# Tokens treated as "locked" when rebuilding state from an existing file.
# ``"true"`` is canonical Inkscape output; ``"1"`` is the legacy value
# emitted by earlier versions of the svgwrite Inkscape extension.
LOCKED_TOKENS = frozenset(("true", "1"))


def set_layer_lock(layer, locked: bool) -> None:
    """Test-side lock toggle expressed through the qualified attribute API.

    This is the same operation a design editor performs when the user flips
    the layer lock switch: write the canonical Sodipodi marker or remove it.
    Using the public ``layer[INSENSITIVE]`` mapping keeps the contract tests
    independent of any convenience helper added to the extension module.
    """
    if locked:
        layer[INSENSITIVE] = "true"
    else:
        layer.attribs.pop(INSENSITIVE, None)


# ---------------------------------------------------------------------------
# Editor-side layer state reconstruction (the "reopen" path of the contract)
# ---------------------------------------------------------------------------


def _local_name(tag: str) -> str:
    """Return the local part of an ElementTree tag (strip the Clark URI)."""
    if isinstance(tag, str) and tag.startswith("{"):
        return tag.rsplit("}", 1)[1]
    return tag


@dataclass(frozen=True)
class LayerRecord:
    """One ``<g>`` node reconstructed from a serialized SVG document."""

    #: Positional element path from the root ``<svg>``, e.g.
    #: ``svg[0]/g[1]/g[0]``.  Unique and stable for a given document.
    path: str
    #: Path of the immediate parent element.
    parent_path: str
    element_id: Optional[str]
    #: ``inkscape:label`` value, or None when absent.
    label: Optional[str]
    #: ``inkscape:groupmode`` value, or None when absent.
    groupmode: Optional[str]
    #: Raw ``sodipodi:insensitive`` value, or None when absent.
    insensitive: Optional[str]
    #: True only for ``<g>`` nodes with ``inkscape:groupmode="layer"``.
    is_layer: bool
    #: True when the Sodipodi lock marker is present and denotes locked.
    locked: bool
    #: Local names of the direct child elements, in document order.
    child_tags: Tuple[str, ...]

    @property
    def kind(self) -> str:
        return "layer" if self.is_layer else "group"


@dataclass(frozen=True)
class DocumentLayerState:
    """Reconstructed layer editing state of one SVG document."""

    records: Tuple[LayerRecord, ...]

    @property
    def layers(self) -> Tuple[LayerRecord, ...]:
        return tuple(record for record in self.records if record.is_layer)

    @property
    def groups(self) -> Tuple[LayerRecord, ...]:
        return tuple(record for record in self.records if not record.is_layer)

    @property
    def locked_layers(self) -> Tuple[LayerRecord, ...]:
        return tuple(record for record in self.layers if record.locked)

    def by_id(self, element_id: str) -> LayerRecord:
        for record in self.records:
            if record.element_id == element_id:
                return record
        raise KeyError("no <g> element with id %r" % element_id)

    def by_path(self, path: str) -> LayerRecord:
        for record in self.records:
            if record.path == path:
                return record
        raise KeyError("no <g> element at path %r" % path)

    def plan(self) -> Dict[str, Dict[str, object]]:
        """Return a comparable, id-keyed summary of the reconstructed state."""
        return {
            record.element_id or record.path: {
                "path": record.path,
                "label": record.label,
                "is_layer": record.is_layer,
                "locked": record.locked,
                "insensitive": record.insensitive,
                "kind": record.kind,
                "child_tags": record.child_tags,
            }
            for record in self.records
        }


def rebuild_layer_state(xml_text: str) -> DocumentLayerState:
    """Rebuild the layer editing state from serialized SVG *xml_text*.

    This mirrors what a design editor does after reopening a saved document:
    parse the XML, identify layers exclusively through the qualified
    Inkscape/Sodipodi attributes bound to their correct namespace URIs, and
    keep the hierarchy position as the identity of same-named layers.
    """
    root = ET.fromstring(xml_text)
    if _local_name(root.tag) != "svg":
        raise ValueError("expected an <svg> root element")

    records = []

    def walk(element: ET.Element, path: str) -> None:
        children = list(element)
        for index, child in enumerate(children):
            tag = _local_name(child.tag)
            child_path = "%s/%s[%d]" % (path, tag, index)
            if tag == "g":
                attrib = child.attrib
                # Look up the qualified attributes through their namespace
                # URI (ElementTree Clark notation).  The literal-prefix
                # fallbacks only apply to hand-written XML without xmlns
                # declarations.
                groupmode = attrib.get(INK_NS + "groupmode")
                if groupmode is None:
                    groupmode = attrib.get(GROUP_MODE)
                label = attrib.get(INK_NS + "label")
                if label is None:
                    label = attrib.get(LABEL)
                insensitive = attrib.get(SOD_NS + "insensitive")
                if insensitive is None:
                    insensitive = attrib.get(INSENSITIVE)

                is_layer = groupmode == "layer"
                locked = (
                    insensitive is not None
                    and insensitive.strip().lower() in LOCKED_TOKENS
                )
                records.append(
                    LayerRecord(
                        path=child_path,
                        parent_path=path,
                        element_id=attrib.get("id"),
                        label=label,
                        groupmode=groupmode,
                        insensitive=insensitive,
                        is_layer=is_layer,
                        locked=locked,
                        child_tags=tuple(
                            _local_name(child_node.tag)
                            for child_node in list(child)
                        ),
                    )
                )
            walk(child, child_path)

    walk(root, "svg[0]")
    return DocumentLayerState(tuple(records))


def find_element_by_id(root: ET.Element, element_id: str) -> ET.Element:
    for element in root.iter():
        if element.attrib.get("id") == element_id:
            return element
    raise KeyError("no element with id %r" % element_id)


# ---------------------------------------------------------------------------
# Document builders
# ---------------------------------------------------------------------------


def build_mixed_document(filename: str):
    """Build the reference contract document.

    Hierarchy (element order below ``<svg>``; ``<defs/>`` is inserted first
    by the Drawing constructor)::

        g#layer-design                     inkscape layer "Design"  (unlocked)
          g#layer-title-main               inkscape layer "Title"   (locked)
            text "Main Title"
          g#layer-title-sub                 inkscape layer "Title"   (unlocked)
            text "Sub Title"
          g#group-decoration               ordinary <g transform>   (editable)
            rect
            circle
        g#layer-notes                      inkscape layer "Notes"   (unlocked)
            line

    Returns ``(drawing, inkscape, nodes)`` where *nodes* maps the stable ids
    of the interesting ``<g>`` elements to the svgwrite objects.
    """
    dwg = svgwrite.Drawing(filename, profile="full", size=(800, 600))
    ink = Inkscape(dwg)

    design = ink.layer(label="Design", id="layer-design")
    dwg.add(design)

    title_main = ink.layer(label="Title", id="layer-title-main", locked=True)
    title_sub = ink.layer(label="Title", id="layer-title-sub")
    decoration = dwg.g(id="group-decoration", transform="translate(12 34)")

    title_main.add(dwg.text("Main Title", insert=(10, 40), font_size=24))
    title_sub.add(dwg.text("Sub Title", insert=(10, 80), font_size=24))
    decoration.add(
        dwg.rect(insert=(0, 0), size=(120, 60), fill="lightblue",
                 stroke="black", stroke_width=2)
    )
    decoration.add(dwg.circle(center=(200, 30), r=20, fill="red"))

    design.add(title_main)
    design.add(title_sub)
    design.add(decoration)

    notes = ink.layer(label="Notes", id="layer-notes")
    notes.add(dwg.line((0, 0), (700, 500), stroke="black", stroke_width=1))
    dwg.add(notes)

    nodes = {
        "design": design,
        "title-main": title_main,
        "title-sub": title_sub,
        "decoration": decoration,
        "notes": notes,
    }
    return dwg, ink, nodes


def build_toggle_document(filename: str):
    """Build a document with an outer layer and two same-name inner layers."""
    dwg = svgwrite.Drawing(filename, profile="full", size=(400, 300))
    ink = Inkscape(dwg)

    outer = ink.layer(label="Outer", id="layer-outer")
    dwg.add(outer)
    first = ink.layer(label="Same", id="same-first")
    second = ink.layer(label="Same", id="same-second", locked=True)
    outer.add(first)
    outer.add(second)

    return dwg, ink, {"outer": outer, "first": first, "second": second}


# ---------------------------------------------------------------------------
# Clause 1: qualified names + hierarchy correspondence in serialized XML
# ---------------------------------------------------------------------------


def test_serialized_xml_uses_correct_inkscape_and_sodipodi_qualified_names():
    dwg, _ink, _nodes = build_mixed_document("contract-qualified.svg")
    xml = dwg.tostring()

    # The namespace declarations bind the conventional prefixes to the exact
    # Inkscape and Sodipodi namespace URIs.
    assert (
        'xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape"' in xml
    )
    assert (
        'xmlns:sodipodi="http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd"'
        in xml
    )

    # Qualified attributes stay spelled with their prefixes - no Clark
    # notation leakage and no auto-generated ``ns0`` prefixes.
    assert "{%s}" % INKSCAPE_NAMESPACE not in xml
    assert "{%s}" % SODIPODI_NAMESPACE not in xml
    assert "ns0:" not in xml and "ns1:" not in xml

    # Four Inkscape layers: Design, Title (twice), Notes.
    assert xml.count('inkscape:groupmode="layer"') == 4
    # The two nested layers deliberately share the label "Title".
    assert xml.count('inkscape:label="Title"') == 2
    # Exactly one layer carries a Sodipodi lock marker in the reference doc.
    assert xml.count(INSENSITIVE + "=") == 1

    # Parsing the serialized text must bind the prefixed attributes to the
    # correct namespace URIs (the editor reads Clark keys after parsing).
    root = ET.fromstring(xml)
    title_main = find_element_by_id(root, "layer-title-main")
    assert title_main.attrib[INK_NS + "groupmode"] == "layer"
    assert title_main.attrib[INK_NS + "label"] == "Title"
    assert title_main.attrib[SOD_NS + "insensitive"] in LOCKED_TOKENS

    title_sub = find_element_by_id(root, "layer-title-sub")
    assert title_sub.attrib[INK_NS + "groupmode"] == "layer"
    assert title_sub.attrib[INK_NS + "label"] == "Title"
    assert SOD_NS + "insensitive" not in title_sub.attrib


def test_same_name_layers_are_resolved_by_hierarchy_path():
    dwg, _ink, _nodes = build_mixed_document("contract-same-name.svg")
    state = rebuild_layer_state(dwg.tostring())

    title_layers = [record for record in state.layers if record.label == "Title"]
    assert len(title_layers) == 2

    main, sub = sorted(title_layers, key=lambda record: record.path)
    # Distinct positional paths inside the shared "Design" parent layer.
    assert main.path == "svg[0]/g[1]/g[0]"
    assert sub.path == "svg[0]/g[1]/g[1]"
    assert main.parent_path == sub.parent_path == "svg[0]/g[1]"

    # The same label resolves to different, independently recoverable
    # identity and lock state once hierarchy is taken into account.
    assert main.element_id == "layer-title-main"
    assert sub.element_id == "layer-title-sub"
    assert main.locked is True
    assert sub.locked is False

    # id-keyed rebuild gives the same correspondence as path-keyed rebuild.
    assert state.by_id("layer-title-main").locked is True
    assert state.by_path("svg[0]/g[1]/g[1]").element_id == "layer-title-sub"

    # Label-only lookup is ambiguous: the contract therefore forbids
    # resolving same-name layers by label alone.
    assert len({record.label for record in title_layers}) == 1
    assert len({record.path for record in title_layers}) == 2


def test_lock_marker_is_attached_to_the_correct_nested_node():
    dwg, _ink, _nodes = build_mixed_document("contract-lock-node.svg")
    state = rebuild_layer_state(dwg.tostring())

    locked = state.locked_layers
    assert len(locked) == 1
    assert locked[0].element_id == "layer-title-main"
    assert locked[0].path == "svg[0]/g[1]/g[0]"
    assert locked[0].insensitive in LOCKED_TOKENS

    # Every other layer - including the same-name sibling - is unlocked and
    # carries no Sodipodi lock marker at all.
    for element_id in (
        "layer-design",
        "layer-title-sub",
        "layer-notes",
    ):
        record = state.by_id(element_id)
        assert record.is_layer is True
        assert record.locked is False
        assert record.insensitive is None


# ---------------------------------------------------------------------------
# Clause 1 (continued): lock toggling across nested same-name layers
# ---------------------------------------------------------------------------


def test_lock_toggle_round_trips_to_the_correct_nested_node():
    dwg, _ink, nodes = build_toggle_document("contract-toggle.svg")
    first = nodes["first"]
    second = nodes["second"]

    def is_locked(layer):
        token = layer.attribs.get(INSENSITIVE)
        return token is not None and str(token).strip().lower() in LOCKED_TOKENS

    # Initial state: only the second same-name layer is locked (the
    # extension's locked=True construction writes a valid lock token).
    state = rebuild_layer_state(dwg.tostring())
    assert state.by_id("same-first").locked is False
    assert state.by_id("same-second").locked is True
    assert is_locked(second) is True
    assert is_locked(first) is False

    # Toggle the unlocked first layer on: the canonical marker appears on
    # the first node only, the second stays locked.
    set_layer_lock(first, True)
    assert first[INSENSITIVE] == "true"
    state = rebuild_layer_state(dwg.tostring())
    assert state.by_id("same-first").locked is True
    assert state.by_id("same-first").insensitive == "true"
    assert state.by_id("same-second").locked is True
    # Paths and qualified layer identity did not move during the toggle.
    assert state.by_id("same-first").path == "svg[0]/g[1]/g[0]"
    assert state.by_id("same-second").path == "svg[0]/g[1]/g[1]"

    # Toggle the first layer off again: the attribute is removed, the node
    # is rebuilt as unlocked, and the second layer is untouched.
    set_layer_lock(first, False)
    assert INSENSITIVE not in first.attribs
    state = rebuild_layer_state(dwg.tostring())
    assert state.by_id("same-first").locked is False
    assert state.by_id("same-first").insensitive is None
    assert state.by_id("same-second").locked is True

    # Unlock the second layer via the qualified attribute API; both siblings
    # are now editable and no lock markers remain in the serialized XML.
    set_layer_lock(second, False)
    state = rebuild_layer_state(dwg.tostring())
    assert all(not record.locked for record in state.layers)
    assert INSENSITIVE not in dwg.tostring()


def test_extension_lock_helpers_provide_canonical_toggle_api():
    # The extension module ships small lock-state helpers for tooling that
    # drives the layer panel; they must use the canonical qualified marker.
    from svgwrite.extensions.inkscape import (
        is_layer_locked,
        get_layer_label,
        set_layer_locked as lib_set_lock,
        toggle_layer_lock,
    )

    dwg, _ink, nodes = build_toggle_document("contract-helper-api.svg")
    first = nodes["first"]
    second = nodes["second"]

    assert get_layer_label(first) == "Same"
    assert get_layer_label(second) == "Same"
    assert is_layer_locked(second) is True
    assert is_layer_locked(first) is False

    assert toggle_layer_lock(first) is True
    assert first[INSENSITIVE] == "true"
    assert is_layer_locked(first) is True

    assert toggle_layer_lock(first) is False
    assert INSENSITIVE not in first.attribs
    assert is_layer_locked(first) is False

    # The setter accepts a bool and keeps the marker on the addressed node.
    lib_set_lock(second, False)
    assert INSENSITIVE not in second.attribs
    lib_set_lock(second, True)
    assert second[INSENSITIVE] == "true"
    assert rebuild_layer_state(dwg.tostring()).by_id(
        "same-second"
    ).locked is True

    # The layer() convenience constructor also writes the canonical
    # Inkscape lock token when locked=True is requested.
    dwg_canonical = svgwrite.Drawing("contract-canonical.svg", profile="full")
    ink_canonical = Inkscape(dwg_canonical)
    locked_layer = ink_canonical.layer(label="Canonical", locked=True)
    dwg_canonical.add(locked_layer)
    assert locked_layer[INSENSITIVE] == "true"
    assert 'sodipodi:insensitive="true"' in dwg_canonical.tostring()


def test_rebuilder_honors_legacy_and_explicit_lock_tokens():
    dwg, _ink, nodes = build_toggle_document("contract-tokens.svg")
    first = nodes["first"]
    second = nodes["second"]

    # The historical extension emitted the integer/string token ``1``; the
    # reopen path must still recognize it as locked on the correct node.
    first[INSENSITIVE] = 1
    state = rebuild_layer_state(dwg.tostring())
    assert state.by_id("same-first").insensitive == "1"
    assert state.by_id("same-first").locked is True
    assert state.by_id("same-second").locked is True  # created locked

    # An explicit ``"false"`` marker means unlocked (attribute presence alone
    # must not be mistaken for a lock).
    second[INSENSITIVE] = "false"
    state = rebuild_layer_state(dwg.tostring())
    assert state.by_id("same-second").insensitive == "false"
    assert state.by_id("same-second").locked is False


# ---------------------------------------------------------------------------
# Clause 2: consecutive documents do not share validation state
# ---------------------------------------------------------------------------


def test_consecutive_documents_keep_independent_validation_state():
    # Document 1 activates the Inkscape extension and validates a full layer
    # tree against the extended contract.
    dwg1 = svgwrite.Drawing("doc-one.svg", profile="full")
    ink1 = Inkscape(dwg1)
    layer1 = ink1.layer(label="Document One Layer", id="doc-one-layer",
                        locked=True)
    dwg1.add(layer1)
    xml1 = dwg1.tostring()
    assert 'inkscape:label="Document One Layer"' in xml1

    # Document 2 is a plain full-profile drawing created afterwards and must
    # not inherit the Inkscape/Sodipodi validation contract.
    dwg2 = svgwrite.Drawing("doc-two.svg", profile="full")
    validator2 = dwg2.validator
    assert LABEL not in validator2.attributes
    assert GROUP_MODE not in validator2.attributes
    assert INSENSITIVE not in validator2.attributes
    assert LABEL not in validator2.elements["g"].valid_attributes
    assert GROUP_MODE not in validator2.elements["g"].valid_attributes
    assert INSENSITIVE not in validator2.elements["g"].valid_attributes
    assert "xmlns:inkscape" not in validator2.elements["svg"].valid_attributes

    # The stock process-wide data tables were not mutated by activating the
    # extension on document 1.
    assert LABEL not in full11.attributes
    assert LABEL not in full11.elements["g"].valid_attributes
    assert "xmlns:inkscape" not in full11.elements["svg"].valid_attributes

    # Validation on the plain document rejects qualified Inkscape attributes
    # instead of silently accepting leaked extension state.
    plain_group = dwg2.g(id="plain-after-inkscape")
    with pytest.raises(ValueError):
        plain_group[LABEL] = "must not be validated as an Inkscape label"
    with pytest.raises(ValueError):
        dwg2["xmlns:inkscape"] = INKSCAPE_NAMESPACE

    # Document 3 activates the extension again and gets its own working
    # contract; document 2 remains plain and isolated afterwards.
    dwg3 = svgwrite.Drawing("doc-three.svg", profile="full")
    ink3 = Inkscape(dwg3)
    layer3 = ink3.layer(label="Document Three Layer", id="doc-three-layer")
    dwg3.add(layer3)
    xml3 = dwg3.tostring()
    assert 'inkscape:label="Document Three Layer"' in xml3
    assert LABEL not in dwg2.validator.attributes
    assert dwg2.validator is not dwg3.validator
    assert dwg1.validator is not dwg3.validator

    # The three documents serialize their own content only.
    assert "Document One Layer" in xml1
    assert "Document Three Layer" in xml3
    assert "Document One Layer" not in xml3
    assert "Document Three Layer" not in xml1


def test_repeated_activation_on_same_drawing_is_idempotent():
    dwg = svgwrite.Drawing("reactivate.svg", profile="full")
    ink = Inkscape(dwg)
    validator_after_first = dwg.validator
    ink_again = Inkscape(dwg)
    # Re-activating the same drawing reuses its private extended validator
    # and does not install a second cloned contract.
    assert dwg.validator is validator_after_first
    layer = ink_again.layer(label="Still Fine", id="reactivated-layer")
    dwg.add(layer)
    state = rebuild_layer_state(dwg.tostring())
    assert state.by_id("reactivated-layer").label == "Still Fine"
    assert 'inkscape:label="Still Fine"' in dwg.tostring()


# ---------------------------------------------------------------------------
# Clause 3: ordinary groups remain editable the original way
# ---------------------------------------------------------------------------


def test_plain_groups_remain_editable_without_inkscape_markers():
    dwg = svgwrite.Drawing("plain-groups.svg", profile="full")
    group = dwg.g(id="plain-group", transform="translate(5 5)", opacity=0.5)
    rect = dwg.rect(insert=(0, 0), size=(10, 10), fill="blue",
                    stroke="black", stroke_width=2)
    group.add(rect)
    dwg.add(group)

    # Original-style editing after construction still works.
    group["opacity"] = 0.75
    rect["fill"] = "red"
    line = dwg.line((0, 0), (10, 10), stroke="green")
    group.add(line)

    xml = dwg.tostring()
    # A plain document contains no Inkscape/Sodipodi contract markup.
    assert "inkscape:" not in xml
    assert "sodipodi:" not in xml

    root = ET.fromstring(xml)
    plain = find_element_by_id(root, "plain-group")
    assert _local_name(plain.tag) == "g"
    assert plain.attrib["transform"] == "translate(5 5)"
    assert plain.attrib["opacity"] == "0.75"
    assert plain.find(SVG_NS + "rect").attrib["fill"] == "red"
    assert plain.find(SVG_NS + "line") is not None

    state = rebuild_layer_state(xml)
    record = state.by_id("plain-group")
    assert record.is_layer is False
    assert record.kind == "group"
    assert record.locked is False
    assert record.label is None and record.groupmode is None
    assert record.child_tags == ("rect", "line")


def test_ordinary_group_inside_layer_is_classified_as_group():
    # The mixed document already places an ordinary editable group inside a
    # layer; verify the rebuild keeps the two node kinds distinct.
    dwg, _ink, nodes = build_mixed_document("mixed-kinds.svg")
    decoration = nodes["decoration"]

    state = rebuild_layer_state(dwg.tostring())
    group_record = state.by_id("group-decoration")
    assert group_record.kind == "group"
    assert group_record.is_layer is False
    assert group_record.locked is False
    assert "circle" in group_record.child_tags

    # Ordinary group stays editable through the original API (a standard
    # presentation attribute passes full-profile validation).
    decoration["opacity"] = 0.6
    decoration.add(dwg.circle(center=(10, 10), r=3, fill="white"))
    edited_xml = dwg.tostring()
    assert 'id="group-decoration"' in edited_xml
    assert 'opacity="0.6"' in edited_xml
    edited_state = rebuild_layer_state(edited_xml)
    assert edited_state.by_id("group-decoration").child_tags == (
        "rect", "circle", "circle"
    )

    parent_layer = edited_state.by_id("layer-design")
    assert edited_state.by_id("group-decoration").parent_path == parent_layer.path
    # All actual layers are recognized despite sharing the tree with groups.
    assert {record.element_id for record in edited_state.layers} == {
        "layer-design",
        "layer-title-main",
        "layer-title-sub",
        "layer-notes",
    }


# ---------------------------------------------------------------------------
# Clause 4: save / reopen and per-document state rebuild
# ---------------------------------------------------------------------------


def test_saved_documents_rebuild_layer_state_independently(tmp_path):
    path_a = tmp_path / "drawing-a.svg"
    path_b = tmp_path / "drawing-b.svg"

    dwg_a, _ink_a, _nodes_a = build_mixed_document(str(path_a))
    # The filename was supplied to the Drawing constructor; save() writes to
    # self.filename (use saveas() to change it).
    dwg_a.save(pretty=True)

    dwg_b = svgwrite.Drawing(str(path_b), profile="full", size=(200, 200))
    ink_b = Inkscape(dwg_b)
    only_layer = ink_b.layer(label="Only in B", id="b-only", locked=True)
    dwg_b.add(only_layer)
    dwg_b.save(pretty=True)

    # Reopen both files the way an editor would (parse the saved bytes).
    text_a = path_a.read_text(encoding="utf-8")
    text_b = path_b.read_text(encoding="utf-8")
    ET.parse(path_a)
    ET.parse(path_b)

    state_a = rebuild_layer_state(text_a)
    state_b = rebuild_layer_state(text_b)

    plan_a = state_a.plan()
    plan_b = state_b.plan()

    # Document A rebuilds the full nested contract.  The raw lock token may
    # be the canonical ``"true"`` (current extension) or the legacy ``"1"``;
    # both reconstruct the same locked state.
    assert set(plan_a) == {
        "layer-design",
        "layer-title-main",
        "layer-title-sub",
        "group-decoration",
        "layer-notes",
    }
    main_plan = plan_a["layer-title-main"]
    assert main_plan["path"] == "svg[0]/g[1]/g[0]"
    assert main_plan["label"] == "Title"
    assert main_plan["is_layer"] is True
    assert main_plan["locked"] is True
    assert main_plan["insensitive"] in LOCKED_TOKENS
    assert main_plan["kind"] == "layer"
    assert main_plan["child_tags"] == ("text",)
    assert plan_a["layer-title-sub"]["locked"] is False
    assert plan_a["group-decoration"]["kind"] == "group"
    assert plan_a["group-decoration"]["child_tags"] == ("rect", "circle")

    # Document B rebuilds only its own state.
    assert set(plan_b) == {"b-only"}
    assert plan_b["b-only"]["label"] == "Only in B"
    assert plan_b["b-only"]["locked"] is True

    # Rebuilding A again (after B was created and rebuilt) returns exactly
    # A's state: no global layer registry or validation cursor is shared.
    state_a_again = rebuild_layer_state(path_a.read_text(encoding="utf-8"))
    assert state_a_again.plan() == plan_a
    assert all("Only in B" != record.label for record in state_a_again.records)

    # The saved files themselves contain no cross-document content.
    assert "Only in B" not in text_a
    assert "layer-title-main" not in text_b


def test_rebuild_ignores_lookalike_attributes_from_wrong_namespaces():
    # A malicious or foreign editor may emit attributes with the same prefix
    # names but bound to different namespace URIs; the contract reader must
    # not treat them as Inkscape/Sodipodi state.
    wrong_namespace_xml = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<svg xmlns="http://www.w3.org/2000/svg" '
        'xmlns:inkscape="http://example.com/not-the-inkscape-namespace" '
        'xmlns:sodipodi="http://example.com/not-sodipodi">\n'
        '  <g id="fake-layer" inkscape:groupmode="layer" '
        'inkscape:label="Fake" sodipodi:insensitive="true"/>\n'
        "</svg>\n"
    )
    state = rebuild_layer_state(wrong_namespace_xml)
    # The node exists as an ordinary group but no contract layer is rebuilt.
    assert len(state.records) == 1
    fake = state.by_id("fake-layer")
    assert fake.is_layer is False
    assert fake.locked is False
    assert fake.label is None
    assert state.layers == ()
    assert state.locked_layers == ()

    # Unprefixed look-alike attributes are equally insufficient.
    unprefixed_xml = (
        '<svg xmlns="http://www.w3.org/2000/svg">'
        '<g id="plain-lookalike" groupmode="layer" label="Lookalike" '
        'insensitive="true"/></svg>'
    )
    state2 = rebuild_layer_state(unprefixed_xml)
    lookalike = state2.by_id("plain-lookalike")
    assert lookalike.is_layer is False
    assert lookalike.locked is False
    assert state2.layers == ()


def test_layer_editing_state_can_be_rebuilt_after_test_document_chain(tmp_path):
    """End-to-end chain: create, toggle, save, create next, rebuild all.

    This is the closing cross-document guarantee: after a chain of documents
    has been exercised, every document's layer editing state is still
    reconstructable from its own serialized XML.
    """
    # Document 1: mixed nested contract, then toggle a lock before saving.
    path1 = tmp_path / "chain-1.svg"
    dwg1, _ink1, nodes1 = build_mixed_document(str(path1))
    set_layer_lock(nodes1["title-sub"], True)  # change one lock
    dwg1.save()

    # Document 2: toggle document with same-name layers, flip a switch.
    path2 = tmp_path / "chain-2.svg"
    dwg2, _ink2, nodes2 = build_toggle_document(str(path2))
    set_layer_lock(nodes2["first"], True)
    dwg2.save()

    # Document 3: a plain group-only drawing (no Inkscape activation).
    path3 = tmp_path / "chain-3.svg"
    dwg3 = svgwrite.Drawing(str(path3), profile="full")
    plain_group3 = dwg3.g(id="just-a-group")
    plain_group3.add(dwg3.rect(insert=(0, 0), size=(10, 10)))
    dwg3.add(plain_group3)
    dwg3.save()

    # Rebuild every document from disk in arbitrary order, repeatedly.
    state1 = rebuild_layer_state(path1.read_text(encoding="utf-8"))
    state3 = rebuild_layer_state(path3.read_text(encoding="utf-8"))
    state2 = rebuild_layer_state(path2.read_text(encoding="utf-8"))
    state1_again = rebuild_layer_state(path1.read_text(encoding="utf-8"))

    # Doc 1 reflects the post-toggle lock of title-sub as well.
    assert state1.by_id("layer-title-main").locked is True
    assert state1.by_id("layer-title-sub").locked is True
    assert state1.by_id("layer-design").locked is False
    assert len(state1.layers) == 4

    # Doc 2: first sibling now locked by the toggle, second remains locked
    # from construction.
    assert state2.by_id("same-first").locked is True
    assert state2.by_id("same-second").locked is True
    assert len(state2.layers) == 3  # outer + two same-name inner layers

    # Doc 3 has only an ordinary group (the auto-inserted <defs> is not a
    # <g> element).
    assert state3.layers == ()
    assert len(state3.groups) == 1
    assert state3.by_id("just-a-group").kind == "group"

    # Repeated rebuild of doc 1 is stable and independent of the others.
    assert state1_again.plan() == state1.plan()
    assert {record.element_id for record in state2.layers}.isdisjoint(
        {record.element_id for record in state1.layers}
    )
