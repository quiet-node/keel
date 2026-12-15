"""Tests for the scripts/keel_config.py API that Keel's skills and checks import."""

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import keel_config  # noqa: E402

VALID = """\
version = 1

[project]
repo = "acme/app"
default_branch = "main"
owners = ["acme"]
"""


def project_with(text):
    """Return a temp project dir whose .claude/keel.toml holds text."""
    tmp = tempfile.TemporaryDirectory()
    config = Path(tmp.name) / ".claude"
    config.mkdir()
    (config / "keel.toml").write_text(text, encoding="utf-8")
    return tmp


class Matches(unittest.TestCase):
    def test_double_star_matches_any_depth(self):
        self.assertTrue(keel_config.matches("src/a/b/tests.rs", ["src/**/tests.rs"]))

    def test_double_star_also_matches_zero_directories(self):
        self.assertTrue(keel_config.matches("src/tests.rs", ["src/**/tests.rs"]))

    def test_other_file_name_does_not_match(self):
        self.assertFalse(keel_config.matches("src/a/b/lib.rs", ["src/**/tests.rs"]))

    def test_trailing_double_star_matches_files_below(self):
        self.assertTrue(keel_config.matches("src/server/http/mod.rs", ["src/server/**"]))
        self.assertFalse(keel_config.matches("src/serverless.rs", ["src/server/**"]))

    def test_single_star_stays_inside_one_directory(self):
        self.assertTrue(keel_config.matches("docs/a.md", ["docs/*.md"]))
        self.assertFalse(keel_config.matches("docs/x/a.md", ["docs/*.md"]))

    def test_any_pattern_of_the_list_may_match(self):
        patterns = ["tests/**", ".github/**"]
        self.assertTrue(keel_config.matches(".github/workflows/ci.yml", patterns))

    def test_empty_pattern_list_matches_nothing(self):
        self.assertFalse(keel_config.matches("src/lib.rs", []))

    def test_trailing_slash_means_the_folder_and_everything_below(self):
        patterns = ["docs/decisions/"]
        self.assertTrue(keel_config.matches("docs/decisions/0001.md", patterns))
        self.assertTrue(keel_config.matches("docs/decisions/old/0001.md", patterns))
        self.assertFalse(keel_config.matches("docs/other/0001.md", patterns))
        self.assertFalse(keel_config.matches("docs/decisions-old/0001.md", patterns))

    def test_a_bare_string_is_not_a_pattern_list(self):
        with self.assertRaises(TypeError):
            keel_config.matches("src/a.rs", "src/**")

    def test_exact_path_matches_only_itself(self):
        self.assertTrue(keel_config.matches("CLAUDE.md", ["CLAUDE.md"]))
        self.assertFalse(keel_config.matches("docs/CLAUDE.md", ["CLAUDE.md"]))


class Load(unittest.TestCase):
    def test_returns_the_parsed_config(self):
        with project_with(VALID) as project:
            config = keel_config.load(project)
        self.assertEqual(config["project"]["repo"], "acme/app")

    def test_invalid_config_raises_naming_the_key_and_problem(self):
        text = VALID.replace('default_branch = "main"\n', "")
        with project_with(text) as project:
            with self.assertRaises(keel_config.ConfigError) as caught:
                keel_config.load(project)
        self.assertEqual(str(caught.exception), "project.default_branch: missing required key")

    def test_missing_file_raises(self):
        with tempfile.TemporaryDirectory() as project:
            with self.assertRaises(keel_config.ConfigError) as caught:
                keel_config.load(project)
        self.assertIn("cannot read", str(caught.exception))

    def test_config_error_is_an_exception_carrying_a_string(self):
        self.assertTrue(issubclass(keel_config.ConfigError, Exception))


if __name__ == "__main__":
    unittest.main()
