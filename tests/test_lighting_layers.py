#!/usr/bin/env python
#coding:utf-8
# Purpose: semantic XML-level tests for alpha-height driven lighting layers
# Created: 2026-12-04
# License: MIT License

"""
Two lighting layers driven by the *same* Alpha height input.

The scenario under test:

* a single named alpha-height layer (``AlphaHeight``) is used as the ``in``
  input of both ``feDiffuseLighting`` (diffuse reflection) and
  ``feSpecularLighting`` (specular reflection);
* the diffuse layer uses an overhead **top light** (``fePointLight`` placed
  above the centre of the plane, shining straight down);
* the specular layer uses a **spotlight** (``feSpotLight``) whose axis points
  at a point *inside* the XY plane;
* light-source parameters (position, direction, the spotlight focus exponent)
  and material parameters (``diffuseConstant`` / ``specularConstant`` /
  material ``specularExponent``) must keep their distinct semantics in the
  generated filter chains;
* the lighting results are referenced by downstream primitives and the
  visible layer elements reference their filters.

Every assertion reads values and reference edges from the **generated XML**
parsed with :mod:`xml.etree.ElementTree` -- the tests do not stop at checking
element names.

Coverage required by the task:

1. the two lightings share the same input name but use **independent parameter
   objects** (no aliased config dicts / attribute stores);
2. **default material parameters** (omitted attributes apply the SVG 1.1
   defaults of ``1``);
3. the **negative light-quantity boundary** (negative
   ``diffuseConstant`` / ``specularConstant`` values are preserved verbatim
   through serialization and XML parsing instead of being clamped or dropped).
"""

import os
import tempfile
import unittest
import xml.etree.ElementTree as ET

import svgwrite


SVG_NS = "http://www.w3.org/2000/svg"
SVG_TAG = "{%s}" % SVG_NS

#: Name of the shared Alpha-height input layer.
ALPHA_INPUT = "AlphaHeight"

CANVAS_WIDTH = 800.0
CANVAS_HEIGHT = 600.0
PLANE_CENTER = (CANVAS_WIDTH / 2.0, CANVAS_HEIGHT / 2.0)

# SVG 1.1, "Lighting filters" defaults (an omitted attribute has the effect of
# the stated value):
#   feDiffuseLighting/diffuseConstant      -> 1
#   feSpecularLighting/specularConstant     -> 1
#   feSpecularLighting/specularExponent     -> 1
#   feSpotLight/specularExponent (focus)    -> 1
#   light x/y/z and pointsAtX/Y/Z           -> 0
DEFAULT_MATERIAL_CONSTANT = 1.0
DEFAULT_MATERIAL_EXPONENT = 1.0
DEFAULT_LIGHT_COORDINATE = 0.0

#: Filter inputs that are built into the SVG filter model (never ``result``
#: names produced inside the filter).
BUILTIN_FILTER_INPUTS = frozenset((
    "SourceGraphic",
    "SourceAlpha",
    "SourceBackground",
    "BackgroundImage",
    "BackgroundAlpha",
))


# ---------------------------------------------------------------------------
# Independent parameter objects -- one per layer, never shared between the
# diffuse and the specular chain.
# ---------------------------------------------------------------------------

class TopLightParams(object):
    """Parameters of the overhead ("top") point light.

    The light sits directly above the centre of the XY plane (positive Z is
    towards the viewer), so its direction onto the plane is vertical.
    """

    def __init__(self, x=PLANE_CENTER[0], y=PLANE_CENTER[1], z=600.0):
        self.x = float(x)
        self.y = float(y)
        self.z = float(z)


class SpotLightParams(object):
    """Parameters of the spotlight aimed at an in-plane point.

    ``target`` is a point on the surface plane (``z == 0``).  ``exponent`` is
    the *light-source* focus exponent (``feSpotLight/specularExponent``);
    ``cone_angle`` is ``limitingConeAngle``.  Either may be ``None`` to leave
    the attribute unset (SVG default / no limiting cone).
    """

    def __init__(self, source=(110.0, 80.0, 320.0),
                 target=(560.0, 420.0, 0.0),
                 exponent=24.0, cone_angle=26.0):
        self.source = tuple(float(v) for v in source)
        self.target = tuple(float(v) for v in target)
        self.exponent = None if exponent is None else float(exponent)
        self.cone_angle = None if cone_angle is None else float(cone_angle)


class DiffuseMaterialParams(object):
    """Material parameters of ``feDiffuseLighting`` (kd / surface scale)."""

    def __init__(self, surface_scale=16.0, diffuse_constant=1.2,
                 lighting_color="#ffffff", kernel_unit_length=1.0):
        self.surface_scale = float(surface_scale)
        # ``None`` => omit the attribute so the SVG default (1) applies.
        self.diffuse_constant = (None if diffuse_constant is None
                                 else float(diffuse_constant))
        self.lighting_color = lighting_color
        self.kernel_unit_length = float(kernel_unit_length)


