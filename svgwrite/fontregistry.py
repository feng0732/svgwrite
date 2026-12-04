#!/usr/bin/env python
#coding:utf-8
# Author:  mozman --<mozman@gmx.at>
# Purpose: offline font resource registry for embedded SVG fonts
# Created: 2022
# Copyright (C) 2022, Manfred Moitzi
# License: MIT License
"""
The **fontregistry** module manages the life-cycle of fonts embedded into an
SVG document for offline renderers which do not have access to the original
font directories.

The contracts enforced by :class:`FontRegistry`:

* font resources are identified by the content of their bytes (a SHA-256
  digest plus the MIME type), so registering the same font again shares the
  already embedded resource instead of duplicating it;
* a family name is bound to exactly one font resource - re-using a family
  name for different font bytes raises :class:`ValueError` instead of silently
  aliasing one font to another;
* registration failures never mutate the registry, so a missing or conflicting
  resource can not leave a half-finished ``@font-face`` style behind;
* the generated CSS keeps the family names and their bound resource
  identities in registration order, and every ``src: url(...)`` always points
  at the data URL built from the exact registered bytes.
"""
import hashlib

from svgwrite.utils import base64_data

FONT_TEMPLATE = """@font-face{{
    font-family: "{name}";
    src: url("{data}");
}}
"""


class FontResource(object):
    """ A single embedded font resource.

    The resource identity is derived from the font bytes, not from the family
    name: two registrations of the same bytes resolve to the very same
    resource object.

    :param bytes data: the raw font bytes
    :param str mimetype: MIME type of the font (e.g. ``"application/x-font-ttf"``)
    """

    def __init__(self, data, mimetype):
        self.data = data
        self.mimetype = mimetype
        self.digest = hashlib.sha256(data).hexdigest()
        self.data_url = base64_data(data, mimetype)

    @property
    def key(self):
        """ Identity tuple of this resource: ``(digest, mimetype)``. """
        return self.digest, self.mimetype

    def css(self, family_name):
        """ Return the ``@font-face`` CSS block binding `family_name` to this
        resource.
        """
        return FONT_TEMPLATE.format(name=family_name, data=self.data_url)

    def __eq__(self, other):
        if not isinstance(other, FontResource):
            return NotImplemented
        return self.key == other.key

    def __hash__(self):
        return hash(self.key)

    def __repr__(self):
        return "FontResource(mimetype={!r}, digest={!r})".format(
            self.mimetype, self.digest[:12])


class FontRegistry(object):
    """ Registry of embedded font resources and their family-name bindings.

    Resources are de-duplicated by the SHA-256 digest of their bytes (plus the
    MIME type); family names are kept in registration order and each name is
    permanently bound to one resource identity.
    """

    def __init__(self):
        # resource key -> FontResource, insertion order = first-seen order
        self._resources = {}
        # family name -> resource key, insertion order = registration order
        self._families = {}

    def __contains__(self, family_name):
        return family_name in self._families

    def __len__(self):
        """ Number of registered family-name bindings. """
        return len(self._families)

    @property
    def font_names(self):
        """ Family names in registration order as a new list. """
        return list(self._families.keys())

    @property
    def resources(self):
        """ Unique :class:`FontResource` objects in first-seen order. """
        return list(self._resources.values())

    def register(self, family_name, data, mimetype):
        """ Register font `data` under the CSS family name `family_name`.

        * Registering the same family name with the same bytes again is
          idempotent and returns the shared :class:`FontResource`.
        * The same bytes registered under a new family name share the existing
          resource (one embedded payload, two family bindings).
        * Registering an already used family name with *different* bytes raises
          :class:`ValueError`; in that case nothing is changed.

        :param str family_name: CSS ``font-family`` name
        :param bytes data: raw font bytes
        :param str mimetype: font MIME type
        :returns: tuple ``(resource, created)`` where `created` is ``True`` when
            a new family binding was added (the caller must emit an
            ``@font-face`` block) and ``False`` when an existing binding was
            reused
        """
        resource = FontResource(data, mimetype)
        key = resource.key
        if family_name in self._families:
            existing_key = self._families[family_name]
            if existing_key != key:
                raise ValueError(
                    "font family {!r} is already bound to a different font "
                    "resource".format(family_name))
            return self._resources[existing_key], False

        # a conflicting binding would have raised above, so from here on the
        # registry only gains new state - failures can't leave half data.
        if key not in self._resources:
            self._resources[key] = resource
        self._families[family_name] = key
        return self._resources[key], True

    def get(self, family_name):
        """ Return the :class:`FontResource` bound to `family_name`.

        :raises KeyError: if the family name is not registered
        """
        return self._resources[self._families[family_name]]

    def css_for(self, family_name):
        """ Return the ``@font-face`` block for one registered family. """
        return self.get(family_name).css(family_name)

    def css_blocks(self):
        """ Return all ``@font-face`` blocks in family registration order. """
        return [self.css_for(name) for name in self._families]

    def stylesheet(self):
        """ Return the concatenated CSS of all registered font families. """
        return "".join(self.css_blocks())
