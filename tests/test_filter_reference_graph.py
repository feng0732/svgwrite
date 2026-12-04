#!/usr/bin/env python
#coding:utf-8
# Author:  mozman --<mozman@gmx.at>
# Purpose: contract tests for filter-primitive reference graphs
# Created: 04.12.2026
# Copyright (C) 2026, Manfred Moitzi
# License: MIT License

"""
Reference-locality contract for filter instances sharing one document.

The SVG filter model (SVG 1.1, chapter 15) scopes every named intermediate
result (the ``result`` attribute) and every reference to one (``in``,
``in2`` and ``feMergeNode/@in``) to the *same* ``<filter>`` element.  When
several filter instances live in one document they may therefore reuse the
same result names, repeat the same input and reorder their primitives
without ever influencing each other.

These tests never inspect python object state: every assertion is derived
from the generated XML so that the contract survives internal refactoring.
Each document is parsed back into a per-filter reference graph and the
graphs are checked for

* **locality** - a reference resolves to a result produced inside the same
  filter (or to a standard input such as ``SourceGraphic``), never to a
  result produced by another filter instance,
* **uniqueness** - every result name inside one filter identifies exactly
  one producing primitive, even when the same name is reused by another
  filter instance,
* **ordering** - the ordered input relations (including repeated inputs
  and the ``feMergeNode`` sequence) round-trip exactly as declared.
"""

import unittest
import xml.etree.ElementTree as etree

import svgwrite
from svgwrite import filters

SVG_NS = 'http://www.w3.org/2000/svg'

# the input keywords every filter may reference without a producing primitive
STANDARD_INPUTS = frozenset((
    'SourceGraphic',
    'SourceAlpha',
    'BackgroundImage',
    'BackgroundAlpha',
    'FillPaint',
    'StrokePaint',
))


def _local(tag):
    """Strip the XML namespace from an element tag."""
    return tag.split('}', 1)[1] if '}' in tag else tag


class FilterGraph(object):
    """Reference graph of one ``<filter>`` element, rebuilt from its XML."""

    def __init__(self, filter_element):
        self.element = filter_element
        # ordered list of primitive tags, documents the primitive ordering
        self.primitive_order = []
        # result name -> tag of the unique primitive producing it
        self.results = {}
        # primitive tag -> ordered list of its input references
        self.inputs = {}
        self._build(filter_element)

    def _build(self, filter_element):
        for primitive in filter_element:
            name = _local(primitive.tag)
            self.primitive_order.append(name)
            inputs = []
            if 'in' in primitive.attrib:
                inputs.append(('in', primitive.get('in')))
            if 'in2' in primitive.attrib:
                inputs.append(('in2', primitive.get('in2')))
            # feMerge carries its ordered input relations in feMergeNode children
            for child in primitive:
                if _local(child.tag) == 'feMergeNode':
                    inputs.append(('feMergeNode', child.get('in')))
            self.inputs[name] = inputs
            if 'result' in primitive.attrib:
                result = primitive.get('result')
                # uniqueness: one result name maps to exactly one producer
                if result in self.results:
                    raise AssertionError(
                        "duplicate result %r in one filter: produced by both "
                        "<%s> and <%s>" % (result, self.results[result], name))
                self.results[result] = name

    def references(self):
        """All input references as ``(primitive, slot, target)`` triples,
        in document order."""
        for name in self.primitive_order:
            for slot, target in self.inputs[name]:
                yield name, slot, target


def parse_filter_graphs(xml_string):
    """Parse generated XML and return the ordered list of FilterGraphs.

    Accepts both full documents (default SVG namespace) and standalone
    ``<filter>`` fragments (no namespace) as produced by ``Filter.tostring``.
    """
    root = etree.fromstring(xml_string)
    filter_elements = [element for element in root.iter()
                       if _local(element.tag) == 'filter']
    return [FilterGraph(element) for element in filter_elements]


def build_document(*filter_objects):
    """Put several pre-built filter instances into one document and return
    the serialized XML."""
    drawing = svgwrite.Drawing(debug=False)
    for filter_object in filter_objects:
        drawing.defs.add(filter_object)
    return drawing.tostring()


