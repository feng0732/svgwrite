#!/usr/bin/env python
#coding:utf-8
# Author:  mozman --<mozman@gmx.at>
# Purpose: test embedded font resource life-cycle contracts
# Created: 2022
# Copyright (C) 2022, Manfred Moitzi
# License: MIT License
"""
Contract tests for the offline font embedding life-cycle:

* reading fonts from bytes / files,
* resource de-duplication by font bytes,
* CSS generation that keeps family name and resource identity together,
* serialization through every output overload (tostring/write/save/saveas),
* and a fully self-contained result for renderers without the original font
  directory.
"""
import base64
import re
import tempfile
import unittest
from io import StringIO
from pathlib import Path

from svgwrite.drawing import Drawing
from svgwrite.fontregistry import FontRegistry, FontResource, FONT_TEMPLATE

TTF_MIME = "application/x-font-ttf"
OTF_MIME = "application/x-font-opentype"

# synthetic, but deterministic font payloads - no real font file is required
# to exercise the resource life-cycle.
FONT_A = bytes(range(256)) + b"font-alpha-payload"
FONT_B = b"the-quick-brown-fox" * 16
FONT_C = b"another-distinct-font-family" * 8

DATA_URL_RE = re.compile(r"url\((?:&quot;|\")(data:([^;]+);[^,]*?,([A-Za-z0-9+/=]+))(?:&quot;|\")\)")
FAMILY_RE = re.compile(r'font-family: (?:&quot;|")([^&"]+)(?:&quot;|")')


def decode_data_url(url):
    """ Split a ``data:<mime>;...;base64,<payload>`` URL into mime and bytes. """
    header, payload = url.split(",", 1)
    mime = header[len("data:"):].split(";", 1)[0]
    return mime, base64.b64decode(payload)


def data_urls(serialized):
    return [match[0] for match in DATA_URL_RE.findall(serialized)]


def font_style_count(dwg):
    return sum(1 for e in dwg.defs.elements if e.elementname == 'style')


class TestFontResourceIdentity(unittest.TestCase):
    def test_identity_derived_from_bytes_not_name(self):
        r1 = FontResource(FONT_A, TTF_MIME)
        r2 = FontResource(FONT_A, TTF_MIME)
        r3 = FontResource(FONT_B, TTF_MIME)
        self.assertEqual(r1, r2)
        self.assertEqual(hash(r1), hash(r2))
        self.assertNotEqual(r1, r3)

    def test_data_url_roundtrips_exact_bytes(self):
        resource = FontResource(FONT_A, TTF_MIME)
        mime, decoded = decode_data_url(resource.data_url)
        self.assertEqual(mime, TTF_MIME)
        self.assertEqual(decoded, FONT_A)

    def test_same_bytes_different_mime_are_distinct_resources(self):
        ttf = FontResource(FONT_A, TTF_MIME)
        otf = FontResource(FONT_A, OTF_MIME)
        self.assertNotEqual(ttf, otf)

    def test_css_binds_family_name_to_resource_identity(self):
        resource = FontResource(FONT_A, TTF_MIME)
        css = resource.css("Serif Alpha")
        expected = FONT_TEMPLATE.format(name="Serif Alpha",
                                        data=resource.data_url)
        self.assertEqual(css, expected)
        self.assertIn('font-family: "Serif Alpha"', css)
        self.assertIn(resource.data_url, css)


