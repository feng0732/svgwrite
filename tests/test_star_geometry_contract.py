"""Cross-layer geometry contract for star polygons.

The vector editor builds a star from :func:`svgwrite.extensions.shapes.star`,
puts the polygon into reusable (nested) groups, adds the shape's own rotation,
serializes the drawing to XML and then hit-tests the serialized ``polygon``
point list.  These tests pin down the whole contract:

* the local point list alternates the ``r1``/``r2`` radii, keeps a fixed
  first-point phase and a stable winding order for odd *and* even spike counts;
* the local geometry is independent of parent/own transforms: the XML round
  trip leaves the point list untouched and the composed transform only moves
  the points in world space;
* hit tests on the serialized point list agree in local and world space;
* sibling shapes and pre-existing shape attributes are not affected by
  building, transforming or exporting another polygon.
"""
import math
import re
import xml.etree.ElementTree as ET

import pytest

from svgwrite import Drawing
from svgwrite.container import Group
from svgwrite.shapes import Polygon
from svgwrite.extensions.shapes import star, centroid
from svgwrite.data.svgparser import is_valid_transferlist

IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
_TRANSFORM_RE = re.compile(r"(matrix|translate|scale|rotate|skewX|skewY)\s*\(([^()]*)\)")

ODD_EVEN_SPIKES = [5, 6, 7, 8, 9]
ROTATIONS = [0.0, 0.31, -0.47, 2.2]

NESTED_CONFIGS = [
    # spikes, r1, r2, rotation, outer translate, inner scale, own rotation
    (5, 10.0, 4.0, 0.10, (30.0, -10.0), (2.5, 1.75), 20.0),
    (6, 10.0, 4.0, -0.30, (30.0, -10.0), (2.5, 1.75), 20.0),
    (7, 4.0, 10.0, 0.37, (-7.0, 42.0), (0.5, 3.25), -15.0),
    (8, 3.0, 20.0, 1.10, (100.0, 20.0), (2.0, 2.0), 45.0),
]


def polar(radius, angle):
    return (radius * math.cos(angle), radius * math.sin(angle))


def star_points(spikes, r1, r2, rotation=0.0):
    return list(star(spikes, r1, r2, rotation))


def assert_close_point(point, expected, abs_tol=1e-9):
    assert math.isclose(point[0], expected[0], abs_tol=abs_tol)
    assert math.isclose(point[1], expected[1], abs_tol=abs_tol)


def assert_close_points(points, expected, abs_tol=1e-9):
    assert len(points) == len(expected)
    for point, exp in zip(points, expected):
        assert_close_point(point, exp, abs_tol=abs_tol)


def compose(left, right):
    """Matrix of ``left * right`` -- ``right`` is applied first."""
    a, b, c, d, e, f = left
    aa, bb, cc, dd, ee, ff = right
    return (
        a * aa + c * bb,
        b * aa + d * bb,
        a * cc + c * dd,
        b * cc + d * dd,
        a * ee + c * ff + e,
        b * ee + d * ff + f,
    )


def scaling_matrix(sx, sy=None):
    return (sx, 0.0, 0.0, sx if sy is None else sy, 0.0, 0.0)


def translation_matrix(tx, ty=0.0):
    return (1.0, 0.0, 0.0, 1.0, tx, ty)


def rotation_matrix(angle_degrees):
    angle = math.radians(angle_degrees)
    cos_a, sin_a = math.cos(angle), math.sin(angle)
    return (cos_a, sin_a, -sin_a, cos_a, 0.0, 0.0)


def transform_point(matrix, point):
    a, b, c, d, e, f = matrix
    x, y = point
    return (a * x + c * y + e, b * x + d * y + f)


def parse_transform_list(value):
    """Parse a serialized SVG transform list into one affine matrix."""
    assert is_valid_transferlist(value), value
    matrix = IDENTITY
    position = 0
    for match in _TRANSFORM_RE.finditer(value):
        assert value[position:match.start()].strip(" ,\t\r\n") == ""
        position = match.end()
        name = match.group(1)
        numbers = [float(part) for part in re.split(r"[,\s]+", match.group(2).strip()) if part]
        if name == "matrix":
            operation = tuple(numbers)
        elif name == "translate":
            operation = translation_matrix(numbers[0], numbers[1] if len(numbers) > 1 else 0.0)
        elif name == "scale":
            operation = scaling_matrix(numbers[0], numbers[1] if len(numbers) > 1 else None)
        elif name == "rotate":
            operation = rotation_matrix(numbers[0])
            if len(numbers) == 3:
                # rotate(angle, cx, cy)
                operation = compose(
                    compose(translation_matrix(numbers[1], numbers[2]), operation),
                    translation_matrix(-numbers[1], -numbers[2]),
                )
        else:  # pragma: no cover - svgwrite never emits other transforms here
            raise AssertionError("unsupported transform: %s" % name)
        matrix = compose(matrix, operation)
    assert value[position:].strip(" ,\t\r\n") == ""
    return matrix