class SpecularMaterialParams(object):
    """Material parameters of ``feSpecularLighting`` (ks / shininess)."""

    def __init__(self, surface_scale=16.0, specular_constant=1.4,
                 specular_exponent=36.0, lighting_color="#ffe9b0",
                 kernel_unit_length=1.0):
        self.surface_scale = float(surface_scale)
        self.specular_constant = (None if specular_constant is None
                                  else float(specular_constant))
        self.specular_exponent = (None if specular_exponent is None
                                  else float(specular_exponent))
        self.lighting_color = lighting_color
        self.kernel_unit_length = float(kernel_unit_length)


# ---------------------------------------------------------------------------
# Builder: generates the two separate layers from the parameter objects.
# ---------------------------------------------------------------------------

class LightingLayers(object):
    """Holds the generated drawing, live svgwrite elements and parsed XML."""

    def __init__(self, drawing, elements, xml_text, root):
        self.drawing = drawing
        self.elements = elements
        self.xml_text = xml_text
        self.root = root


def _optional_number_kwarg(xml_attr, value):
    """Return a kwargs fragment only when ``value`` is not ``None``."""
    if value is None:
        return {}
    return {xml_attr: value}


def build_lighting_layers(diffuse_material, specular_material,
                          top_light, spot_light,
                          width=CANVAS_WIDTH, height=CANVAS_HEIGHT,
                          alpha_input=ALPHA_INPUT):
    """Build one drawing containing two independent lighting layers.

    The two chains share only the *name* of the Alpha-height input
    (``alpha_input``); every parameter object and every generated element
    belongs to exactly one chain.

    Each filter chain is::

        feGaussianBlur(SourceAlpha, stdDeviation=2.5) -> result AlphaHeight
        <feDiffuseLighting|feSpecularLighting in=AlphaHeight result=Lit>
            <fePointLight|feSpotLight .../>
        </...>
        feComposite(in=Lit, in2=AlphaHeight, operator="in") -> result Layer

    A visible ``<g>`` containing a ``<rect filter="url(#...)">`` references
    each filter.
    """
    dwg = svgwrite.Drawing("alpha_lighting_layers.svg", size=(width, height),
                           profile="full")
    elements = {}

    def add_alpha_height_stage(filter_obj, stage_key):
        # The source alpha channel is the height map; a light blur publishes
        # it under the shared Alpha-input name.  Filter results are
        # chain-local, so each layer defines its own AlphaHeight producer.
        stage = filter_obj.feGaussianBlur(in_="SourceAlpha",
                                           stdDeviation=2.5,
                                           result=alpha_input)
        elements[stage_key] = stage
        return stage

    # ---------------- Layer 1: diffuse reflection + top light --------------
    diffuse_filter = dwg.defs.add(dwg.filter(
        id="DiffuseTopFilter", x=0, y=0, width=width, height=height,
        filterUnits="userSpaceOnUse"))
    add_alpha_height_stage(diffuse_filter, "diffuse_alpha_stage")

    diffuse_kwargs = dict(
        in_=alpha_input,
        result="DiffuseLit",
        surfaceScale=diffuse_material.surface_scale,
        kernelUnitLength=diffuse_material.kernel_unit_length,
        lighting_color=diffuse_material.lighting_color,
    )
    diffuse_kwargs.update(_optional_number_kwarg(
        "diffuseConstant", diffuse_material.diffuse_constant))
    diffuse_lighting = diffuse_filter.feDiffuseLighting(**diffuse_kwargs)
    top_light_element = diffuse_lighting.fePointLight(
        source=(top_light.x, top_light.y, top_light.z))
    diffuse_composite = diffuse_filter.feComposite(
        "DiffuseLit", in2=alpha_input, operator="in",
        result="DiffuseLayer")

    diffuse_group = dwg.add(dwg.g(id="layer-diffuse-top"))
    diffuse_group.add(dwg.rect(
        insert=(0, 0), size=(width, height), fill="none",
        filter="url(#DiffuseTopFilter)"))

    elements.update({
        "diffuse_filter": diffuse_filter,
        "diffuse_lighting": diffuse_lighting,
        "top_light": top_light_element,
        "diffuse_composite": diffuse_composite,
        "diffuse_group": diffuse_group,
    })

    # ---------------- Layer 2: specular reflection + spotlight ------------
    specular_filter = dwg.defs.add(dwg.filter(
        id="SpecularSpotFilter", x=0, y=0, width=width, height=height,
        filterUnits="userSpaceOnUse"))
    add_alpha_height_stage(specular_filter, "specular_alpha_stage")

    specular_kwargs = dict(
        in_=alpha_input,
        result="SpecularLit",
        surfaceScale=specular_material.surface_scale,
        kernelUnitLength=specular_material.kernel_unit_length,
        lighting_color=specular_material.lighting_color,
    )
    specular_kwargs.update(_optional_number_kwarg(
        "specularConstant", specular_material.specular_constant))
    specular_kwargs.update(_optional_number_kwarg(
        "specularExponent", specular_material.specular_exponent))
    specular_lighting = specular_filter.feSpecularLighting(**specular_kwargs)

    spot_kwargs = {}
    spot_kwargs.update(_optional_number_kwarg(
        "specularExponent", spot_light.exponent))
    spot_kwargs.update(_optional_number_kwarg(
        "limitingConeAngle", spot_light.cone_angle))
    spot_light_element = specular_lighting.feSpotLight(
        source=spot_light.source, target=spot_light.target, **spot_kwargs)
    specular_composite = specular_filter.feComposite(
        "SpecularLit", in2=alpha_input, operator="in",
        result="SpecularLayer")

    specular_group = dwg.add(dwg.g(id="layer-specular-spot"))
    specular_group.add(dwg.rect(
        insert=(0, 0), size=(width, height), fill="none",
        filter="url(#SpecularSpotFilter)"))

    elements.update({
        "specular_filter": specular_filter,
        "specular_lighting": specular_lighting,
        "spot_light": spot_light_element,
        "specular_composite": specular_composite,
        "specular_group": specular_group,
    })

    xml_text = dwg.tostring()
    root = ET.fromstring(xml_text)  # raises if the generated XML is malformed
    return LightingLayers(dwg, elements, xml_text, root)