class TestFontRegistry(unittest.TestCase):
    def setUp(self):
        self.registry = FontRegistry()

    def test_register_returns_resource_and_creates_binding(self):
        resource, created = self.registry.register("Alpha", FONT_A, TTF_MIME)
        self.assertTrue(created)
        self.assertIsInstance(resource, FontResource)
        self.assertIn("Alpha", self.registry)
        self.assertEqual(self.registry.get("Alpha"), resource)
        self.assertEqual(self.registry.font_names, ["Alpha"])
        self.assertEqual(self.registry.resources, [resource])

    def test_repeated_registration_same_font_shares_resource(self):
        first, created1 = self.registry.register("Alpha", FONT_A, TTF_MIME)
        second, created2 = self.registry.register("Alpha", FONT_A, TTF_MIME)
        self.assertTrue(created1)
        self.assertFalse(created2)
        # the very same resource object is shared - one embedded payload
        self.assertIs(first, second)
        self.assertEqual(len(self.registry), 1)
        self.assertEqual(len(self.registry.resources), 1)
        self.assertEqual(self.registry.font_names, ["Alpha"])

    def test_same_bytes_under_new_family_shares_resource(self):
        first, _ = self.registry.register("Alpha", FONT_A, TTF_MIME)
        second, created = self.registry.register("Alpha Alias", FONT_A, TTF_MIME)
        self.assertTrue(created)
        self.assertIs(first, second)
        self.assertEqual(len(self.registry.resources), 1)
        self.assertEqual(len(self.registry), 2)
        self.assertEqual(self.registry.font_names, ["Alpha", "Alpha Alias"])

    def test_different_fonts_cannot_alias_same_family_name(self):
        self.registry.register("Alpha", FONT_A, TTF_MIME)
        with self.assertRaises(ValueError):
            self.registry.register("Alpha", FONT_B, TTF_MIME)
        # the original binding is untouched
        resource = self.registry.get("Alpha")
        _, decoded = decode_data_url(resource.data_url)
        self.assertEqual(decoded, FONT_A)
        self.assertEqual(self.registry.font_names, ["Alpha"])

    def test_registration_failure_leaves_no_half_finished_state(self):
        self.registry.register("Alpha", FONT_A, TTF_MIME)
        resources_before = list(self.registry.resources)
        with self.assertRaises(ValueError):
            self.registry.register("Alpha", FONT_B, TTF_MIME)
        self.assertEqual(self.registry.resources, resources_before)
        self.assertEqual(self.registry.font_names, ["Alpha"])
        self.assertEqual(len(self.registry), 1)

    def test_different_fonts_get_different_resources(self):
        a, _ = self.registry.register("Alpha", FONT_A, TTF_MIME)
        b, _ = self.registry.register("Beta", FONT_B, TTF_MIME)
        self.assertIsNot(a, b)
        self.assertEqual(len(self.registry.resources), 2)
        self.assertEqual(self.registry.font_names, ["Alpha", "Beta"])

    def test_css_blocks_keep_registration_order(self):
        self.registry.register("Alpha", FONT_A, TTF_MIME)
        self.registry.register("Beta", FONT_B, TTF_MIME)
        self.registry.register("Gamma", FONT_C, OTF_MIME)
        blocks = self.registry.css_blocks()
        self.assertEqual(len(blocks), 3)
        names = FAMILY_RE.findall("".join(blocks))
        self.assertEqual(names, ["Alpha", "Beta", "Gamma"])

    def test_each_css_block_matches_its_own_bytes(self):
        self.registry.register("Alpha", FONT_A, TTF_MIME)
        self.registry.register("Beta", FONT_B, TTF_MIME)
        for name, payload in (("Alpha", FONT_A), ("Beta", FONT_B)):
            css = self.registry.css_for(name)
            url = DATA_URL_RE.findall(css)[0][0]
            mime, decoded = decode_data_url(url)
            self.assertEqual(decoded, payload)
            self.assertIn('font-family: "{}"'.format(name), css)

    def test_stylesheet_concatenates_all_blocks(self):
        self.registry.register("Alpha", FONT_A, TTF_MIME)
        self.registry.register("Beta", FONT_B, TTF_MIME)
        sheet = self.registry.stylesheet()
        self.assertEqual(sheet,
                         self.registry.css_for("Alpha")
                         + self.registry.css_for("Beta"))

    def test_unknown_family_lookup_raises(self):
        with self.assertRaises(KeyError):
            self.registry.get("Not Registered")

    def test_font_names_returns_copy(self):
        self.registry.register("Alpha", FONT_A, TTF_MIME)
        names = self.registry.font_names
        names.append("mutated")
        self.assertEqual(self.registry.font_names, ["Alpha"])