def parse_points(value):
    return [tuple(float(part) for part in token.split(",")) for token in value.split()]


def point_in_polygon(point, polygon):
    """Crossing-number hit test, the usual geometry used for picking."""
    x, y = point
    inside = False
    count = len(polygon)
    for index in range(count):
        x1, y1 = polygon[index]
        x2, y2 = polygon[(index + 1) % count]
        if (y1 > y) != (y2 > y):
            crossing_x = (x2 - x1) * (y - y1) / (y2 - y1) + x1
            if x < crossing_x:
                inside = not inside
    return inside


def signed_area(polygon):
    doubled = 0.0
    count = len(polygon)
    for index in range(count):
        x1, y1 = polygon[index]
        x2, y2 = polygon[(index + 1) % count]
        doubled += x1 * y2 - x2 * y1
    return doubled / 2.0


def local_name(element):
    return element.tag.rsplit("}", 1)[-1]


def xml_elements_by_id(xml_string, element_name):
    root = ET.fromstring(xml_string)
    return {
        element.attrib.get("id"): element
        for element in root.iter()
        if local_name(element) == element_name
    }


def hit_probes(spikes, r1, r2, rotation):
    """Probes that must hit/miss the star regardless of spike parity."""
    first_tip = polar(r1, rotation)
    second_tip = polar(r2, rotation + math.pi / spikes)
    edge_mid = ((first_tip[0] + second_tip[0]) / 2.0, (first_tip[1] + second_tip[1]) / 2.0)
    edge_radius = math.hypot(*edge_mid)
    edge_angle = math.atan2(edge_mid[1], edge_mid[0])
    return (
        ("center", (0.0, 0.0), True),
        ("inside_first_radius", polar(0.9 * r1, rotation), True),
        ("beyond_first_radius", polar(1.1 * r1, rotation), False),
        ("inside_second_radius", polar(0.9 * r2, rotation + math.pi / spikes), True),
        ("beyond_second_radius", polar(1.1 * r2, rotation + math.pi / spikes), False),
        ("inside_first_edge_mid", polar(0.9 * edge_radius, edge_angle), True),
        ("beyond_first_edge_mid", polar(1.1 * edge_radius, edge_angle), False),
    )


def build_nested_star(
    spikes, r1, r2, rotation, outer_translate, inner_scale, own_rotation,
    shape_id="star", **shape_attributes
):
    drawing = Drawing("star.svg", size=(400, 400))
    outer = drawing.add(Group(id="outer"))
    outer.translate(*outer_translate)
    inner = outer.add(Group(id="inner"))
    inner.scale(*inner_scale)
    polygon = inner.add(
        Polygon(points=star_points(spikes, r1, r2, rotation), id=shape_id, **shape_attributes)
    )
    polygon.rotate(own_rotation)
    return drawing, outer, inner, polygon


def test_star_alternates_radii_and_keeps_first_point_phase():
    """Odd and even spike counts follow one point-list layout."""
    for spikes in ODD_EVEN_SPIKES:
        for rotation in ROTATIONS:
            points = star_points(spikes, r1=10.0, r2=4.0, rotation=rotation)
            assert len(points) == 2 * spikes

            expected = [
                polar(10.0 if index % 2 == 0 else 4.0, rotation + index * math.pi / spikes)
                for index in range(2 * spikes)
            ]
            assert_close_points(points, expected)

            first = points[0]
            assert math.isclose(math.atan2(first[1], first[0]), rotation, abs_tol=1e-12)
            assert math.isclose(math.hypot(*first), 10.0, abs_tol=1e-12)

            radii = [math.hypot(*point) for point in points]
            assert radii[0::2] == pytest.approx([10.0] * spikes, abs=1e-12)
            assert radii[1::2] == pytest.approx([4.0] * spikes, abs=1e-12)


def test_star_radii_are_not_normalized_by_size():
    """``r1`` stays the first ring even when it is the smaller radius."""
    for spikes in ODD_EVEN_SPIKES:
        points = star_points(spikes, r1=4.0, r2=10.0, rotation=0.25)
        radii = [math.hypot(*point) for point in points]
        assert radii[0::2] == pytest.approx([4.0] * spikes, abs=1e-12)
        assert radii[1::2] == pytest.approx([10.0] * spikes, abs=1e-12)
        assert_close_point(points[0], polar(4.0, 0.25))


