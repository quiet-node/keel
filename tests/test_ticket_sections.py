"""Tests for shared/ticket_sections.py: the one table of ticket sections and the body parser."""

import sys
import time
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

    def test_only_cr_and_lf_end_the_type_line(self):
        for text in ("feat\x85junk", "feat\x0bjunk", "feat\u2028junk"):
            with self.subTest(text=text):
                self.assertEqual(ticket_sections.parse_type(text), text)
        self.assertEqual(ticket_sections.parse_type("\rfix\rjunk"), "fix")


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

    def test_closing_fence_indented_four_spaces_does_not_close(self):
        body = "## Why\n```\ncode\n    ```\n## Goal\nx\n"
        self.assertEqual(list(ticket_sections.parse(body)), ["why"])
        for line in ("   ```", "```  ", "````"):
            with self.subTest(line=line):
                got = ticket_sections.parse(f"## Why\n```\ncode\n{line}\n## Goal\nx\n")
                self.assertEqual(list(got), ["why", "goal"])

    def test_heading_inside_html_comment_is_content(self):
        body = "## Why\n<!--\n## Goal\nhidden\n-->\n## Out of scope\nn\n"
        got = ticket_sections.parse(body)
        self.assertEqual(list(got), ["why", "out of scope"])

    def test_html_comment_closes_on_the_line_holding_the_end_marker(self):
        got = ticket_sections.parse("## Why\n<!-- note -->\n## Goal\nx\n")
        self.assertEqual(list(got), ["why", "goal"])

    def test_unclosed_html_comment_swallows_the_rest(self):
        self.assertEqual(list(ticket_sections.parse("## Why\n<!--\n## Goal\nx\n")), ["why"])

    def test_fence_marker_inside_html_comment_does_not_open_a_fence(self):
        got = ticket_sections.parse("## Why\n<!--\n```\n-->\n## Goal\nx\n")
        self.assertEqual(list(got), ["why", "goal"])

    def test_only_cr_and_lf_break_lines(self):
        got = ticket_sections.parse("## Goal\nA\u2028## Why\u2029B\x85C\x0c\n## Out of scope\n")
        self.assertEqual(list(got), ["goal", "out of scope"])
        self.assertEqual(ticket_sections.parse("## Goal\rA\r## Why\rB"), {"goal": "A", "why": "B"})

    def test_names_filter_keeps_other_headings_as_content(self):
        body = "## Acceptance criteria\n### Slice 1\nitem\n## Goal\nA"
        got = ticket_sections.parse(body, names={"acceptance criteria", "goal"})
        self.assertEqual(got["acceptance criteria"], "### Slice 1\nitem")
        self.assertEqual(got["goal"], "A")

    def test_repeated_heading_joins_text(self):
        got = ticket_sections.parse("## Goal\nA\n## Goal\nB")
        self.assertEqual(got, {"goal": "A\n\nB"})

    def test_html_comments_are_removed_from_section_text(self):
        got = ticket_sections.parse("## Type\n<!-- one of: feat, fix -->\nchore\n## Why\nw <!-- a\nb --> x\n")
        self.assertEqual(got, {"type": "chore", "why": "w  x"})

    def test_inline_html_comment_that_does_not_close_in_its_paragraph_is_content(self):
        for text in (
            "Users lose data <!-- sometimes\n\nbecause the export drops rows -->",
            "Users lose data <!-- sometimes",
        ):
            with self.subTest(text=text):
                self.assertEqual(ticket_sections.parse(f"## Why\n{text}\n")["why"], text)

    def test_html_comment_in_code_is_content(self):
        for text in (
            "```\n<!-- shown -->\n```",
            "```\n<!--\n```\nreal",
            "~~~\n<!-- a\n~~~\nb -->",
        ):
            with self.subTest(text=text):
                self.assertEqual(ticket_sections.parse(f"## Why\n{text}\n")["why"], text)
        for indent in ("    ", "\t", "  \t"):
            with self.subTest(indent=indent):
                got = ticket_sections.parse(f"## Why\n{indent}<!-- shown as code -->\n")
                self.assertEqual(got["why"], "<!-- shown as code -->")

    def test_indented_line_after_an_html_comment_block_is_code(self):
        got = ticket_sections.parse("## Why\n<!-- a -->\n    <!-- shown as code -->\n")
        self.assertEqual(got["why"], "<!-- shown as code -->")

    def test_indented_comment_continuing_a_paragraph_is_removed(self):
        got = ticket_sections.parse("## Why\ntext\n    <!-- hidden -->\n")
        self.assertEqual(got["why"], "text")

    def test_indented_line_inside_an_html_comment_block_is_removed(self):
        got = ticket_sections.parse("## Why\n<!--\n    hidden\n-->\n")
        self.assertEqual(got["why"], "")

    def test_leading_byte_order_mark_is_dropped(self):
        self.assertEqual(ticket_sections.parse("\ufeff## Type\nchore\n"), {"type": "chore"})

    def test_heading_closing_sequence(self):
        for line, key in [
            ("## Goal ##", "goal"),
            ("##\tGoal\t#\t", "goal"),
            ("## C#", "c#"),
            ("### Goal #x", "goal #x"),
        ]:
            with self.subTest(line=line):
                self.assertEqual(list(ticket_sections.parse(f"{line}\nA\n")), [key])

    def test_heading_with_a_long_run_of_blanks_parses_in_linear_time(self):
        body = "## Type\nfeat\n## a" + " " * 200_000 + "b\n## Goal\ng\n"
        start = time.monotonic()
        got = ticket_sections.parse(body)
        self.assertLess(time.monotonic() - start, 2.0)
        self.assertEqual(list(got), ["type", "a" + " " * 200_000 + "b", "goal"])

    def test_many_unclosed_inline_comment_openers_parse_in_linear_time(self):
        text = "x " + "<!-- " * 40_000
        start = time.monotonic()
        got = ticket_sections.parse(f"## Why\n{text}\n")
        self.assertLess(time.monotonic() - start, 2.0)
        self.assertEqual(got["why"], text.strip())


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

    def test_section_holding_only_an_html_comment_is_blank(self):
        for text in ("<!-- fill in -->", "<!--\nfill in\n-->", "<!-- a --> <!-- b -->", "<!-- a --> <!-- open"):
            with self.subTest(text=text):
                body = self.body().replace("## Why\ntext", f"## Why\n{text}")
                self.assertEqual(ticket_sections.missing_sections(body), ["Why"])

    def test_text_beside_an_html_comment_is_kept(self):
        body = self.body().replace("## Why\ntext", "## Why\n<!-- note --> real")
        self.assertEqual(ticket_sections.missing_sections(body), [])

    def test_heading_only_inside_an_html_comment_is_missing(self):
        body = self.body(drop=("Out of scope",)) + "\n<!--\n## Out of scope\nn\n-->\n"
        self.assertEqual(ticket_sections.missing_sections(body), ["Out of scope"])

    def test_heading_after_a_unicode_line_break_is_missing(self):
        body = self.body().replace("\n## Out of scope\ntext", "\u2028## Out of scope\u2028text")
        self.assertEqual(ticket_sections.missing_sections(body), ["Out of scope"])

    def test_type_after_an_html_comment_is_read(self):
        body = self.body().replace("## Type\nchore", "## Type\n<!-- one of: feat, fix -->\nchore")
        self.assertEqual(ticket_sections.missing_sections(body), [])

    def test_html_comment_shown_as_code_is_not_blank(self):
        for text in ("    <!-- shown as code -->", "```\n<!-- shown -->\n```"):
            with self.subTest(text=text):
                body = self.body().replace("## Why\ntext", f"## Why\n{text}")
                self.assertEqual(ticket_sections.missing_sections(body), [])

    def test_body_with_a_byte_order_mark_has_its_type(self):
        self.assertEqual(ticket_sections.missing_sections("\ufeff" + self.body()), [])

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

    def test_extras_of_another_type_are_not_required(self):
        self.assertEqual(ticket_sections.missing_sections(self.body("chore")), [])


if __name__ == "__main__":
    unittest.main()
