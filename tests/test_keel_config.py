"""Tests for the shared/keel_config.py API that Keel's skills and checks import."""

import json
import sys
import tempfile
import tomllib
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

    def test_review_table_holds_a_check_and_a_bounded_timeout(self):
        config = keel_config.loads((VALID + '\n[review]\ncheck = "cargo test"\ntimeout_minutes = 120\n').encode(), "x")
        self.assertEqual(config["review"], {"check": "cargo test", "timeout_minutes": 120})
        self.assertEqual(keel_config.loads((VALID + '\n[review]\ncheck = "make"\n').encode(), "x")["review"], {"check": "make"})
        for table, problem in (
            ("timeout_minutes = 5", "review.check: missing required key"),
            ('check = ""', "review.check: expected at least 1 character(s)"),
            ('check = ["cargo", "test"]', "review.check: expected string, got array"),
            ('check = "make"\ntimeout_minutes = 0', "review.timeout_minutes: expected at least 1, got 0"),
            ('check = "make"\ntimeout_minutes = 121', "review.timeout_minutes: expected at most 120, got 121"),
            ('check = "make"\ntimeout_minutes = 1.5', "review.timeout_minutes: expected integer, got number"),
            ('check = "make"\nshell = true', "review.shell: unknown key"),
        ):
            with self.subTest(table=table):
                with self.assertRaises(keel_config.ConfigError) as caught:
                    keel_config.loads((VALID + f"\n[review]\n{table}\n").encode(), "x")
                self.assertEqual(str(caught.exception), problem)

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


# A current keel.toml with comments and a nested table, which a migration must keep.
COMMENTED = """\
# Keel settings for acme/notes.
version = 1

[project]
owners = ["acme"]  # the one owner

[pull_requests.size]
limit = 400
product_paths = ["src/**"]
"""


def schema_with_format(number):
    """Return a temp schema file, as keel.schema.json with version.const set to number."""
    schema = json.loads(keel_config.SCHEMA_PATH.read_text(encoding="utf-8"))
    schema["properties"]["version"]["const"] = number
    tmp = tempfile.TemporaryDirectory()
    path = Path(tmp.name) / "keel.schema.json"
    path.write_text(json.dumps(schema), encoding="utf-8")
    return tmp, path


# The step from format 1 to format 2 for the tests: labels.slice_plan becomes labels.split.
TO_FORMAT_2 = {"from": 1, "to": 2, "operations": [{"op": "rename_key", "table": "labels", "from": "slice_plan", "to": "split"}]}


def step(*operations, start=1):
    """Return a migrations.json step from format start to start + 1 doing operations."""
    return {"from": start, "to": start + 1, "operations": list(operations)}


def migrations_with(*steps):
    """Return a temp migrations.json holding steps."""
    tmp = tempfile.TemporaryDirectory()
    path = Path(tmp.name) / "migrations.json"
    path.write_text(json.dumps({"migrations": list(steps)}), encoding="utf-8")
    return tmp, path


def future_schema():
    """Return a temp schema in format 2, where labels holds split in place of slice_plan."""
    tmp, path = schema_with_format(2)
    schema = json.loads(path.read_text(encoding="utf-8"))
    schema["properties"]["labels"]["properties"] = {"split": {"type": "string", "minLength": 1}}
    schema["properties"]["labels"]["required"] = ["split"]
    path.write_text(json.dumps(schema), encoding="utf-8")
    return tmp, path


