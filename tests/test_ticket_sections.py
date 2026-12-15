"""Tests for scripts/ticket_sections.py: the one table of ticket sections and the body parser."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import ticket_sections  # noqa: E402

TYPES = ["feature", "bug", "docs", "tidy-up", "rules", "test", "perf"]
CONFIG = {"tickets": {"types": {name: "x" for name in TYPES}}}

COMMON = [
    "Type",
    "Goal",
    "Why",
    "Acceptance criteria",
    "Must not break",
    "Test first",
    "Out of scope",
    "Size estimate",
]

EXTRA = {
    "bug": ["Steps to reproduce", "Expected", "Actual"],
    "feature": ["Who uses it", "Usage example"],
    "docs": ["Which document", "Reader outcome"],
    "tidy-up": ["Behavior unchanged"],
    "rules": [],
    "test": ["Pinned behavior"],
    "perf": ["Benchmark", "Before and after"],
}


class TableTest(unittest.TestCase):
    def test_every_type_has_the_common_sections(self):
        for name in TYPES:
            with self.subTest(type=name):
                got = ticket_sections.required_sections(name, CONFIG)
                self.assertEqual(got[: len(COMMON)], COMMON)

    def test_extra_sections_per_type(self):
        for name, extra in EXTRA.items():
            with self.subTest(type=name):
                got = ticket_sections.required_sections(name, CONFIG)
                self.assertEqual(got[len(COMMON) :], extra)

    def test_type_match_ignores_case(self):
        got = ticket_sections.required_sections("Bug", CONFIG)
        self.assertIn("Steps to reproduce", got)

    def test_unknown_type_lists_valid_types_in_config_order(self):
        with self.assertRaises(ticket_sections.UnknownTypeError) as ctx:
            ticket_sections.required_sections("chore", CONFIG)
        self.assertEqual(
            str(ctx.exception),
            "unknown type 'chore'; valid types: feature, bug, docs, tidy-up, rules, test, perf",
        )

    def test_config_type_without_extras_gets_the_common_sections(self):
        config = {"tickets": {"types": {"spike": "chore"}}}
        self.assertEqual(ticket_sections.required_sections("spike", config), COMMON)


class ParseTypeTest(unittest.TestCase):
    def test_plain_and_parenthesis(self):
        for text, want in [
            ("feature", "feature"),
            ("  bug \n", "bug"),
            ("rules (CI)", "rules"),
            ("tidy-up (rename)\nmore", "tidy-up"),
            ("\n\nperf", "perf"),
            ("", ""),
            ("(feature)", "(feature)"),
        ]:
            with self.subTest(text=text):
                self.assertEqual(ticket_sections.parse_type(text), want)


class ParseTest(unittest.TestCase):
    def test_levels_two_and_three_split_sections(self):
        got = ticket_sections.parse("## Goal\nA\n### Why\nB\n")
        self.assertEqual(got, {"goal": "A", "why": "B"})

    def test_keys_ignore_case_and_text_is_stripped(self):
        got = ticket_sections.parse("## GOAL\n\n  A  \n\n")
        self.assertEqual(got, {"goal": "A"})

    def test_level_one_and_four_are_content(self):
        got = ticket_sections.parse("## Goal\n# Title\n#### Deep\nA\n")
        self.assertEqual(got, {"goal": "# Title\n#### Deep\nA"})

    def test_text_before_first_heading_is_dropped(self):
        self.assertEqual(ticket_sections.parse("intro\n## Goal\nA"), {"goal": "A"})

    def test_closing_hashes_and_crlf(self):
        got = ticket_sections.parse("## Goal ##\r\nA\r\n### Why\r\n_No response_\r\n")
        self.assertEqual(got, {"goal": "A", "why": "_No response_"})

    def test_heading_inside_code_fence_is_content(self):
        body = "## Usage example\n```md\n## Goal\n```\n~~~\n### Why\n~~~\n"
        got = ticket_sections.parse(body)
        self.assertEqual(list(got), ["usage example"])

    def test_names_filter_keeps_other_headings_as_content(self):
        body = "## Acceptance criteria\n### Slice 1\nitem\n## Goal\nA"
        got = ticket_sections.parse(body, names={"acceptance criteria", "goal"})
        self.assertEqual(got["acceptance criteria"], "### Slice 1\nitem")
        self.assertEqual(got["goal"], "A")

    def test_repeated_heading_joins_text(self):
        got = ticket_sections.parse("## Goal\nA\n## Goal\nB")
        self.assertEqual(got, {"goal": "A\n\nB"})


class MissingSectionsTest(unittest.TestCase):
    def body(self, ticket_type="rules", drop=(), blank=()):
        parts = []
        for name in ticket_sections.required_sections(ticket_type, CONFIG):
            if name in drop:
                continue
            text = ticket_type if name == "Type" else "text"
            if name in blank:
                text = ""
            parts.append(f"## {name}\n{text}\n")
        return "\n".join(parts)

    def test_complete_body_has_nothing_missing(self):
        self.assertEqual(ticket_sections.missing_sections(self.body(), CONFIG), [])

    def test_missing_and_blank_sections_in_table_order(self):
        body = self.body(drop=("Why",), blank=("Goal",))
        self.assertEqual(ticket_sections.missing_sections(body, CONFIG), ["Goal", "Why"])

    def test_no_response_counts_as_blank(self):
        body = self.body().replace("## Goal\ntext", "## Goal\n_No response_")
        self.assertEqual(ticket_sections.missing_sections(body, CONFIG), ["Goal"])

    def test_missing_type_checks_only_the_common_sections(self):
        body = self.body("feature", drop=("Type",))
        self.assertEqual(ticket_sections.missing_sections(body, CONFIG), ["Type"])

    def test_empty_type_is_missing_not_unknown(self):
        body = self.body("feature", blank=("Type",))
        self.assertEqual(ticket_sections.missing_sections(body, CONFIG), ["Type"])

    def test_unknown_type_raises(self):
        body = self.body().replace("## Type\nrules", "## Type\nchore")
        with self.assertRaises(ticket_sections.UnknownTypeError):
            ticket_sections.missing_sections(body, CONFIG)

    def test_extras_of_another_type_are_not_required(self):
        self.assertEqual(ticket_sections.missing_sections(self.body("rules"), CONFIG), [])


if __name__ == "__main__":
    unittest.main()