# ---------------------------------------------------------------------------
# XML inspection helpers
# ---------------------------------------------------------------------------

def qtag(name):
    return SVG_TAG + name


def find_filter(root, filter_id):
    """Return the parsed ``<filter>`` element with ``id == filter_id``."""
    for filt in root.iter(qtag("filter")):
        if filt.get("id") == filter_id:
            return filt
    raise AssertionError("filter with id=%r not found in generated XML"
                         % filter_id)


def direct_child(parent, name):
    """Return the first direct child with the given SVG element name."""
    for child in list(parent):
        if child.tag == qtag(name):
            return child
    return None


def find_result_producer(filt, result_name):
    """Return the direct filter primitive that publishes ``result_name``."""
    for prim in list(filt):
        if prim.get("result") == result_name:
            return prim
    return None


def attr_float(element, attribute, default=None):
    """Read an XML attribute as float, applying ``default`` when absent."""
    raw = element.get(attribute)
    if raw is None:
        return default
    return float(raw)


def vector_between(source, target):
    return tuple(float(t) - float(s) for s, t in zip(source, target))


def assert_chain_references_resolve(testcase, filt):
    """Assert every ``in``/``in2`` reference resolves to an earlier result.

    This checks the actual reference graph read from XML: a reference must
    either name a built-in filter input or a ``result`` produced by a
    primitive that precedes the consumer in the same filter chain.
    """
    primitives = list(filt)
    producer_index = {}
    for index, prim in enumerate(primitives):
        result = prim.get("result")
        if result is not None:
            producer_index[result] = index

    for index, prim in enumerate(primitives):
        for ref_attr in ("in", "in2"):
            ref = prim.get(ref_attr)
            if ref is None or ref in BUILTIN_FILTER_INPUTS:
                continue
            testcase.assertIn(
                ref, producer_index,
                "<%s> %s=%r references a result that no primitive in "
                "filter %r produces" % (prim.tag, ref_attr, ref,
                                         filt.get("id")))
            testcase.assertLess(
                producer_index[ref], index,
                "<%s> references %r before that result is produced"
                % (prim.tag, ref))


def default_layers():
    """Build the standard two-layer fixture with the default parameter set."""
    return build_lighting_layers(
        DiffuseMaterialParams(),
        SpecularMaterialParams(),
        TopLightParams(),
        SpotLightParams(),
    )


# ---------------------------------------------------------------------------
# 1) Shared Alpha input, but independent parameter objects
# ---------------------------------------------------------------------------

