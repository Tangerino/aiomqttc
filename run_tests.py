"""Test runner for the layered modules, on CPython and MicroPython.

Add new test modules to the ``MODULES`` list below. We list them explicitly
rather than scanning the filesystem because MicroPython's os/importlib surface
is too limited for reliable discovery.

Run:
    python run_tests.py          # CPython
    micropython run_tests.py     # MicroPython (cwd must be the repo root)

To run the same logic tests against the single-file bundle, use
run_tests_bundle.py.
"""

import sys

from tests import (
    _framework,
    test_config,
    test_conformance,
    test_helpers,
    test_protocol,
    test_stats,
)

MODULES = [
    test_stats,
    test_protocol,
    test_helpers,
    test_config,
    # Last: it runs the whole MQTT conformance suite, about half a minute on
    # CPython (some scenarios wait on real Keep Alive time). No-op elsewhere.
    test_conformance,
]


def main():
    return _framework.run_modules(MODULES)


if __name__ == "__main__":
    sys.exit(main())
