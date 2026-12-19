"""Tests for the shared/keel_config.py API that Keel's skills and checks import."""

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "shared"))

import keel_config  # noqa: E402

VALID = """\
version = 1

[project]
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

    def test_matching_ignores_letter_case(self):
        self.assertTrue(keel_config.matches(".Claude/Keel.toml", [".claude/keel.toml"]))
        self.assertTrue(keel_config.matches("CLAUDE.md", ["claude.md"]))
        self.assertTrue(keel_config.matches("\u212aeel.toml", ["keel.toml"]))
        self.assertTrue(keel_config.matches("DOCS/Decisions/1.md", ["docs/decisions/"]))

    def test_matching_folds_as_a_case_insensitive_unicode_file_system(self):
        self.assertTrue(keel_config.matches("straße.md", ["STRASSE.md"]))
        self.assertTrue(keel_config.matches("re\u0300gles.md", ["r\u00e8gles.md"]))
        self.assertTrue(keel_config.matches("r\u00e8gles/a.md", ["RE\u0300GLES/"]))
        self.assertTrue(keel_config.matches("\u0390.md", ["\u0399\u0308\u0301.md"]))


class LinkNames(unittest.TestCase):
    def test_a_name_below_a_landing_keeps_its_segments_when_folding_changes_length(self):
        self.assertEqual(keel_config.names_of("straße/x", [("docs/rules", "STRASSE")]), {"straße/x", "docs/rules/x"})

    def test_a_landing_spelled_in_another_normal_form_reads_the_file(self):
        self.assertEqual(keel_config.names_of("docs/rul\u00e9s.md", [("CLAUDE.md", "docs/rule\u0301s.md")]), {"docs/rul\u00e9s.md", "CLAUDE.md"})

    def test_a_landing_that_meets_the_name_only_once_casefolded_reads_it(self):
        self.assertEqual(keel_config.names_of("\u1fd2/x", [("rules", "\u0399\u0308\u0300")]), {"\u1fd2/x", "rules/x"})

    def test_a_link_found_in_another_normal_form_is_followed(self):
        links = keel_config.fold_links({"Docs\u0301": "real"})
        self.assertEqual(keel_config.follow("docs\u0301/x", links), {"docs\u0301/x", "real/x"})
        self.assertEqual(keel_config.follow("doc\u015b/x", links), {"doc\u015b/x", "real/x"})

    def test_a_link_that_cannot_be_proven_raises_naming_the_path(self):
        cases = {
            "a NUL byte": {"rules": "src\0junk"},
            "an absolute target": {"rules": "/etc/tools"},
            "a climb past the root that comes back": {"rules": "../repo/src"},
            "a climb through another link": {"rules": "up/x", "up": ".."},
            "a climb from a folder": {"docs/rules": "../../src"},
        }
        for case, links in cases.items():
            with self.subTest(case=case):
                path = next(iter(links))
                with self.assertRaises(keel_config.LinkEscapeError) as caught:
                    keel_config.follow(path, keel_config.fold_links(links))
                self.assertIsInstance(caught.exception, keel_config.ChangeError)
                self.assertIn(path, str(caught.exception))

    def test_a_climb_that_stays_inside_is_followed(self):
        self.assertEqual(keel_config.follow("docs/rules", keel_config.fold_links({"docs/rules": "../src"})), {"docs/rules", "src"})


def record(path, old="100644", new="100644"):
    """Return a raw diff record for path with these modes."""
    return keel_config.Record(old, new, path)


class RulesAmong(unittest.TestCase):
    def rules(self, records, globs=()):
        """Return the rules paths among records for a config with these rules globs."""
        return keel_config.rules_among(records, {"paths": {"rules": list(globs)}})

    def test_globs_name_rules_paths_ignoring_case(self):
        records = [record("CLAUDE.md"), record("src/a.rs"), record(".GitHub/workflows/ci.yml")]
        self.assertEqual(self.rules(records, ["claude.md", ".github/"]), ["CLAUDE.md", ".GitHub/workflows/ci.yml"])

    def test_config_file_and_gitmodules_are_always_rules(self):
        records = [record(".claude/keel.toml"), record(".Claude/KEEL.toml"), record(".gitmodules"), record("src/a.rs")]
        self.assertEqual(self.rules(records), [".claude/keel.toml", ".Claude/KEEL.toml", ".gitmodules"])

    def test_every_link_and_submodule_is_rules(self):
        records = [
            record("docs/a", "000000", "120000"),
            record("docs/b", "120000", "000000"),
            record("docs/c", "100644", "120000"),
            record("vendor/lib", "000000", "160000"),
            record("vendor/old", "160000", "000000"),
            record("src/a.rs", "100644", "100755"),
        ]
        self.assertEqual(self.rules(records), ["docs/a", "docs/b", "docs/c", "vendor/lib", "vendor/old"])

    def test_a_config_without_paths_still_has_the_fixed_rules(self):
        self.assertEqual(keel_config.rules_among([record(".claude/keel.toml")], {}), [".claude/keel.toml"])


class ParseRaw(unittest.TestCase):
    def test_reads_modes_and_paths_of_raw_records(self):
        raw = ":100644 100755 aaa aaa M\0b\0:000000 120000 000 bbb A\0a\tb\nc\0"
        self.assertEqual(
            keel_config.parse_raw(raw),
            [keel_config.Record("100644", "100755", "b", "aaa"), keel_config.Record("000000", "120000", "a\tb\nc", "bbb")],
        )

    def test_empty_output_has_no_records(self):
        self.assertEqual(keel_config.parse_raw(""), [])


class Load(unittest.TestCase):
    def test_returns_the_parsed_config(self):
        with project_with(VALID) as project:
            config = keel_config.load(project)
        self.assertEqual(config["project"]["owners"], ["acme"])

    def test_invalid_config_raises_naming_the_key_and_problem(self):
        text = VALID.replace('owners = ["acme"]\n', "")
        with project_with(text) as project:
            with self.assertRaises(keel_config.ConfigError) as caught:
                keel_config.load(project)
        self.assertEqual(str(caught.exception), "project.owners: missing required key")

    def test_missing_file_raises(self):
        with tempfile.TemporaryDirectory() as project:
            with self.assertRaises(keel_config.ConfigError) as caught:
                keel_config.load(project)
        self.assertIn("cannot read", str(caught.exception))

    def test_loads_names_the_label_in_errors(self):
        with self.assertRaises(keel_config.ConfigError) as caught:
            keel_config.loads("[\n", "abc:.claude/keel.toml")
        self.assertTrue(str(caught.exception).startswith("abc:.claude/keel.toml: invalid TOML"))
        self.assertEqual(keel_config.loads(VALID, "x")["project"]["owners"], ["acme"])

    def test_rules_key_is_a_glob_list(self):
        with self.assertRaises(keel_config.ConfigError) as caught:
            keel_config.loads(VALID + '\n[paths]\nrules = "CLAUDE.md"\n', "x")
        self.assertEqual(str(caught.exception), "paths.rules: expected array, got string")
        with self.assertRaises(keel_config.ConfigError) as caught:
            keel_config.loads(VALID + '\n[paths]\nharness = ["CLAUDE.md"]\n', "x")
        self.assertEqual(str(caught.exception), "paths.harness: unknown key")

    def test_a_float_is_refused_by_its_type(self):
        size = '\n[pull_requests.size]\nlimit = {}\nproduct_paths = ["a"]\n'
        for value in ("inf", "nan", "1.5"):
            with self.subTest(value=value), self.assertRaises(keel_config.ConfigError) as caught:
                keel_config.loads(VALID + size.format(value), "x")
            self.assertEqual(str(caught.exception), "pull_requests.size.limit: expected integer, got number")
        with self.assertRaises(keel_config.ConfigError) as caught:
            keel_config.loads(VALID + size.format(0), "x")
        self.assertEqual(str(caught.exception), "pull_requests.size.limit: expected at least 1, got 0")

    def test_config_error_is_an_exception_carrying_a_string(self):
        with self.assertRaises(Exception) as caught:
            keel_config.loads(VALID + '\n[paths]\nharness = ["CLAUDE.md"]\n', "x")
        self.assertIs(type(caught.exception), keel_config.ConfigError)
        self.assertEqual(caught.exception.args, ("paths.harness: unknown key",))


if __name__ == "__main__":
    unittest.main()
