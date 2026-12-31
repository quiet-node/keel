"""Tests for shared/ticket_sections.py: the one table of ticket sections and the body parser."""

import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared"))

import ticket_sections  # noqa: E402

class TableTest(unittest.TestCase):
    def test_the_required_sections_of_each_layout(self):
        required = {kind: [name for name, needed, _ in rows if needed] for kind, rows in ticket_sections.LAYOUTS.items()}
        self.assertEqual(required, {"ticket": ["Problem", "Acceptance criteria"], "pr": ["Problem", "What changed"]})

    def test_section_order(self):
        self.assertEqual(
            [name for name, _, _ in ticket_sections.LAYOUTS["ticket"]],
            ["Decision needed", "Background", "Problem", "Acceptance criteria", "Out of scope"],
        )
        self.assertEqual([name for name, _, _ in ticket_sections.LAYOUTS["pr"]], ["Background", "Problem", "What changed", "Known limit"])


class SplitDetailsTest(unittest.TestCase):
    def split(self, body):
        """Return (visible, details) stripped of blank lines at both ends."""
        visible, blocks = ticket_sections.split_details(body)
        return visible.strip(), "\n".join(blocks).strip()

    def joined(self, body):
        """Return (visible, details) with the blocks joined."""
        visible, blocks = ticket_sections.split_details(body)
        return visible, "\n".join(blocks)

    def test_a_block_is_split_out_and_its_tags_are_dropped(self):
        body = "a\n<details>\n<summary>More</summary>\n\nb\n\n</details>\nc"
        self.assertEqual(self.split(body), ("a\nc", "b"))

    def test_tags_on_one_line(self):
        self.assertEqual(self.split("<details><summary>s</summary>b</details>\nc"), ("c", "b"))
        self.assertEqual(self.split("<DETAILS open>\n<summary>\nlong\n</summary>\nb</details>"), ("", "b"))

    def test_nested_blocks_stay_folded(self):
        body = "<details>\n<details>\nb\n</details>\nc\n</details>\nd"
        self.assertEqual(self.split(body), ("d", "b\nc"))

    def test_an_unclosed_block_runs_to_the_end(self):
        self.assertEqual(self.split("a\n<details>\nb"), ("a", "b"))

    def test_an_unclosed_summary_keeps_its_text(self):
        for body, want in (
            ("<details>\n<summary>s\n\nb\n\n</details>\nc", ("c", "<summary>s\n\nb")),
            ("<details>\n<summary>s\nb</details>\nc", ("c", "<summary>s\nb")),
            ("<details>\n<summary>s\nb", ("", "<summary>s\nb")),
        ):
            with self.subTest(body=body):
                self.assertEqual(self.split(body), want)

    def test_a_closing_tag_followed_by_text_closes_the_block(self):
        for body, want in (
            ("<details>\nb\n</details> tail\nc", (" tail\nc", "b")),
            ("<details>\nb\n</details><!-- x -->\nc", ("<!-- x -->\nc", "b")),
            ("<details>\nb </details> <br>\nc", (" <br>\nc", "b ")),
            ("<details>\nb\n</DETAILS>.\nc", (".\nc", "b")),
            ("<details>\n<details>\nb\n</details></details> t\nc", (" t\nc", "b")),
            ("<details>\n<summary>s\nb\n</details> tail", (" tail", "<summary>s\nb")),
        ):
            with self.subTest(body=body):
                self.assertEqual(self.joined(body), want)

    def test_a_closing_tag_in_inline_code_closes_nothing(self):
        for line in ("Use `</details>` to close.", "``a ` </details>`` b", "`x` then `</details>`"):
            with self.subTest(line=line):
                self.assertEqual(self.joined(f"<details>\n{line}\n</details>\nc"), ("c", line))

    def test_an_unmatched_backtick_hides_no_closing_tag(self):
        self.assertEqual(self.joined("<details>\na ` b </details> c"), (" c", "a ` b "))

    def test_tags_in_code_or_comments_open_nothing(self):
        for body in ("```\n<details>\n```\nb", "<!--\n<details>\n-->\nb", "    <details>\nb", "`<details>` b"):
            with self.subTest(body=body):
                self.assertEqual(self.joined(body), (body, ""))

    def test_a_ticket_reference_inside_details_counts(self):
        body = "<details>\n<summary>s</summary>\n\nCloses #4\n\n</details>"
        self.assertEqual(ticket_sections.ticket_refs(body), [(None, 4)])


class RequiredAnswersTest(unittest.TestCase):
    def test_a_heading_of_the_same_or_a_higher_level_ends_the_skip(self):
        for heading in ("# Next", "#", "  # Next #", "## Next", "##", "### Next", "###\tNext", "<h1>Next</h1>", "<H2 id=a>Next</H2>", "  <h3>", "Next\n===", "Next\n---", "Two\nlines\n  = "):
            with self.subTest(heading=heading):
                got = ticket_sections.without_required_answers(f"### Required answers\n\nskipped\n\n{heading}\n\nkept")
                self.assertEqual(got, f"{heading}\n\nkept")

    def test_a_lower_heading_or_a_line_that_only_looks_like_one_does_not_end_it(self):
        for line in ("#### Sub", "#hashtag", "<h4>Sub</h4>", "<hr>", "`<h2>`", "\n---", "\n===", "```\n# code\n```", "<!--\n# comment\n-->", "    # code"):
            with self.subTest(line=line):
                self.assertEqual(ticket_sections.without_required_answers(f"a\n### Required answers\n\n{line}\n\nskipped"), "a")

    def test_a_repeated_answers_heading_does_not_shorten_the_skip(self):
        for first, second in (("##", "###"), ("###", "##"), ("###", "###")):
            with self.subTest(first=first, second=second):
                body = f"{first} Required answers\n\na\n\n{second} Required answers\n\nb\n\n### Other\n\nc"
                want = "" if "##" in (first, second) else "### Other\n\nc"
                self.assertEqual(ticket_sections.without_required_answers(body), want)

    def test_the_skip_ends_with_its_folded_block(self):
        block = "<details>\n<summary>s</summary>\n\n{}\n\n</details>\n"
        body = block.format("### Required answers\n\nskipped") + "between\n" + block.format("kept")
        _, blocks = ticket_sections.split_details(body)
        self.assertEqual([ticket_sections.without_required_answers(part).strip() for part in blocks], ["", "kept"])

    def test_a_setext_heading_below_the_answers_level_does_not_end_it(self):
        self.assertEqual(ticket_sections.without_required_answers("## Required answers\n\nNext\n---\n\nx\n"), "Next\n---\n\nx\n")
        self.assertEqual(ticket_sections.without_required_answers("# Required answers\n\nx"), "# Required answers\n\nx")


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


if __name__ == "__main__":
    unittest.main()
