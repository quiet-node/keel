"""Tests for shared/ticket_sections.py: the one table of ticket sections and the body parser."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared"))

import check_commit_title  # noqa: E402
import ticket_sections  # noqa: E402

COMMON = ["Type", "Goal", "Why", "Acceptance criteria", "Out of scope", "Size estimate"]

EXTRA = {
    "feat": ["Who uses it", "Usage example"],
    "fix": ["Steps to reproduce", "Expected", "Actual"],
    "docs": ["Which document", "Reader outcome"],
    "refactor": ["Behavior unchanged"],
    "test": ["Pinned behavior"],
    "perf": ["Benchmark", "Before and after"],
    "chore": [],
}


class TableTest(unittest.TestCase):
    def test_six_common_sections(self):
        self.assertEqual(list(ticket_sections.COMMON), COMMON)

    def test_every_type_has_the_common_sections(self):
        for name in EXTRA:
            with self.subTest(type=name):
                got = ticket_sections.required_sections(name)
                self.assertEqual(got[: len(COMMON)], COMMON)

    def test_extra_sections_per_type(self):
        for name, extra in EXTRA.items():
            with self.subTest(type=name):
                got = ticket_sections.required_sections(name)
                self.assertEqual(got[len(COMMON) :], extra)

    def test_types_are_the_keys_of_the_table_in_order(self):
        self.assertEqual(ticket_sections.TYPES, tuple(ticket_sections.EXTRA))
        self.assertEqual(list(ticket_sections.TYPES), list(EXTRA))

    def test_types_are_the_one_list_of_check_commit_title(self):
        self.assertIs(ticket_sections.TYPES, check_commit_title.TYPES)

    def test_type_match_ignores_case(self):
        got = ticket_sections.required_sections("Fix")
        self.assertIn("Steps to reproduce", got)

    def test_unknown_type_lists_the_seven_types(self):
        with self.assertRaises(ticket_sections.UnknownTypeError) as ctx:
            ticket_sections.required_sections("spike")
        self.assertEqual(
            str(ctx.exception),
            "unknown type 'spike'; valid types: feat, fix, docs, refactor, test, perf, chore",
        )

    def test_old_type_names_are_unknown(self):
        for name in ("feature", "bug", "tidy-up", "rules"):
            with self.subTest(type=name):
                with self.assertRaises(ticket_sections.UnknownTypeError):
                    ticket_sections.required_sections(name)

    def test_removed_sections_are_not_known(self):
        for name in ("must not break", "test first"):
            self.assertNotIn(name, ticket_sections.KNOWN_NAMES)


class ParseTypeTest(unittest.TestCase):
    def test_plain_and_parenthesis(self):
        for text, want in [
            ("feat", "feat"),
            ("  fix \n", "fix"),
            ("chore (CI)", "chore"),
            ("refactor (rename)\nmore", "refactor"),
            ("\n\nperf", "perf"),
            ("", ""),
            ("(feat)", "(feat)"),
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

    def test_backticks_after_a_backtick_run_are_inline_code_not_a_fence(self):
        got = ticket_sections.parse("## Goal\n```make all```\n## Why\nw\n~~~ a`b\n## Out of scope\n~~~\n")
        self.assertEqual(list(got), ["goal", "why"])
        self.assertEqual(got["goal"], "```make all```")

    def test_fence_closes_only_with_at_most_three_spaces_of_indent(self):
        got = ticket_sections.parse("## Type\nchore\n```\n    ```\n## Goal\ng\n   ```\n## Why\nw\n")
        self.assertEqual(got, {"type": "chore\n```\n    ```\n## Goal\ng\n   ```", "why": "w"})
        got = ticket_sections.parse("## Type\nchore\n~~~\n\t~~~\n## Goal\ng\n~~~ \n## Why\nw\n")
        self.assertEqual(list(got), ["type", "why"])

    def test_heading_inside_an_html_comment_is_content(self):
        got = ticket_sections.parse("## Type\nchore\n<!--\n## Goal\ng\n-->\n## Why\nw\n")
        self.assertEqual(got, {"type": "chore\n<!--\n## Goal\ng\n-->", "why": "w"})

    def test_one_line_html_comment_ends_where_it_starts(self):
        got = ticket_sections.parse("## Type\n   <!-- hint -->\n## Goal\ng\n<!-->\n## Why\nw\n")
        self.assertEqual(list(got), ["type", "goal", "why"])

    def test_comment_inside_a_fence_and_fence_inside_a_comment_open_nothing(self):
        got = ticket_sections.parse("## Type\n```\n<!--\n```\n## Goal\ng\n<!--\n```\n-->\n## Why\nw\n")
        self.assertEqual(list(got), ["type", "goal", "why"])

    def test_names_filter_keeps_other_headings_as_content(self):
        body = "## Acceptance criteria\n### Slice 1\nitem\n## Goal\nA"
        got = ticket_sections.parse(body, names={"acceptance criteria", "goal"})
        self.assertEqual(got["acceptance criteria"], "### Slice 1\nitem")
        self.assertEqual(got["goal"], "A")

    def test_repeated_heading_joins_text(self):
        got = ticket_sections.parse("## Goal\nA\n## Goal\nB")
        self.assertEqual(got, {"goal": "A\n\nB"})


class MissingSectionsTest(unittest.TestCase):
    def body(self, ticket_type="chore", drop=(), blank=()):
        parts = []
        for name in ticket_sections.required_sections(ticket_type):
            if name in drop:
                continue
            text = ticket_type if name == "Type" else "text"
            if name in blank:
                text = ""
            parts.append(f"## {name}\n{text}\n")
        return "\n".join(parts)

    def test_complete_body_has_nothing_missing(self):
        self.assertEqual(ticket_sections.missing_sections(self.body()), [])

    def test_missing_and_blank_sections_in_table_order(self):
        body = self.body(drop=("Why",), blank=("Goal",))
        self.assertEqual(ticket_sections.missing_sections(body), ["Goal", "Why"])

    def test_no_response_counts_as_blank(self):
        body = self.body().replace("## Goal\ntext", "## Goal\n_No response_")
        self.assertEqual(ticket_sections.missing_sections(body), ["Goal"])

    def test_missing_type_checks_only_the_common_sections(self):
        body = self.body("feat", drop=("Type",))
        self.assertEqual(ticket_sections.missing_sections(body), ["Type"])

    def test_empty_type_is_missing_not_unknown(self):
        body = self.body("feat", blank=("Type",))
        self.assertEqual(ticket_sections.missing_sections(body), ["Type"])

    def test_unknown_type_raises(self):
        body = self.body().replace("## Type\nchore", "## Type\nspike")
        with self.assertRaises(ticket_sections.UnknownTypeError):
            ticket_sections.missing_sections(body)

    def test_sections_inside_an_html_comment_are_missing(self):
        body = self.body().replace("## Goal", "<!--\n## Goal").replace("## Size estimate\ntext\n", "## Size estimate\ntext\n-->\n")
        self.assertEqual(ticket_sections.missing_sections(body), COMMON[1:])

    def test_section_whose_only_text_is_an_html_comment_is_blank(self):
        body = self.body().replace("## Goal\ntext", "## Goal\n<!-- say what\nchanges -->").replace("## Why\ntext", "## Why\n<!-- a --> <!-- b")
        self.assertEqual(ticket_sections.missing_sections(body), ["Goal", "Why"])
        body = self.body().replace("## Goal\ntext", "## Goal\n<!-- hint -->\ntext")
        self.assertEqual(ticket_sections.missing_sections(body), [])
        body = self.body().replace("## Type\nchore", "## Type\n<!-- chore -->")
        self.assertEqual(ticket_sections.missing_sections(body), ["Type"])

    def test_extras_of_another_type_are_not_required(self):
        self.assertEqual(ticket_sections.missing_sections(self.body("chore")), [])


if __name__ == "__main__":
    unittest.main()