class TestSharedAlphaInputWithDistinctParameterObjects(unittest.TestCase):

    def setUp(self):
        self.diffuse_material = DiffuseMaterialParams()
        self.specular_material = SpecularMaterialParams()
        self.top_light = TopLightParams()
        self.spot_light = SpotLightParams()
        self.layers = build_lighting_layers(
            self.diffuse_material, self.specular_material,
            self.top_light, self.spot_light)
        self.root = self.layers.root

    def test_both_lightings_consume_the_same_alpha_height_input(self):
        diffuse_filter = find_filter(self.root, "DiffuseTopFilter")
        specular_filter = find_filter(self.root, "SpecularSpotFilter")
        diffuse_lighting = direct_child(diffuse_filter,
                                        "feDiffuseLighting")
        specular_lighting = direct_child(specular_filter,
                                         "feSpecularLighting")

        # read from the generated XML, not from the live Python objects
        self.assertEqual(diffuse_lighting.get("in"), ALPHA_INPUT)
        self.assertEqual(specular_lighting.get("in"), ALPHA_INPUT)

        # the shared input name is produced inside each chain so the
        # reference is resolvable in both filter graphs
        self.assertIsNotNone(
            find_result_producer(diffuse_filter, ALPHA_INPUT))
        self.assertIsNotNone(
            find_result_producer(specular_filter, ALPHA_INPUT))

        # the live builder handed the same input value to both chains
        elems = self.layers.elements
        self.assertEqual(elems["diffuse_lighting"]["in"],
                         elems["specular_lighting"]["in"],
                         ALPHA_INPUT)

    def test_parameter_objects_and_attribute_stores_are_not_shared(self):
        # the configuration objects are distinct instances ...
        self.assertIsNot(self.diffuse_material, self.specular_material)
        self.assertIsNot(self.top_light, self.spot_light)

        elems = self.layers.elements
        # ... and every generated element owns its own attribute dictionary
        self.assertIsNot(elems["diffuse_lighting"].attribs,
                         elems["specular_lighting"].attribs)
        self.assertIsNot(elems["top_light"].attribs,
                         elems["spot_light"].attribs)
        self.assertIsNot(elems["diffuse_filter"].attribs,
                         elems["specular_filter"].attribs)

        # each chain carries only its own material semantics
        diffuse_filter = find_filter(self.root, "DiffuseTopFilter")
        specular_filter = find_filter(self.root, "SpecularSpotFilter")
        diffuse_lighting = direct_child(diffuse_filter,
                                        "feDiffuseLighting")
        specular_lighting = direct_child(specular_filter,
                                         "feSpecularLighting")
        self.assertEqual(attr_float(diffuse_lighting,
                                    "diffuseConstant"), 1.2)
        self.assertIsNone(diffuse_lighting.get("specularConstant"))
        self.assertEqual(attr_float(specular_lighting,
                                    "specularConstant"), 1.4)
        self.assertIsNone(specular_lighting.get("diffuseConstant"))

    def test_mutation_of_one_parameter_object_does_not_reach_other_layer(self):
        # mutate the diffuse-side parameter objects after the first build
        self.diffuse_material.diffuse_constant = 9.9
        self.top_light.z = 1234.0

        # re-serializing the already-built drawing keeps the values that were
        # captured into the independent element attribute stores
        root_after = ET.fromstring(self.layers.drawing.tostring())
        diffuse_lighting = direct_child(
            find_filter(root_after, "DiffuseTopFilter"),
            "feDiffuseLighting")
        top_light = direct_child(diffuse_lighting, "fePointLight")
        specular_lighting = direct_child(
            find_filter(root_after, "SpecularSpotFilter"),
            "feSpecularLighting")
        spot_light = direct_child(specular_lighting, "feSpotLight")

        self.assertEqual(attr_float(diffuse_lighting,
                                    "diffuseConstant"), 1.2)
        self.assertEqual(attr_float(top_light, "z"), 600.0)
        # the specular chain is completely unaffected by the diffuse mutation
        self.assertEqual(attr_float(specular_lighting,
                                    "specularConstant"), 1.4)
        self.assertEqual(attr_float(spot_light, "x"), 110.0)

        # rebuilding with the mutated object changes only the diffuse chain
        rebuilt = build_lighting_layers(
            self.diffuse_material, SpecularMaterialParams(),
            TopLightParams(z=1234.0), SpotLightParams())
        rebuilt_diffuse = direct_child(
            find_filter(rebuilt.root, "DiffuseTopFilter"),
            "feDiffuseLighting")
        rebuilt_top = direct_child(rebuilt_diffuse, "fePointLight")
        rebuilt_specular = direct_child(
            find_filter(rebuilt.root, "SpecularSpotFilter"),
            "feSpecularLighting")
        self.assertEqual(attr_float(rebuilt_diffuse,
                                    "diffuseConstant"), 9.9)
        self.assertEqual(attr_float(rebuilt_top, "z"), 1234.0)
        self.assertEqual(attr_float(rebuilt_specular,
                                   "specularConstant"), 1.4)

    def test_generated_xml_round_trips_through_a_saved_file(self):
        # "read the light nodes from the generated XML" -- also exercise the
        # save/parse path of a real SVG file.
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "alpha_lighting_layers.svg")
            self.layers.drawing.saveas(path)
            with open(path, "rb") as handle:
                file_root = ET.parse(handle).getroot()

        d_lighting = direct_child(
            find_filter(file_root, "DiffuseTopFilter"),
            "feDiffuseLighting")
        s_lighting = direct_child(
            find_filter(file_root, "SpecularSpotFilter"),
            "feSpecularLighting")
        self.assertIsNotNone(direct_child(d_lighting, "fePointLight"))
        self.assertIsNotNone(direct_child(s_lighting, "feSpotLight"))
        self.assertEqual(d_lighting.get("in"), ALPHA_INPUT)
        self.assertEqual(s_lighting.get("in"), ALPHA_INPUT)