class TestSameNameResultsAreLocal(unittest.TestCase):
    """Two filter instances reuse the identical intermediate result names.

    Each reference must resolve to the result of its *own* filter; the
    shared names must never collapse into one global, cross-filter result.
    """

    def _build_shadow_filter(self, deviation, dx, dy, mode):
        f = filters.Filter(debug=False)
        f.feGaussianBlur('SourceGraphic', stdDeviation=deviation, result='blur')
        f.feOffset('blur', dx=dx, dy=dy, result='shadow')
        f.feBlend('SourceGraphic', in2='shadow', mode=mode)
        return f

    def test_same_named_results_do_not_cross_resolve(self):
        first = self._build_shadow_filter(2, 4, 4, 'normal')
        second = self._build_shadow_filter(5, 10, 10, 'multiply')

        graphs = parse_filter_graphs(build_document(first, second))
        self.assertEqual(len(graphs), 2)

        for graph in graphs:
            # the result names are identical in both filters ...
            self.assertEqual(set(graph.results), {'blur', 'shadow'})
            for primitive, slot, target in graph.references():
                if target in STANDARD_INPUTS:
                    continue
                # ... but every reference resolves inside the same filter
                self.assertIn(target, graph.results,
                              "%r on <%s> leaves its own filter" % (target, primitive))

    def test_each_result_name_has_one_unique_producer_per_filter(self):
        first = self._build_shadow_filter(2, 4, 4, 'normal')
        second = self._build_shadow_filter(5, 10, 10, 'multiply')

        graphs = parse_filter_graphs(build_document(first, second))
        # same producer structure in each independently scoped graph
        expected_producers = {'blur': 'feGaussianBlur', 'shadow': 'feOffset'}
        for graph in graphs:
            self.assertEqual(graph.results, expected_producers)

    def test_parameter_differences_survive_the_shared_names(self):
        # the actual primitive attributes prove which filter owns which result
        first = self._build_shadow_filter(2, 4, 4, 'normal')
        second = self._build_shadow_filter(5, 10, 10, 'multiply')
        xml = build_document(first, second)

        root = etree.fromstring(xml)
        blur_elements = [el for el in root.iter()
                         if _local(el.tag) == 'feGaussianBlur']
        self.assertEqual([b.get('stdDeviation') for b in blur_elements],
                         ['2', '5'])
        blend_elements = [el for el in root.iter()
                          if _local(el.tag) == 'feBlend']
        self.assertEqual([b.get('mode') for b in blend_elements],
                         ['normal', 'multiply'])


class TestNestedMergeGraph(unittest.TestCase):
    """A filter feeding nested results into feMerge.

    The merge nodes reference results produced earlier in the same filter
    and their order is part of the ordered input relation.
    """

    def test_merge_nodes_reference_local_results_in_order(self):
        f = filters.Filter(debug=False)
        f.feGaussianBlur('SourceAlpha', stdDeviation=2, result='softBlur')
        f.feOffset('softBlur', dx=3, dy=3, result='offsetBlur')
        f.feFlood(flood_color='black', result='color')
        f.feComposite('color', in2='offsetBlur', operator='in', result='shadow')
        f.feMerge(['offsetBlur', 'shadow', 'SourceGraphic'])

        graph, = parse_filter_graphs(f.tostring())

        self.assertEqual(graph.results, {
            'softBlur': 'feGaussianBlur',
            'offsetBlur': 'feOffset',
            'color': 'feFlood',
            'shadow': 'feComposite',
        })

        merge_inputs = [target for primitive, slot, target in graph.references()
                        if primitive == 'feMerge']
        # feMergeNode order is an ordered input relation
        self.assertEqual(merge_inputs,
                         ['offsetBlur', 'shadow', 'SourceGraphic'])
        for target in merge_inputs:
            self.assertTrue(target in graph.results or target in STANDARD_INPUTS)

        # the composite explicitly binds its two input slots in fixed order
        composite_inputs = [(slot, target)
                            for primitive, slot, target in graph.references()
                            if primitive == 'feComposite']
        self.assertEqual(composite_inputs,
                         [('in', 'color'), ('in2', 'offsetBlur')])

    def test_nested_merge_inside_multi_instance_document(self):
        first = filters.Filter(debug=False)
        first.feGaussianBlur('SourceGraphic', stdDeviation=1, result='layer')
        first.feMerge(['layer', 'SourceGraphic'])

        second = filters.Filter(debug=False)
        second.feGaussianBlur('SourceGraphic', stdDeviation=9, result='layer')
        second.feMerge(['SourceGraphic', 'layer'])

        graphs = parse_filter_graphs(build_document(first, second))
        self.assertEqual(len(graphs), 2)

        first_merge = [t for p, s, t in graphs[0].references() if p == 'feMerge']
        second_merge = [t for p, s, t in graphs[1].references() if p == 'feMerge']
        # identical result name, opposite merge order - both stay local
        self.assertEqual(first_merge, ['layer', 'SourceGraphic'])
        self.assertEqual(second_merge, ['SourceGraphic', 'layer'])


