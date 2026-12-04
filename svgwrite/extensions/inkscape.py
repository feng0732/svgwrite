# Copyright (c) 2018 Manfred Moitzi
# License: MIT License
# based on work of:
# Copyright (c) 2018 Antonio Ospite <ao2@ao2.it>

"""Inkscape / Sodipodi layer extension.

A layer in Inkscape is an extended ``<g>`` container carrying the qualified
attributes::

    inkscape:groupmode="layer"   # marks the group as a layer
    inkscape:label="..."         # user visible layer name
    sodipodi:insensitive="true"  # locked layer (objects are not selectable)

Inkscape supports *nested* layers and several layers may share the same
``inkscape:label``; the stable identity of such layers is their position in
the XML hierarchy, never the label text alone.

The Inkscape/Sodipodi validation contract is installed **per drawing**:
the stock validators are process-wide cached objects backed by shared
module-level data tables, so the extension clones those tables before adding
its qualified attributes.  Activating the extension on one drawing therefore
never changes the validation state of a document created afterwards.
"""

import copy

from svgwrite.data.types import SVGAttribute

INKSCAPE_NAMESPACE = 'http://www.inkscape.org/namespaces/inkscape'
SODIPODI_NAMESPACE = 'http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd'
INKSCAPE_ATTRIBUTES = {
    'xmlns:inkscape': SVGAttribute('xmlns:inkscape',
                                   anim=False,
                                   types=[],
                                   const=frozenset([INKSCAPE_NAMESPACE])),
    'xmlns:sodipodi': SVGAttribute('xmlns:sodipodi',
                                   anim=False,
                                   types=[],
                                   const=frozenset([SODIPODI_NAMESPACE])),
    'inkscape:groupmode': SVGAttribute('inkscape:groupmode',
                                       anim=False,
                                       types=[],
                                       const=frozenset(['layer'])),
    'inkscape:label': SVGAttribute('inkscape:label',
                                   anim=False,
                                   types=frozenset(['string']),
                                   const=[]),
    'sodipodi:insensitive': SVGAttribute('sodipodi:insensitive',
                                         anim=False,
                                         types=[],
                                         const=frozenset(['true', 'false', '0', '1']))
}


GROUP_MODE = 'inkscape:groupmode'
LABEL = 'inkscape:label'
INSENSITIVE = 'sodipodi:insensitive'

# Canonical lock tokens as written by Inkscape itself.
LOCKED_VALUE = 'true'
UNLOCKED_VALUE = 'false'
# Values accepted when rebuilding layer state from an existing document;
# the historical svgwrite extension emitted ``1`` for a locked layer.
LOCKED_TOKENS = frozenset(('true', '1'))
UNLOCKED_TOKENS = frozenset(('false', '0'))

# Qualified attributes added to the root ``<svg>`` element and to ``<g>``
# elements by the Inkscape contract.
SVG_EXTRA_ATTRIBUTES = frozenset(('xmlns:inkscape', 'xmlns:sodipodi'))
GROUP_EXTRA_ATTRIBUTES = frozenset((GROUP_MODE, LABEL, INSENSITIVE))


def is_layer_locked(layer):
    """Return ``True`` if the svgwrite layer *layer* carries a lock marker.

    Both the canonical Inkscape value (``"true"``) and the legacy
    ``"1"`` value emitted by earlier versions of this extension are
    recognized.  A missing or explicitly unlocked marker means the layer is
    editable.
    """
    value = layer.attribs.get(INSENSITIVE)
    if value is None:
        return False
    return str(value).strip().lower() in LOCKED_TOKENS


def set_layer_locked(layer, locked):
    """Set or clear the Sodipodi lock marker of an Inkscape layer.

    Locking serializes ``sodipodi:insensitive="true"`` on the given layer
    element.  Unlocking removes the attribute entirely, which matches the
    markup Inkscape writes for unlocked layers and keeps the qualified
    attribute attached to exactly the toggled node.
    """
    if locked:
        layer[INSENSITIVE] = LOCKED_VALUE
    else:
        layer.attribs.pop(INSENSITIVE, None)
    return layer