# ---------------------------------------------------------------------------
# 2a) Diffuse layer: top light direction/position + material constant + refs
# ---------------------------------------------------------------------------

class TestDiffuseTopLightLayer(unittest.TestCase):

    def setUp(self):
        self.layers = default_layers()
        self.root = self.layers.root
        self.filter = find_filter(self.root, "DiffuseTopFilter")
        self.lighting = direct_child(self.filter, "feDiffuseLighting")
        self.light = direct_child(self.lighting, "fePointLight")

    def test_top_light_position_and_vertical_direction(self):
        # the diffuse layer carries the overhead top light as fePointLight
        self.assertEqual(self.light.tag, qtag("fePointLight"))
        # position read back from the parsed <fePointLight> node
        x = attr_float(self.light, "x")
        y = attr_float(self.light, "y")
        z = attr_float(self.light, "z")
        self.assertEqual((x, y), PLANE_CENTER)
        self.assertGreater(z, 0.0)  # +Z points towards the viewer/above plane

        # the top light is aimed at the plane centre: its direction vector is
        # exactly vertical and points towards the plane (negative Z)
        direction = vector_between((x, y, z),
                                   (PLANE_CENTER[0], PLANE_CENTER[1], 0.0))
        self.assertEqual(direction, (0.0, 0.0, -600.0))
        self.assertEqual(direction[0], 0.0)
        self.assertEqual(direction[1], 0.0)
        self.assertLess(direction[2], 0.0)

    def test_diffuse_material_parameters_keep_their_semantics(self):
        self.assertEqual(self.lighting.tag, qtag("feDiffuseLighting"))
        self.assertEqual(attr_float(self.lighting, "diffuseConstant"), 1.2)
        self.assertEqual(attr_float(self.lighting, "surfaceScale"), 16.0)
        self.assertEqual(attr_float(self.lighting,
                                   "kernelUnitLength"), 1.0)
        self.assertEqual(self.lighting.get("lighting-color"), "#ffffff")
        # diffuse material must not carry specular-only parameters
        self.assertIsNone(self.lighting.get("specularConstant"))
        self.assertIsNone(self.lighting.get("specularExponent"))

    def test_diffuse_lighting_result_is_referenced_downstream(self):
        self.assertEqual(self.lighting.get("in"), ALPHA_INPUT)
        self.assertEqual(self.lighting.get("result"), "DiffuseLit")
        composite = direct_child(self.filter, "feComposite")
        self.assertIsNotNone(composite)
        self.assertEqual(composite.get("in"), "DiffuseLit")
        self.assertEqual(composite.get("in2"), ALPHA_INPUT)
        self.assertEqual(composite.get("operator"), "in")
        self.assertEqual(composite.get("result"), "DiffuseLayer")
        assert_chain_references_resolve(self, self.filter)

    def test_visible_diffuse_layer_references_its_filter(self):
        group = self.root.find(
            ".//" + qtag("g") + "[@id='layer-diffuse-top']")
        self.assertIsNotNone(group)
        rect = direct_child(group, "rect")
        self.assertIsNotNone(rect)
        self.assertEqual(rect.get("filter"), "url(#DiffuseTopFilter)")

        # every url(#...) filter reference in the document resolves to a
        # filter element present in the generated XML
        filter_ids = {f.get("id") for f in self.root.iter(qtag("filter"))}
        for element in self.root.iter():
            ref = element.get("filter")
            if ref is not None and ref.startswith("url(#"):
                self.assertIn(ref[len("url(#"):-1], filter_ids)


# ---------------------------------------------------------------------------
# 2b) Specular layer: spotlight direction/position + two exponent semantics
#     + material constant + downstream references
# ---------------------------------------------------------------------------