class ReadMigrations(unittest.TestCase):
    def test_the_local_file_reaches_format(self):
        steps = keel_config.read_migrations(keel_config.MIGRATIONS_PATH.read_bytes())
        self.assertEqual((steps[0]["from"], steps[-1]["to"]) if steps else (1, 1), (1, keel_config.FORMAT))

    def test_reads_each_known_operation(self):
        steps = [
            step(
                {"op": "rename_key", "table": "labels", "from": "a", "to": "b"},
                {"op": "remove_key", "table": "", "key": "old"},
                {"op": "add_default", "table": "pull_requests.size", "key": "limit", "value": 400},
                {"op": "add_default", "table": "x", "key": "on", "value": True},
                {"op": "add_default", "table": "x", "key": "names", "value": ["a"]},
                {"op": "move_table", "from": "labels", "to": "names.labels"},
            ),
            step(start=2),
        ]
        self.assertEqual(keel_config.read_migrations(json.dumps({"migrations": steps}).encode()), steps)

    def test_refuses_anything_outside_the_format(self):
        good = {"op": "remove_key", "table": "", "key": "old"}
        cases = {
            "not JSON": b"{",
            "not UTF-8": b"\xff",
            "too large": b'{"migrations": []}' + b" " * keel_config.MIGRATIONS_CAP,
            "nested too deeply": b"[" * 30000,
            "not an object": [],
            "another key": {"migrations": [], "why": 1},
            "a repeated key": b'{"migrations": [], "migrations": []}',
            "no list": {"migrations": {}},
            "a step with another key": {"migrations": [{**step(), "why": 1}]},
            "a step that skips a format": {"migrations": [{"from": 1, "to": 3, "operations": []}]},
            "a bool format": {"migrations": [{"from": True, "to": 2, "operations": []}]},
            "steps that are not contiguous": {"migrations": [step(), step(start=3)]},
            "operations that are not a list": {"migrations": [{"from": 1, "to": 2, "operations": {}}]},
            "an unknown operation": {"migrations": [step({"op": "run", "table": ""})]},
            "an operation that is not text": {"migrations": [step({"op": ["remove_key"], "table": "", "key": "old"})]},
            "an unknown field": {"migrations": [step({**good, "why": "x"})]},
            "a missing field": {"migrations": [step({"op": "remove_key", "table": ""})]},
            "a key that is not bare": {"migrations": [step({**good, "key": "a b"})]},
            "a dotted key": {"migrations": [step({**good, "key": "a.b"})]},
            "a table that is not dotted bare keys": {"migrations": [step({**good, "table": "a..b"})]},
            "a float value": {"migrations": [step({"op": "add_default", "table": "", "key": "n", "value": 1.5})]},
            "a list of numbers": {"migrations": [step({"op": "add_default", "table": "", "key": "n", "value": [1]})]},
            "a lone surrogate": {"migrations": [step({"op": "add_default", "table": "", "key": "n", "value": "\ud800"})]},
            "the version key": {"migrations": [step({**good, "key": "version"})]},
            "a rename onto the version key": {"migrations": [step({"op": "rename_key", "table": "", "from": "a", "to": "version"})]},
            "a move of the top level": {"migrations": [step({"op": "move_table", "from": "", "to": "x"})]},
            "a move into itself": {"migrations": [step({"op": "move_table", "from": "a", "to": "a.b"})]},
        }
        for name, given in cases.items():
            with self.subTest(name), self.assertRaises(ValueError):
                keel_config.read_migrations(given if isinstance(given, bytes) else json.dumps(given).encode())


# A keel.toml in format 1 with comments, a multi-line list, and a nested table, which every operation must keep.
FORMAT_1 = """\
# Keel settings.
version = 1

[project]
owners = ["acme"]  # the one owner

[labels]
slice_plan = "needs-slices"  # the label

[pull_requests.size]
limit = 400

[paths]
rules = [
  ".claude/**",  # config
  ".github/**",
]
"""


