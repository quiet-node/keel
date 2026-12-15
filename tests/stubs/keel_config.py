"""Test-only stand-in for scripts/keel_config.py (issue #5). Delete when #5 lands.

Tests patch load, so this holds only the names check_issue_body.py imports. A real
scripts/keel_config.py shadows this file, because tests/stubs is appended to sys.path last.
"""


class ConfigError(Exception):
    """The project config is missing or invalid."""


def load(project_dir):
    """Stand-in for keel_config.load; every test patches it."""
    raise NotImplementedError("patch keel_config.load in the test")