def test_star_winding_order_is_stable_for_odd_and_even_spikes():
    """Vertices advance counter-clockwise by a constant angular step."""
    for spikes in ODD_EVEN_SPIKES:
        for rotation in ROTATIONS:
            for r1, r2 in ((10.0, 4.0), (4.0, 10.0)):
                points = star_points(spikes, r1, r2, rotation)
                step = 2.0 * math.pi / len(points)
                assert math.isclose(step, math.pi / spikes, abs_tol=1e-12)

                angles = [math.atan2(point[1], point[0]) for point in points]
                deltas = [
                    (angles[index + 1] - angles[index]) % (2.0 * math.pi)
                    for index in range(len(angles) - 1)
                ]
                closing = (angles[0] - angles[-1]) % (2.0 * math.pi)
                assert deltas == pytest.approx([step] * (len(points) - 1), abs=1e-12)
                assert math.isclose(closing, step, abs_tol=1e-12)

                # positive signed area: same counter-clockwise winding for both parities
                expected_area = spikes * r1 * r2 * math.sin(math.pi / spikes)
                assert signed_area(points) == pytest.approx(expected_area, abs=1e-9)


def test_star_centroid_is_origin_for_all_parities():
    for spikes in ODD_EVEN_SPIKES:
        for rotation in ROTATIONS:
            assert_close_point(centroid(star_points(spikes, 10.0, 4.0, rotation)), (0.0, 0.0))


@pytest.mark.parametrize("config", NESTED_CONFIGS)
def test_composite_transform_changes_only_world_coordinates(config):
    spikes, r1, r2, rotation, outer_translate, inner_scale, own_rotation = config
    expected_local = star_points(spikes, r1, r2, rotation)
    drawing, outer, inner, polygon = build_nested_star(*config)
    xml_string = drawing.tostring()
    serialized = xml_elements_by_id(xml_string, "polygon")["star"]
    exported_points = parse_points(serialized.attrib["points"])

    # XML round trip must not bake any transform into the local geometry
    assert_close_points(exported_points, expected_local)

    parent_matrix = parse_transform_list(outer.attribs["transform"])
    inner_matrix = parse_transform_list(inner.attribs["transform"])
    own_matrix = parse_transform_list(serialized.attrib["transform"])
    assert parent_matrix == pytest.approx(translation_matrix(*outer_translate))
    assert inner_matrix == pytest.approx(scaling_matrix(*inner_scale))
    assert own_matrix == pytest.approx(rotation_matrix(own_rotation))

    groups = xml_elements_by_id(xml_string, "g")
    assert groups["outer"].attrib["transform"] == "translate(%s,%s)" % outer_translate
    assert groups["inner"].attrib["transform"] == "scale(%s,%s)" % inner_scale

    composite = compose(compose(parent_matrix, inner_matrix), own_matrix)
    assert composite != pytest.approx(IDENTITY)
    world_points = [transform_point(composite, point) for point in exported_points]
    assert_close_points(world_points, [transform_point(composite, point) for point in expected_local])

    # the map is rigid: vertex identity and ordering survive, and only world
    # space is affected -- the polygon's stored local list is not mutated
    det = composite[0] * composite[3] - composite[1] * composite[2]
    assert math.isclose(
        signed_area(world_points) / signed_area(exported_points), det, rel_tol=1e-9
    )
    assert len(world_points) == 2 * spikes
    for local, world in zip(exported_points, world_points):
        assert_close_point(world, transform_point(composite, local))
    assert_close_point(centroid(world_points), transform_point(composite, centroid(exported_points)))
    assert_close_points(polygon.points, expected_local)


def test_identity_composite_transform_preserves_coordinates():
    drawing, outer, inner, polygon = build_nested_star(
        5, 10.0, 4.0, 0.2, (0.0, 0.0), (1.0, 1.0), 0.0
    )
    xml_string = drawing.tostring()
    serialized = xml_elements_by_id(xml_string, "polygon")["star"]
    composite = compose(
        compose(
            parse_transform_list(outer.attribs["transform"]),
            parse_transform_list(inner.attribs["transform"]),
        ),
        parse_transform_list(serialized.attrib["transform"]),
    )
    assert composite == pytest.approx(IDENTITY)
    exported_points = parse_points(serialized.attrib["points"])
    assert_close_points(
        [transform_point(composite, point) for point in exported_points], exported_points
    )


