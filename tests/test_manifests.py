"""Tests for the plugin and marketplace manifests."""

import json
import unittest
from pathlib import Path

MANIFEST_DIR = Path(__file__).resolve().parents[1] / ".claude-plugin"


def load(name):
    """Read one JSON file of the .claude-plugin directory."""
    return json.loads((MANIFEST_DIR / name).read_text(encoding="utf-8"))


class Manifests(unittest.TestCase):
    def test_plugin_is_named_keel(self):
        self.assertEqual(load("plugin.json")["name"], "keel")

    def test_plugin_has_a_semver_version(self):
        self.assertRegex(load("plugin.json")["version"], r"^\d+\.\d+\.\d+$")

    def test_marketplace_serves_keel_from_its_own_commit(self):
        entries = {entry["name"]: entry for entry in load("marketplace.json")["plugins"]}
        self.assertEqual(entries["keel"]["source"], "./")


if __name__ == "__main__":
    unittest.main()