class TestRepeatedInputs(unittest.TestCase):
    """The same input may feed several primitives and several input slots.

    Repeating an input must not deduplicate or reorder the relations.
    """

    def test_same_result_consumed_by_multiple_primitives(self):
        f = filters.Filter(debug=False)
        f.feGaussianBlur('SourceGraphic', stdDeviation=2, result='blur')
        f.feOffset('blur', dx=5, dy=5, result='offset')
        f.feComposite('blur', in2='offset', operator='over', result='combo')
        f.feBlend('blur', in2='combo', mode='normal')

        graph, = parse_filter_graphs(f.tostring())

        consumers = [(primitive, slot)
                     for primitive, slot, target in graph.references()
                     if target == 'blur']
        # 'blur' is consumed three times and every relation is retained
        self.assertEqual(consumers, [
            ('feOffset', 'in'),
            ('feComposite', 'in'),
            ('feBlend', 'in'),
        ])

    def test_same_input_repeated_in_one_primitive(self):
        f = filters.Filter(debug=False)
        f.feTurbulence(type_='fractalNoise', result='noise')
        # both input slots of feComposite bound to the same intermediate
        f.feComposite('noise', in2='noise', operator='arithmetic')

        graph, = parse_filter_graphs(f.tostring())
        composite_inputs = [(slot, target)
                            for primitive, slot, target in graph.references()
                            if primitive == 'feComposite']
        self.assertEqual(composite_inputs,
                         [('in', 'noise'), ('in2', 'noise')])

    def test_duplicate_merge_nodes_keep_multiplicity_and_order(self):
        f = filters.Filter(debug=False)
        f.feGaussianBlur('SourceGraphic', stdDeviation=2, result='blur')
        f.feMerge(['blur', 'blur', 'SourceGraphic', 'blur'])

        graph, = parse_filter_graphs(f.tostring())
        merge_inputs = [target for primitive, slot, target in graph.references()
                        if primitive == 'feMerge']
        self.assertEqual(merge_inputs,
                         ['blur', 'blur', 'SourceGraphic', 'blur'])


class TestReorderedCompositeGraph(unittest.TestCase):
    """Two filters built from the same primitives in different order.

    Reordering primitives must produce distinct, still locally resolvable
    graphs rather than a canonicalized shared graph.
    """

    def test_reordered_primitives_keep_their_own_reference_chains(self):
        # filter A: blur -> offset -> composite on top
        first = filters.Filter(debug=False)
        first.feGaussianBlur('SourceGraphic', stdDeviation=2, result='step1')
        first.feOffset('step1', dx=3, dy=3, result='step2')
        first.feComposite('SourceGraphic', in2='step2', operator='over')

        # filter B: same names, but offset is built before the blur and the
        # final composite consumes them in reversed slot order
        second = filters.Filter(debug=False)
        second.feOffset('SourceGraphic', dx=8, dy=8, result='step2')
        second.feGaussianBlur('step2', stdDeviation=4, result='step1')
        second.feComposite('step1', in2='SourceGraphic', operator='in')

        graphs = parse_filter_graphs(build_document(first, second))
        first_graph, second_graph = graphs

        # primitive order round-trips instead of being canonicalized
        self.assertEqual(first_graph.primitive_order,
                         ['feGaussianBlur', 'feOffset', 'feComposite'])
        self.assertEqual(second_graph.primitive_order,
                         ['feOffset', 'feGaussianBlur', 'feComposite'])

        # result names coincide ...
        self.assertEqual(first_graph.results, second_graph.results)
        # ... yet each name points at a different local producer
        self.assertEqual(first_graph.results['step1'], 'feGaussianBlur')
        self.assertEqual(second_graph.results['step1'], 'feGaussianBlur')
        self.assertEqual(first_graph.results['step2'], 'feOffset')
        self.assertEqual(second_graph.results['step2'], 'feOffset')

        # every chain stays resolvable inside its own filter
        for graph in graphs:
            for primitive, slot, target in graph.references():
                if target not in STANDARD_INPUTS:
                    self.assertIn(target, graph.results)

        # the reordered composite keeps its distinct slot bindings
        first_composite = [(s, t) for p, s, t in first_graph.references()
                           if p == 'feComposite']
        second_composite = [(s, t) for p, s, t in second_graph.references()
                            if p == 'feComposite']
        self.assertEqual(first_composite,
                         [('in', 'SourceGraphic'), ('in2', 'step2')])
        self.assertEqual(second_composite,
                         [('in', 'step1'), ('in2', 'SourceGraphic')])

    def test_appending_inputs_after_earlier_primitives_extends_the_graph(self):
        """Inputs appended after an existing primitive extend, never replace,
        earlier relations."""
        f = filters.Filter(debug=False)
        f.feGaussianBlur('SourceGraphic', stdDeviation=1, result='a')
        first_merge = f.feMerge(['a'])
        # later additions must not overwrite the already declared merge input
        f.feGaussianBlur('SourceGraphic', stdDeviation=7, result='b')
        first_merge.feMergeNode(('b',))
        f.feMerge(['b', 'a'])

        graph, = parse_filter_graphs(f.tostring())
        merges = [node for node in graph.element.iter()
                  if _local(node.tag) == 'feMerge']
        self.assertEqual(len(merges), 2)

        first_inputs = [n.get('in') for n in merges[0]
                        if _local(n.tag) == 'feMergeNode']
        second_inputs = [n.get('in') for n in merges[1]
                         if _local(n.tag) == 'feMergeNode']
        self.assertEqual(first_inputs, ['a', 'b'])
        self.assertEqual(second_inputs, ['b', 'a'])


