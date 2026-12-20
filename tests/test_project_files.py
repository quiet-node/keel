"""Tests for shared/project_files.py: the Keel pin in settings.json and keel.toml text."""

import json
import sys
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "shared"))

import project_files  # noqa: E402

SHA = "1234567890abcdef1234567890abcdef12345678"
PIN = {"source": {"source": "github", "repo": "quiet-node/keel", "ref": SHA}}


class PinSettingsTest(unittest.TestCase):
    def test_no_settings_gets_the_pin_and_the_plugin(self):
        text = project_files.pin_settings(None, SHA)
        self.assertTrue(text.endswith("}\n"))
        self.assertEqual(json.loads(text), {"extraKnownMarketplaces": {"keel": PIN}, "enabledPlugins": {"keel@keel": True}})

    def test_every_existing_key_is_kept_in_order(self):
        settings = {
            "$schema": "https://json.schemastore.org/claude-code-settings.json",
            "permissions": {"deny": ["Bash(git push * main)"]},
            "extraKnownMarketplaces": {"other": {"source": {"source": "github", "repo": "a/b"}}},
            "enabledPlugins": {"other@other": False},
            "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "bash"}]}]},
            "number": 1.5,
            "text": "straße ✓",
        }
        text = project_files.pin_settings(json.dumps(settings), SHA)
        pinned = json.loads(text)
        self.assertEqual(list(pinned), list(settings))
        self.assertEqual(pinned["extraKnownMarketplaces"], {"other": settings["extraKnownMarketplaces"]["other"], "keel": PIN})
        self.assertEqual(pinned["enabledPlugins"], {"other@other": False, "keel@keel": True})
        for key in ("$schema", "permissions", "hooks", "number", "text"):
            self.assertEqual(pinned[key], settings[key])
        self.assertIn("straße ✓", text)

    def test_an_existing_keel_entry_keeps_its_other_keys_and_gets_the_new_ref(self):
        settings = {"extraKnownMarketplaces": {"keel": {"source": {"source": "github", "repo": "quiet-node/keel", "ref": "0" * 40}, "autoUpdate": False}}}
        pinned = json.loads(project_files.pin_settings(json.dumps(settings), SHA))
        self.assertEqual(pinned["extraKnownMarketplaces"]["keel"], {**PIN, "autoUpdate": False})

    def test_keels_own_source_keeps_its_other_keys(self):
        settings = {"extraKnownMarketplaces": {"keel": {"source": {"source": "github", "repo": "quiet-node/keel", "ref": "0" * 40, "path": "sub"}}}}
        pinned = json.loads(project_files.pin_settings(json.dumps(settings), SHA))
        self.assertEqual(pinned["extraKnownMarketplaces"]["keel"]["source"], {**PIN["source"], "path": "sub"})

    def test_refuses_a_keel_source_that_is_not_keels_repository(self):
        for source in (
            {"source": "directory", "path": "/src/keel"},
            {"source": "github", "repo": "fork/keel"},
            {"source": "git", "repo": "quiet-node/keel", "url": "https://example.com/keel.git"},
            {"repo": "quiet-node/keel"},
        ):
            with self.subTest(source=source):
                with self.assertRaisesRegex(ValueError, "^extraKnownMarketplaces.keel.source must name Keel's GitHub repository, quiet-node/keel$"):
                    project_files.pin_settings(json.dumps({"extraKnownMarketplaces": {"keel": {"source": source}}}), SHA)
        with self.assertRaisesRegex(ValueError, "^extraKnownMarketplaces.keel.source must be a JSON object$"):
            project_files.pin_settings(json.dumps({"extraKnownMarketplaces": {"keel": {"source": "quiet-node/keel"}}}), SHA)

    def test_a_pinned_file_is_unchanged_by_a_second_pin(self):
        once = project_files.pin_settings('{"a": 1}', SHA)
        self.assertEqual(project_files.pin_settings(once, SHA), once)

    def test_refuses_settings_it_cannot_keep_whole(self):
        for text in (
            "[]",
            "not json",
            '{"a": 1, "a": 2}',
            '{"a": {"b": 1, "b": 2}}',
            '{"extraKnownMarketplaces": []}',
            '{"extraKnownMarketplaces": {"keel": "x"}}',
            '{"enabledPlugins": ["keel@keel"]}',
            '{"a": NaN}',
            '{"a": Infinity}',
            '{"a": 1e400}',
            '{"a": 1e-999}',
            '{"a": 1.00000000000000001}',
            '{"a": 1e-99999999999999999999}',
            '{"a": 0e99999999999999999999}',
            '{"a": 0.1000000000000000055511151231257827021181583404541015625}',
            '{"a": "\\ud800"}',
            '{"\\udc00": 1}',
        ):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    project_files.pin_settings(text, SHA)


    def test_a_number_is_refused_with_what_it_would_be_written_back_as(self):
        with self.assertRaisesRegex(ValueError, r"^holds the number 1e-999, which would be written back as 0\.0$"):
            project_files.read_settings('{"a": 1e-999}')

    def test_a_number_a_float_holds_exactly_is_kept(self):
        for text, value in (('{"a": 1.5}', 1.5), ('{"a": 1e2}', 100.0), ('{"a": -0.0}', -0.0), ('{"a": 12345678901234567890}', 12345678901234567890)):
            with self.subTest(text=text):
                self.assertEqual(json.loads(project_files.pin_settings(text, SHA))["a"], value)

    def test_read_settings_refuses_what_pin_settings_refuses(self):
        self.assertEqual(project_files.read_settings('{"a": [1, {"b": 2}]}'), {"a": [1, {"b": 2}]})
        for text in ("[]", '{"a": 1, "a": 2}', '{"a": NaN}', '{"a": "\\ud800"}'):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    project_files.read_settings(text)


class TomlTextTest(unittest.TestCase):
    def test_writes_top_level_values_then_tables(self):
        config = {"version": 1, "project": {"owners": ["acme"]}, "paths": {"rules": [".claude/**", "**/CLAUDE.md"]}}
        text = project_files.toml_text(config)
        self.assertEqual(text, 'version = 1\n\n[project]\nowners = ["acme"]\n\n[paths]\nrules = [".claude/**", "**/CLAUDE.md"]\n')
        self.assertEqual(tomllib.loads(text), config)

    def test_hostile_strings_round_trip(self):
        names = ['a"b', "a\\b", "a\nb", "a\tb", "a\x7fb", "a\x00b", "a\u2028b", "a\u2029b", '"]\n[x]\ny = "', "ß✓", "a'b", "a\\u0041b"]
        config = {"version": 1, "branches": {"grandfathered": names}}
        text = project_files.toml_text(config)
        self.assertEqual(tomllib.loads(text), config)
        self.assertEqual(text.count("\n"), 4, "every string stays on its own line")
        self.assertNotIn("\u2028", text)

    def test_a_bool_round_trips(self):
        config = {"flag": True, "t": {"off": False}}
        self.assertEqual(project_files.toml_text(config), "flag = true\n\n[t]\noff = false\n")

    def test_an_empty_list_round_trips(self):
        config = {"commits": {"scopes": []}}
        self.assertEqual(tomllib.loads(project_files.toml_text(config)), config)

    def test_refuses_what_it_cannot_write(self):
        for config in (
            {"bad key": 1},
            {"t": {"bad key": 1}},
            {"t": {"nested": {"x": 1}}},
            {"n": 1.5},
            {"names": [1]},
            {"name": "\ud800"},
        ):
            with self.subTest(config=config):
                with self.assertRaises(ValueError):
                    project_files.toml_text(config)


if __name__ == "__main__":
    unittest.main()
