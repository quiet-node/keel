"""Tests for skills/ticket/check_ticket.py: the ticket body check."""

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "shared"))
sys.path.insert(0, str(HERE.parent / "skills" / "ticket"))

import check_ticket  # noqa: E402
import ticket_sections  # noqa: E402

FIXTURES = HERE / "fixtures" / "tickets"
TYPES = ticket_sections.TYPES


def make_body(ticket_type="feat", drop=(), blank=(), heading="##", newline="\n"):
    """Build a complete ticket body of ticket_type, minus the dropped or blanked sections."""
    parts = []
    for name in ticket_sections.required_sections(ticket_type):
        if name in drop:
            continue
        text = ticket_type if name == "Type" else "text"
        if name in blank:
            text = ""
        parts.append(f"{heading} {name}{newline}{text}{newline}")
    return newline.join(parts)


def run_all(*argv):
    """Run main in process; return (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = check_ticket.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def run_main(*argv):
    """Like run_all, without stderr: (exit code, stdout)."""
    code, out, _ = run_all(*argv)
    return code, out


class FileCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.tmp = Path(tmp.name)
        cls.count = 0

    def write(self, name, text):
        """Write text to a fresh file in the class's temp dir and return its path."""
        type(self).count += 1
        path = self.tmp / f"{self.count}-{name}"
        path.write_bytes(text.encode("utf-8"))
        return str(path)


class BodyTest(FileCase):
    def check(self, body):
        path = self.write("body.md", body)
        return run_main("--body-file", path)

    def test_missing_section_reported(self):
        self.assertEqual(self.check(make_body("feat", drop=("Out of scope",))), (1, "missing: Out of scope\n"))

    def test_complete_body_passes(self):
        self.assertEqual(self.check(make_body("feat")), (0, ""))

    def test_one_line_per_missing_section(self):
        code, out = self.check(make_body("fix", drop=("Why", "Actual")))
        self.assertEqual((code, out), (1, "missing: Why\nmissing: Actual\n"))

    def test_both_heading_levels(self):
        for heading in ("##", "###"):
            with self.subTest(heading=heading):
                self.assertEqual(self.check(make_body(heading=heading))[0], 0)

    def test_heading_case_is_ignored(self):
        body = make_body("chore").replace("## Goal", "## GOAL").replace("## Why", "## why")
        self.assertEqual(self.check(body)[0], 0)

    def test_crlf_body_passes(self):
        self.assertEqual(self.check(make_body("test", newline="\r\n"))[0], 0)

    def test_empty_and_no_response_are_missing(self):
        for label, text in [("empty", ""), ("spaces", "  \n \t"), ("placeholder", "_No response_")]:
            with self.subTest(text=label):
                body = make_body("feat").replace("## Goal\ntext", f"## Goal\n{text}")
                self.assertEqual(self.check(body), (1, "missing: Goal\n"))

    def test_missing_type_is_reported_as_missing(self):
        self.assertEqual(self.check(make_body("feat", drop=("Type",))), (1, "missing: Type\n"))

    def test_extra_sections_follow_type(self):
        for ticket_type in TYPES:
            for extra in ticket_sections.required_sections(ticket_type)[len(ticket_sections.COMMON) :]:
                with self.subTest(type=ticket_type, dropped=extra):
                    code, out = self.check(make_body(ticket_type, drop=(extra,)))
                    self.assertEqual((code, out), (1, f"missing: {extra}\n"))
            with self.subTest(type=ticket_type, complete=True):
                self.assertEqual(self.check(make_body(ticket_type))[0], 0)

    def test_extras_of_another_type_are_not_required(self):
        self.assertEqual(self.check(make_body("chore")), (0, ""))

    def test_type_may_carry_a_trailing_parenthesis(self):
        body = make_body("chore").replace("## Type\nchore", "## Type\nchore (CI)")
        self.assertEqual(self.check(body), (0, ""))

    def test_unknown_type(self):
        body = make_body("chore").replace("## Type\nchore", "## Type\nfeature")
        self.assertEqual(
            self.check(body),
            (1, "unknown type 'feature'; valid types: feat, fix, docs, refactor, test, perf, chore\n"),
        )

    def test_type_left_empty_by_stripping_is_unknown_not_skipped(self):
        for text in ("(feat)", "( feat )"):
            with self.subTest(type=text):
                body = make_body("feat", drop=("Who uses it", "Usage example"))
                body = body.replace("## Type\nfeat", f"## Type\n{text}")
                code, out = self.check(body)
                self.assertEqual(code, 1)
                self.assertTrue(out.startswith(f"unknown type '{text}'"), out)

    def test_body_starting_with_a_byte_order_mark_passes(self):
        self.assertEqual(self.check("\ufeff" + make_body("chore")), (0, ""))

    def test_one_complete_fixture_per_type(self):
        for ticket_type in TYPES:
            with self.subTest(type=ticket_type):
                code, out = run_main("--body-file", str(FIXTURES / f"ok-{ticket_type}.md"))
                self.assertEqual((code, out), (0, ""))

    def test_two_goals_fixture_is_complete_for_the_script(self):
        self.assertEqual(run_main("--body-file", str(FIXTURES / "two-unrelated-items.md")), (0, ""))

    def test_unreadable_body_file_exits_2_without_a_traceback(self):
        latin1 = self.tmp / "latin1.md"
        latin1.write_bytes(b"## Goal\n\xff\xfe")
        bad = {"missing": "/nonexistent/body.md", "directory": str(self.tmp), "not utf-8": str(latin1)}
        for label, path in bad.items():
            with self.subTest(file=label):
                code, out, err = run_all("--body-file", path)
                self.assertEqual((code, out), (2, ""))
                self.assertTrue(err.startswith("error: "), err)
                self.assertNotIn("Traceback", err)

    def test_body_over_the_size_cap_exits_2(self):
        path = self.write("big.md", "x" * (check_ticket.MAX_BODY_CHARS + 1))
        code, out, err = run_all("--body-file", path)
        self.assertEqual((code, out), (2, ""))
        self.assertTrue(err.startswith("error: "), err)

    def test_body_at_the_size_cap_is_read(self):
        path = self.write("edge.md", "x" * check_ticket.MAX_BODY_CHARS)
        self.assertEqual(run_all("--body-file", path)[0], 1)


class UsageTest(unittest.TestCase):
    def test_body_file_is_required(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                check_ticket.main([])
        self.assertEqual(ctx.exception.code, 2)

    def test_config_flag_is_gone(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                check_ticket.main(["--body-file", "x", "--config", "y"])
        self.assertEqual(ctx.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