class ApplyMigrations(unittest.TestCase):
    def apply(self, *operations, text=FORMAT_1):
        """Return text moved to format 2 by one step doing operations."""
        return keel_config.apply_migrations(text, [step(*operations)], 2)

    def test_each_operation_edits_only_its_lines_and_bumps_the_version(self):
        bumped = FORMAT_1.replace("version = 1", "version = 2")
        cases = {
            "rename_key": ({"op": "rename_key", "table": "labels", "from": "slice_plan", "to": "split"}, bumped.replace("slice_plan = ", "split = ")),
            "remove_key of a multi-line list": ({"op": "remove_key", "table": "paths", "key": "rules"}, bumped.split("rules = [")[0]),
            "add_default in a table": ({"op": "add_default", "table": "labels", "key": "other", "value": "x"}, bumped.replace("# the label\n", '# the label\nother = "x"\n')),
            "add_default at the top level": ({"op": "add_default", "table": "", "key": "strict", "value": True}, bumped.replace("version = 2\n", "version = 2\nstrict = true\n")),
            "add_default of a new table": ({"op": "add_default", "table": "commits", "key": "scopes", "value": ["api"]}, bumped + '\n[commits]\nscopes = ["api"]\n'),
            "add_default of a key that is there": ({"op": "add_default", "table": "labels", "key": "slice_plan", "value": "y"}, bumped),
            "move_table with its subtables": ({"op": "move_table", "from": "pull_requests", "to": "prs"}, bumped.replace("[pull_requests.size]", "[prs.size]")),
        }
        for name, (operation, expected) in cases.items():
            with self.subTest(name):
                self.assertEqual(self.apply(operation), expected)

    def test_add_default_leaves_the_comment_and_blank_line_before_the_next_header_with_it(self):
        text = "version = 1\n[a]\nx = 1\n\n# about b\n[b]\ny = 2\n"
        added = self.apply({"op": "add_default", "table": "a", "key": "z", "value": 3}, text=text)
        self.assertEqual(added, "version = 2\n[a]\nx = 1\nz = 3\n\n# about b\n[b]\ny = 2\n")
        empty = self.apply({"op": "add_default", "table": "a", "key": "z", "value": 3}, text="version = 1\n[a]\n# about b\n[b]\ny = 2\n")
        self.assertEqual(empty, "version = 2\n[a]\nz = 3\n# about b\n[b]\ny = 2\n")

    def test_add_default_goes_after_a_multi_line_string_whose_last_line_starts_with_a_hash(self):
        for quote in ('"""', "'''"):
            with self.subTest(quote=quote):
                text = f"version = 1\n[a]\nx = {quote}\nfoo\n# bar{quote}\n\n# about b\n[b]\ny = 2\n"
                added = self.apply({"op": "add_default", "table": "a", "key": "z", "value": 3}, text=text)
                self.assertEqual(added, f"version = 2\n[a]\nx = {quote}\nfoo\n# bar{quote}\nz = 3\n\n# about b\n[b]\ny = 2\n")
                self.assertEqual(tomllib.loads(added)["a"], {"x": "foo\n# bar", "z": 3})

    def test_steps_run_in_order_from_the_file_format_to_the_target(self):
        steps = [step({"op": "rename_key", "table": "labels", "from": "slice_plan", "to": "split"}), step({"op": "rename_key", "table": "labels", "from": "split", "to": "plan"}, start=2)]
        self.assertEqual(keel_config.apply_migrations(FORMAT_1, steps, 3), FORMAT_1.replace("version = 1", "version = 3").replace("slice_plan = ", "plan = "))
        self.assertEqual(keel_config.apply_migrations(FORMAT_1.replace("version = 1", "version = 2").replace("slice_plan", "split"), steps, 3), FORMAT_1.replace("version = 1", "version = 3").replace("slice_plan = ", "plan = "))

    def test_a_file_at_or_past_the_target_or_with_no_integer_version_is_left_as_it_is(self):
        for version in ("2", "3", '"1"', "true"):
            with self.subTest(version=version):
                text = FORMAT_1.replace("version = 1", f"version = {version}")
                self.assertEqual(keel_config.apply_migrations(text, [], 2), text)

    def test_refuses_what_it_cannot_apply_exactly(self):
        cases = {
            "no step from the file format": ([], FORMAT_1),
            "a rename of a missing key": ([step({"op": "rename_key", "table": "labels", "from": "none", "to": "split"})], FORMAT_1),
            "a rename onto a key that is there": ([step({"op": "rename_key", "table": "labels", "from": "slice_plan", "to": "split"})], FORMAT_1.replace("# the label\n", '# the label\nsplit = "b"\n')),
            "a rename in a missing table": ([step({"op": "rename_key", "table": "branches", "from": "a", "to": "b"})], FORMAT_1),
            "a remove of a missing key": ([step({"op": "remove_key", "table": "labels", "key": "none"})], FORMAT_1),
            "a move of a missing table": ([step({"op": "move_table", "from": "commits", "to": "c"})], FORMAT_1),
            "a move onto a table that is there": ([step({"op": "move_table", "from": "labels", "to": "paths"})], FORMAT_1),
            "a layout the line editor cannot follow": ([step({"op": "rename_key", "table": "labels", "from": "slice_plan", "to": "split"})], 'version = 1\nlabels.slice_plan = "x"\n'),
            "no bare version line": ([step({"op": "remove_key", "table": "labels", "key": "slice_plan"})], '"version" = 1\n\n[labels]\nslice_plan = "x"\n'),
        }
        for name, (steps, text) in cases.items():
            with self.subTest(name), self.assertRaises(ValueError):
                keel_config.apply_migrations(text, steps, 2)


class LoadMigrates(unittest.TestCase):
    def future(self):
        """Patch keel_config to a format 2 that its migrations.json reaches from format 1 with TO_FORMAT_2."""
        schema_tmp, schema = future_schema()
        migrations_tmp, migrations = migrations_with(TO_FORMAT_2)
        for cleanup in (schema_tmp.cleanup, migrations_tmp.cleanup):
            self.addCleanup(cleanup)
        for patch in (
            mock.patch.object(keel_config, "SCHEMA_PATH", schema),
            mock.patch.object(keel_config, "FORMAT", 2),
            mock.patch.object(keel_config, "MIGRATIONS_PATH", migrations),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def test_format_is_the_schema_version(self):
        schema = json.loads(keel_config.SCHEMA_PATH.read_text(encoding="utf-8"))
        self.assertEqual(keel_config.FORMAT, schema["properties"]["version"]["const"])

    def test_load_migrates_an_older_format_in_memory_before_validation(self):
        self.future()
        with project_with(VALID + '\n[labels]\nslice_plan = "split"\n') as project:
            config = keel_config.load(project)
            self.assertEqual(config, {"version": 2, "project": {"owners": ["acme"]}, "labels": {"split": "split"}})
            self.assertIn("slice_plan", (Path(project) / ".claude" / "keel.toml").read_text(encoding="utf-8"), "the file is not rewritten")

    def test_a_current_file_never_reads_the_migrations(self):
        with mock.patch.object(keel_config, "MIGRATIONS_PATH", ROOT / "no-such-file.json"), project_with(COMMENTED) as project:
            self.assertEqual(keel_config.load(project)["pull_requests"]["size"], {"limit": 400, "product_paths": ["src/**"]})

    def test_a_file_the_migrations_cannot_reach_or_that_fails_validation_is_refused(self):
        self.future()
        for text in (VALID, VALID.replace("version = 1", "version = 3"), VALID.replace("version = 1", "version = 0")):
            with self.subTest(text=text), self.assertRaises(keel_config.ConfigError):
                keel_config.loads(text.encode(), "x")


if __name__ == "__main__":
    unittest.main()