class TestDrawingFontEmbedding(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.font_a = Path(self.tmp.name) / "alpha.ttf"
        self.font_b = Path(self.tmp.name) / "beta.ttf"
        self.font_a.write_bytes(FONT_A)
        self.font_b.write_bytes(FONT_B)

    def tearDown(self):
        self.tmp.cleanup()

    def test_embed_font_reads_file_and_registers_resource(self):
        dwg = Drawing()
        resource = dwg.embed_font("Alpha", str(self.font_a))
        self.assertEqual(dwg.fonts.font_names, ["Alpha"])
        _, decoded = decode_data_url(resource.data_url)
        self.assertEqual(decoded, FONT_A)
        # one @font-face <style> exists in defs
        self.assertEqual(font_style_count(dwg), 1)

    def test_embed_font_data_accepts_raw_bytes(self):
        dwg = Drawing()
        resource = dwg.embed_font_data("Alpha", FONT_A, TTF_MIME)
        _, decoded = decode_data_url(resource.data_url)
        self.assertEqual(decoded, FONT_A)
        self.assertEqual(font_style_count(dwg), 1)

    def test_repeated_embed_same_font_shares_single_resource(self):
        dwg = Drawing()
        first = dwg.embed_font("Alpha", str(self.font_a))
        second = dwg.embed_font("Alpha", str(self.font_a))
        self.assertIs(first, second)
        # still one resource and exactly one style element
        self.assertEqual(len(dwg.fonts.resources), 1)
        self.assertEqual(font_style_count(dwg), 1)
        serialized = dwg.tostring()
        self.assertEqual(len(data_urls(serialized)), 1)

    def test_same_file_registered_twice_from_different_paths(self):
        other_path = Path(self.tmp.name) / "alpha_copy.ttf"
        other_path.write_bytes(FONT_A)
        dwg = Drawing()
        first = dwg.embed_font("Alpha", str(self.font_a))
        second = dwg.embed_font("Alpha", str(other_path))
        self.assertIs(first, second)
        self.assertEqual(len(dwg.fonts.resources), 1)
        self.assertEqual(font_style_count(dwg), 1)

    def test_different_fonts_do_not_alias_each_other(self):
        dwg = Drawing()
        a = dwg.embed_font("Alpha", str(self.font_a))
        b = dwg.embed_font("Beta", str(self.font_b))
        self.assertIsNot(a, b)
        self.assertEqual(len(dwg.fonts.resources), 2)
        serialized = dwg.tostring()
        urls = data_urls(serialized)
        self.assertEqual(len(urls), 2)
        payloads = [decode_data_url(url)[1] for url in urls]
        self.assertIn(FONT_A, payloads)
        self.assertIn(FONT_B, payloads)

    def test_reusing_family_name_for_different_bytes_fails_atomically(self):
        dwg = Drawing()
        dwg.embed_font("Alpha", str(self.font_a))
        serialized_before = dwg.tostring()
        with self.assertRaises(ValueError):
            dwg.embed_font_data("Alpha", FONT_B, TTF_MIME)
        # no extra style, registry and serialized output unchanged
        self.assertEqual(font_style_count(dwg), 1)
        self.assertEqual(dwg.fonts.font_names, ["Alpha"])
        self.assertEqual(dwg.tostring(), serialized_before)

    def test_missing_file_leaves_no_half_finished_style(self):
        dwg = Drawing()
        missing = str(Path(self.tmp.name) / "does_not_exist.ttf")
        with self.assertRaises(FileNotFoundError):
            dwg.embed_font("Ghost", missing)
        self.assertEqual(dwg.fonts.font_names, [])
        self.assertEqual(len(dwg.fonts.resources), 0)
        self.assertEqual(font_style_count(dwg), 0)
        self.assertNotIn("@font-face", dwg.tostring())

    def test_existing_text_references_unchanged_by_later_registration(self):
        dwg = Drawing()
        dwg.embed_font("Alpha", str(self.font_a))
        text = dwg.text("typeset in Alpha", insert=(10, 20),
                        font_family="Alpha")
        xml_before = text.tostring()
        whole_before = dwg.tostring()
        # a later, unrelated registration must not rewrite existing nodes
        dwg.embed_font_data("Beta", FONT_B, TTF_MIME)
        self.assertEqual(text.tostring(), xml_before)
        whole_after = dwg.tostring()
        # the pre-existing Alpha block is present byte-for-byte in the new
        # output; only an additional Beta block was appended
        self.assertIn(
            dwg.fonts.get("Alpha").css("Alpha"),
            whole_after)
        self.assertTrue(whole_after.startswith(
            whole_before[:whole_before.index("</defs>")]))

    def test_tostring_is_self_contained(self):
        dwg = Drawing()
        dwg.embed_font("Alpha", str(self.font_a))
        dwg.embed_font_data("Beta", FONT_B, TTF_MIME)
        serialized = dwg.tostring()
        urls = data_urls(serialized)
        self.assertEqual(len(urls), 2)
        for url in urls:
            self.assertTrue(url.startswith("data:application/"))
            # a self-contained font source never points at the network
            self.assertNotIn("http://", url)
            self.assertNotIn("https://", url)
        # no local font path leaks into the document
        self.assertNotIn(str(self.font_a), serialized)
        # every payload decodes back to the registered bytes
        decoded = {decode_data_url(url)[1] for url in urls}
        self.assertEqual(decoded, {FONT_A, FONT_B})

    def test_write_overload_contains_embedded_resource(self):
        dwg = Drawing()
        dwg.embed_font("Alpha", str(self.font_a))
        stream = StringIO()
        dwg.write(stream)
        output = stream.getvalue()
        stream.close()
        self.assertIn("<?xml version=", output)
        urls = data_urls(output)
        self.assertEqual(len(urls), 1)
        self.assertEqual(decode_data_url(urls[0])[1], FONT_A)

    def test_write_pretty_contains_embedded_resource(self):
        dwg = Drawing()
        dwg.embed_font("Alpha", str(self.font_a))
        stream = StringIO()
        dwg.write(stream, pretty=True, indent=2)
        output = stream.getvalue()
        stream.close()
        urls = data_urls(output)
        self.assertEqual(len(urls), 1)
        self.assertEqual(decode_data_url(urls[0])[1], FONT_A)

    def test_save_and_saveas_are_self_contained(self):
        target = Path(self.tmp.name) / "saved.svg"
        dwg = Drawing(str(target))
        dwg.embed_font("Alpha", str(self.font_a))
        dwg.save()
        on_disk = target.read_text(encoding="utf-8")
        self.assertEqual(decode_data_url(data_urls(on_disk)[0])[1], FONT_A)
        self.assertNotIn(str(self.font_a), on_disk)

        target2 = Path(self.tmp.name) / "saved_as.svg"
        dwg.saveas(str(target2), pretty=True)
        on_disk2 = target2.read_text(encoding="utf-8")
        self.assertEqual(decode_data_url(data_urls(on_disk2)[0])[1], FONT_A)

    def test_two_drawings_have_independent_registries(self):
        dwg1 = Drawing()
        dwg2 = Drawing()
        dwg1.embed_font("Alpha", str(self.font_a))
        self.assertEqual(dwg2.fonts.font_names, [])
        self.assertEqual(len(dwg2.fonts.resources), 0)
        self.assertEqual(font_style_count(dwg2), 0)
        self.assertNotIn("@font-face", dwg2.tostring())

    def test_nested_svg_has_its_own_registry(self):
        dwg = Drawing()
        nested = dwg.add(dwg.svg(insert=(0, 0), size=(100, 100)))
        self.assertIsInstance(nested.fonts, FontRegistry)
        self.assertIsNot(nested.fonts, dwg.fonts)
        nested.embed_font_data("Nested Alpha", FONT_A, TTF_MIME)
        # the outer document still embeds the payload through the nested
        # registry, exactly once
        self.assertEqual(len(data_urls(dwg.tostring())), 1)
        self.assertEqual(dwg.fonts.font_names, [])
        self.assertEqual(nested.fonts.font_names, ["Nested Alpha"])

    def test_multi_document_reuse_same_bytes_one_payload_each(self):
        # the offline service reuses one font across several documents:
        # every document stays self-contained with its own single payload.
        outputs = []
        for _ in range(3):
            dwg = Drawing()
            dwg.embed_font_data("Shared Alpha", FONT_A, TTF_MIME)
            # reuse within the document across several text nodes
            dwg.embed_font_data("Shared Alpha", FONT_A, TTF_MIME)
            dwg.text("one", insert=(0, 10), font_family="Shared Alpha")
            dwg.text("two", insert=(0, 20), font_family="Shared Alpha")
            serialized = dwg.tostring()
            self.assertEqual(len(data_urls(serialized)), 1)
            outputs.append(serialized)
        # all three documents carry the identical embedded payload
        payload = decode_data_url(data_urls(outputs[0])[0])[1]
        for serialized in outputs[1:]:
            self.assertEqual(
                decode_data_url(data_urls(serialized)[0])[1], payload)


if __name__ == '__main__':
    unittest.main()
