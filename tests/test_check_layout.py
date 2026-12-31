"""Tests for shared/check_layout.py: the ticket and pull request layout check."""

import contextlib
import io
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "shared"))

import check_layout  # noqa: E402
import ticket_sections  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"
TICKET = "## Problem\n\nx\n\n## Acceptance criteria\n\n- [ ] y\n"
PR = "Closes #1\n\n## Problem\n\nx\n\n## What changed\n\n- y\n"


def words(count):
    """Return count words."""
    return " ".join(["word"] * count)


def folded(text):
    """Return text in a Details block."""
    return f"\n<details>\n<summary>Details</summary>\n\n{text}\n\n</details>\n"


def run_main(*argv):
    """Run main in process; return (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = check_layout.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class SectionsTest(unittest.TestCase):
    def test_complete_bodies_have_no_problem(self):
        self.assertEqual(check_layout.problems("ticket", TICKET), [])
        self.assertEqual(check_layout.problems("pr", PR), [])

    def test_fixtures_pass(self):
        for folder, kind in (("tickets", "ticket"), ("prs", "pr")):
            for path in (FIXTURES / folder).glob("*.md"):
                with self.subTest(fixture=path.name):
                    self.assertEqual(check_layout.problems(kind, path.read_text(encoding="utf-8")), [])

    def test_each_required_section_is_reported_when_absent_or_blank(self):
        for kind, body in (("ticket", TICKET), ("pr", PR)):
            for name, required, _ in ticket_sections.LAYOUTS[kind]:
                if not required:
                    continue
                for changed in (body.replace(f"## {name}", "## Other"), body.replace(f"## {name}\n\n", f"## {name}\n\n<!-- no -->\n\n## Background\n\n")):
                    with self.subTest(kind=kind, section=name):
                        self.assertIn(f"missing: {name}", check_layout.problems(kind, changed))

    def test_no_response_counts_as_blank(self):
        self.assertEqual(check_layout.problems("ticket", TICKET.replace("\nx\n", "\n_No response_\n")), ["missing: Problem"])

    def test_folded_details_do_not_fill_a_section(self):
        body = "## Problem\n\nx\n\n## Acceptance criteria\n" + folded("text")
        self.assertEqual(check_layout.problems("ticket", body), ["missing: Acceptance criteria"])

    def test_a_section_inside_details_does_not_count(self):
        body = "## Problem\n\nx\n" + folded("## Acceptance criteria\n\ny")
        self.assertEqual(check_layout.problems("ticket", body), ["missing: Acceptance criteria"])

    def test_a_subheading_stays_in_its_section(self):
        self.assertEqual(check_layout.problems("ticket", TICKET.replace("- [ ] y", "### Part 1\n\n- [ ] y")), [])

    def test_a_ticket_without_sections_is_not_small(self):
        self.assertEqual(check_layout.problems("ticket", "Fix a typo."), ["missing: Problem", "missing: Acceptance criteria"])


class SmallPullRequestTest(unittest.TestCase):
    def test_a_short_body_without_sections_passes(self):
        self.assertEqual(check_layout.problems("pr", "Closes #3\n\nFixes a typo in the README.\n"), [])

    def test_the_limit_is_the_boundary(self):
        limit = ticket_sections.SMALL_PR_LIMIT
        self.assertEqual(check_layout.problems("pr", words(limit)), [])
        self.assertEqual(check_layout.problems("pr", words(limit + 1)), ["missing: Problem", "missing: What changed"])

    def test_a_bare_reference_an_empty_body_a_heading_or_details_is_not_small(self):
        for body in ("", "Closes #3", "Closes #3\n\n## Notes\n\nA typo.", "Closes #3\n\nA typo." + folded("x")):
            with self.subTest(body=body):
                self.assertIn("missing: Problem", check_layout.problems("pr", body))


class LimitTest(unittest.TestCase):
    def test_the_visible_part_is_limited(self):
        used = check_layout.word_count(TICKET)
        room = ticket_sections.WORD_LIMIT - used
        self.assertEqual(check_layout.problems("ticket", TICKET + words(room)), [])
        self.assertEqual(check_layout.problems("ticket", TICKET + words(room + 1)), ["visible part: 251 words, limit 250"])

    def test_details_have_their_own_limit(self):
        limit = ticket_sections.DETAILS_LIMIT
        self.assertEqual(check_layout.problems("pr", PR + folded(words(limit))), [])
        self.assertEqual(check_layout.problems("pr", PR + folded(words(limit + 1))), ["Details: 151 words, limit 150"])

    def test_required_answers_are_not_counted(self):
        answers = f"### Required answers\n\n{words(400)}\n\n#### Security\n\n{words(400)}"
        self.assertEqual(check_layout.problems("pr", PR + folded(answers)), [])
        after = f"{answers}\n\n### Where\n\n{words(151)}"
        self.assertEqual(check_layout.problems("pr", PR + folded(after)), ["Details: 152 words, limit 150"])

    def test_required_answers_outside_details_are_counted(self):
        self.assertTrue(check_layout.problems("pr", f"{PR}\n### Required answers\n\n{words(300)}\n"))

    def test_comments_and_punctuation_are_not_words(self):
        self.assertEqual(check_layout.word_count("a | - <!-- b c --> --- d2"), 2)

    def test_a_long_body_of_tags_and_marks_is_linear(self):
        for body in ("<details>\n" * 5000, "<details><summary>" * 3000, "." * 65536):
            start = time.monotonic()
            check_layout.problems("pr", body)
            self.assertLess(time.monotonic() - start, 2)


class MainTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)

    def run_body(self, data, kind="ticket"):
        """Write data to a body file and run main on it."""
        path = self.tmp / "body.md"
        path.write_bytes(data)
        return run_main("--kind", kind, "--body-file", str(path))

    def test_exit_0_and_1(self):
        self.assertEqual(self.run_body(TICKET.encode()), (0, "", ""))
        self.assertEqual(self.run_body(b"## Problem\n\nx\n"), (1, "missing: Acceptance criteria\n", ""))

    def test_an_unusable_file_exits_2(self):
        for data in (b"\xff", b"x" * (check_layout.MAX_BODY_CHARS + 1)):
            code, out, err = self.run_body(data)
            self.assertEqual((code, out), (2, ""))
            self.assertTrue(err.startswith("error: "), err)
        self.assertEqual(run_main("--kind", "pr", "--body-file", str(self.tmp / "none"))[0], 2)

    def test_the_longest_body_is_read(self):
        self.assertEqual(self.run_body(b"x" * check_layout.MAX_BODY_CHARS)[0], 1)

    def test_usage_errors_exit_2(self):
        for argv in ([], ["--body-file", "x"], ["--kind", "issue", "--body-file", "x"]):
            with self.subTest(argv=argv), self.assertRaises(SystemExit) as raised, contextlib.redirect_stderr(io.StringIO()):
                check_layout.main(argv)
            self.assertEqual(raised.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
