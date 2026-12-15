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

    def test_marketplace_lists_keel_pinned_by_full_sha(self):
        entries = {entry["name"]: entry for entry in load("marketplace.json")["plugins"]}
        source = entries["keel"]["source"]
        self.assertEqual(source["source"], "github")
        self.assertEqual(source["repo"], "quiet-node/keel")
        self.assertRegex(source["sha"], r"^[0-9a-f]{40}$")


if __name__ == "__main__":
    unittest.main()
