"""Pytest bootstrap for the in-tree svgwrite package.

The project is developed against the checkout itself and is not necessarily
installed into the active Python environment.  When pytest is started through
a console script, ``sys.path[0]`` is the directory of the pytest executable
rather than the project root, so ``import svgwrite`` would fail during test
collection.  Make the project root importable before any test module is
collected.
"""

import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)