@pytest.mark.parametrize(
    "spikes,r1,r2",
    [(5, 10.0, 4.0), (6, 4.0, 10.0), (7, 10.0, 7.0), (8, 3.0, 20.0)],
)
def test_hit_testing_agrees_in_local_and_world_space(spikes, r1, r2):
    rotation = 0.15
    drawing, outer, inner, _ = build_nested_star(
        spikes, r1, r2, rotation, (12.0, -5.0), (2.0, 1.5), 25.0
    )
    xml_string = drawing.tostring()
    serialized = xml_elements_by_id(xml_string, "polygon")["star"]
    local_points = parse_points(serialized.attrib["points"])
    composite = compose(
        compose(
            parse_transform_list(outer.attribs["transform"]),
            parse_transform_list(inner.attribs["transform"]),
        ),
        parse_transform_list(serialized.attrib["transform"]),
    )
    world_points = [transform_point(composite, point) for point in local_points]

    for name, local_probe, expected in hit_probes(spikes, r1, r2, rotation):
        assert point_in_polygon(local_probe, local_points) is expected, name
        assert point_in_polygon(transform_point(composite, local_probe), world_points) is expected, name

    # the centroid is a hit in both spaces
    assert point_in_polygon((0.0, 0.0), local_points)
    assert point_in_polygon(transform_point(composite, (0.0, 0.0)), world_points)


def test_sibling_stars_do_not_share_points_or_attributes():
    drawing = Drawing("siblings.svg", size=(400, 400))
    group = drawing.add(Group(id="group"))
    group.translate(5.0, 7.0)

    first = group.add(
        Polygon(
            star_points(5, 10.0, 4.0, 0.2),
            id="first",
            fill="#ff0000",
            stroke="#000080",
            stroke_width=2,
        )
    )
    second = group.add(Polygon(star_points(6, 4.0, 10.0, -0.3), id="second", fill="#00ff00"))
    first.rotate(10.0)
    second.translate(3.0, 4.0)

    # building and transforming the second polygon left the first untouched
    assert_close_points(first.points, star_points(5, 10.0, 4.0, 0.2))
    assert first.attribs["fill"] == "#ff0000"
    assert first.attribs["stroke"] == "#000080"
    assert first.attribs["transform"] == "rotate(10.0)"

    xml_string = drawing.tostring()
    exported = xml_elements_by_id(xml_string, "polygon")
    assert set(exported) == {"first", "second"}
    assert exported["first"].attrib["fill"] == "#ff0000"
    assert exported["second"].attrib["fill"] == "#00ff00"
    assert exported["first"].attrib["transform"] == "rotate(10.0)"
    assert exported["second"].attrib["transform"] == "translate(3.0,4.0)"
    first_points = parse_points(exported["first"].attrib["points"])
    second_points = parse_points(exported["second"].attrib["points"])
    assert_close_points(first_points, first.points)
    assert_close_points(second_points, second.points)
    assert point_in_polygon((0.0, 0.0), first_points)

    # parity survives nested-group export: 5 spikes -> 10 points, 6 -> 12
    assert len(first_points) == 2 * 5
    assert len(second_points) == 2 * 6
    assert math.isclose(math.hypot(*first_points[0]), 10.0, abs_tol=1e-9)
    assert math.isclose(math.hypot(*second_points[0]), 4.0, abs_tol=1e-9)
    assert math.isclose(
        math.atan2(second_points[0][1], second_points[0][0]), -0.3, abs_tol=1e-12
    )

    # a probe inside one star's tip region misses the sibling's notch region,
    # so the two exported point lists are still geometrically independent
    inside_first_tip = polar(9.5, 0.2)
    inside_second_notch = polar(9.5, -0.3 + math.pi / 6)
    assert point_in_polygon(inside_first_tip, first_points)
    assert not point_in_polygon(inside_first_tip, second_points)
    assert not point_in_polygon(inside_second_notch, first_points)
    assert point_in_polygon(inside_second_notch, second_points)


def test_polygon_copies_points_and_preserves_existing_attributes():
    shared = star_points(7, 10.0, 4.0, 0.0)
    shared_count = len(shared)
    first = Polygon(shared, id="first", transform="rotate(5)")
    second = Polygon(shared, id="second", transform="rotate(5)")

    first.points.append((12345.0, 67890.0))
    first["opacity"] = 0.5
    # neither the other polygon nor the caller's list may alias the copy
    assert len(second.points) == shared_count
    assert (12345.0, 67890.0) not in second.points
    assert len(shared) == shared_count
    assert "opacity" not in second.attribs

    # an own transform is appended, existing attributes stay intact
    second.translate(3.0, 4.0)
    second.scale(2.0)
    assert second.attribs["transform"] == "rotate(5) translate(3.0,4.0) scale(2.0)"
    assert is_valid_transferlist(second.attribs["transform"])

    xml_string = second.tostring()
    exported = xml_elements_by_id(xml_string, "polygon")["second"]
    exported_points = parse_points(exported.attrib["points"])
    assert_close_points(exported_points, shared)
    assert len(exported_points) == 2 * 7
    assert not point_in_polygon((12345.0, 67890.0), exported_points)
    assert exported.attrib["transform"] == second.attribs["transform"]
    assert point_in_polygon((0.0, 0.0), parse_points(exported.attrib["points"]))