class TestSpecularSpotLightLayer(unittest.TestCase):

    def setUp(self):
        self.layers = default_layers()
        self.root = self.layers.root
        self.filter = find_filter(self.root, "SpecularSpotFilter")
        self.lighting = direct_child(self.filter, "feSpecularLighting")
        self.light = direct_child(self.lighting, "feSpotLight")

    def test_spotlight_position_and_in_plane_target_define_axis(self):
        self.assertEqual(self.light.tag, qtag("feSpotLight"))

        source = (attr_float(self.light, "x"),
                  attr_float(self.light, "y"),
                  attr_float(self.light, "z"))
        self.assertEqual(source, (110.0, 80.0, 320.0))

        # pointsAtZ=0 is suppressed by svgwrite's zero-coordinate handling;
        # reading the XML with the SVG 1.1 default of 0 recovers the intended
        # in-plane target (z == 0).
        target = (
            attr_float(self.light, "pointsAtX", DEFAULT_LIGHT_COORDINATE),
            attr_float(self.light, "pointsAtY", DEFAULT_LIGHT_COORDINATE),
            attr_float(self.light, "pointsAtZ", DEFAULT_LIGHT_COORDINATE),
        )
        self.assertEqual(target, (560.0, 420.0, 0.0))

        # the target is a point inside the plane rectangle
        self.assertGreaterEqual(target[0], 0.0)
        self.assertLessEqual(target[0], CANVAS_WIDTH)
        self.assertGreaterEqual(target[1], 0.0)
        self.assertLessEqual(target[1], CANVAS_HEIGHT)
        self.assertEqual(target[2], 0.0)

        # the beam axis points from the source towards the in-plane point:
        # downward (negative Z) and angled in XY -- unlike the vertical top
        # light of the diffuse layer
        axis = vector_between(source, target)
        self.assertEqual(axis, (450.0, 340.0, -320.0))
        self.assertLess(axis[2], 0.0)
        self.assertNotEqual(axis[0], 0.0)
        self.assertNotEqual(axis[1], 0.0)

    def test_light_focus_exponent_differs_from_material_shininess(self):
        # specularExponent ON THE LIGHT NODE controls spotlight focus ...
        self.assertEqual(attr_float(self.light, "specularExponent"), 24.0)
        self.assertEqual(attr_float(self.light, "limitingConeAngle"), 26.0)

        # ... while the same-named attribute ON THE MATERIAL NODE controls the
        # specular highlight sharpness and must keep its own value
        self.assertEqual(self.lighting.tag, qtag("feSpecularLighting"))
        self.assertEqual(attr_float(self.lighting, "specularExponent"), 36.0)
        self.assertEqual(attr_float(self.lighting, "specularConstant"), 1.4)
        self.assertEqual(attr_float(self.lighting, "surfaceScale"), 16.0)
        self.assertEqual(self.lighting.get("lighting-color"), "#ffe9b0")

        light_exponent = attr_float(self.light, "specularExponent")
        material_exponent = attr_float(self.lighting, "specularExponent")
        self.assertNotEqual(light_exponent, material_exponent)
        # the two same-named attributes live on different nodes and were
        # never merged into one shared parameter
        self.assertIsNot(self.light.attrib, self.lighting.attrib)

        # the specular material must not carry the diffuse-only constant
        self.assertIsNone(self.lighting.get("diffuseConstant"))

    def test_specular_lighting_result_is_referenced_downstream(self):
        self.assertEqual(self.lighting.get("in"), ALPHA_INPUT)
        self.assertEqual(self.lighting.get("result"), "SpecularLit")
        composite = direct_child(self.filter, "feComposite")
        self.assertIsNotNone(composite)
        self.assertEqual(composite.get("in"), "SpecularLit")
        self.assertEqual(composite.get("in2"), ALPHA_INPUT)
        self.assertEqual(composite.get("operator"), "in")
        self.assertEqual(composite.get("result"), "SpecularLayer")
        assert_chain_references_resolve(self, self.filter)

    def test_visible_specular_layer_references_its_filter(self):
        group = self.root.find(
            ".//" + qtag("g") + "[@id='layer-specular-spot']")
        self.assertIsNotNone(group)
        rect = direct_child(group, "rect")
        self.assertIsNotNone(rect)
        self.assertEqual(rect.get("filter"), "url(#SpecularSpotFilter)")


# ---------------------------------------------------------------------------
# 3) Default material parameters
# ---------------------------------------------------------------------------

