"""Tests for scripts/check_config.py, run as a user would run it."""

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECKER = ROOT / "scripts" / "check_config.py"
SCHEMA = ROOT / "schema" / "keel.schema.json"

MINIMAL = """\
version = 1

[project]
repo = "acme/app"
default_branch = "main"
owners = ["acme"]
"""


def run_checker(text, *flags):
    """Write text to a keel.toml in a temp dir and run the checker on it."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "keel.toml"
        path.write_text(text, encoding="utf-8")
        return subprocess.run(
            [sys.executable, str(CHECKER), *flags, str(path)],
            capture_output=True,
            text=True,
            check=False,
        )


def spec_section(heading):
    """Return the text of the SPEC.md section that starts at heading."""
    spec = (ROOT / "SPEC.md").read_text(encoding="utf-8")
    start = spec.index(heading)
    end = spec.find("\n## ", start + 1)
    return spec[start : end if end != -1 else len(spec)]


class ValidFile(unittest.TestCase):
    def test_minimal_file_exits_0_and_prints_nothing_wrong(self):
        result = run_checker(MINIMAL)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")

    def test_huge_integer_is_still_a_valid_integer(self):
        result = run_checker(MINIMAL + "[tests]\nreruns = 1" + "0" * 400 + "\n")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_json_flag_prints_the_parsed_config(self):
        result = run_checker(MINIMAL, "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["project"]["repo"], "acme/app")

    def test_bagang_example_in_spec_passes(self):
        block = re.search(
            r"### 8\.2.*?```toml\n(.*?)\n```", spec_section("## 8."), re.S
        )
        self.assertIsNotNone(block, "no toml block under section 8.2")
        result = run_checker(block.group(1) + "\n")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_test_name_regex_accepted(self):
        result = run_checker(MINIMAL + '[tests]\ntest_name_regex = "^\\\\S+: test$"\n')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_required_check_is_a_name(self):
        result = run_checker(MINIMAL + '[review]\nrequired_check = "required"\n', "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["review"]["required_check"], "required")

    def test_schema_defines_every_key_of_section_8_table(self):
        schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
        table = spec_section("### 8.1")
        listed = {
            row.split(".")[0]
            for row in re.findall(r"^\| `([a-z_.]+)` \|", table, re.M)
        }
        self.assertEqual(listed, set(schema["properties"]))


class InvalidFile(unittest.TestCase):
    def assert_fails_with(self, text, message):
        result = run_checker(text)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(message, result.stderr.splitlines())

    def test_empty_required_check(self):
        result = run_checker(MINIMAL + '[review]\nrequired_check = ""\n')
        self.assertEqual(result.returncode, 1)
        self.assertIn("review.required_check", result.stderr)

    def test_missing_required_key(self):
        text = MINIMAL.replace('default_branch = "main"\n', "")
        self.assert_fails_with(text, "project.default_branch: missing required key")

    def test_missing_required_table(self):
        self.assert_fails_with("version = 1\n", "project: missing required key")

    def test_wrong_type_names_the_key_and_both_types(self):
        text = MINIMAL + '[pull_requests.size]\nlimit = "five hundred"\nproduct_paths = []\n'
        self.assert_fails_with(
            text, "pull_requests.size.limit: expected integer, got string"
        )

    def test_test_name_regex_must_be_a_string(self):
        self.assert_fails_with(
            MINIMAL + "[tests]\ntest_name_regex = 3\n", "tests.test_name_regex: expected string, got integer"
        )

    def test_boolean_is_not_an_integer(self):
        text = MINIMAL.replace("version = 1", "version = true")
        self.assert_fails_with(text, "version: expected integer, got boolean")

    def test_unknown_key(self):
        self.assert_fails_with('colour = "red"\n' + MINIMAL, "colour: unknown key")

    def test_unknown_key_inside_a_table(self):
        text = MINIMAL.replace('owners = ["acme"]', 'owners = ["acme"]\nowner = "acme"')
        self.assert_fails_with(text, "project.owner: unknown key")

    def test_unsupported_version(self):
        text = MINIMAL.replace("version = 1", "version = 2")
        self.assert_fails_with(text, "version: expected 1, got 2")

    def test_error_inside_an_array_item_names_its_index(self):
        text = MINIMAL + '[[invariants]]\nid = 3\ntext = "x"\n'
        self.assert_fails_with(text, "invariants[0].id: expected string, got integer")

    def test_review_panel_key(self):
        for panel in ("interim", "candidate"):
            with self.subTest(panel=panel):
                result = run_checker(MINIMAL + f'[review]\npanel = "{panel}"\n')
                self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_fails_with(
            MINIMAL + '[review]\npanel = "both"\n',
            "review.panel: expected 'interim' or 'candidate', got 'both'",
        )

    def test_model_may_be_a_string_or_a_table_only(self):
        text = MINIMAL + "[review.models]\nverifier = 3\n"
        self.assert_fails_with(
            text, "review.models.verifier: expected string or object, got integer"
        )

    def test_every_problem_is_reported(self):
        text = 'colour = "red"\n' + MINIMAL.replace('repo = "acme/app"\n', "")
        result = run_checker(text)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(
            sorted(result.stderr.splitlines()),
            ["colour: unknown key", "project.repo: missing required key"],
        )

    def test_pattern_must_match_the_whole_value(self):
        text = MINIMAL.replace('repo = "acme/app"', 'repo = "acme/app\\n"')
        result = run_checker(text)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertTrue(result.stderr.startswith("project.repo: "), result.stderr)

    def test_non_finite_numbers_are_rejected(self):
        for value in ("nan", "inf", "-inf"):
            with self.subTest(value=value):
                text = MINIMAL + f"[benchmarks]\nmax_slowdown_percent = {value}\n"
                self.assert_fails_with(
                    text,
                    f"benchmarks.max_slowdown_percent: expected a finite number, got {value}",
                )

    def test_key_names_are_escaped_in_error_lines(self):
        result = run_checker('"a\\nb" = 1\n' + MINIMAL)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.splitlines(), ['"a\\nb": unknown key'])

    def test_breaker_invariant_must_name_a_listed_invariant(self):
        text = (
            MINIMAL
            + '[[invariants]]\nid = "counted-once"\ntext = "x"\n'
            + '[review]\nbreaker_invariants = ["counted-once", "counted-twice"]\n'
        )
        self.assert_fails_with(
            text, "review.breaker_invariants[1]: unknown invariant id 'counted-twice'"
        )

    def test_toml_syntax_error(self):
        result = run_checker("version = \n")
        self.assertEqual(result.returncode, 1)
        self.assertIn("invalid TOML", result.stderr)

    def test_deeply_nested_array_is_one_error_line_not_a_traceback(self):
        result = run_checker("x = " + "[" * 600 + "]" * 600 + "\n")
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn("invalid TOML", result.stderr)

    def test_integer_over_the_digit_limit_is_one_error_line(self):
        result = run_checker("x = 1" + "0" * 5000 + "\n")
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn("invalid TOML", result.stderr)

    def assert_one_config_error_line(self, result):
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("Traceback", result.stderr)
        lines = result.stderr.splitlines()
        self.assertEqual(len(lines), 1, result.stderr)
        self.assertTrue(lines[0].startswith("config error: ValueError: "), lines[0])

    def test_unexpected_error_while_validating_is_one_error_line(self):
        text = MINIMAL + "[tests]\ncoverage_floor_percent = 0x" + "f" * 4000 + "\n"
        self.assert_one_config_error_line(run_checker(text))

    def test_unexpected_error_while_printing_json_is_one_error_line(self):
        text = MINIMAL + "[tests]\nreruns = 0x" + "f" * 4000 + "\n"
        self.assert_one_config_error_line(run_checker(text, "--json"))

    def test_unreadable_file(self):
        result = subprocess.run(
            [sys.executable, str(CHECKER), "/nonexistent/keel.toml"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("cannot read", result.stderr)


if __name__ == "__main__":
    unittest.main()
