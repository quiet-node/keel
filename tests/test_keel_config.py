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

    def test_case_is_ignored(self):
        self.assertTrue(keel_config.matches("claude.md", ["CLAUDE.md"]))
        self.assertTrue(keel_config.matches(".Cargo/config.toml", [".cargo/**"]))
        self.assertTrue(keel_config.matches("DOCS/A.MD", ["docs/"]))
        self.assertTrue(keel_config.matches(".claude/settings.json", [".CLAUDE/**"]))
        self.assertFalse(keel_config.matches("src/a.rs", ["CLAUDE.md"]))

    def test_canonically_equal_names_match(self):
        kelvin = "K"
        self.assertTrue(keel_config.matches(f".claude/{kelvin}eel.toml", [".claude/keel.toml"]))
        self.assertTrue(keel_config.matches("docs/café.md", ["docs/café.md"]))


    def test_folding_never_narrows_a_match(self):
        for path, pattern in (
            ("docs/\u00e9.md", "docs/?.md"),
            ("docs/stra\u00dfe.md", "docs/stra?e.md"),
            ("src/money/\ufb01.rs", "src/money/?.rs"),
            ("docs/a.md", "docs/[Z-a].md"),
            ("docs/\u00e9.md", "docs/[\u00e9].md"),
        ):
            with self.subTest(path=path, pattern=pattern):
                self.assertTrue(keel_config.matches(path, [pattern]))


class RawDiff(unittest.TestCase):
    def test_reads_paths_and_symbolic_links(self):
        raw = (
            ":100644 100644 1111111 2222222 M\0src/a.rs\0"
            ":000000 120000 0000000 3333333 A\0docs/x.md\0"
            ":120000 000000 4444444 0000000 D\0docs/old.md\0"
            ":100644 120000 5555555 6666666 T\0docs/now.md\0"
            ":000000 160000 0000000 7777777 A\0vendor/x\0"
            ":160000 000000 8888888 0000000 D\0vendor/y\0"
        )
        self.assertEqual(
            keel_config.read_raw_diff(raw),
            (
                ["src/a.rs", "docs/x.md", "docs/old.md", "docs/now.md", "vendor/x", "vendor/y"],
                {"docs/x.md", "docs/old.md", "docs/now.md", "vendor/x", "vendor/y"},
            ),
        )

    def test_keeps_every_character_of_a_path(self):
        raw = ":100644 100644 1111111 2222222 M\0docs/a\nb\r.md\0"
        self.assertEqual(keel_config.read_raw_diff(raw), (["docs/a\nb\r.md"], set()))

    def test_empty_diff_is_no_paths(self):
        self.assertEqual(keel_config.read_raw_diff(""), ([], set()))

    def test_name_only_output_is_rejected(self):
        for raw in ("src/a.rs\0README.md\0", "src/a.rs\nREADME.md\n", ":100644 100644 1 2 M\0"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                keel_config.read_raw_diff(raw)

    def test_rename_records_are_rejected(self):
        with self.assertRaises(ValueError):
            keel_config.read_raw_diff(":100644 100644 1111111 2222222 R100\0a.rs\0b.rs\0")


class SpecText(unittest.TestCase):
    def test_spec_names_case_and_symbolic_links(self):
        spec = (ROOT / "SPEC.md").read_text(encoding="utf-8")
        config_section = spec[spec.index("### 8.1 What belongs in `keel.toml`"):spec.index("### 8.2 Bagang example")]
        ci_section = spec[spec.index("### 4.2 Enforcement, layer 2"):spec.index("### 4.3 Enforcement, layer 3")]
        self.assertIn("Matching ignores case", config_section)
        self.assertIn("classes each printed path as harness only", config_section)
        self.assertIn("A symbolic link (git mode `120000`)", ci_section)
        self.assertIn("The harness set is a union, never a subtraction.", ci_section)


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