class TestStandardInputReferences(unittest.TestCase):
    """Standard inputs need no producing primitive and remain local too."""

    def test_standard_inputs_resolve_without_local_result(self):
        f = filters.Filter(debug=False)
        f.feGaussianBlur('SourceAlpha', stdDeviation=2, result='blur')
        f.feBlend('SourceGraphic', in2='blur', mode='normal')

        graph, = parse_filter_graphs(f.tostring())
        targets = {target for _, _, target in graph.references()}
        self.assertIn('SourceGraphic', targets)
        self.assertIn('SourceAlpha', targets)
        for target in targets:
            self.assertTrue(target in graph.results or target in STANDARD_INPUTS)


class TestSingleInstanceBackwardCompatibility(unittest.TestCase):
    """Documents produced through the existing Filter interface keep working.

    Both the direct ``filters.Filter()`` construction and the
    ``Drawing.filter()`` factory (with auto ids and ``url(#id)`` references
    from shapes) must serialize to the same reference graph.
    """

    def test_direct_filter_serialization_is_unchanged(self):
        f = filters.Filter(profile='full', debug=True)
        f.feGaussianBlur('SourceGraphic', stdDeviation=2, result='blur')
        f.feOffset('blur', dx=4, dy=4)
        # exact XML string locks the established serialization format
        self.assertEqual(
            f.tostring(),
            '<filter><feGaussianBlur in="SourceGraphic" result="blur" '
            'stdDeviation="2" /><feOffset dx="4" dy="4" in="blur" /></filter>')

    def test_drawing_factory_document_round_trips(self):
        drawing = svgwrite.Drawing(debug=True)
        f = drawing.defs.add(drawing.filter())
        f.feGaussianBlur('SourceGraphic', stdDeviation=2, result='blur')
        f.feOffset('blur', dx=3, dy=3)
        circle = drawing.circle(center=(10, 10), r=5,
                                filter=f.get_funciri())
        drawing.add(circle)

        xml = drawing.tostring()
        graph, = parse_filter_graphs(xml)
        self.assertEqual(graph.results, {'blur': 'feGaussianBlur'})
        offset_inputs = [(s, t) for p, s, t in graph.references()
                         if p == 'feOffset']
        self.assertEqual(offset_inputs, [('in', 'blur')])

        # the shape still points at the filter through its generated funciri
        root = etree.fromstring(xml)
        filter_element = next(el for el in root.iter()
                              if _local(el.tag) == 'filter')
        filter_id = filter_element.get('id')
        circle_element = next(el for el in root.iter()
                              if _local(el.tag) == 'circle')
        self.assertEqual(circle_element.get('filter'), 'url(#%s)' % filter_id)

    def test_feMerge_interface_serialization_is_unchanged(self):
        f = filters.Filter()
        f.feMerge(['Layer1', 'Layer2'])
        self.assertEqual(
            f.tostring(),
            '<filter><feMerge><feMergeNode in="Layer1" />'
            '<feMergeNode in="Layer2" /></feMerge></filter>')

    def test_empty_filter_remains_valid(self):
        f = filters.Filter(profile='full', debug=True)
        graph, = parse_filter_graphs(f.tostring())
        self.assertEqual(graph.primitive_order, [])
        self.assertEqual(list(graph.references()), [])


if __name__ == '__main__':
    unittest.main()
