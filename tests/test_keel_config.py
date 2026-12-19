"""Tests for the shared/keel_config.py API that Keel's skills and checks import."""

import sys
import tempfile
import unittest
from pathlib import Path, PurePosixPath
from unittest import mock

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

    def test_matching_reads_names_as_a_checkout_that_ignores_case_does(self):
        self.assertTrue(keel_config.matches("stra\u00dfe.md", ["STRASSE.md"]))
        self.assertTrue(keel_config.matches("docs/proce\u00df.md", ["docs/process.md"]))
        self.assertTrue(keel_config.matches("re\u0300gles.md", ["r\u00e8gles.md"]))
        self.assertTrue(keel_config.matches("cafe\u0301.md", ["caf\u00e9.md"]))
        self.assertTrue(keel_config.matches("r\u00e8gles/a.md", ["RE\u0300GLES/"]))
        self.assertTrue(keel_config.matches("\u0390.md", ["\u0399\u0308\u0301.md"]))
        self.assertFalse(keel_config.matches("strase.md", ["STRASSE.md"]))

    def test_one_letter_written_composed_or_decomposed_is_one_glob_character(self):
        self.assertTrue(keel_config.matches("docs/\u00e9.md", ["docs/?.md"]))
        self.assertTrue(keel_config.matches("docs/e\u0301.md", ["docs/?.md"]))
        self.assertTrue(keel_config.matches("\ud55c.md", ["?.md"]))
        self.assertTrue(keel_config.matches("\u00e9.md", ["[\u00e9].md"]))

    def test_a_letter_that_folds_to_two_still_matches_one_glob_character(self):
        self.assertTrue(keel_config.matches("\u00df.md", ["[\u00df].md"]))
        self.assertTrue(keel_config.matches("docs/\u00df/a.md", ["docs/?/"]))
        self.assertTrue(keel_config.matches("\u0130.md", ["?.md"]))
        self.assertFalse(keel_config.matches("ab.md", ["?.md"]))

    def test_compiled_globs_match_as_full_match_does(self):
        globs = ["CLAUDE.md", "docs/**", "docs/", "src/**/tests.rs", "*.md", "docs/*.md", ".github/**", "a/?/b", "[ab].md", "[!a].md", "**", "**/x.md", "./a.md", "docs//x.md", "stra\u00dfe/"]
        paths = ["CLAUDE.md", "claude.md", "docs/a.md", "docs", "docs/x/y.md", "src/tests.rs", "src/a/b/tests.rs", ".github/ci.yml", "a/b/b", "b.md", "x.md", "q/x.md", "a.md", "Docs/X.md", "STRASSE/a", ""]
        for pattern in globs:
            written = pattern + "**" if pattern.endswith("/") else pattern
            for path in paths:
                with self.subTest(pattern=pattern, path=path):
                    expected = PurePosixPath(keel_config.fold(path)).full_match(keel_config.fold(written)) or PurePosixPath(path).full_match(written, case_sensitive=False)
                    self.assertEqual(keel_config.matches(path, [pattern]), expected)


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

    def test_alias_below_a_landing_whose_folded_length_differs_keeps_its_folders(self):
        landing = [("docs/rules", "STRASSE")]
        index = keel_config.landing_index(landing)
        self.assertEqual(keel_config.names_of("stra\u00dfe/x", index), {"stra\u00dfe/x", "docs/rules/x"})
        self.assertEqual(keel_config.names_of("STRASSE", index), {"STRASSE", "docs/rules"})
        self.assertEqual(keel_config.names_of("strassex/y", index), {"strassex/y"})
        records = [record("stra\u00dfe/x"), record("src/a.rs")]
        self.assertEqual(keel_config.rules_among(records, {"paths": {"rules": ["docs/rules/"]}}, [landing]), ["stra\u00dfe/x"])

    def test_work_grows_with_the_names_read_not_with_every_link_per_name(self):
        links, files = 100, 100
        landing = [(f"link{i}", "docs") for i in range(links)]
        records = [record(f"docs/f{i}") for i in range(files)]
        globs = {"paths": {"rules": [f"g{i}/**" for i in range(30)]}}
        with mock.patch.object(keel_config, "fold", wraps=keel_config.fold) as fold:
            self.assertEqual(keel_config.rules_among(records, globs, [landing] * 3), [])
        self.assertLess(fold.call_count, 8 * files * (links + 1))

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
            keel_config.loads(b"[\n", "abc:.claude/keel.toml")
        self.assertTrue(str(caught.exception).startswith("abc:.claude/keel.toml: invalid TOML"))
        self.assertEqual(keel_config.loads(VALID.encode(), "x")["project"]["owners"], ["acme"])

    def test_file_and_git_text_decode_alike_as_strict_utf8(self):
        cases = ((VALID + "# caf\xe9\n").encode("latin-1"), VALID.replace("\n", "\r").encode())
        for data in cases:
            with self.subTest(data=data), tempfile.TemporaryDirectory() as project:
                path = Path(project) / "keel.toml"
                path.write_bytes(data)
                for read in (lambda: keel_config.load_file(path), lambda: keel_config.loads(data, path)):
                    with self.assertRaises(keel_config.ConfigError) as caught:
                        read()
                    self.assertTrue(str(caught.exception).startswith(f"{path}: invalid TOML: "), caught.exception)
        crlf = VALID.replace("\n", "\r\n").encode()
        self.assertEqual(keel_config.loads(crlf, "x")["project"]["owners"], ["acme"])

    def test_rules_key_is_a_glob_list(self):
        with self.assertRaises(keel_config.ConfigError) as caught:
            keel_config.loads((VALID + '\n[paths]\nrules = "CLAUDE.md"\n').encode(), "x")
        self.assertEqual(str(caught.exception), "paths.rules: expected array, got string")
        with self.assertRaises(keel_config.ConfigError) as caught:
            keel_config.loads((VALID + '\n[paths]\nharness = ["CLAUDE.md"]\n').encode(), "x")
        self.assertEqual(str(caught.exception), "paths.harness: unknown key")

    def test_glob_with_a_leading_slash_is_refused(self):
        text = VALID + '\n[paths]\nrules = ["CLAUDE.md", "/docs/**"]\n'
        text += '\n[pull_requests.size]\nlimit = 1\nproduct_paths = ["/src/**"]\nexclude = ["/src/gen/"]\n'
        with self.assertRaises(keel_config.ConfigError) as caught:
            keel_config.loads(text.encode(), "x")
        reason = "a glob written from the repository root, with no leading /"
        self.assertEqual(
            str(caught.exception).splitlines(),
            [
                f"paths.rules[1]: expected {reason}, got '/docs/**'",
                f"pull_requests.size.product_paths[0]: expected {reason}, got '/src/**'",
                f"pull_requests.size.exclude[0]: expected {reason}, got '/src/gen/'",
            ],
        )

    def test_config_error_is_an_exception_carrying_a_string(self):
        with self.assertRaises(Exception) as caught:
            keel_config.loads((VALID + '\n[paths]\nharness = ["CLAUDE.md"]\n').encode(), "x")
        self.assertIs(type(caught.exception), keel_config.ConfigError)
        self.assertEqual(caught.exception.args, ("paths.harness: unknown key",))


if __name__ == "__main__":
    unittest.main()