class TestDefaultMaterialParameters(unittest.TestCase):

    def test_omitted_material_parameters_apply_svg_defaults(self):
        layers = build_lighting_layers(
            DiffuseMaterialParams(diffuse_constant=None),
            SpecularMaterialParams(specular_constant=None,
                                   specular_exponent=None),
            TopLightParams(),
            SpotLightParams(exponent=None, cone_angle=None),
        )
        diffuse_filter = find_filter(layers.root, "DiffuseTopFilter")
        specular_filter = find_filter(layers.root, "SpecularSpotFilter")
        diffuse_lighting = direct_child(diffuse_filter,
                                        "feDiffuseLighting")
        specular_lighting = direct_child(specular_filter,
                                         "feSpecularLighting")
        top_light = direct_child(diffuse_lighting, "fePointLight")
        spot_light = direct_child(specular_lighting, "feSpotLight")

        # the optional material/light attributes are simply absent from XML
        self.assertIsNone(diffuse_lighting.get("diffuseConstant"))
        self.assertIsNone(specular_lighting.get("specularConstant"))
        self.assertIsNone(specular_lighting.get("specularExponent"))
        self.assertIsNone(spot_light.get("specularExponent"))
        self.assertIsNone(spot_light.get("limitingConeAngle"))

        # reading the XML with the SVG 1.1 defaults gives the prescribed
        # default material behaviour (all constants/exponents == 1)
        self.assertEqual(
            attr_float(diffuse_lighting, "diffuseConstant",
                       DEFAULT_MATERIAL_CONSTANT), 1.0)
        self.assertEqual(
            attr_float(specular_lighting, "specularConstant",
                       DEFAULT_MATERIAL_CONSTANT), 1.0)
        self.assertEqual(
            attr_float(specular_lighting, "specularExponent",
                       DEFAULT_MATERIAL_EXPONENT), 1.0)
        self.assertEqual(
            attr_float(spot_light, "specularExponent",
                       DEFAULT_MATERIAL_EXPONENT), 1.0)

        # defaults do not break the chain structure or references
        self.assertIsNotNone(top_light)
        self.assertIsNotNone(spot_light)
        assert_chain_references_resolve(self, diffuse_filter)
        assert_chain_references_resolve(self, specular_filter)

    def test_explicit_default_values_are_serialized_instead_of_omitted(self):
        layers = build_lighting_layers(
            DiffuseMaterialParams(diffuse_constant=1.0),
            SpecularMaterialParams(specular_constant=1.0,
                                   specular_exponent=1.0),
            TopLightParams(),
            SpotLightParams(exponent=1.0, cone_angle=None),
        )
        diffuse_lighting = direct_child(
            find_filter(layers.root, "DiffuseTopFilter"),
            "feDiffuseLighting")
        specular_lighting = direct_child(
            find_filter(layers.root, "SpecularSpotFilter"),
            "feSpecularLighting")
        spot_light = direct_child(specular_lighting, "feSpotLight")

        self.assertEqual(diffuse_lighting.get("diffuseConstant"), "1.0")
        self.assertEqual(attr_float(diffuse_lighting,
                                    "diffuseConstant"), 1.0)
        self.assertEqual(specular_lighting.get("specularConstant"), "1.0")
        self.assertEqual(specular_lighting.get("specularExponent"), "1.0")
        self.assertEqual(spot_light.get("specularExponent"), "1.0")
        # no limiting cone was requested -> attribute stays absent
        self.assertIsNone(spot_light.get("limitingConeAngle"))

    def test_bare_light_nodes_default_coordinates_to_zero_in_xml(self):
        dwg = svgwrite.Drawing("light_defaults.svg", size=(100, 100),
                                profile="full")
        filt = dwg.defs.add(dwg.filter(id="DefaultLightFilter"))
        diffuse_lighting = filt.feDiffuseLighting(ALPHA_INPUT)
        diffuse_lighting.fePointLight()
        specular_lighting = filt.feSpecularLighting(ALPHA_INPUT)
        specular_lighting.feSpotLight()

        root = ET.fromstring(dwg.tostring())
        parsed_filter = find_filter(root, "DefaultLightFilter")
        parsed_diffuse = direct_child(parsed_filter, "feDiffuseLighting")
        parsed_specular = direct_child(parsed_filter, "feSpecularLighting")
        point = direct_child(parsed_diffuse, "fePointLight")
        spot = direct_child(parsed_specular, "feSpotLight")
        self.assertIsNotNone(point)
        self.assertIsNotNone(spot)

        # svgwrite omits zero coordinates; XML consumers apply the SVG default
        # of 0, so the parsed semantic position is the origin for both lights
        for attribute in ("x", "y", "z"):
            self.assertEqual(
                attr_float(point, attribute, DEFAULT_LIGHT_COORDINATE), 0.0)
            self.assertEqual(
                attr_float(spot, attribute, DEFAULT_LIGHT_COORDINATE), 0.0)
        for attribute in ("pointsAtX", "pointsAtY", "pointsAtZ"):
            self.assertEqual(
                attr_float(spot, attribute, DEFAULT_LIGHT_COORDINATE), 0.0)