def toggle_layer_lock(layer):
    """Flip the lock state of *layer* and return the new locked state."""
    locked = not is_layer_locked(layer)
    set_layer_locked(layer, locked)
    return locked


def get_layer_label(layer):
    """Return the ``inkscape:label`` of *layer* or ``None``."""
    return layer.attribs.get(LABEL)


def _extend_validator(validator):
    """Build a drawing-private validator extended with the Inkscape contract.

    :func:`svgwrite.validator2.get_validator` returns cached validator
    instances whose ``attributes`` and ``elements`` tables are the shared
    module-level data structures of ``svgwrite.data.full11`` and
    ``svgwrite.data.tiny12``.  Mutating those tables in place would leak the
    Inkscape/Sodipodi attribute contract into every other drawing of the same
    profile, so the tables (and the element specifications) are copied before
    the extension attributes are added.
    """
    attributes = dict(validator.attributes)
    attributes.update(INKSCAPE_ATTRIBUTES)

    elements = dict(validator.elements)
    for element_name, extra_attributes in (
            ('svg', SVG_EXTRA_ATTRIBUTES),
            ('g', GROUP_EXTRA_ATTRIBUTES)):
        element_spec = elements[element_name]
        extended_spec = copy.copy(element_spec)
        extended_spec.valid_attributes = (
            frozenset(extra_attributes) | element_spec.valid_attributes
        )
        elements[element_name] = extended_spec

    extended_validator = copy.copy(validator)
    extended_validator.attributes = attributes
    extended_validator.elements = elements
    return extended_validator


def _setup_validator(validator):
    """Extend *validator* in place with the Inkscape attributes.

    This is the historical setup hook kept for backwards compatibility with
    code that calls it directly.  New code should activate the extension via
    :class:`Inkscape`, which installs a private validator clone per drawing
    and therefore does not share validation state between documents.
    """
    # setup already done?
    if 'xmlns:inkscape' in validator.attributes:
        return

    validator.attributes.update(INKSCAPE_ATTRIBUTES)
    elements = validator.elements

    # extend SVG attributes
    elements['svg'].valid_attributes = (
        SVG_EXTRA_ATTRIBUTES | elements['svg'].valid_attributes
    )

    # extend group attributes
    elements['g'].valid_attributes = (
        GROUP_EXTRA_ATTRIBUTES | elements['g'].valid_attributes
    )


class Inkscape(object):
    """
    Extension to support SOME Inkscape features.

    Activate it once per drawing::

        inkscape = Inkscape(dwg)
        layer = inkscape.layer(label="My Layer", locked=True)

    The extension state (namespaces and validated qualified attributes) is
    bound to this drawing's parameter; consecutively created drawings do
    not inherit it.
    """
    def __init__(self, drawing):
        self.svg = drawing
        validator = drawing.validator
        # Install the extended contract on a drawing-private validator so
        # other documents keep their stock validation state.
        if LABEL not in validator.attributes:
            drawing.validator = _extend_validator(validator)
        drawing['xmlns:inkscape'] = INKSCAPE_NAMESPACE
        drawing['xmlns:sodipodi'] = SODIPODI_NAMESPACE

    def layer(self, label=None, locked=False, **kwargs):
        """
        Create new Inkscape layer.

        Args:
            label: layer name as string.  Nested layers may reuse the same
                label; hierarchy position and element id resolve them.
            locked: when set to True, mark the layer with
                ``sodipodi:insensitive="true"`` so a design editor treats
                objects at this layer as unselectable.

        All keyword arguments are forwarded to :meth:`svgwrite.Drawing.g`,
        so any ordinary group attribute (``id``, ``transform``, ...) can be
        set on the layer.
        """
        new_layer = self.svg.g(**kwargs)
        new_layer[GROUP_MODE] = 'layer'
        if label is not None:
            new_layer[LABEL] = label
        set_layer_locked(new_layer, locked)
        return new_layer