# ---------------------------------------------------------------------------
# 4) Negative light-quantity boundary
# ---------------------------------------------------------------------------

class TestNegativeLightQuantityBoundary(unittest.TestCase):

    #: negative values just past the non-negative boundary, a fractional
    #: negative and a larger negative amount.
    NEGATIVE_VALUES = (-1.0, -0.25, -0.0001, -12.5)

    def _build_constant_chain(self, lighting_name, constant_attribute, value):
        """Build a minimal filter carrying one lighting constant ``value``."""
        dwg = svgwrite.Drawing("negative_light.svg", size=(200, 200),
                               profile="full")
        filt = dwg.defs.add(dwg.filter(id="NegativeLightFilter"))
        if lighting_name == "feDiffuseLighting":
            lighting = filt.feDiffuseLighting(
                ALPHA_INPUT, surfaceScale=10,
                **{constant_attribute: value})
            lighting.fePointLight(source=(100, 100, 300))
        else:
            lighting = filt.feSpecularLighting(
                ALPHA_INPUT, surfaceScale=10, specularExponent=32,
                **{constant_attribute: value})
            lighting.feSpotLight(source=(10, 10, 50),
                                 target=(100, 100, 0))
        xml_text = dwg.tostring()
        root = ET.fromstring(xml_text)
        return xml_text, find_filter(root, "NegativeLightFilter")

    def test_negative_diffuse_constant_round_trips_from_xml(self):
        for value in self.NEGATIVE_VALUES:
            with self.subTest(diffuseConstant=value):
                xml_text, filt = self._build_constant_chain(
                    "feDiffuseLighting", "diffuseConstant", value)
                lighting = direct_child(filt, "feDiffuseLighting")
                # exact value after XML parse -- no clamping to 0, no abs()
                self.assertEqual(attr_float(lighting, "diffuseConstant"),
                                 value)
                # the serialized XML itself keeps the negative sign and the
                # original numeric spelling; construction under the default
                # debug=True / profile='full' validator accepts the value
                self.assertIn('diffuseConstant="%s"' % value, xml_text)

    def test_negative_specular_constant_round_trips_from_xml(self):
        for value in self.NEGATIVE_VALUES:
            with self.subTest(specularConstant=value):
                xml_text, filt = self._build_constant_chain(
                    "feSpecularLighting", "specularConstant", value)
                lighting = direct_child(filt, "feSpecularLighting")
                self.assertEqual(attr_float(lighting, "specularConstant"),
                                 value)
                self.assertIn('specularConstant="%s"' % value, xml_text)

    def test_zero_is_preserved_at_the_non_negative_boundary(self):
        # SVG defines the constants as "any non-negative number"; 0 is the
        # boundary and must be serialized as a real value, not dropped.
        for lighting_name, attribute in (
                ("feDiffuseLighting", "diffuseConstant"),
                ("feSpecularLighting", "specularConstant")):
            with self.subTest(attribute=attribute):
                xml_text, filt = self._build_constant_chain(
                    lighting_name, attribute, 0.0)
                lighting = direct_child(filt, lighting_name)
                self.assertIsNotNone(lighting.get(attribute))
                self.assertEqual(attr_float(lighting, attribute), 0.0)
                self.assertIn('%s="0.0"' % attribute, xml_text)

    def test_negative_quantities_in_integrated_two_layer_build(self):
        layers = build_lighting_layers(
            DiffuseMaterialParams(diffuse_constant=-0.5),
            SpecularMaterialParams(specular_constant=-2.0,
                                   specular_exponent=40.0),
            TopLightParams(), SpotLightParams())

        diffuse_lighting = direct_child(
            find_filter(layers.root, "DiffuseTopFilter"),
            "feDiffuseLighting")
        specular_lighting = direct_child(
            find_filter(layers.root, "SpecularSpotFilter"),
            "feSpecularLighting")

        self.assertEqual(attr_float(diffuse_lighting,
                                    "diffuseConstant"), -0.5)
        self.assertEqual(attr_float(specular_lighting,
                                   "specularConstant"), -2.0)
        self.assertEqual(attr_float(specular_lighting,
                                   "specularExponent"), 40.0)
        # negative light quantity stays on its own material node only
        self.assertIsNone(diffuse_lighting.get("specularConstant"))
        self.assertIsNone(specular_lighting.get("diffuseConstant"))

        assert_chain_references_resolve(
            self, find_filter(layers.root, "DiffuseTopFilter"))
        assert_chain_references_resolve(
            self, find_filter(layers.root, "SpecularSpotFilter"))


if __name__ == "__main__":
    unittest.main()
